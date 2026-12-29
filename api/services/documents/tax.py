"""The tax family: the W-2/1099 commit warnings + the upserts.

§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the tax
kind's DB side: the money-field/box-map constants, the ledger
DIV cross-check warnings and the two fingerprint upserts (the
W-2 upsert reuses the 1099 box-map columns). The tax PROMPT +
extraction warnings ride ``reconcile.py`` with the shape chain.
"""

from __future__ import annotations


import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import LedgerEntry, TaxDocument
from api.services.documents.reconcile import _money_text
from api.services.documents.schemas import (
    _W2_MONEY_FIELDS,
    Tax1099Fields,
    W2Fields,
)
from api.statement_map import TAX1099_MAP, render_sections

logger = logging.getLogger(__name__)

_OCR_LOW_CONFIDENCE_WARNING_CAP = 3
#: Per-form mapping from Tax1099Fields money fields to the reused W-2 box
#: columns: INT maps interest_income/withheld to Box 1/Box 2; DIV maps
#: ordinary/qualified dividends to Box 1/Box 3 and withheld to Box 2.
_TAX1099_BOX_MAP: Dict[str, Dict[str, str]] = {
    "1099-INT": {
        "interest_income": "box1_wages",
        "federal_withheld": "box2_federal_withheld",
    },
    "1099-DIV": {
        "ordinary_dividends": "box1_wages",
        "qualified_dividends": "box3_ss_wages",
        "federal_withheld": "box2_federal_withheld",
    },
}
def tax1099_prompt() -> str:
    """Extraction prompt for a Form 1099-INT / 1099-DIV (§12.7zw: the
    field semantics ride the schema's ``Field(description=...)``).
    §12.7zpq: ``TAX1099_MAP`` is load-bearing (same contract as the
    W-2's)."""
    return (
        "Extract the 1099 from the document as JSON matching the schema. "
        "Send every money value as a decimal string without currency "
        "symbols; use null when a box is absent.\n" + render_sections(TAX1099_MAP)
    )

def tax1099_warnings(fields: Tax1099Fields) -> List[str]:
    """Reconciliation warnings for one extracted 1099-INT/1099-DIV."""
    warnings: List[str] = []
    if not 1999 <= fields.tax_year <= 2100:
        warnings.append(
            f"Tax year {fields.tax_year} looks out of range (expected 1999-2100)."
        )
    if not fields.payer.strip():
        warnings.append("Payer name is empty; verify the 1099 issuer.")
    if fields.form == "1099-INT" and (
        fields.interest_income is None and fields.federal_withheld is None
    ):
        warnings.append(
            "The 1099-INT carried neither interest income nor federal "
            "withheld — verify the extraction."
        )
    if fields.form == "1099-DIV" and (
        fields.ordinary_dividends is None
        and fields.qualified_dividends is None
        and fields.federal_withheld is None
    ):
        warnings.append(
            "The 1099-DIV carried no dividend or withholding money — "
            "verify the extraction."
        )
    if fields.qualified_dividends is not None and fields.ordinary_dividends is not None:
        if fields.qualified_dividends > fields.ordinary_dividends:
            warnings.append(
                "Qualified dividends exceed ordinary dividends — unusual; "
                "worth a quick review."
            )
    return warnings

def _entry_year(ts: str) -> Optional[int]:
    """Parse a ledger timestamp into its calendar year, or None when invalid."""
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts).date().year
    except ValueError:
        try:
            return date.fromisoformat(ts[:10]).year
        except ValueError:
            return None


def _ledger_dividend_total(db: Session, tax_year: int) -> Optional[Decimal]:
    """
    Total ledger dividends for one tax year (the ``DIVIDEND``-kind sum that
    :func:`api.services.tax.investments_tax` aggregates), or ``None`` when the
    query fails — the commit-time cross-check is fail-safe: an unanswerable
    query means no warning, never a crash. A year with no ``DIVIDEND`` entries
    sums to zero (the same total the tax service reports for it).
    """
    try:
        entries = db.scalars(
            select(LedgerEntry).where(LedgerEntry.kind == "DIVIDEND")
        ).all()
    except Exception as exc:
        logger.warning("Ledger dividend query failed: %s", exc, exc_info=True)
        return None
    try:
        total = Decimal("0")
        for entry in entries:
            if _entry_year(entry.ts) != tax_year:
                continue
            total += parse_decimal(entry.usd, field="ledger.usd")
        return money(total, field="ledger.usd")
    except Exception as exc:
        logger.warning("Ledger dividend total failed: %s", exc, exc_info=True)
        return None


def _tax1099_commit_warnings(
    db: Session, fields: Tax1099Fields
) -> List[str]:
    """Commit-time reconciliation for a 1099-DIV: ledger dividend cross-check.

    Warns when a committed 1099-DIV's ordinary dividends differ from the
    ledger's ``DIVIDEND`` total for that tax year by more than a cent. Any
    ledger-query failure degrades to no warning.
    """
    if fields.form != "1099-DIV" or fields.ordinary_dividends is None:
        return []
    ledger_total = _ledger_dividend_total(db, fields.tax_year)
    if ledger_total is None:
        return []
    reported = money(fields.ordinary_dividends, field="ordinary_dividends")
    if abs(reported - ledger_total) <= Decimal("0.01"):
        return []
    return [
        f"Committed 1099-DIV ordinary dividends ({_money_text(reported)}) "
        f"differ from the ledger's {fields.tax_year} dividend total "
        f"({_money_text(ledger_total)})."
    ]


def _upsert_tax_document(
    db: Session, fields: Tax1099Fields, fingerprint: str
) -> int:
    """Insert or update a 1099 row keyed by (tax_year, issuer, form_type)."""
    issuer = fields.payer.strip()
    box_map = _TAX1099_BOX_MAP[fields.form]
    existing = db.scalars(
        select(TaxDocument).where(
            TaxDocument.tax_year == fields.tax_year,
            TaxDocument.issuer == issuer,
            TaxDocument.form_type == fields.form,
        )
    ).first()
    if existing is None:
        row = TaxDocument(
            tax_year=fields.tax_year,
            issuer=issuer,
            ein=fields.tin.strip(),
            state="",
            form_type=fields.form,
            source_sha256=fingerprint,
        )
        for source_name, column in box_map.items():
            setattr(row, column, getattr(fields, source_name))
        db.add(row)
        db.flush()
        return row.id
    for source_name, column in box_map.items():
        value = getattr(fields, source_name)
        if value is not None:
            setattr(existing, column, value)
    if fields.tin.strip():
        existing.ein = fields.tin.strip()
    existing.source_sha256 = fingerprint
    db.flush()
    return existing.id


def _upsert_w2_tax_document(
    db: Session, fields: W2Fields, fingerprint: str
) -> int:
    """Insert or update the W-2 TaxDocument keyed by (tax_year, issuer)."""
    issuer = fields.employer.strip()
    existing = db.scalars(
        select(TaxDocument).where(
            TaxDocument.tax_year == fields.tax_year,
            TaxDocument.issuer == issuer,
            TaxDocument.form_type == "W-2",
        )
    ).first()
    if existing is None:
        row = TaxDocument(
            tax_year=fields.tax_year,
            issuer=issuer,
            ein=fields.ein.strip(),
            state=fields.state.strip(),
            form_type="W-2",
            source_sha256=fingerprint,
        )
        for name in _W2_MONEY_FIELDS:
            setattr(row, name, getattr(fields, name))
        db.add(row)
        db.flush()
        return row.id
    for name in _W2_MONEY_FIELDS:
        value = getattr(fields, name)
        if value is not None:
            setattr(existing, name, value)
    if fields.ein.strip():
        existing.ein = fields.ein.strip()
    if fields.state.strip():
        existing.state = fields.state.strip()
    existing.source_sha256 = fingerprint
    db.flush()
    return existing.id

