"""Document extraction pipeline: PDF/text triage, LLM extraction, reconciliation.

Deterministic side of the §8.2 document track. The LLM is imported lazily
inside functions so every helper here stays unit-testable without an LLM
environment; its output is treated as untrusted input and re-validated
deterministically (money via :func:`api.database.money`, dates via
``datetime.date.fromisoformat``). Bank-statement rows are fed through the
existing CSV imports service, so dedupe/category logic is never duplicated.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import os
import tempfile
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import DocumentImport, MortgageStatement, TaxDocument
from api.schemas import (
    DocumentCommitRequest,
    DocumentCommitResult,
    DocumentPreview,
    ImportCommitRequest,
    ImportCommitRow,
    ImportPreviewRequest,
)
from api.services import imports as imports_service

DOCUMENT_KINDS = ("w2", "mortgage", "bank_statement")
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_TEXT_CHARS = 400_000  # ~pages cap guard
MAX_BANK_ROWS = 2000
ALLOWED_PDF_CONTENT_TYPES = {"application/pdf"}
ALLOWED_TEXT_SUFFIXES = {".txt", ".text", ".md"}

_RATE_SCALE = Decimal("0.0001")
_W2_MONEY_FIELDS = (
    "box1_wages",
    "box2_federal_withheld",
    "box3_ss_wages",
    "box4_ss_tax",
    "box5_medicare_wages",
    "box6_medicare_tax",
    "box16_state_wages",
    "box17_state_tax",
)
_MORTGAGE_MONEY_FIELDS = (
    "total_payment",
    "principal",
    "interest",
    "escrow",
    "remaining_balance",
)


class DocumentPreviewError(ValueError):
    """Raised when a document cannot be previewed (maps to HTTP 400)."""


# ---------------------------------------------------------------------------
# File sniffing + text extraction (deterministic; OCR degrades fail-safe)
# ---------------------------------------------------------------------------


def sniff_pdf(page_texts: List[str]) -> str:
    """Guess the document kind from concatenated page text."""
    text = "\n".join(page_texts).lower()
    if "form w-2" in text or "wage and earnings statement" in text:
        return "w2"
    mortgage_hints = ("escrow", "principal and interest", "loan number", "loan #", "lender")
    if any(hint in text for hint in mortgage_hints):
        return "mortgage"
    return "bank_statement"


def extract_pdf_text(raw: bytes) -> List[str]:
    """Return per-page text from a PDF; [] when pypdf is missing or fails."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw))
        return [(page.extract_text() or "") for page in reader.pages]
    except Exception:
        return []


def ocr_pdf_pages(raw: bytes) -> List[str]:
    """
    Run OCRmyPDF over a scanned PDF and return per-page text.

    The ``ocrmypdf`` import is lazy so the module stays importable without the
    dependency (the local dev venv may lack it, and the prod image installs it
    via pip). The PDF is written to a temporary file and OCR'd with
    ``skip_text=True`` — pages that already carry a text layer are left
    untouched, only image-only pages get OCR'd. The searchable PDF is then read
    back with :func:`extract_pdf_text`. Any failure (missing ocrmypdf, missing
    tesseract binary, parse error) degrades to ``[]`` — OCR never crashes the
    upload endpoint.
    """
    src_path = ""
    dst_path = ""
    try:
        import ocrmypdf

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as src:
            src.write(raw)
            src_path = src.name
        dst_path = src_path + ".ocr.pdf"
        ocrmypdf.ocr(
            src_path,
            dst_path,
            skip_text=True,
            language="eng",
            output_type="pdf",
            jobs=1,
        )
        with open(dst_path, "rb") as ocr_file:
            return extract_pdf_text(ocr_file.read())
    except Exception:
        return []
    finally:
        for path in (src_path, dst_path):
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass


LOCAL_HOST_MARKERS = (
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "::1",
    "host.docker.internal",
    ".internal",
    ".lan",
)


def llm_host_is_local() -> bool:
    """True when LLM_HOST points at a local/private endpoint (or is unset)."""
    host = os.getenv("LLM_HOST", "").strip()
    if not host:
        return True  # unconfigured: extraction fails safe to a VETO anyway
    lowered = host.lower()
    return any(marker in lowered for marker in LOCAL_HOST_MARKERS)


def prepare_document_text(
    *, filename: str, content_type: str, raw: bytes, provided_text: Optional[str]
) -> Tuple[List[str], str]:
    """
    Return ``(page_texts, source)`` for an upload.

    ``source`` is one of ``"pdf-text-layer"``, ``"pdf-ocr"`` (scanned PDFs
    recognized by OCRmyPDF/Tesseract), ``"pdf-no-text-layer"`` or
    ``"upload-text"``. PDFs are parsed with pypdf; image-only PDFs fall back
    to OCR (:func:`ocr_pdf_pages`, which degrades to ``[]`` on any failure);
    text uploads must supply ``provided_text`` (the browser reads files with
    ``file.text()``, exactly like the CSV importer).
    """
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError(
            f"Document exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit"
        )
    suffix = ""
    dot = filename.rfind(".")
    if dot != -1:
        suffix = filename[dot:].lower()
    if content_type in ALLOWED_PDF_CONTENT_TYPES or suffix == ".pdf":
        page_texts = extract_pdf_text(raw)
        if not any(page.strip() for page in page_texts):
            # Scanned/image-only PDF: try OCR (fail-safe degrades to []).
            ocr_texts = ocr_pdf_pages(raw)
            if any(page.strip() for page in ocr_texts):
                return ocr_texts, "pdf-ocr"
            return [], "pdf-no-text-layer"
        return page_texts, "pdf-text-layer"
    if content_type.startswith("text/") or suffix in ALLOWED_TEXT_SUFFIXES:
        text = (provided_text or "").strip()
        if not text:
            raise ValueError(
                "Provide document text for this upload (paste the statement "
                "text or upload a PDF with a text layer)."
            )
        if len(text) > MAX_TEXT_CHARS:
            raise ValueError(
                f"Document text exceeds the {MAX_TEXT_CHARS} character limit"
            )
        return [text], "upload-text"
    raise ValueError(f"Unsupported content type: {content_type}")


# ---------------------------------------------------------------------------
# Pydantic extraction schemas (module level, exported for tests)
# ---------------------------------------------------------------------------


class W2Fields(BaseModel):
    model_config = ConfigDict(extra="ignore")

    employer: str
    ein: str = ""
    tax_year: int
    box1_wages: Optional[Decimal] = None
    box2_federal_withheld: Optional[Decimal] = None
    box3_ss_wages: Optional[Decimal] = None
    box4_ss_tax: Optional[Decimal] = None
    box5_medicare_wages: Optional[Decimal] = None
    box6_medicare_tax: Optional[Decimal] = None
    box16_state_wages: Optional[Decimal] = None
    box17_state_tax: Optional[Decimal] = None
    state: str = ""


class MortgageFields(BaseModel):
    model_config = ConfigDict(extra="ignore")

    lender: str
    loan_number: str = ""
    #: ISO date string or null.
    statement_date: Optional[str] = None
    due_day: Optional[int] = None
    total_payment: Optional[Decimal] = None
    principal: Optional[Decimal] = None
    interest: Optional[Decimal] = None
    escrow: Optional[Decimal] = None
    remaining_balance: Optional[Decimal] = None
    interest_rate_percent: Optional[Decimal] = None


class BankRow(BaseModel):
    date: str
    description: str
    #: Signed decimal string; negative = debit.
    amount: str
    running_balance: Optional[str] = None


class BankStatementFields(BaseModel):
    model_config = ConfigDict(extra="ignore")

    account: str = ""
    rows: List[BankRow] = []


# ---------------------------------------------------------------------------
# Prompt builders (deterministic, pure)
# ---------------------------------------------------------------------------


def w2_prompt() -> str:
    """Extraction prompt for a Form W-2."""
    return (
        "Extract the W-2 fields as JSON. Return the employer name, EIN, "
        "tax year, the state code, and the money boxes: box1_wages, "
        "box2_federal_withheld, box3_ss_wages, box4_ss_tax, "
        "box5_medicare_wages, box6_medicare_tax, box16_state_wages and "
        "box17_state_tax. Boxes may be null when absent. Send money as "
        "decimal strings without currency symbols."
    )


def mortgage_prompt() -> str:
    """Extraction prompt for a mortgage statement."""
    return (
        "Extract the mortgage statement fields as JSON: lender, loan_number, "
        "statement_date (ISO date or null), due_day (1..31), total_payment, "
        "the principal / interest / escrow split, remaining_balance and "
        "interest_rate_percent (e.g. 6.5 for 6.5%). Send money as decimal "
        "strings without currency symbols; use null when a field is absent."
    )


def bank_prompt() -> str:
    """Extraction prompt for a bank statement."""
    return (
        "Extract the bank statement as JSON: the account name and a rows "
        "array with date (ISO), description, amount (signed decimal string; "
        "negative = debit) and running_balance (or null) for every "
        "transaction line."
    )


# ---------------------------------------------------------------------------
# Reconciliation checks (flag, never auto-accept)
# ---------------------------------------------------------------------------


def _money_text(value: Decimal) -> str:
    return f"${value:,.2f}"


def w2_warnings(fields: W2Fields) -> List[str]:
    """Reconciliation warnings for one extracted W-2."""
    warnings: List[str] = []
    if not 1999 <= fields.tax_year <= 2100:
        warnings.append(
            f"Tax year {fields.tax_year} looks out of range (expected 1999-2100)."
        )
    if not fields.employer.strip():
        warnings.append("Employer name is empty; verify the W-2 issuer.")
    if fields.box3_ss_wages is not None and fields.box4_ss_tax is not None:
        expected = money(fields.box3_ss_wages * Decimal("0.062"), field="box4_ss_tax")
        if abs(fields.box4_ss_tax - expected) > Decimal("1.00"):
            warnings.append(
                "Box 4 withheld tax looks inconsistent with Box 3 wages "
                f"(expected about {_money_text(expected)})."
            )
    if fields.box5_medicare_wages is not None and fields.box6_medicare_tax is not None:
        expected = money(
            fields.box5_medicare_wages * Decimal("0.0145"), field="box6_medicare_tax"
        )
        if abs(fields.box6_medicare_tax - expected) > Decimal("1.00"):
            warnings.append(
                "Box 6 Medicare tax looks inconsistent with Box 5 wages "
                f"(expected about {_money_text(expected)})."
            )
    if (
        fields.box1_wages is not None
        and fields.box3_ss_wages is not None
        and fields.box5_medicare_wages is not None
        and fields.box1_wages > fields.box3_ss_wages + fields.box5_medicare_wages
    ):
        warnings.append(
            "Box 1 wages exceed Box 3 + Box 5 wages — unusual but legal "
            "(pre-tax deductions); worth a quick review."
        )
    return warnings


def mortgage_warnings(fields: MortgageFields) -> List[str]:
    """Reconciliation warnings for one extracted mortgage statement."""
    warnings: List[str] = []
    if (
        fields.total_payment is not None
        and fields.principal is not None
        and fields.interest is not None
        and fields.escrow is not None
    ):
        parts = fields.principal + fields.interest + fields.escrow
        if abs(parts - fields.total_payment) > Decimal("0.01"):
            warnings.append(
                f"Principal + interest + escrow ({_money_text(parts)}) does not "
                f"equal the total payment ({_money_text(fields.total_payment)})."
            )
    if fields.due_day is not None and not 1 <= fields.due_day <= 31:
        warnings.append(f"Due day {fields.due_day} is outside 1-31.")
    if fields.remaining_balance is not None and fields.remaining_balance < Decimal("0"):
        warnings.append("Remaining balance is negative; verify the statement.")
    if (
        fields.interest_rate_percent is not None
        and not (Decimal("0") < fields.interest_rate_percent <= Decimal("20"))
    ):
        warnings.append(
            f"Interest rate {fields.interest_rate_percent}% is outside the "
            "plausible 0-20% range."
        )
    return warnings


def bank_warnings(fields: BankStatementFields) -> List[str]:
    """Reconciliation warnings for one extracted bank statement."""
    warnings: List[str] = []
    for row in fields.rows:
        label = row.description.strip() or row.date.strip() or "row"
        try:
            date.fromisoformat(row.date.strip())
        except (ValueError, AttributeError):
            warnings.append(f"Row '{label}': date '{row.date}' could not be parsed.")
        try:
            amount = imports_service._parse_amount(row.amount)
        except Exception:
            amount = None
        if amount is None:
            warnings.append(
                f"Row '{label}': amount '{row.amount}' could not be parsed."
            )
    return warnings


# ---------------------------------------------------------------------------
# Deterministic coercion of LLM output (untrusted input)
# ---------------------------------------------------------------------------


def _coerce_w2(fields: W2Fields) -> W2Fields:
    updates: Dict[str, Any] = {}
    for name in _W2_MONEY_FIELDS:
        value = getattr(fields, name)
        if value is not None:
            updates[name] = money(value, field=name)
    updates["employer"] = fields.employer.strip()
    updates["ein"] = fields.ein.strip()
    updates["state"] = fields.state.strip()
    return fields.model_copy(update=updates)


def _coerce_mortgage(fields: MortgageFields) -> MortgageFields:
    updates: Dict[str, Any] = {}
    for name in _MORTGAGE_MONEY_FIELDS:
        value = getattr(fields, name)
        if value is not None:
            updates[name] = money(value, field=name)
    if fields.interest_rate_percent is not None:
        updates["interest_rate_percent"] = parse_decimal(
            fields.interest_rate_percent, field="interest_rate_percent"
        ).quantize(_RATE_SCALE, rounding=ROUND_HALF_UP)
    updates["lender"] = fields.lender.strip()
    updates["loan_number"] = fields.loan_number.strip()
    if fields.statement_date is not None:
        try:
            updates["statement_date"] = date.fromisoformat(
                fields.statement_date.strip()
            ).isoformat()
        except ValueError:
            updates["statement_date"] = None
    return fields.model_copy(update=updates)


def _coerce_bank(fields: BankStatementFields) -> BankStatementFields:
    rows = [
        row.model_copy(
            update={
                "date": row.date.strip(),
                "description": row.description.strip(),
                "amount": row.amount.strip(),
            }
        )
        for row in fields.rows
    ]
    return fields.model_copy(update={"account": fields.account.strip(), "rows": rows})


def _fields_payload(model: BaseModel) -> Dict[str, Any]:
    """Serialize a coerced model to JSON-safe values (Decimals as strings)."""
    return model.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------


def _extract_fields(
    kind: str, text: str
) -> Tuple[BaseModel, List[str]]:
    """Run the LLM extraction for one kind and coerce/reconcile the output."""
    from ai import extract as ai_extract  # lazy: keeps this module LLM-free on import

    prompts: Dict[str, Any] = {
        "w2": (w2_prompt(), W2Fields),
        "mortgage": (mortgage_prompt(), MortgageFields),
        "bank_statement": (bank_prompt(), BankStatementFields),
    }
    prompt, schema_model = prompts[kind]
    result = ai_extract.extract_structured(
        prompt, schema_model, context=text[:MAX_TEXT_CHARS]
    )
    if result.error is not None or result.value is None:
        raise DocumentPreviewError(f"Extraction failed: {result.error}")
    model = result.value
    if kind == "w2":
        assert isinstance(model, W2Fields)
        coerced = _coerce_w2(model)
        return coerced, w2_warnings(coerced)
    if kind == "mortgage":
        assert isinstance(model, MortgageFields)
        coerced = _coerce_mortgage(model)
        return coerced, mortgage_warnings(coerced)
    assert isinstance(model, BankStatementFields)
    coerced = _coerce_bank(model)
    return coerced, bank_warnings(coerced)


def _build_preview(
    db: Session,
    *,
    filename: str,
    content_type: str,
    raw: bytes,
    provided_text: Optional[str],
    kind: Optional[str],
) -> Tuple[DocumentPreview, str]:
    """Run the full preview pipeline; return (preview, source fingerprint)."""
    page_texts, source = prepare_document_text(
        filename=filename, content_type=content_type, raw=raw, provided_text=provided_text
    )
    if source == "pdf-no-text-layer":
        raise DocumentPreviewError(
            "No text layer found and OCR produced no text — export the PDF "
            "as text or paste the statement text."
        )
    joined = "\n\n".join(page_texts)
    if len(joined) > MAX_TEXT_CHARS:
        raise DocumentPreviewError(
            f"Document text exceeds the {MAX_TEXT_CHARS} character limit"
        )
    resolved_kind = kind if kind is not None else sniff_pdf(joined)
    if resolved_kind not in DOCUMENT_KINDS:
        raise DocumentPreviewError(f"Unknown document kind: {resolved_kind}")

    fingerprint = (
        hashlib.sha256(raw).hexdigest()
        if raw
        else hashlib.sha256(joined.encode("utf-8")).hexdigest()
    )
    warnings: List[str] = []
    if source == "pdf-ocr":
        warnings.append(
            "OCR'd from a scanned PDF — verify the extracted text against "
            "the original."
        )
    if not llm_host_is_local():
        warnings.append(
            "LLM_HOST is not local — document text was sent to a remote "
            "endpoint."
        )
    existing = db.scalars(
        select(DocumentImport).where(DocumentImport.source_sha256 == fingerprint)
    ).first()
    duplicate = existing is not None
    if existing is not None:
        warnings.append(
            f"This document matches previously imported file "
            f"'{existing.filename}'."
        )

    fields_model, field_warnings = _extract_fields(resolved_kind, joined)
    warnings.extend(field_warnings)

    preview = DocumentPreview(
        kind=resolved_kind,  # type: ignore[arg-type]
        filename=filename,
        source=source,  # type: ignore[arg-type]
        page_count=len(page_texts),
        duplicate=duplicate,
        duplicate_of=existing.filename if existing is not None else None,
        warnings=warnings,
        fields=_fields_payload(fields_model),
    )
    return preview, fingerprint


def preview_document(
    db: Session,
    *,
    filename: str,
    content_type: str,
    raw: bytes,
    provided_text: Optional[str],
    kind: Optional[str],
) -> DocumentPreview:
    """Build the review preview for one document upload (no DB writes)."""
    preview, _ = _build_preview(
        db,
        filename=filename,
        content_type=content_type,
        raw=raw,
        provided_text=provided_text,
        kind=kind,
    )
    return preview


def decode_raw_base64(value: Optional[str]) -> bytes:
    """Decode an optional base64 upload into raw bytes (400-mapped errors)."""
    if not value:
        return b""
    try:
        return base64.b64decode(value, validate=True)
    except binascii.Error as exc:
        raise ValueError("raw_base64 is not valid base64") from exc


def _upsert_tax_document(
    db: Session, fields: W2Fields, fingerprint: str
) -> int:
    """Insert or update the TaxDocument keyed by (tax_year, issuer)."""
    issuer = fields.employer.strip()
    existing = db.scalars(
        select(TaxDocument).where(
            TaxDocument.tax_year == fields.tax_year, TaxDocument.issuer == issuer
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


def _commit_mortgage(
    db: Session, fields: MortgageFields, fingerprint: str
) -> int:
    """Insert one MortgageStatement row (no upsert)."""
    statement_date: Optional[date] = None
    if fields.statement_date:
        try:
            statement_date = date.fromisoformat(fields.statement_date)
        except ValueError:
            statement_date = None
    row = MortgageStatement(
        lender=fields.lender.strip(),
        loan_number=fields.loan_number.strip(),
        statement_date=statement_date,
        due_day=fields.due_day,
        total_payment=fields.total_payment,
        principal=fields.principal,
        interest=fields.interest,
        escrow=fields.escrow,
        remaining_balance=fields.remaining_balance,
        interest_rate_percent=fields.interest_rate_percent,
        source_sha256=fingerprint,
    )
    db.add(row)
    db.flush()
    return row.id


def _csv_quote(value: str) -> str:
    """Quote one CSV cell when it contains a comma, quote or newline."""
    if any(char in value for char in (",", '"', "\n")):
        return '"' + value.replace('"', '""') + '"'
    return value


def _commit_bank(
    db: Session, fields: BankStatementFields, filename: str, warnings: List[str]
) -> Tuple[int, int]:
    """Feed extracted bank rows through the CSV imports preview/commit path."""
    csv_lines = ["Date,Description,Amount"]
    for row in fields.rows[:MAX_BANK_ROWS]:
        csv_lines.append(
            f"{_csv_quote(row.date)},{_csv_quote(row.description)},{_csv_quote(row.amount)}"
        )
    csv_text = "\n".join(csv_lines) + "\n"
    preview = imports_service.preview_import(
        db, ImportPreviewRequest(csv_text=csv_text, account=fields.account)
    )
    commit_rows: List[ImportCommitRow] = []
    for row in preview.rows:
        if row.errors:
            warnings.append(
                f"Row {row.line} ({row.description or row.date}) was not "
                f"imported: {'; '.join(row.errors)}"
            )
            continue
        commit_rows.append(
            ImportCommitRow(
                line=row.line,
                date=row.date,
                description=row.description,
                amount=row.amount,
                category=row.category or "Other Expenses",
                subcategory="",
                notes="",
            )
        )
    if not commit_rows:
        return 0, 0
    result = imports_service.commit_import(
        db,
        ImportCommitRequest(
            account=fields.account, filename=filename, rows=commit_rows
        ),
    )
    return result.imported, result.skipped_duplicates


def commit_document(
    db: Session, payload: DocumentCommitRequest
) -> DocumentCommitResult:
    """Re-validate and persist one confirmed document upload."""
    raw = decode_raw_base64(payload.raw_base64)
    preview, fingerprint = _build_preview(
        db,
        filename=payload.filename,
        content_type=payload.content_type,
        raw=raw,
        provided_text=payload.text,
        kind=payload.kind,
    )
    warnings: List[str] = list(preview.warnings)
    document_id: Optional[int] = None
    imported = 0
    skipped_duplicates = 0

    if preview.kind == "w2":
        fields = W2Fields.model_validate(preview.fields)
        document_id = _upsert_tax_document(db, fields, fingerprint)
    elif preview.kind == "mortgage":
        fields = MortgageFields.model_validate(preview.fields)
        document_id = _commit_mortgage(db, fields, fingerprint)
    else:
        fields = BankStatementFields.model_validate(preview.fields)
        if fields.rows:
            imported, skipped_duplicates = _commit_bank(
                db, fields, payload.filename, warnings
            )
        else:
            warnings.append("No transaction rows were found in the statement.")

    audit = DocumentImport(
        filename=payload.filename,
        source_sha256=fingerprint,
        kind=preview.kind,
        status="committed",
        warnings="\n".join(warnings),
    )
    db.add(audit)
    try:
        db.flush()
        db.commit()
    except Exception:
        db.rollback()
        raise
    return DocumentCommitResult(
        status="committed",
        document_id=document_id,
        imported=imported,
        skipped_duplicates=skipped_duplicates,
        warnings=warnings,
    )


def list_documents(db: Session) -> List[DocumentImport]:
    """Audit/history rows, newest first."""
    stmt = select(DocumentImport).order_by(
        DocumentImport.created_at.desc(), DocumentImport.id.desc()
    )
    return list(db.scalars(stmt).all())


def list_tax_documents(db: Session) -> List[TaxDocument]:
    """W-2 tax records, newest tax year first (read-only Tax Center feed)."""
    stmt = select(TaxDocument).order_by(
        TaxDocument.tax_year.desc(),
        TaxDocument.updated_at.desc(),
        TaxDocument.id.desc(),
    )
    return list(db.scalars(stmt).all())


def list_mortgage_statements(db: Session) -> List[MortgageStatement]:
    """Mortgage statements, newest committed first."""
    stmt = select(MortgageStatement).order_by(
        MortgageStatement.created_at.desc(), MortgageStatement.id.desc()
    )
    return list(db.scalars(stmt).all())


def _clamp_day_into_month(day: int, anchor: date) -> int:
    """Clamp ``day`` into ``anchor``'s month (e.g. day 31 in February -> 28)."""
    if anchor.month == 12:
        next_month = anchor.replace(year=anchor.year + 1, month=1, day=1)
    else:
        next_month = anchor.replace(month=anchor.month + 1, day=1)
    last_day = (next_month - timedelta(days=1)).day
    return min(day, last_day)


def mortgage_schedule_suggestion(
    db: Session, statement: MortgageStatement
) -> Optional[Dict[str, object]]:
    """
    Return the suggested recurring-schedule payload for one committed
    mortgage statement, or ``None`` when it cannot seed one (currently only
    when ``total_payment`` is missing or non-positive).

    The payload keys match :class:`~api.schemas.RecurringEntryCreate`
    exactly so the frontend can POST it straight to ``POST
    /api/tracker/recurring``:

    - ``start_date``: ``due_day`` (clamped to 1..31) placed in the month of
      ``statement_date`` — or the current month when the statement date is
      missing. E.g. due day 40 clamps to the 31st.
    - ``description``: ``"<lender> mortgage"`` when the lender is non-empty,
      else ``"Mortgage payment"``.
    - ``category``: ``"Mortgage"`` (a seeded payment category; the tracker
      validates it when the schedule is created).
    - ``cadence`` ``"monthly"``, ``duration_months`` ``0`` (open-ended).
    - ``notes``: ``"Auto-filled from the {source} mortgage statement."``
      where ``source`` is the statement-date ISO string or ``"latest"``.

    ``db`` is accepted for API symmetry with the other service helpers but
    is not needed for this deterministic computation.
    """
    if statement.total_payment is None or statement.total_payment <= Decimal("0"):
        return None
    amount = money(statement.total_payment, field="total_payment")

    due_day = statement.due_day
    if statement.statement_date is not None:
        anchor = statement.statement_date
        source = anchor.isoformat()
    else:
        anchor = date.today()
        source = "latest"
    clamped_day = (
        _clamp_day_into_month(min(31, max(1, due_day)), anchor)
        if due_day is not None
        else None
    )
    start = (
        anchor.replace(day=clamped_day) if clamped_day is not None else anchor
    )

    lender = statement.lender.strip()
    description = f"{lender} mortgage" if lender else "Mortgage payment"
    return {
        "kind": "payment",
        "description": description,
        "category": "Mortgage",
        "amount": amount,
        "start_date": start,
        "duration_months": 0,
        "cadence": "monthly",
        "notes": f"Auto-filled from the {source} mortgage statement.",
    }


def delete_document(db: Session, document_id: int) -> bool:
    """Delete one audit row (tax/mortgage rows are kept)."""
    row = db.get(DocumentImport, document_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True