"""Incomes section services — the S4 gross-to-net rehaul (§5.1/D4/D5/D12).

Deterministic, no LLM. Two axes back the report:

- **Sources** (``income_sources`` table): where income came from —
  employer, client, person. ``kind`` marks the W-2 employers that carry
  the D5 gross baseline.
- **Allocations** (``income_allocations`` table + the
  ``kv_state["income_allocations"]`` vocabulary): where gross went
  before it hit the bank — 401k, healthcare, deferred comp, garnishment,
  taxes. The vocabulary is editable at runtime (same KVState pattern as
  ``bank_category_aliases``); D12 ships the schema + default vocabulary
  now and the W-2/garnishment data later.

The waterfall aggregates a period window: net deposits (income
transactions, transfer categories excluded) split into allocated vs
unallocated, the source breakdown, the allocation breakdown, and the
latest W-2 gross baseline with its deposits-vs-gross variance. Money is
Decimal TEXT everywhere.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

import json

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import (
    FinancialCategory,
    IncomeAllocation,
    IncomeSource,
    KVState,
    TaxDocument,
    Transaction,
)

ZERO = Decimal("0.00")

#: ``kv_state`` key holding the editable allocation vocabulary (D12).
ALLOCATIONS_KEY = "income_allocations"

#: D12 default vocabulary — seeded by migration ``0012_income_sources``.
DEFAULT_ALLOCATIONS: Tuple[str, ...] = (
    "401k",
    "Healthcare",
    "Deferred Comp",
    "Garnishment",
    "Taxes",
)

#: The income sources that carry the D5 gross baseline (W-2 employers).
W2_KIND = "w2_employer"

#: Label for income transactions with no bound source (backfill surface).
UNASSIGNED_SOURCE = "Unassigned"


class IncomeSourceNotFoundError(ValueError):
    """Raised when an income source id does not exist."""


class IncomeSourceConflictError(ValueError):
    """Raised when a source name already exists (case-insensitive)."""


# ---------------------------------------------------------------------------
# Window helpers (mirror sections._period)
# ---------------------------------------------------------------------------


def _period(days: int) -> Tuple[datetime, datetime]:
    """The trailing ``days``-day window ending now, in the storage shape.

    Transaction dates are stored NAIVE local wall-clock (manual rows go
    through ``tracker._normalize_dt`` which strips the offset; imports use
    ``datetime.combine(row.date, time.min)``), so the window bounds must be
    naive-local too — the same anchor sections' ``_period`` uses. An aware
    (UTC) bound silently drops same-day rows from the trailing window: the
    ``days=1`` fallback missed a deposit dated ``date.today()`` whenever the
    UTC-anchored window start passed midnight (the §12.7zj fix).
    """
    end = datetime.now()
    start = end - timedelta(days=days)
    return start, end


def _resolve_period(
    start: Optional[datetime], end: Optional[datetime], days: int
) -> Tuple[datetime, datetime]:
    """An explicit ``start``/``end`` window wins, else the trailing ``days``.

    The PeriodPicker UI sends explicit ISO dates (month presets, year+month,
    or a custom from/to); the trailing window remains the fallback for
    callers that only know the day count. Mirrors sections' ``_period_range``
    so the waterfall agrees with the other section reports.
    """
    if start is not None and end is not None:
        if start > end:
            raise ValueError("The range start must be on or before its end.")
        if (end - start).days > 3650:
            raise ValueError("The range must span at most 3650 days.")
        return start, end
    return _period(days)


# ---------------------------------------------------------------------------
# Sources CRUD
# ---------------------------------------------------------------------------


def list_sources(db: Session) -> List[IncomeSource]:
    stmt = select(IncomeSource).order_by(
        IncomeSource.name.asc(), IncomeSource.id.asc()
    )
    return list(db.scalars(stmt).all())


def _find_source_by_name(db: Session, name: str) -> Optional[IncomeSource]:
    """Case-insensitive name lookup (the service-level uniqueness rule)."""
    return db.execute(
        select(IncomeSource).where(IncomeSource.name.ilike(name.strip()))
    ).scalar_one_or_none()


def create_source(db: Session, name: str, kind: str, notes: str = "") -> IncomeSource:
    trimmed = name.strip()
    if not trimmed:
        raise ValueError("Source name must not be empty")
    if _find_source_by_name(db, trimmed) is not None:
        raise IncomeSourceConflictError(
            f"An income source named {trimmed!r} already exists"
        )
    source = IncomeSource(name=trimmed, kind=kind, notes=notes.strip())
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


def update_source(db: Session, source_id: int, name: str, kind: str, notes: str) -> IncomeSource:
    source = db.get(IncomeSource, source_id)
    if source is None:
        raise IncomeSourceNotFoundError(f"Unknown income source: {source_id}")
    trimmed = name.strip()
    if not trimmed:
        raise ValueError("Source name must not be empty")
    existing = _find_source_by_name(db, trimmed)
    if existing is not None and existing.id != source.id:
        raise IncomeSourceConflictError(
            f"An income source named {trimmed!r} already exists"
        )
    source.name = trimmed
    source.kind = kind
    source.notes = notes.strip()
    db.commit()
    db.refresh(source)
    return source


def delete_source(db: Session, source_id: int) -> bool:
    """Delete one source; its bound transactions fall back to Unassigned.

    §12.7zt: ``transactions.source_id`` has no ``ON DELETE`` behavior, so
    deleting a source with bound rows used to raise an FK IntegrityError
    (a 500 in prod). Unbind first — the rows become ``Unassigned`` and
    the family re-appears in the suggestions — then delete.
    """
    source = db.get(IncomeSource, source_id)
    if source is None:
        return False
    bound = db.scalars(
        select(Transaction).where(Transaction.source_id == source_id)
    ).all()
    for transaction in bound:
        transaction.source_id = None
    db.delete(source)
    db.commit()
    return True


def bind_transactions_to_source(
    db: Session,
    source_id: int,
    description_contains: Optional[str] = None,
) -> int:
    """Bind matching UNBOUND income transactions to one source.

    The "income from where" wiring: payroll/rent deposits land Unassigned
    at import, and this bulk-binds them once the source exists. Only
    positive non-transfer rows with ``source_id IS NULL`` match — a row
    already bound to another source is never overwritten (pass
    ``overwrite=False`` semantics). ``description_contains``
    (case-insensitive substring) narrows the match; ``None``/blank binds
    every unbound income row. Returns the bound count.
    """
    source = db.get(IncomeSource, source_id)
    if source is None:
        raise IncomeSourceNotFoundError(f"Unknown income source: {source_id}")
    transfers = _transfer_names(db)
    stmt = select(Transaction).where(Transaction.source_id.is_(None))
    needle = (description_contains or "").strip().lower()
    if needle:
        stmt = stmt.where(func.lower(Transaction.description).contains(needle))
    transactions = db.scalars(stmt).all()
    bound = 0
    for transaction in transactions:
        if transaction.category in transfers:
            continue
        # §12.7zxy: the structural guard — a paired transfer leg is an
        # inter-account move whatever its category says, so it never
        # binds to an income source.
        if transaction.transfer_pair_id is not None:
            continue
        if parse_decimal(transaction.amount) <= ZERO:
            continue
        transaction.source_id = source_id
        bound += 1
    db.commit()
    return bound


# ---------------------------------------------------------------------------
# §12.7zk: the unassigned-income source proposals
# ---------------------------------------------------------------------------


#: Up to this many example descriptions per proposal (the UI shows them
#: as context; the bind needle is the family label, not the examples).
_MAX_SOURCE_EXAMPLES = 5

#: Up to this many proposals the surface returns (largest families first).
_MAX_SOURCE_PROPOSALS = 12

#: The NFCU statement boilerplate that prefixes every payroll deposit
#: ("Deposit - ACH Paid From <employer> …" / "Deposit - <employer> …").
#: Stripped from the family label so the proposal names the source,
#: not the bank's phrasing.
_BOILERPLATE_PREFIX_RE = re.compile(
    r"^(?:DEPOSIT\s+)?(?:-?\s*)?(?:ACH\s+PAID\s+FROM\s+)?"
)

#: Trailing role tokens that describe the deposit's kind, not its source
#: ("… Payroll", "… Salary") — stripped so the label stays the source.
_ROLE_TOKENS = frozenset({"PAYROLL", "SALARY"})


def _is_code_token(token: str) -> bool:
    """A trailing merchant code, not a source name ("REFD", "MBBK").

    NFCU prints concatenated merchant codes at the row's end; a token
    with NO vowels of 4+ characters is a code (real names carry vowels —
    "DIVIDEND", "MOBILE", "MOM", "DB", "TAX" all survive).
    """
    return len(token) >= 4 and not any(
        character in "AEIOU" for character in token
    )


def _source_family_label(description: str) -> str:
    """The normalized family label of one description (§12.7zk).

    Deterministic normalization, largest-family-first grouping input:

    1. Whitespace collapse + uppercase (case-insensitive grouping).
    2. Drop every token CONTAINING A DIGIT — the bank's fixed 5-char ACH
       suffix ("01Afd1"), the check/statement reference ("0001301315")
       and the merchant code ("81581") are noise, not source identity.
    3. Strip the statement boilerplate prefix ("Deposit - ACH Paid
       From", "Deposit -").
    4. Strip trailing role tokens ("Payroll"/"Salary") and trailing
       vowel-less merchant codes ("GASTTAXRFD", "REFD").

    The result is the proposed source name (title-cased) AND the bind
    needle — the same substring ``PUT /sources/{id}/bind`` matches on,
    so the family's rows and the proposal always agree.
    """
    collapsed = " ".join(description.strip().split()).upper()
    if not collapsed:
        return ""
    tokens = [
        token
        for token in collapsed.split()
        if not any(character.isdigit() for character in token)
    ]
    label = _BOILERPLATE_PREFIX_RE.sub("", " ".join(tokens)).strip()
    # Strip trailing role tokens and merchant-code tails until stable.
    while True:
        parts = label.rsplit(" ", 1)
        if len(parts) != 2:
            break
        last = parts[1]
        if last not in _ROLE_TOKENS and not _is_code_token(last):
            break
        candidate = parts[0].strip()
        if not candidate:
            break
        label = candidate
    return label.strip()


def _source_kind_for(label: str, category: str) -> str:
    """The proposed kind for one family (§12.7zk heuristic, §12.7zt extended).

    Payroll/salary/employer rows are salary (or W-2 employers); rent,
    dividend/interest, gift, refund and rewards rows get their own
    first-class kinds; everything else is ``other_income``. The UI
    shows the kind next to the name and the user can change it before
    accepting — the proposal is a starting point, not a verdict.
    """
    haystack = f"{label} {category}".lower()
    if "dividend" in haystack or "interest" in haystack:
        return "dividends"
    if "rent" in haystack:
        return "rent"
    if "payroll" in haystack or "salary" in haystack or "wage" in haystack:
        return "salary"
    if "gift" in haystack:
        return "gifts"
    if "refund" in haystack:
        return "refund"
    if "reward" in haystack:
        return "rewards"
    return "other_income"


def propose_income_source_suggestions(db: Session) -> List[Dict[str, Any]]:
    """Propose source name + kind + bind needles for the unassigned rows.

    Deterministic family grouping over the UNBOUND positive non-transfer
    income rows: descriptions are normalized (:func:`_source_family_label`)
    and grouped, largest family first. A family whose normalized label
    matches an existing source name (case-insensitive) carries that
    source's ``existing_source_id`` — the UI can offer a plain bind
    instead of a create. This is the "detect the income source" half of
    the report: no LLM, no floats, and the accept path is the existing
    create + bind endpoints (one POST + one PUT per proposal).
    """
    transfers = _transfer_names(db)
    rows = [
        transaction
        for transaction in db.scalars(
            select(Transaction).where(Transaction.source_id.is_(None))
        ).all()
        if transaction.category not in transfers
        # §12.7zxy: the structural guard — a paired transfer leg is an
        # inter-account move, never an income row to propose from.
        and transaction.transfer_pair_id is None
        and parse_decimal(transaction.amount) > ZERO
    ]
    if not rows:
        return []

    existing_names = {
        source.name.strip().upper(): source.id for source in list_sources(db)
    }

    families: Dict[str, Dict[str, Any]] = {}
    for transaction in rows:
        label = _source_family_label(transaction.description or "")
        if not label:
            continue
        family = families.setdefault(
            label,
            {
                "row_count": 0,
                "amount": ZERO,
                "examples": [],
                "category": transaction.category,
                "existing_source_id": existing_names.get(label),
            },
        )
        family["row_count"] += 1
        family["amount"] += parse_decimal(transaction.amount)
        if len(family["examples"]) < _MAX_SOURCE_EXAMPLES:
            family["examples"].append(transaction.description)

    proposals: List[Dict[str, Any]] = []
    for label, family in families.items():
        # A family already covered by an existing source keeps its id but
        # only surfaces when it still has rows (the bind can still run).
        proposals.append(
            {
                "name": label.title(),
                "kind": _source_kind_for(label, family["category"]),
                "row_count": family["row_count"],
                "amount": str(
                    money(family["amount"], field="transactions.amount")
                ),
                "examples": family["examples"],
                "bind_needles": [label],
                "existing_source_id": family["existing_source_id"],
            }
        )
    proposals.sort(key=lambda item: (-item["row_count"], item["name"]))
    return proposals[:_MAX_SOURCE_PROPOSALS]


def _transfer_names(db: Session) -> frozenset:
    """Every ``is_transfer`` category name (excluded from income binding)."""
    return frozenset(
        db.scalars(
            select(FinancialCategory.name).where(
                FinancialCategory.is_transfer.is_(True)
            )
        ).all()
    )


# ---------------------------------------------------------------------------
# Allocation vocabulary (KVState-backed, D12)
# ---------------------------------------------------------------------------


def _read_vocabulary(db: Session) -> List[str]:
    row = db.get(KVState, ALLOCATIONS_KEY)
    if row is None:
        return list(DEFAULT_ALLOCATIONS)
    try:
        parsed = json.loads(row.value)
    except ValueError:
        return list(DEFAULT_ALLOCATIONS)
    if not isinstance(parsed, list):
        return list(DEFAULT_ALLOCATIONS)
    return [str(item) for item in parsed]


def _write_vocabulary(db: Session, values: List[str]) -> None:
    row = db.get(KVState, ALLOCATIONS_KEY)
    serialized = json.dumps(values)
    if row is None:
        db.add(KVState(key=ALLOCATIONS_KEY, value=serialized))
    else:
        row.value = serialized


def list_allocations(db: Session) -> List[str]:
    return _read_vocabulary(db)


def add_allocation(db: Session, name: str) -> List[str]:
    trimmed = name.strip()
    if not trimmed:
        raise ValueError("Allocation name must not be empty")
    values = _read_vocabulary(db)
    if any(value.lower() == trimmed.lower() for value in values):
        raise ValueError(f"Allocation {trimmed!r} already exists")
    values.append(trimmed)
    _write_vocabulary(db, values)
    db.commit()
    return values


def remove_allocation(db: Session, name: str) -> List[str]:
    values = _read_vocabulary(db)
    remaining = [value for value in values if value.lower() != name.strip().lower()]
    if len(remaining) == len(values):
        raise ValueError(f"Unknown allocation: {name}")
    _write_vocabulary(db, remaining)
    db.commit()
    return remaining


# ---------------------------------------------------------------------------
# Per-transaction allocation writes (used by the tracker wiring)
# ---------------------------------------------------------------------------


def replace_allocations(
    db: Session,
    transaction: Transaction,
    entries: List[Tuple[str, Decimal]],
) -> None:
    """Replace one transaction's allocation rows (S4 wiring)."""
    stmt = select(IncomeAllocation).where(
        IncomeAllocation.transaction_id == transaction.id
    )
    for existing in db.scalars(stmt).all():
        db.delete(existing)
    db.flush()
    for allocation, amount in entries:
        db.add(
            IncomeAllocation(
                transaction_id=transaction.id,
                allocation=allocation,
                amount=money(amount),
            )
        )


def delete_allocations_for_transaction(db: Session, transaction_id: int) -> None:
    stmt = select(IncomeAllocation).where(
        IncomeAllocation.transaction_id == transaction_id
    )
    for allocation in db.scalars(stmt).all():
        db.delete(allocation)


def _allocations_by_transaction(db: Session) -> Dict[int, List[Dict[str, Any]]]:
    stmt = select(IncomeAllocation).order_by(IncomeAllocation.id.asc())
    grouped: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for allocation in db.scalars(stmt).all():
        grouped[allocation.transaction_id].append(
            {"allocation": allocation.allocation, "amount": parse_decimal(allocation.amount)}
        )
    return dict(grouped)


# ---------------------------------------------------------------------------
# Waterfall report (§5.6 Incomes row: gross-to-net waterfall + breakdowns)
# ---------------------------------------------------------------------------


def income_waterfall(
    db: Session,
    days: int = 90,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Aggregate the period window into the gross-to-net waterfall shape.

    ``net_deposits`` — positive non-transfer income transactions in the
    window. ``allocated``/``unallocated`` — the sum of bound
    ``income_allocations`` on those transactions vs the remainder.
    ``by_source`` — per source name (including ``Unassigned`` for
    transactions with no bound source). ``by_allocation`` — per
    vocabulary name. ``w2_baseline`` — the latest W-2 box-1 gross with
    ``deposits_vs_gross`` variance (zero/absent until the W-2 exists,
    D5/D12). An explicit ``start``/``end`` window (the PeriodPicker's
    custom range) wins over the trailing ``days`` window.
    """
    window_start, window_end = _resolve_period(start, end, days)
    transfers = _transfer_names(db)
    transactions = [
        tx
        for tx in db.scalars(
            select(Transaction).where(
                Transaction.date >= window_start, Transaction.date <= window_end
            )
        ).all()
        if tx.category not in transfers
        # §12.7zxy: the structural guard — a paired transfer leg is an
        # inter-account move, never a net-deposit row.
        and tx.transfer_pair_id is None
        and parse_decimal(tx.amount) > ZERO
    ]

    sources_by_id = {source.id: source for source in list_sources(db)}
    allocations_by_tx = _allocations_by_transaction(db)

    net_deposits = ZERO
    allocated = ZERO
    by_source: Dict[str, Decimal] = defaultdict(lambda: ZERO)
    by_allocation: Dict[str, Decimal] = defaultdict(lambda: ZERO)
    for transaction in transactions:
        amount = parse_decimal(transaction.amount)
        net_deposits += amount
        label = (
            sources_by_id[transaction.source_id].name
            if transaction.source_id is not None
            and transaction.source_id in sources_by_id
            else UNASSIGNED_SOURCE
        )
        by_source[label] += amount
        for entry in allocations_by_tx.get(transaction.id, []):
            by_allocation[entry["allocation"]] += entry["amount"]
            allocated += entry["amount"]

    w2_baseline, w2_issuer, w2_year = _latest_w2(db)

    return {
        "period_start": window_start,
        "period_end": window_end,
        "net_deposits": net_deposits,
        "allocated": allocated,
        "unallocated": net_deposits - allocated,
        "by_source": dict(by_source),
        "by_allocation": dict(by_allocation),
        "w2_baseline": w2_baseline,
        "w2_issuer": w2_issuer,
        "w2_year": w2_year,
        "deposits_vs_gross": net_deposits - w2_baseline if w2_baseline is not None else None,
    }


def _latest_w2(db: Session) -> Tuple[Optional[Decimal], str, Optional[int]]:
    """The most recent W-2 box-1 gross (D5 baseline; None until a W-2 exists)."""
    stmt = select(TaxDocument).where(TaxDocument.form_type == "W-2")
    documents = list(db.scalars(stmt).all())
    if not documents:
        return None, "", None
    latest = max(documents, key=lambda doc: (doc.tax_year, doc.id))
    if latest.box1_wages is None:
        return None, latest.issuer, latest.tax_year
    return parse_decimal(latest.box1_wages), latest.issuer, latest.tax_year


def _transfer_names(db: Session) -> frozenset:
    stmt = select(FinancialCategory.name).where(FinancialCategory.is_transfer)
    return frozenset(db.scalars(stmt).all())
