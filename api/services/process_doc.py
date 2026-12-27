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
import csv
import hashlib
import io
import logging
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, UTC
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, List, Literal, Optional, Tuple, Union, get_args, get_origin

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from api.config import get_settings
from api.database import money, parse_decimal
from api.models import (
    Account,
    DocumentImport,
    ImportBatch,
    LedgerEntry,
    MortgageStatement,
    MortgageStatementActivity,
    MortgageStatementPayment,
    TaxDocument,
    Transaction,
)
from api.schemas import (
    AccountCreate,
    AccountResponse,
    AccountSpec,
    AiCategorySuggestion,
    CommittedAccountLabel,
    DocumentCommitRequest,
    DocumentCommitResult,
    DocumentDuplicateInfo,
    DocumentPreview,
    ImportCommitRequest,
    ImportCommitRow,
    ImportPreviewRequest,
    ImportProcessRequest,
    ImportProcessResponse,
    MortgageSuggestionResponse,
    ProcessedInputRow,
    ProcessedRow,
)
from api.services import derive
from api.services import process_csv as process_csv_service
from api.statement_map import (
    BANK_MAP,
    MORTGAGE_MAP,
    TAX1099_MAP,
    W2_MAP,
    render_sections,
)

logger = logging.getLogger(__name__)

DOCUMENT_KINDS = ("w2", "tax_1099", "mortgage", "bank_statement")
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_TEXT_CHARS = 400_000  # ~pages cap guard
MAX_BANK_ROWS = 2000
#: Page-count cap for PDF uploads; anything longer is rejected (maps to 400).
MAX_PDF_PAGES = 25
ALLOWED_PDF_CONTENT_TYPES = {"application/pdf"}
ALLOWED_TEXT_SUFFIXES = {".txt", ".text", ".md"}

_OCR_RENDER_DPI = 300
_OCR_TIMEOUT_SECONDS = 300.0
_RATE_SCALE = Decimal("0.0001")
#: Maximum length of a suggested bank-account label (chars).
ACCOUNT_LABEL_MAX_CHARS = 80
#: Account keywords scanned (case-insensitive) by :func:`suggest_account_label`
#: when the statement text carries no account-number line.
_ACCOUNT_KEYWORDS = ("checking", "savings", "credit card", "money market")
#: Matches an account-number label line **followed by digits**:
#: ``Account number: 1234`` / ``Account# 123456`` / ``Account # 1234`` /
#: ``Account Number: 3340 2895 5110`` (case-insensitive, flexible spacing).
#: The trailing digit is required so a table header row such as Navy Federal's
#: deposit-voucher ``ACCOUNT NUMBER ACCOUNT TYPE AMOUNT ENCLOSED`` is NOT
#: mistaken for the account line.
_ACCOUNT_LINE_RE = re.compile(r"account\s*(?:number|#)\s*:?\s*\d", re.IGNORECASE)
#: A run of at least four digits — used by the keyword scan to prefer an
#: account line that also carries an account number (``EveryDay Checking -
#: 7077096985``) over a bare keyword line or an unrelated date-bearing line.
_ACCOUNT_NUMBER_HINT_RE = re.compile(r"\d{4}")
#: Tesseract word-confidence (0-100) below which an OCR'd page is flagged for
#: manual review; pages at or above it are considered confidently recognized.
_OCR_LOW_CONFIDENCE_THRESHOLD = 60.0
#: Cap on the per-page low-confidence OCR warnings in one preview.
_OCR_LOW_CONFIDENCE_WARNING_CAP = 3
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
#: Money fields on :class:`Tax1099Fields`, quantized to cents like W-2 boxes.
_TAX1099_MONEY_FIELDS = (
    "interest_income",
    "federal_withheld",
    "ordinary_dividends",
    "qualified_dividends",
)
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
_MORTGAGE_MONEY_FIELDS = (
    "total_payment",
    "principal",
    "interest",
    "escrow",
    "remaining_balance",
)
#: §slice A: the money fields on :class:`PaymentHistoryRow`, quantized to
#: cents like every other money field (the ``payment_date`` is not money —
#: it rides the statement-date parse instead). §12.7zxn added the three
#: year-to-date columns of the "Paid Year to Date" breakdown; §12.7zvw
#: renamed the two last-month legs onto their true names (``principal`` /
#: ``interest``) and added the YTD interest home.
_PAYMENT_HISTORY_MONEY_FIELDS = (
    "principal",
    "interest",
    "escrow",
    "total",
    "ytd_interest",
    "ytd_principal",
    "ytd_escrow",
    "ytd_total",
)


class DocumentPreviewError(ValueError):
    """Raised when a document cannot be previewed (maps to HTTP 400)."""


class EditedFieldsError(DocumentPreviewError):
    """Raised when client-edited fields fail validation (maps to HTTP 422)."""


# ---------------------------------------------------------------------------
# File sniffing + text extraction (deterministic; OCR degrades fail-safe)
# ---------------------------------------------------------------------------


def sniff_pdf(page_texts: List[str] | str) -> str:
    """Guess the document kind from concatenated page text.

    Accepts either the per-page list (each page is one text blob) or an
    already-joined string (the preview/commit call sites pass ``joined``);
    joining the two forms identically keeps the hint matching intact — a
    bare string would otherwise be joined character-by-character.
    """
    if isinstance(page_texts, str):
        text = page_texts.lower()
    else:
        text = "\n".join(page_texts).lower()
    if "form w-2" in text or "wage and earnings statement" in text:
        return "w2"
    if any(hint in text for hint in ("form 1099-int", "form 1099-div", "1099-int", "1099-div")):
        return "tax_1099"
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
    except Exception as exc:
        logger.warning("PDF text extraction failed: %s", exc, exc_info=True)
        return []


def _filename_stem(filename: str) -> str:
    """Last path segment of ``filename`` with its extension stripped."""
    name = filename.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].strip()
    dot = name.rfind(".")
    if dot != -1:
        name = name[:dot]
    return name.strip()


def suggest_account_label(filename: str, text: str) -> str:
    """Fallback account label when the extraction left ``account`` blank.

    1. First non-empty line matching an account-number label followed by a
       digit (``Account number: 1234`` / ``Account# 123456`` / ``Account #``
       / ``Account Number:``), whitespace-collapsed, truncated to 80 chars.
       Real BOA eStmts carry legal boilerplate ("credit cards stored within
       a digital wallet", "an eligible U.S. checking or savings") above the
       account line, so the number pattern must win over keyword lines. A
       table header row (Navy Federal's deposit voucher
       ``ACCOUNT NUMBER ACCOUNT TYPE AMOUNT ENCLOSED``) carries no number
       after the label and is skipped.
    2. Else the first non-empty line containing an account keyword from
       :data:`_ACCOUNT_KEYWORDS` (case-insensitive). A keyword line that
       also carries a 4+ digit run (``EveryDay Checking - 7077096985``) wins
       over a bare keyword line so the label keeps the account number.
       Whitespace-collapsed, truncated to 80 chars.
    3. Else the filename stem (last path segment, extension stripped)
       truncated to 80 chars; "" when both are empty.

    Pure and deterministic: handles CRLF/newline line endings, blank lines
    and filenames with no extension.
    """

    def _collapse(value: str) -> str:
        return " ".join(value.split())[:ACCOUNT_LABEL_MAX_CHARS]

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if _ACCOUNT_LINE_RE.search(line):
            label = _collapse(line)
            if label:
                return label
    keyword_fallback = ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        lowered = line.lower()
        if not any(keyword in lowered for keyword in _ACCOUNT_KEYWORDS):
            continue
        label = _collapse(line)
        if not label:
            continue
        if _ACCOUNT_NUMBER_HINT_RE.search(label):
            return label
        if not keyword_fallback:
            keyword_fallback = label
    if keyword_fallback:
        return keyword_fallback
    return _collapse(_filename_stem(filename))


def _prefer_numbered_label(extracted: str, filename: str, text: str) -> str:
    """Prefer the statement's account-number line over a digitless label.

    The LLM sometimes returns the cardholder's name (``MICHAEL DAMTE
    HAILE``) as the top-level account even when the statement carries an
    ``Account number: 3340 2895 5110`` line — a digitless label can never
    match an existing account by number (D11) and reads poorly in the
    Banking views. When the extracted label carries NO 4+ digit run and the
    deterministic :func:`suggest_account_label` fallback finds a label that
    DOES (an account-number line), the numbered label wins. A digitless
    suggestion (keyword/filename fallbacks) never replaces the extraction:
    combined statements like ``Navy Federal Checking + Savings`` keep
    their (intentionally digitless) labels.
    """
    if _ACCOUNT_NUMBER_HINT_RE.search(extracted):
        return extracted
    suggested = suggest_account_label(filename, text)
    if _ACCOUNT_NUMBER_HINT_RE.search(suggested):
        return suggested
    return extracted


def _parse_tesseract_tsv_confidence(tsv_path: str) -> Optional[float]:
    """Return the mean Tesseract word confidence (0-100) for one OCR'd page.

    Tesseract's TSV has the fixed header ``level, page_num, block_num,
    par_num, line_num, word_num, left, top, width, height, conf, text`` and
    one row per layout element. Only level-5 (word) rows with non-empty
    ``text`` and a non-negative numeric ``conf`` count toward the mean
    (layout rows carry ``conf = -1``). The parse is fail-safe: a missing or
    unreadable file, malformed rows, or a page with no words all return
    ``None`` (no confidence available), so callers never crash on a bad TSV.
    """
    total = Decimal("0")
    count = 0
    try:
        with open(tsv_path, encoding="utf-8") as tsv_file:
            reader = csv.DictReader(tsv_file, delimiter="\t")
            for record in reader:
                level = (record.get("level") or "").strip()
                if level != "5":
                    continue
                text = (record.get("text") or "").strip()
                if not text:
                    continue
                raw_conf = (record.get("conf") or "").strip()
                try:
                    confidence = Decimal(raw_conf)
                except InvalidOperation:
                    continue
                if not confidence.is_finite() or confidence < 0:
                    continue
                total += confidence
                count += 1
    except (OSError, csv.Error, UnicodeDecodeError):
        return None
    if count > 0:
        return float(total / Decimal(count))
    return None


def ocr_pdf_pages(raw: bytes) -> Tuple[List[str], List[Optional[float]]]:
    """
    OCR a scanned PDF via Ghostscript + Tesseract; return per-page text + confidence.

    Ghostscript rasterizes each page to a 300 DPI grayscale PNG and the
    Tesseract CLI recognizes every page in ``txt`` + ``tsv`` mode, yielding
    both the page text and per-word confidences (0-100) that
    :func:`_parse_tesseract_tsv_confidence` averages per page (``None`` when
    the page's TSV is missing/malformed or has no words). Both binaries come
    from the prod Dockerfile (``ghostscript``, ``tesseract-ocr``); no
    ocrmypdf is involved. Work happens inside a temporary directory that is
    cleaned up automatically, and the PDF page count is capped at
    :data:`MAX_PDF_PAGES`. Any failure (missing binaries, junk bytes,
    subprocess error/timeout, malformed output) degrades to ``([], [])`` —
    OCR never crashes the upload endpoint.
    """
    try:
        with tempfile.TemporaryDirectory(prefix="micro-allocator-ocr-") as workdir:
            src_path = os.path.join(workdir, "input.pdf")
            with open(src_path, "wb") as src_file:
                src_file.write(raw)
            subprocess.run(
                [
                    "gs",
                    "-q",
                    "-dSAFER",
                    "-dBATCH",
                    "-dNOPAUSE",
                    "-sDEVICE=pnggray",
                    f"-r{_OCR_RENDER_DPI}",
                    # Bound rasterization work on huge PDFs; one extra page
                    # lets the cap check below reject anything over the limit.
                    f"-dLastPage={MAX_PDF_PAGES + 1}",
                    f"-sOutputFile={os.path.join(workdir, 'page-%04d.png')}",
                    src_path,
                ],
                check=True,
                timeout=_OCR_TIMEOUT_SECONDS,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            pages = sorted(
                name
                for name in os.listdir(workdir)
                if name.startswith("page-") and name.endswith(".png")
            )
            if not pages or len(pages) > MAX_PDF_PAGES:
                return [], []
            texts: List[str] = []
            confidences: List[Optional[float]] = []
            for page_name in pages:
                image_path = os.path.join(workdir, page_name)
                output_base = os.path.join(workdir, page_name + ".ocr")
                subprocess.run(
                    ["tesseract", image_path, output_base, "-l", "eng", "txt", "tsv"],
                    check=True,
                    timeout=_OCR_TIMEOUT_SECONDS,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                with open(
                    output_base + ".txt", encoding="utf-8", errors="replace"
                ) as txt_file:
                    texts.append(txt_file.read().strip())
                confidences.append(
                    _parse_tesseract_tsv_confidence(output_base + ".tsv")
                )
            return texts, confidences
    except Exception as exc:
        logger.warning("OCR of PDF pages failed: %s", exc, exc_info=True)
        return [], []


LOCAL_HOST_MARKERS = (
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "::1",
    "host.docker.internal",
    ".internal",
    ".lan",
    # Tailscale CGNAT range: the user's own machines (m4-max runs the omlx
    # LLM server at 100.92.57.68:11434, reached from prod over the tailnet).
    "100.",
)


def llm_host_is_local() -> bool:
    """True when LLM_HOST points at a local/private endpoint (or is unset)."""
    host = os.getenv("LLM_HOST", "").strip()
    if not host:
        return True  # unconfigured: extraction fails safe to a VETO anyway
    lowered = host.lower()
    return any(marker in lowered for marker in LOCAL_HOST_MARKERS)


# ---------------------------------------------------------------------------
# Boilerplate stripper (§12.7zxg) — the data-only text the LLM sees
# ---------------------------------------------------------------------------
#
# Page 1 of a statement PDF is mostly chrome: the deposit-voucher / mail
# instruction block, the paperless/marketing pitch, the barcode + address
# strings, the contact-info block. The LLM extracts better from DATA lines
# (the statement period, the amounts, the account lines, the transaction
# rows) than from the noise, and the noise is what tempted the nested-shape
# escape in the first place. The stripper is a deterministic line filter —
# no LLM, no page geometry — applied to the LLM's context only (the preview
# still shows the raw text, so the user sees what was extracted from).


#: Lines whose (case-insensitive, whitespace-collapsed) form starts with one
#: of these prefixes are chrome: the voucher/mail instructions, the
#: paperless pitch, the contact block, the payment-coupon row.
_BOILERPLATE_PREFIXES: Tuple[str, ...] = (
    "mark \"x\"",
    "address/order",
    "items on reverse",
    "(for mail use only",
    "deposits may not be available",
    "deposit voucher",
    "account number account type",
    "say \"yes\" to paperless",
    "if you haven't already, go paperless",
    "to get started, select",
    "it's an easy way to reduce",
    "insured by ncua",
    "if your address has changed",
    "\"x\" the box and write",
    "address on the reverse side",
    "make checks payable to",
    "loan payment coupon",
    "representation of printed document",
    "internet reprint",
    "member service",
    "customer service information",
    "customer service:",
    "en español",
    "mail billing inquiries to",
    "mail payment to",
    "do not send mail or payments",
    "do not send cash through the mail",
    "questions about this bill",
    "toll-free in the u.s.",
    "for toll-free numbers when overseas",
    "collect internationally",
    "please disregard payments",
    "if interest paid is needed",
    "*if interest paid is needed",
    "visit navyfederal.org for more",
    "www.navyfederal.org",
    "www.bankofamerica.com",
    "www.newrez.com",
    "bankofamerica.com",
    "navyfederal.org",
    "newrez.com",
)

#: A line that is ONLY a barcode / tracking string (hashes, long digit runs,
#: the `#000000Q1Y2XTQ9A2#` style) — no data signal, pure chrome.
_BARCODE_LINE_RE = re.compile(
    r"^\s*[#0-9A-Z\-•\s]{6,}\s*$"
)

#: The payment-coupon trailing row (NFCU's `43001618902294  0.00  10/11/2026`
#: — a long digit run + a date, no description). Dropped when it carries no
#: keyword signal.
_COUPON_ROW_RE = re.compile(r"^\s*\d{10,}\s+\$?\d[\d,.]*\s+\d{1,2}/\d{1,2}/\d{2,4}\s*$")


def _is_boilerplate_line(line: str) -> bool:
    """True when one text line is chrome (voucher / marketing / contact /
    barcode / coupon) rather than a data line. Pure and deterministic."""
    collapsed = " ".join(line.split()).lower()
    if not collapsed:
        return True  # blank lines carry no data
    if any(collapsed.startswith(prefix) for prefix in _BOILERPLATE_PREFIXES):
        return True
    if _BARCODE_LINE_RE.match(line) and not re.search(r"\d{4}", collapsed):
        # A pure barcode/tracking run with no 4+ digit account signal.
        return True
    return bool(_COUPON_ROW_RE.match(line))


def strip_boilerplate(page_texts: List[str]) -> List[str]:
    """Return the data-only version of the per-page text (one line per kept
    line, blank-line runs collapsed to one).

    The stripper drops the statement PDF's chrome — the deposit-voucher /
    mail instructions, the paperless pitch, the contact block, the barcode
    + address strings, the payment-coupon row — and keeps every line that
    carries a data signal (the statement period, the amounts, the account
    lines, the transaction rows). Applied to the LLM's context only
    (:func:`prepare_document_text` feeds the stripper's output to the
    extraction); the preview still shows the raw text. A page that strips to
    nothing keeps its original text (the fail-safe: never hand the LLM an
    empty context when the page had content).
    """
    stripped: List[str] = []
    for page in page_texts:
        kept: List[str] = []
        prev_blank = False
        for line in page.splitlines():
            if _is_boilerplate_line(line):
                continue
            is_blank = not line.strip()
            if is_blank and prev_blank:
                continue  # collapse blank-line runs
            prev_blank = is_blank
            kept.append(line)
        # Fail-safe: a page that strips to nothing keeps its original text.
        stripped.append(
            "\n".join(kept) if any(line.strip() for line in kept) else page
        )
    return stripped


def prepare_document_text(
    *, filename: str, content_type: str, raw: bytes, provided_text: Optional[str]
) -> Tuple[List[str], str, List[Optional[float]]]:
    """
    Return ``(page_texts, source, ocr_confidences)`` for an upload.

    ``source`` is one of ``"pdf-text-layer"``, ``"pdf-ocr"`` (scanned PDFs
    recognized by Ghostscript/Tesseract), ``"pdf-no-text-layer"`` or
    ``"upload-text"``. PDFs are parsed with pypdf and capped at
    :data:`MAX_PDF_PAGES` pages; image-only PDFs fall back to OCR
    (:func:`ocr_pdf_pages`, which degrades to ``([], [])`` on any failure)
    and carry a per-page mean OCR confidence (``None`` entries when OCR
    returned no confidence for a page — missing/malformed Tesseract TSV;
    ``[]`` for non-OCR sources); text uploads must supply ``provided_text``
    (the browser reads files with ``file.text()``, exactly like the CSV
    importer).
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
        if len(page_texts) > MAX_PDF_PAGES:
            raise ValueError(f"PDF exceeds the {MAX_PDF_PAGES}-page limit")
        if not any(page.strip() for page in page_texts):
            # Scanned/image-only PDF: try OCR (fail-safe degrades to []).
            ocr_texts, ocr_confidences = ocr_pdf_pages(raw)
            if any(page.strip() for page in ocr_texts):
                return ocr_texts, "pdf-ocr", ocr_confidences
            return [], "pdf-no-text-layer", []
        return page_texts, "pdf-text-layer", []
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
        return [text], "upload-text", []
    raise ValueError(f"Unsupported content type: {content_type}")


# ---------------------------------------------------------------------------
# Pydantic extraction schemas (module level, exported for tests)
# ---------------------------------------------------------------------------


class W2Fields(BaseModel):
    """Canonical item: ONE Form W-2, extracted (§12.7zw).

    The LLM fills this shape — the field descriptions ARE the extraction
    contract (they ride ``model_json_schema()`` into the prompt); the
    per-kind prompt carries only the cross-cutting conventions (the money
    encoding). A non-instance (a pay-stub header, a YTD summary box) is
    not a W-2 and is never emitted.
    """

    model_config = ConfigDict(extra="ignore")

    employer: str = Field(description="The issuing employer's name.")
    ein: str = Field(
        default="",
        description="The employer's EIN, formatted as NN-NNNNNNN; null when absent.",
    )
    tax_year: int = Field(description="The W-2's tax year (a 4-digit year).")
    box1_wages: Optional[Decimal] = Field(
        default=None, description="Box 1 — federal taxable wages, or null when absent."
    )
    box2_federal_withheld: Optional[Decimal] = Field(
        default=None, description="Box 2 — federal income tax withheld, or null."
    )
    box3_ss_wages: Optional[Decimal] = Field(
        default=None, description="Box 3 — Social Security wages, or null."
    )
    box4_ss_tax: Optional[Decimal] = Field(
        default=None, description="Box 4 — Social Security tax withheld, or null."
    )
    box5_medicare_wages: Optional[Decimal] = Field(
        default=None, description="Box 5 — Medicare wages, or null."
    )
    box6_medicare_tax: Optional[Decimal] = Field(
        default=None, description="Box 6 — Medicare tax withheld, or null."
    )
    box16_state_wages: Optional[Decimal] = Field(
        default=None, description="Box 16 — state wages, or null."
    )
    box17_state_tax: Optional[Decimal] = Field(
        default=None, description="Box 17 — state income tax withheld, or null."
    )
    state: str = Field(
        default="",
        description="The 2-letter state code from box 15/16/17; null when absent.",
    )

    @field_validator("ein", "state", mode="before")
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        """Accept a cleared optional text field sent as JSON null."""
        return "" if value is None else value


class Tax1099Fields(BaseModel):
    """Canonical item: ONE Form 1099-INT or 1099-DIV extraction (§12.7zw).

    The LLM fills this shape — the field descriptions ARE the extraction
    contract (they ride ``model_json_schema()`` into the prompt); the
    per-kind prompt carries only the cross-cutting conventions (the money
    encoding).
    """

    model_config = ConfigDict(extra="ignore")

    form: Literal["1099-INT", "1099-DIV"] = Field(
        description="Which 1099 form this is — exactly \"1099-INT\" or \"1099-DIV\"."
    )
    #: Issuer (broker/bank name); stored in ``tax_documents.issuer``.
    payer: str = Field(description="The issuing payer/broker/bank name.")
    #: Payer TIN; stored in ``tax_documents.ein``.
    tin: str = Field(
        default="",
        description="The payer's TIN; null when absent.",
    )
    tax_year: int = Field(description="The 1099's tax year (a 4-digit year).")
    #: 1099-INT box 1 (interest income).
    interest_income: Optional[Decimal] = Field(
        default=None,
        description="1099-INT box 1 (interest income), or null when absent.",
    )
    #: 1099-INT box 4 / 1099-DIV box 7 (federal tax withheld).
    federal_withheld: Optional[Decimal] = Field(
        default=None,
        description="1099-INT box 4 / 1099-DIV box 7 (federal tax withheld), or null.",
    )
    #: 1099-DIV box 1a (ordinary dividends).
    ordinary_dividends: Optional[Decimal] = Field(
        default=None,
        description="1099-DIV box 1a (ordinary dividends), or null.",
    )
    #: 1099-DIV box 2a (qualified dividends).
    qualified_dividends: Optional[Decimal] = Field(
        default=None,
        description="1099-DIV box 2a (qualified dividends), or null.",
    )

    @field_validator("tin", mode="before")
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        """Accept a cleared optional text field sent as JSON null."""
        return "" if value is None else value


class PaymentHistoryRow(BaseModel):
    """Canonical item: ONE past-payment line of a mortgage statement (§slice A).

    The statement's Payment History / Transaction Ledger section lands here
    — its own home — instead of year-to-date history sums masquerading as
    the current payment's breakdown (the fields the LLM used to shoveel
    them into now come from the Payment Summary section ONLY, per
    :data:`api.statement_map.MORTGAGE_MAP`). The field descriptions ARE
    the extraction contract (they ride ``model_json_schema()`` into the
    prompt). Money is a decimal string or null; dates are ISO strings or
    null — a row a statement never prints stays null.
    """

    model_config = ConfigDict(extra="ignore")

    payment_date: Optional[str] = Field(
        default=None,
        description=(
            "The payment date as ISO (YYYY-MM-DD); null when the statement "
            "shows no date for the row."
        ),
    )
    principal: Optional[Decimal] = Field(
        default=None,
        description=(
            "The row's last-month PRINCIPAL figure (the breakdown's "
            "\"Paid Last Month\" Principal column); null when the row "
            "shows none."
        ),
    )
    interest: Optional[Decimal] = Field(
        default=None,
        description=(
            "The row's last-month INTEREST figure (the breakdown's "
            "\"Paid Last Month\" Interest column); null when the row "
            "shows none."
        ),
    )
    escrow: Optional[Decimal] = Field(
        default=None,
        description="The row's escrow/taxes+insurance amount, or null.",
    )
    total: Optional[Decimal] = Field(
        default=None,
        description="The row's total payment amount, or null.",
    )
    ytd_interest: Optional[Decimal] = Field(
        default=None,
        description=(
            "The year-to-date INTEREST paid (the breakdown's \"Paid Year "
            "to Date\" Interest figure); null when the row shows none."
        ),
    )
    #: §12.7zxn: the statement's "Paid Year to Date" column figures. The
    #: NewRez/NFCU breakdowns print BOTH columns side by side — the last
    #: month's per-component figures (the row's own fields) AND the
    #: year-to-date totals; before this slice the YTD column was dropped
    #: entirely (the user: "you can see the YTD is 17,935.77 and it's
    #: ignoring that").
    ytd_principal: Optional[Decimal] = Field(
        default=None,
        description=(
            "The year-to-date PRINCIPAL paid (the breakdown's \"Paid Year "
            "to Date\" Principal figure); null when the row shows none."
        ),
    )
    ytd_escrow: Optional[Decimal] = Field(
        default=None,
        description=(
            "The year-to-date ESCROW paid (the breakdown's \"Paid Year to "
            "Date\" Escrow figure); null when the row shows none."
        ),
    )
    ytd_total: Optional[Decimal] = Field(
        default=None,
        description=(
            "The year-to-date TOTAL paid (the breakdown's \"Paid Year to "
            "Date\" Total figure); null when the row shows none."
        ),
    )

    @field_validator("payment_date", mode="before")
    @classmethod
    def _none_to_none(cls, value: object) -> Optional[str]:
        """Coerce a cleared date cell sent as JSON null to ``None``."""
        return None if value is None else str(value)


class ActivityRow(BaseModel):
    """Canonical item: ONE line of a mortgage statement's Transaction
    Activity section (§12.7zxn).

    The statement's Transaction Activity ledger (e.g. NewRez's
    "Transaction Activity (11/03/2026 - 12/04/2026)" block — Date /
    Description / Charges / Payments) lands here instead of vanishing.
    The field descriptions ARE the extraction contract (they ride
    ``model_json_schema()`` into the prompt). Charges and Payments are
    decimal strings or null; the Charges column is money OUT (the
    payment the servicer applied) and Payments is money IN — per the
    statement's own column headers, not a sign convention.
    """

    model_config = ConfigDict(extra="ignore")

    date: Optional[str] = Field(
        default=None,
        description=(
            "The activity line's date as ISO (YYYY-MM-DD); null when the "
            "line shows no date."
        ),
    )
    description: str = Field(
        default="",
        description="The activity line's description as printed.",
    )
    charges: Optional[Decimal] = Field(
        default=None,
        description=(
            "The line's Charges amount (money applied out of the loan, "
            "e.g. a Regular Payment); null when the line shows none."
        ),
    )
    payments: Optional[Decimal] = Field(
        default=None,
        description=(
            "The line's Payments amount (money paid IN by the borrower); "
            "null when the line shows none."
        ),
    )

    @field_validator("date", mode="before")
    @classmethod
    def _none_to_none(cls, value: object) -> Optional[str]:
        """Coerce a cleared date cell sent as JSON null to ``None``."""
        return None if value is None else str(value)

    @field_validator("description", mode="before")
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        """Coerce a JSON null description to the empty string."""
        return "" if value is None else value


class LoanFields(BaseModel):
    """Canonical item: ONE loan statement's summary (§12.7zw, §slice A;
    §12.7zpq slice B: the LOAN family — mortgage / auto / student / card
    loan all share this shape, ``loan_type`` names the kind).

    The LLM fills this shape — the field descriptions ARE the extraction
    contract (they ride ``model_json_schema()`` into the prompt); the
    per-kind prompt carries only the cross-cutting conventions (the money
    encoding) + the section map (which statement section feeds which
    field). A payment-schedule line is not the statement summary and is
    never emitted as one; the past payments live in
    :attr:`payment_history`, never in the due-payment fields.
    """

    model_config = ConfigDict(extra="ignore")

    lender: str = Field(description="The loan's lender/servicer name.")
    #: §12.7zpq (slice B): the loan family the statement belongs to.
    loan_type: Literal["mortgage", "auto", "student", "card"] = Field(
        default="mortgage",
        description=(
            "The loan family the statement is: \"mortgage\", \"auto\", "
            "\"student\" or \"card\". Read it from the statement's own "
            "wording (\"Your Loan\"/\"Auto Loan\"/\"Student Loan\"/"
            "\"Card\"); default to \"mortgage\" when the statement never "
            "says."
        ),
    )
    loan_number: str = Field(
        default="", description="The loan number; null when absent."
    )
    #: ISO date string or null.
    statement_date: Optional[str] = Field(
        default=None,
        description="The statement date as ISO (YYYY-MM-DD); null when absent.",
    )
    due_day: Optional[int] = Field(
        default=None, description="The monthly due day (1-31); null when absent."
    )
    total_payment: Optional[Decimal] = Field(
        default=None,
        description=(
            "The total monthly payment — the statement's 'Regular Monthly "
            "Payment', 'Payment Due', 'Total Due' or 'TOTAL' amount; null "
            "when the statement shows no payment amount."
        ),
    )
    principal: Optional[Decimal] = Field(
        default=None, description="The principal portion, or null."
    )
    interest: Optional[Decimal] = Field(
        default=None,
        description=(
            "The interest portion of the payment; when the statement shows "
            "no breakdown, the 'Current Year Interest Paid' (year-to-date "
            "interest) amount; null when absent."
        ),
    )
    escrow: Optional[Decimal] = Field(
        default=None, description="The escrow/taxes+insurance portion, or null."
    )
    remaining_balance: Optional[Decimal] = Field(
        default=None, description="The remaining principal balance, or null."
    )
    interest_rate_percent: Optional[Decimal] = Field(
        default=None,
        description="The interest rate as a percent (e.g. 6.5 for 6.5%), or null.",
    )
    #: §slice A: the statement's past-payments breakdown — the Payment
    #: History / Transaction Ledger rows. A declared field on the model,
    #: so the §11.5a edited-fields path (which validates the client's
    #: full fields object against it) accepts the list instead of
    #: dropping it through ``extra="ignore"``.
    payment_history: List[PaymentHistoryRow] = Field(
        default_factory=list,
        description=(
            "The statement's past-payment history — one row per payment "
            "from the Payment History / Transaction Ledger section. NOT "
            "the due-payment summary: a year-to-date or history figure "
            "never fills total_payment/principal/interest/escrow."
        ),
    )
    #: §12.7zxn: the loan's maturity date (the Account Information
    #: section's "Maturity Date" line, e.g. NewRez's 12/01/2049). A
    #: declared field so the edited-fields path accepts it.
    maturity_date: Optional[str] = Field(
        default=None,
        description=(
            "The loan's maturity date as ISO (YYYY-MM-DD) from the "
            "Account Information section's \"Maturity Date\" line; null "
            "when the statement shows none."
        ),
    )
    #: §12.7zxn: the statement's Transaction Activity ledger rows
    #: (Date / Description / Charges / Payments). A declared field so
    #: the edited-fields path accepts the list.
    activity_rows: List[ActivityRow] = Field(
        default_factory=list,
        description=(
            "The statement's Transaction Activity lines — one row per "
            "activity line (date, description, charges, payments). The "
            "section's date-range heading is context, never a row."
        ),
    )

    @field_validator("loan_number", mode="before")
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        """Accept a cleared optional text field sent as JSON null."""
        return "" if value is None else value

    @field_validator("loan_type", mode="before")
    @classmethod
    def _normalize_loan_type(cls, value: object) -> object:
        """§12.7zpq (slice B): the loan family normalizes BEFORE the
        ``Literal`` narrows it — a case/whitespace variant of a known
        kind reads as that kind; an unknown word degrades to the
        "mortgage" default (the extraction never fails the extraction).
        A null (the model emitted the key cleared) reads as the default."""
        if value is None:
            return "mortgage"
        loan_type = " ".join(str(value).lower().split())
        return loan_type if loan_type in ("mortgage", "auto", "student", "card") else "mortgage"

    @field_validator("payment_history", mode="before")
    @classmethod
    def _none_to_empty_history(cls, value: object) -> object:
        """Accept a cleared history list sent as JSON null."""
        return [] if value is None else value

    @field_validator("activity_rows", mode="before")
    @classmethod
    def _none_to_empty_activity(cls, value: object) -> object:
        """Accept a cleared activity list sent as JSON null (§12.7zxn)."""
        return [] if value is None else value


class BankRow(BaseModel):
    """Canonical item: ONE transaction line of a bank statement (§12.7zw).

    The LLM fills this shape — the field descriptions ARE the extraction
    contract (they ride ``model_json_schema()`` into the prompt). A row is
    an instance only when it carries its OWN economic event: a section
    heading, a subtotal, a summary block or a line that merely DUPLICATES
    an already-listed line's date + amount (a detail echo — e.g. a bare
    "ACH" under a listed transfer) is NOT a transaction and is never
    emitted. :func:`bank_warnings` flags the remaining suspicious echoes
    deterministically, so a missed one surfaces in review instead of
    importing silently.

    ``date`` / ``description`` / ``amount`` / ``account`` coerce a JSON
    null to the empty string: the LLM intermittently emits ``amount: null``
    for balance-summary rows, and one such row must never fail the whole
    extraction. :func:`bank_warnings` flags the empty cells and
    :func:`_commit_bank` skips the row (with a warning) — no bad row is
    ever silently imported.

    ``account`` is the row's own account label on a combined multi-account
    statement (e.g. ``EveryDay Checking - 7077096985``); blank on
    single-account statements, where the statement-level
    :attr:`BankStatementFields.account` applies.
    """

    date: str = Field(
        default="",
        description="The transaction date as ISO (YYYY-MM-DD).",
    )
    description: str = Field(
        default="",
        description="The transaction's description as printed on the statement.",
    )
    amount: str = Field(
        default="",
        description=(
            "The signed amount as a decimal string; negative = debit (money "
            "out), positive = credit (money in). On a credit-card statement "
            "purchases/charges are NEGATIVE and payments/credits POSITIVE, "
            "matching this convention even when the statement prints them "
            "the other way."
        ),
    )
    running_balance: Optional[str] = Field(
        default=None,
        description=(
            "The row's running balance as a decimal string when the statement "
            "prints one; null when it does not."
        ),
    )
    #: Row-level account label (combined statements); "" = statement account.
    account: str = Field(
        default="",
        description=(
            "On a combined multi-account statement, the heading of the "
            "section this row belongs to (e.g. \"EveryDay Checking - "
            "7077096985\"); blank on single-account statements."
        ),
    )
    #: §12.7v: the user's per-row category choice (review UI). "" = let the
    #: imports suggestions (merchant rules / sign fallback) decide.
    category: str = ""
    #: §12.7zo: the review-selected income source (row key → id). Null =
    #: unassigned; the commit validates the id against the sources table.
    source_id: Optional[int] = None
    #: §12.7zp: the row-level account re-link (Edit Selected dialog). Null =
    #: the group's binding applies; a set id wins over the request-level
    #: bind (the commit validates the id against the accounts table).
    account_id: Optional[int] = None
    #: §12.7zr: the row-level transfer-leg override (Edit Selected dialog).
    #: Null = the plan's auto-pair derivation applies.
    leg: Optional[Literal["outflow", "inflow", "transfer"]] = None

    @field_validator(
        "date", "description", "amount", "account", "category", mode="before"
    )
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        """Coerce a JSON null (or non-string cell) to the empty string."""
        return "" if value is None else value

    @field_validator("source_id", "account_id", mode="before")
    @classmethod
    def _none_to_none(cls, value: object) -> Optional[int]:
        """Coerce a JSON null (or absent key) to ``None``."""
        return None if value is None else int(str(value))


class BankStatementFields(BaseModel):
    """Canonical item: ONE bank statement extraction (§12.7zw).

    The LLM fills this shape — the field descriptions ARE the extraction
    contract (they ride ``model_json_schema()`` into the prompt); the
    per-kind prompt carries only the cross-cutting conventions. The rows
    are the transaction instances: a summary block, a section heading or a
    duplicate echo of an already-listed line is not a ``BankRow`` and is
    never emitted (see :class:`BankRow`).
    """

    model_config = ConfigDict(extra="ignore")

    account: str = Field(
        default="",
        description=(
            "The statement's account name. On a combined multi-account "
            "statement use a short combined label (e.g. \"Navy Federal "
            "Checking + Savings\"); on a single-account statement the "
            "account name. Prefer the statement's OWN account-identity line "
            "(an \"Account number: …\" line carrying the account or card "
            "number) over the cardholder/account-holder name; keep the "
            "digits in the label."
        ),
    )
    rows: List[BankRow] = Field(
        default_factory=list,
        description=(
            "The statement's TRANSACTION lines — one :class:`BankRow` per "
            "economic event. Skip balance-summary rows (Beginning Balance, "
            "Ending Balance, Totals, Statement Period — they feed "
            "``ending_balance`` instead) and any line that merely duplicates "
            "an already-listed line's date + amount (a detail echo, e.g. a "
            "bare \"ACH\" under a listed transfer). When in doubt, keep the "
            "row — the review grid shows it."
        ),
    )
    #: §12.7ze: the statement's ENDING balance from its summary block (BOA
    #: prints "Ending balance on January 6, 2026 $2,532.23" — the only
    #: balance signal on statements whose rows carry no running-balance
    #: column). Decimal string or null when the statement shows none.
    ending_balance: Optional[str] = Field(
        default=None,
        description=(
            "The summary block's ENDING balance as a decimal string (e.g. "
            "\"Ending balance on January 6, 2026 $2,532.23\" → \"2532.23\"); "
            "null when the statement shows none."
        ),
    )
    #: The statement's as-of date for the ending balance (ISO, e.g. the
    #: "January 6, 2026" it prints); null when absent — the commit then
    #: falls back to the last row date.
    ending_balance_date: Optional[str] = Field(
        default=None,
        description=(
            "The ISO date the ending balance belongs to (e.g. \"2026-01-06\"); "
            "null when absent."
        ),
    )
    #: §12.7zf: the statement's own product/type hint ("Adv Plus Banking",
    #: "EveryDay Checking", "Membership Savings") — the create-account
    #: form's kind suggestion for labels the deterministic parser cannot
    #: classify (digits-only BOA labels carry no kind keyword).
    account_type: Optional[str] = Field(
        default=None,
        description=(
            "The statement's own product/type words (e.g. \"Adv Plus "
            "Banking\", \"EveryDay Checking\", \"Membership Savings\"); null "
            "when absent."
        ),
    )

    @field_validator("account", "ending_balance", "ending_balance_date", "account_type", mode="before")
    @classmethod
    def _none_to_empty(cls, value: object) -> object:
        """Accept a cleared field sent as JSON null."""
        return "" if value is None else value


#: Per-kind fields model, used to validate client-edited commit fields.
_KIND_FIELDS_MODELS: Dict[str, type] = {
    "w2": W2Fields,
    "tax_1099": Tax1099Fields,
    "mortgage": LoanFields,
    "bank_statement": BankStatementFields,
}


# ---------------------------------------------------------------------------
# Shape reconciler (§12.7zxf) — the deterministic normalization layer
# ---------------------------------------------------------------------------
#
# The LLM's ``format`` payload constrains JSON-ness but NOT the key shape:
# a model with strong document priors re-derives its own schema (a nested
# ``institution``/``statement`` tree for a bank statement, an ``employer``
# dict for a W-2, ``servicer_name`` for a mortgage). ``extra="ignore"`` then
# either DROPS the unknown tree silently (the combined-NFCU "0 rows" bug) or
# fails the whole extraction on one renamed required key. The reconciler is
# the missing normalization layer between the raw JSON and the validator:
# the LLM proposes, the reconciler normalizes, the schema validates. Pure
# and deterministic — no LLM, no HTTP — so every repair is a test pin.


#: Alias families: target schema field → the model's alternate spellings.
#: Keyed by the TARGET field name (not the kind), so a new statement type
#: reuses the same families. Each entry lists the spellings the model has
#: been observed emitting; the first present-and-non-empty value wins, and a
#: target the model already set correctly is never overwritten.
_SHAPE_ALIASES: Dict[str, Tuple[str, ...]] = {
    "lender": ("lender_name", "servicer", "servicer_name", "loan_servicer", "servicer_company"),
    "remaining_balance": ("outstanding_principal", "principal_balance", "unpaid_balance"),
    "form": ("form_type", "form_name", "type"),
    "payer": ("payer_name", "issuer", "issuer_name"),
    "tin": ("payer_tin", "payer_taxpayer_id", "payer_ein"),
    "ein": ("employer_ein", "employer_id_number", "employer_id"),
    "employer": ("employer_name", "company", "company_name"),
    "account": ("account_name", "account_label", "statement_account"),
    "account_type": ("product_type", "product", "account_kind"),
    "statement_date": ("date", "statement_period_end", "as_of_date"),
}

#: Keys whose value is a nested CONTAINER the reconciler may hoist from —
#: the model's "section" objects. A required scalar field the model nested
#: under one of these is pulled out (and the container's other children are
#: merged up when they match a schema field).
_HOIST_CONTAINER_KEYS: Tuple[str, ...] = (
    "statement",
    "accounts",
    "boxes",
    "sections",
    "summary",
    "institution",
)


def _is_scalar_type(annotation: object) -> bool:
    """True when a schema field's annotation is a scalar (str/int/Decimal/
    Literal/Optional-of-scalar) rather than a nested model or list. The
    reconciler unwraps a container ONLY onto a scalar field — a nested
    ``employer: {name: …}`` onto ``employer: str``, never onto a list."""
    origin = get_origin(annotation)
    if origin is list or origin is dict:
        return False
    if origin is Union or origin is Literal:
        return all(_is_scalar_type(arg) for arg in get_args(annotation))
    return annotation in (str, int, float, Decimal, bool) or annotation is type(None)


def _reconcile_shape(raw: object, schema_model: type[BaseModel]) -> Tuple[Dict[str, Any], List[str]]:
    """Repair the model's raw JSON into ``schema_model``'s declared shape.

    Returns ``(reconciled_dict, repairs)`` where ``repairs`` is the human-
    readable list of the repairs applied (rides the preview's ``warnings``
    so the user sees what was fixed). Three deterministic repairs, applied
    in order, each schema-driven (only touches fields the schema declares):

    1. **Nested-section hoisting** — a required scalar field the model
       nested inside a container (``employer: {name: …}``, or a bank
       ``statement.accounts[].transactions[]`` tree) is pulled to the top
       level. For the bank case the per-row ``account`` is stamped from the
       enclosing account's heading, exactly the combined-NFCU shape.
    2. **Box-dict flattening** — a ``boxes`` container's children are
       hoisted and ``box_N_x`` canonicalized to ``boxN_x``.
    3. **Alias families** — a target field the model renamed
       (``servicer_name`` → ``lender``) is mapped; the first present-and-
       non-empty alias wins and a correctly-set target is never overwritten.

    Never invents a value and never drops one the schema needs: a field the
    reconciler cannot place stays absent and the validator reports it (the
    corrective retry then re-asks with the named error).
    """
    if not isinstance(raw, dict):
        return {}, []
    repairs: List[str] = []
    working = dict(raw)
    properties = set(schema_model.model_fields.keys())

    # --- 1. scalar-field unwrap ------------------------------------------
    # A schema field declared SCALAR but the model nested it under a
    # container (``employer: {name: …, ein: …}``): pull the container's
    # name-like child onto the flat field AND merge its remaining children
    # up when they name other schema fields (``ein``). Runs BEFORE the
    # container hoist so a nested scalar field is never mistaken for a
    # section container.
    for key in list(working.keys()):
        value = working.get(key)
        if key not in properties or not isinstance(value, dict):
            continue
        field_type = schema_model.model_fields[key].annotation
        if not _is_scalar_type(field_type):
            continue
        for sub_key in ("name", key, f"{key}_name", "value", "label"):
            if sub_key in value and value[sub_key] not in (None, "", []):
                working[key] = value[sub_key]
                repairs.append(f"unwrapped '{key}.{sub_key}' onto '{key}'")
                break
        # Merge the container's remaining children onto sibling schema
        # fields (``employer.ein`` → ``ein``) so a nested W-2 employer
        # carries its EIN through too.
        for sub_key, sub_value in value.items():
            if sub_key in properties and sub_key not in working and sub_value not in (None, "", []):
                working[sub_key] = sub_value
                repairs.append(f"hoisted '{sub_key}' from '{key}'")

    # --- 2. nested-section hoisting --------------------------------------
    # A container key whose value is a dict/list: merge its children up when
    # they name a schema field. For the bank statement, hoist the nested
    # accounts[].transactions into a flat rows list, stamping each row's
    # account from its section heading. ``boxes`` is skipped here — it has
    # its own canonicalizing flattening step below.
    for key in list(working.keys()):
        if key not in _HOIST_CONTAINER_KEYS or key == "boxes":
            continue
        value = working.pop(key)
        if isinstance(value, dict):
            # Bank "statement" wrapper: recurse into its accounts.
            if key == "statement":
                inner, inner_repairs = _reconcile_shape(value, schema_model)
                working.update(inner)
                repairs.extend(inner_repairs)
                continue
            for sub_key, sub_value in value.items():
                if sub_key in properties and sub_key not in working:
                    working[sub_key] = sub_value
                    repairs.append(f"hoisted '{sub_key}' from '{key}'")
        elif isinstance(value, list):
            # "accounts": [ {…transactions…} ] → flat rows (+ account stamp).
            for section in value:
                if not isinstance(section, dict):
                    continue
                heading = str(
                    section.get("account_name")
                    or section.get("name")
                    or section.get("account")
                    or ""
                ).strip()
                transactions = section.get("transactions")
                if not isinstance(transactions, list):
                    continue
                rows = working.setdefault("rows", [])
                if not isinstance(rows, list):
                    continue
                for txn in transactions:
                    if not isinstance(txn, dict):
                        continue
                    row = dict(txn)
                    if heading and not str(row.get("account") or "").strip():
                        row["account"] = heading
                    rows.append(row)
                    repairs.append(f"hoisted a transaction from '{key}'")

    # --- 3. box-dict flattening ------------------------------------------
    boxes = working.pop("boxes", None)
    if isinstance(boxes, dict):
        for box_key, box_value in boxes.items():
            if not isinstance(box_key, str):
                continue
            canonical = re.sub(r"^box_(\d+)_", r"box\1_", box_key)
            if canonical in properties and canonical not in working:
                working[canonical] = box_value
                if canonical != box_key:
                    repairs.append(f"canonicalized '{box_key}' to '{canonical}'")

    # --- 4. alias families -----------------------------------------------
    for target, aliases in _SHAPE_ALIASES.items():
        if target in properties and target not in working:
            for alias in aliases:
                if alias in working and working[alias] not in (None, "", []):
                    working[target] = working.pop(alias)
                    repairs.append(f"mapped '{alias}' to '{target}'")
                    break
        else:
            # Target already set (or not a schema field): drop the alias so
            # a stale renamed key never rides into the validated model.
            for alias in aliases:
                if alias in working:
                    working.pop(alias)
                    break

    return working, repairs


def _reconcile_and_validate(
    parsed: object, schema_model: type[BaseModel]
) -> Tuple[Optional[BaseModel], List[str], Optional[str]]:
    """Reconcile + validate one parsed LLM reply.

    ``parsed`` is the fence-stripped, JSON-decoded reply (``extract.py``
    owns the parse so this module stays free of the fence logic). Returns
    ``(model, repairs, error)``: exactly one of ``model`` / ``error`` is
    populated. ``repairs`` lists the shape repairs the reconciler applied
    (empty when the model already emitted the right shape). On a validation
    failure the error is the Pydantic message — the caller feeds it back as
    the corrective retry's second chance.
    """
    reconciled, repairs = _reconcile_shape(parsed, schema_model)
    try:
        return schema_model.model_validate(reconciled), repairs, None
    except Exception as exc:
        return None, repairs, f"{type(exc).__name__} - {exc}"


# ---------------------------------------------------------------------------
# Prompt builders (deterministic, pure)
# ---------------------------------------------------------------------------


def w2_prompt() -> str:
    """Extraction prompt for a Form W-2 (§12.7zw: conventions only — the
    field semantics ride the schema's ``Field(description=...)``).
    §12.7zpq: the declared section map (``W2_MAP``) is load-bearing — it
    rides the prompt like the mortgage map has since slice A."""
    return (
        "Extract the W-2 from the document as JSON matching the schema. "
        "Send every money value as a decimal string without currency "
        "symbols; use null when a box is absent.\n" + render_sections(W2_MAP)
    )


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


def mortgage_prompt() -> str:
    """Extraction prompt for a mortgage statement (§12.7zw: the field
    semantics ride the schema's ``Field(description=...)``). §12.7zxd:
    the consumer-loan-bill statements' amount wording rides here — the
    statement prints "Regular Monthly Payment" / "TOTAL" / "Current Year
    Interest Paid" lines the bare schema words left the model guessing.
    §slice A: the section map (:data:`api.statement_map.MORTGAGE_MAP`)
    rides too — the due-payment fields come from the Payment Summary
    section ONLY and the past payments land in ``payment_history``.
    §12.7zpq (slice B): the model + prompt name the whole LOAN family —
    the same shape serves mortgage / auto / student / card-loan bills
    (statement 45's NFCU car-loan bill is the motivating document); the
    ``loan_type`` line captures WHICH kind the statement is."""
    return (
        "Extract the loan statement summary (mortgage, auto, student or "
        "card loan) from the document as JSON matching the schema. Send "
        "every money value as a decimal string without currency symbols; "
        "use null when a field is absent. statement_date is ISO "
        "(YYYY-MM-DD); interest_rate_percent is a percent (e.g. 6.5 for "
        "6.5%); due_day is 1-31. loan_type names the loan family the "
        "statement is (\"mortgage\", \"auto\", \"student\" or \"card\"). "
        "When the statement shows a 'Regular Monthly Payment', 'Payment "
        "Due' or 'TOTAL' amount, that is the total_payment. When it shows "
        "'Current Year Interest Paid' or an interest breakdown, that is "
        "the interest. payment_history holds one row per past payment "
        "(the Payment History / Transaction Ledger section); each row's "
        "money values are decimal strings, its payment_date is ISO.\n"
        + render_sections(MORTGAGE_MAP)
    )


def bank_prompt() -> str:
    """Extraction prompt for a bank statement (§12.7zw: the per-quirk
    suppressions moved into the schema's field descriptions — a row is an
    instance only when it carries its own economic event, so a summary
    block, a heading or a duplicate echo is never emitted. The prompt keeps
    the cross-cutting conventions only). §12.7zxe: the flat-shape contract
    rides here — a combined multi-account statement's two columns once
    tempted the model into a nested ``institution``/``statement`` shape
    with zero ``rows`` (the fail-safe validated an empty list); the
    explicit top-level-field sentence keeps it on the schema's shape."""
    return (
        "Extract the bank statement from the document as JSON matching the "
        "schema. Send every money value as a decimal string without "
        "currency symbols; use null when a field is absent. On a "
        "credit-card statement, purchases/charges are NEGATIVE amounts "
        "(money out) and payments/credits are POSITIVE, matching the "
        "schema's negative = debit convention even when the statement "
        "itself prints purchases unsigned/positive and payments negative "
        "(its \"Purchases and Adjustments\" / \"Payments and Other "
        "Credits\" totals show the raw statement sign convention). "
        "Emit EXACTLY the schema's top-level fields: \"account\" (the "
        "statement's account name or a combined label) and \"rows\" (a "
        "flat list of BankRow objects — date/description/amount/"
        "running_balance/account). Do NOT nest the transactions under "
        "accounts or sections.\n" + render_sections(BANK_MAP)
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


def mortgage_warnings(fields: LoanFields) -> List[str]:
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
    if len(fields.rows) > MAX_BANK_ROWS:
        warnings.append(
            f"Statement contained {len(fields.rows)} rows; only the first "
            f"{MAX_BANK_ROWS} are imported."
        )
    for row in fields.rows:
        label = row.description.strip() or row.date.strip() or "row"
        try:
            date.fromisoformat(row.date.strip())
        except (ValueError, AttributeError):
            warnings.append(f"Row '{label}': date '{row.date}' could not be parsed.")
        try:
            amount = process_csv_service._parse_amount(row.amount)
        except Exception:
            amount = None
        if amount is None:
            warnings.append(
                f"Row '{label}': amount '{row.amount}' could not be parsed."
            )
    warnings.extend(_duplicate_echo_warnings(fields))
    return warnings


def _duplicate_echo_warnings(fields: BankStatementFields) -> List[str]:
    """§12.7zw: flag a row that merely DUPLICATES an earlier row's economic
    event (the deterministic guard for a missed extraction echo).

    A statement that prints a detail sub-line under its parent transaction
    (the bare-"ACH" ghost shape — a line whose date + amount + description
    echo an already-listed line) is not a separate transaction. The schema's
    row description tells the LLM not to emit it; this guard catches the
    one that slips through so the review grid surfaces it instead of the
    commit importing it silently. Same date + same amount + same
    description = a suspicious echo; the FIRST occurrence is the transaction
    and later repeats warn.
    """
    warnings: List[str] = []
    seen: set[Tuple[str, str, str]] = set()
    for row in fields.rows[:MAX_BANK_ROWS]:
        label = row.description.strip() or row.date.strip() or "row"
        amount = process_csv_service._parse_amount(row.amount)
        amount_key = (
            format(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")
            if amount is not None
            else row.amount.strip()
        )
        key = (row.date.strip(), amount_key, row.description.strip())
        if key in seen:
            warnings.append(
                f"Row '{label}' duplicates an earlier row (same date, amount "
                "and description) — it may be a detail echo, not a separate "
                "transaction; verify before committing."
            )
        seen.add(key)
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


def _coerce_tax1099(fields: Tax1099Fields) -> Tax1099Fields:
    updates: Dict[str, Any] = {}
    for name in _TAX1099_MONEY_FIELDS:
        value = getattr(fields, name)
        if value is not None:
            updates[name] = money(value, field=name)
    updates["payer"] = fields.payer.strip()
    updates["tin"] = fields.tin.strip()
    return fields.model_copy(update=updates)


def _coerce_mortgage(fields: LoanFields) -> LoanFields:
    updates: Dict[str, Any] = {}
    for name in _MORTGAGE_MONEY_FIELDS:
        value = getattr(fields, name)
        if value is not None:
            updates[name] = money(value, field=name)
    # §12.7zpq (slice B): the loan family normalizes the same way — a
    # case/whitespace variant of a known kind reads as that kind, an
    # unknown word degrades to the "mortgage" default (the field never
    # fails the extraction).
    loan_type = " ".join(str(fields.loan_type).lower().split())
    if loan_type not in ("mortgage", "auto", "student", "card"):
        loan_type = "mortgage"
    updates["loan_type"] = loan_type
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
    # §12.7zxn: the maturity date rides the same ISO repair — an
    # unparseable value degrades to null (the field clears, the rest of
    # the extraction survives), mirroring the statement-date path.
    if fields.maturity_date is not None:
        try:
            updates["maturity_date"] = date.fromisoformat(
                fields.maturity_date.strip()
            ).isoformat()
        except ValueError:
            updates["maturity_date"] = None
    # §slice A: the payment-history rows are untrusted input like every
    # other field — each row's money quantizes to cents and its date
    # normalizes to ISO. An unparseable date degrades to null (the row
    # survives; the date cell does not), mirroring the statement-date
    # repair above.
    history: List[PaymentHistoryRow] = []
    for row in fields.payment_history:
        row_updates: Dict[str, Any] = {}
        for name in _PAYMENT_HISTORY_MONEY_FIELDS:
            value = getattr(row, name)
            if value is not None:
                row_updates[name] = money(value, field=name)
        if row.payment_date is not None:
            try:
                row_updates["payment_date"] = date.fromisoformat(
                    row.payment_date.strip()
                ).isoformat()
            except ValueError:
                row_updates["payment_date"] = None
        history.append(row.model_copy(update=row_updates))
    updates["payment_history"] = history
    # §12.7zxn: the Transaction Activity rows are untrusted input too —
    # each line's charges/payments quantize to cents and its date
    # normalizes to ISO (an unparseable date degrades to null; the line
    # survives), same contract as the history rows above.
    activity: List[ActivityRow] = []
    for line in fields.activity_rows:
        line_updates: Dict[str, Any] = {"description": line.description.strip()}
        for name in ("charges", "payments"):
            value = getattr(line, name)
            if value is not None:
                line_updates[name] = money(value, field=name)
        if line.date is not None:
            try:
                line_updates["date"] = date.fromisoformat(
                    line.date.strip()
                ).isoformat()
            except ValueError:
                line_updates["date"] = None
        activity.append(line.model_copy(update=line_updates))
    updates["activity_rows"] = activity
    return fields.model_copy(update=updates)


def _coerce_bank(fields: BankStatementFields) -> BankStatementFields:
    rows = [
        row.model_copy(
            update={
                "date": row.date.strip(),
                "description": row.description.strip(),
                "amount": row.amount.strip(),
                "running_balance": row.running_balance.strip()
                if row.running_balance is not None
                else None,
                "account": row.account.strip(),
            }
        )
        for row in fields.rows
    ]
    return fields.model_copy(update={"account": fields.account.strip(), "rows": rows})


def _effective_row_account(row: BankRow, statement_account: str) -> str:
    """Account label that applies to one bank row.

    A combined multi-account statement labels each row with its own section
    heading; single-account statements leave ``row.account`` blank and fall
    back to the statement-level ``account``.
    """
    label = row.account.strip()
    return label if label else statement_account.strip()


def _bank_account_groups(
    fields: BankStatementFields,
) -> List[Tuple[str, List[Tuple[int, BankRow]]]]:
    """Group the (capped) rows by effective account label.

    Returns ``[(account, [(row_index, row), ...]), ...]`` in first-appearance
    order, where ``row_index`` is the row's position in ``fields.rows``. The
    preview bridge (:func:`_fields_payload`) and the commit
    (:func:`_commit_bank`) both iterate these groups, so the per-row
    duplicate flags always match what the commit will insert — the dedupe
    hash (``import_hash``) includes the account, and a combined statement
    commits each account as its own import batch.
    """
    groups: Dict[str, List[Tuple[int, BankRow]]] = {}
    statement_account = fields.account.strip()
    for index, row in enumerate(fields.rows[:MAX_BANK_ROWS]):
        account = _effective_row_account(row, statement_account)
        groups.setdefault(account, []).append((index, row))
    return list(groups.items())


@dataclass
class _PreviewLegRow:
    """The preview re-pair pass's :class:`derive.LegRow` adapter (§12.7zxh).

    ``_fields_payload``'s statement-level cross-account pass needs
    ``derive.stamp_pairs``' row shape (``leg`` / ``leg_seeded`` /
    ``category``) while writing the stamps back onto the ``rows_status``
    dicts; this mutable adapter is the bridge. The row's leg is the
    BRIDGE-STAMPED leg (the group plan's output) with the user's seeded
    override winning; ``leg_seeded`` marks the user's override so
    ``stamp_pairs`` keeps its direction.
    """

    leg: Optional[str]
    leg_seeded: bool
    category: Optional[str]


def _fields_payload(
    db: Session, kind: str, fields_model: BaseModel
) -> Dict[str, Any]:
    """Serialize a coerced model to JSON-safe values (Decimals as strings).

    For ``bank_statement`` the payload additionally carries a ``rows_status``
    list aligned 1:1 with ``fields.rows``: the per-row ``duplicate`` flag and
    ``errors`` list computed by the *same* :func:`process_csv_service.preview_import`
    bridge that ``_commit_bank`` runs at commit time (without committing), so
    the preview grid can show duplicate/error status before the commit. Rows
    are bridged per effective account (a combined multi-account statement
    hashes each row against its own account), and each status is written back
    at the row's own index. When a bridge run's output is not the same length
    as its row group, those rows degrade to empty status (fail-safe, never a
    wrong alignment).
    """
    payload = fields_model.model_dump(mode="json")
    if kind == "bank_statement" and isinstance(payload.get("rows"), list):
        rows_count = len(payload["rows"])
        empty_status = {
            "duplicate": False,
            "errors": [],
            # §12.7zw-next: the bridge's DERIVED category + its source
            # (the preview grid shows the suggestion — e.g. "Rent" with an
            # amber "Suggested" marker — instead of an empty placeholder).
            "category": None,
            "category_source": None,
            # §12.7zs: the derive stage's per-row tags (the preview grid
            # shows the derived bucket + transfer leg before commit).
            "bucket": None,
            "leg": None,
            "leg_partner_line": None,
            # §12.7zu: the derive stage's source match (the preview grid
            # shows the derived source before commit).
            "source_id": None,
        }
        statuses: List[Dict[str, Any]] = [
            dict(empty_status) for _ in range(rows_count)
        ]
        try:
            assert isinstance(fields_model, BankStatementFields)
            transfer_names = process_csv_service._transfer_categories(db)
            # §12.7zxh: the cross-account REPAIR at the PREVIEW stage — the
            # per-group bridges below pair greedily WITHIN each account, so
            # a combined statement's money move (the savings outflow ↔ the
            # checking inflow) would never form at preview time even though
            # the Processing/commit stages pair it. Collect every group's
            # transfer legs and re-pair the multi-member
            # ``(date, abs(amount))`` keys statement-wide, mirroring
            # ``process_bank``'s dry-run pass exactly (the partner line is
            # the statement-level line: row 0 → line 2).
            # §12.7zxi: the leg collection gates on the row's EFFECTIVE
            # category — the user's review override
            # (``fields_model.rows[index].category``) when set, else the
            # BRIDGE-DERIVED one. The PROCESS stage
            # (``category=preview_row.category or "Other Expenses"``) and
            # the COMMIT's bridge (``_bank_bridge_csv``) both carry the
            # row's own category, so a row the user re-categorised to a
            # non-transfer category must exit the pairing at preview too
            # (a "Utilities" override on a transfer-keyed row no longer
            # shows a stale transfer leg). The status dicts keep shipping
            # the DERIVED category + ``category_source`` (the grid renders
            # the override itself); only the membership decision changes.
            # One entry per transfer-category leg: (status dict, parsed
            # amount, statement row index, group account label).
            legs: List[Tuple[Dict[str, Any], Decimal, int, str]] = []
            for account, group in _bank_account_groups(fields_model):
                group_rows = [row for _index, row in group]
                bridge = process_csv_service.preview_import(
                    db,
                    ImportPreviewRequest(
                        csv_text=_bank_bridge_csv(group_rows), account=account
                    ),
                )
                if len(bridge.rows) != len(group_rows):
                    continue
                for (index, row), bridged in zip(group, bridge.rows):
                    statuses[index] = {
                        "duplicate": bool(bridged.duplicate),
                        "errors": list(bridged.errors),
                        # §12.7zw-next: the derived category + its source
                        # ride the status so the preview shows the
                        # suggestion (a placeholder "— suggested —" hid the
                        # derived value the grid was already computing).
                        "category": bridged.category,
                        "category_source": bridged.category_source,
                        "bucket": bridged.bucket,
                        "leg": bridged.leg,
                        "leg_partner_line": bridged.leg_partner_line,
                        "source_id": bridged.source_id,
                        # Private re-pair key (consumed below; NOT part of
                        # the status dict the payload ships — deleted
                        # before writeback so the grid stays unchanged).
                        "_date": bridged.date,
                    }
                    # §12.7zxi: the pairing membership uses the row's
                    # EFFECTIVE category — the review override (the row's
                    # own ``category`` field) wins; "" means no override,
                    # so the bridge-derived category applies. The PROCESS
                    # stage (``preview_row.category or "Other Expenses"``)
                    # and the COMMIT's bridge (``_bank_bridge_csv``) both
                    # carry the row's own category, so a row the user
                    # re-categorised to a non-transfer category must exit
                    # the pairing at preview too — otherwise the grid shows
                    # a stale transfer leg that Processing/commit drop.
                    # The status dicts keep shipping the DERIVED category +
                    # ``category_source`` (the grid renders the override
                    # itself); only the membership decision changes.
                    effective_category = row.category.strip() or bridged.category
                    if (
                        effective_category in transfer_names
                        and not bridged.errors
                        and not bridged.duplicate
                    ):
                        # The re-pair rides the COMMIT's fresh-legs-only
                        # contract: a duplicate row is skipped by the commit
                        # (its counterpart already carries the pair), so its
                        # leg never rides the pairing.
                        amount = process_csv_service._parse_amount(bridged.amount)
                        if amount is not None:
                            legs.append((statuses[index], amount, index, account))
            # The user's per-row leg override (the row-end Edit dialog)
            # seeds the leg BEFORE any pairing — the explicit leg wins the
            # direction (the §12.7zr contract); an unset one is None.
            seeded_legs: Dict[int, Optional[str]] = {
                index: row.leg for index, row in enumerate(fields_model.rows)
            }
            grouped: Dict[
                Tuple[str, Decimal],
                List[Tuple[Dict[str, Any], Decimal, int, str]],
            ] = {}
            for status, amount, index, identity in legs:
                grouped.setdefault((status["_date"], abs(amount)), []).append(
                    (status, amount, index, identity)
                )
            for members in grouped.values():
                if len(members) < 2:
                    continue
                plans = derive.cross_account_pair_plan(
                    [
                        (
                            amount,
                            identity,
                            seeded_legs.get(index)
                            or (status["leg"] if status["leg"] in (
                                derive.LEG_OUTFLOW,
                                derive.LEG_INFLOW,
                            ) else None),
                        )
                        for status, amount, index, identity in members
                    ]
                )
                # Every member of a multi-member key re-derives its leg from
                # THIS pass — the group bridge's stamps lose. The user's
                # seeded override survives (``leg_seeded`` — ``stamp_pairs``
                # protects it); an unseeded displaced leg takes the neutral
                # stamp.
                for status, _amount, index, _identity in members:
                    status["leg_partner_line"] = None
                    if seeded_legs.get(index) is None:
                        status["leg"] = derive.LEG_TRANSFER
                row_list: List[_PreviewLegRow] = [
                    _PreviewLegRow(
                        leg=seeded_legs.get(index) or status["leg"],
                        leg_seeded=seeded_legs.get(index) is not None,
                        category=status["category"],
                    )
                    for status, _amount, index, _identity in members
                ]
                pair_plans = [
                    derive.PairPlan(outflow_index=out_index, inflow_index=in_index)
                    for out_index, in_index in plans
                ]
                partner_by_index = derive.stamp_pairs(row_list, pair_plans, transfer_names)
                for index, (status, _amount, _row_index, _identity) in enumerate(
                    members
                ):
                    status["leg"] = row_list[index].leg
                for index, partner in partner_by_index.items():
                    members[index][0]["leg_partner_line"] = members[partner][2] + 2
            # Drop the private re-pair key so the status dicts ship exactly
            # the shape the grid pins.
            for status in statuses:
                status.pop("_date", None)
        except Exception as exc:
            logger.warning(
                "Bank rows_status bridge failed: %s", exc, exc_info=True
            )
            statuses = [dict(empty_status) for _ in range(rows_count)]
        payload["rows_status"] = statuses
    return payload


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------


def _extract_fields(
    kind: str, text: str
) -> Tuple[BaseModel, List[str]]:
    """Run the LLM extraction for one kind and coerce/reconcile the output.

    §12.7zxg: the extraction's context is the boilerplate-STRIPPED text
    (:func:`strip_boilerplate`) — the voucher/marketing/contact/barcode
    chrome is dropped so the LLM sees data lines only (the preview + the
    fingerprint keep the raw text). The strip is fail-safe: a page that
    strips to nothing keeps its original text.
    """
    from ai import extract as ai_extract  # lazy: keeps this module LLM-free on import

    prompts: Dict[str, Any] = {
        "w2": (w2_prompt(), W2Fields),
        "tax_1099": (tax1099_prompt(), Tax1099Fields),
        "mortgage": (mortgage_prompt(), LoanFields),
        "bank_statement": (bank_prompt(), BankStatementFields),
    }
    prompt, schema_model = prompts[kind]
    settings = get_settings()
    stripped_text = "\n\n".join(strip_boilerplate(text.split("\n\n")))
    result = ai_extract.extract_structured(
        prompt,
        schema_model,
        context=stripped_text[:MAX_TEXT_CHARS],
        model=settings.llm_model,
        timeout=settings.llm_timeout,
        reconcile=_reconcile_and_validate,
    )
    if result.error is not None or result.value is None:
        raise DocumentPreviewError(f"Extraction failed: {result.error}")
    model = result.value
    shape_repairs = [
        f"Shape repair: {repair}." for repair in result.repairs
    ]
    if kind == "w2":
        assert isinstance(model, W2Fields)
        coerced = _coerce_w2(model)
        return coerced, shape_repairs + w2_warnings(coerced)
    if kind == "tax_1099":
        assert isinstance(model, Tax1099Fields)
        coerced = _coerce_tax1099(model)
        return coerced, shape_repairs + tax1099_warnings(coerced)
    if kind == "mortgage":
        assert isinstance(model, LoanFields)
        coerced = _coerce_mortgage(model)
        warnings = shape_repairs + mortgage_warnings(coerced)
        if model.statement_date is not None and coerced.statement_date is None:
            warnings.insert(
                0,
                f"Statement date '{model.statement_date.strip()}' could not be "
                "parsed; it was cleared.",
            )
        return coerced, warnings
    assert isinstance(model, BankStatementFields)
    coerced = _coerce_bank(model)
    return coerced, shape_repairs + bank_warnings(coerced)


def _validate_edited_fields(
    kind: str, payload: Dict[str, Any]
) -> Tuple[BaseModel, List[str]]:
    """Validate the client's full fields object and run the same
    coerce/warnings chain the LLM path uses.

    The payload must carry every key of the kind's fields model (the
    preview emits exactly those); missing keys or values that fail the
    model's validation raise :class:`EditedFieldsError` (HTTP 422). The
    mortgage statement-date repair (unparseable → cleared + warning)
    applies here too, mirroring :func:`_extract_fields`.
    """
    model_class = _KIND_FIELDS_MODELS[kind]
    try:
        model = model_class.model_validate(payload)
    except Exception as exc:
        raise EditedFieldsError(f"Invalid edited fields: {exc}") from exc
    if kind == "w2":
        assert isinstance(model, W2Fields)
        coerced = _coerce_w2(model)
        return coerced, w2_warnings(coerced)
    if kind == "tax_1099":
        assert isinstance(model, Tax1099Fields)
        coerced = _coerce_tax1099(model)
        return coerced, tax1099_warnings(coerced)
    if kind == "mortgage":
        assert isinstance(model, LoanFields)
        coerced = _coerce_mortgage(model)
        warnings = mortgage_warnings(coerced)
        if model.statement_date is not None and coerced.statement_date is None:
            warnings.insert(
                0,
                f"Statement date '{model.statement_date.strip()}' could not be "
                "parsed; it was cleared.",
            )
        return coerced, warnings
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
    page_texts, source, ocr_confidences = prepare_document_text(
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
    ocr_confidence: Optional[float] = None
    if source == "pdf-ocr":
        warnings.append(
            "OCR'd from a scanned PDF — verify the extracted text against "
            "the original."
        )
        known = [value for value in ocr_confidences if value is not None]
        if known:
            ocr_confidence = min(known)
        # One warning per low-confidence page (tesseract 0-100 scale), capped
        # at the first 3 so a badly scanned document does not flood the list.
        low_flagged = 0
        for index, value in enumerate(ocr_confidences):
            if value is None or low_flagged >= 3:
                continue
            if value < _OCR_LOW_CONFIDENCE_THRESHOLD:
                low_flagged += 1
                warnings.append(
                    f"Low OCR confidence (page {index + 1}: "
                    f"{value:.1f}%) — verify the extracted text."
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

    # §12.2: a blank extracted bank account gets the deterministic
    # fallback label (account-number line > keyword line > filename stem)
    # BEFORE the fields payload is built, so the bridge/duplicate status
    # runs the same account the commit will. A digitless extraction (the
    # LLM returning the cardholder name) is upgraded to the statement's
    # account-number line when one exists — the numbered label is what
    # matches an existing account (D11). The §11.5a edited-fields
    # commit path never reaches this — a client-supplied account stays
    # verbatim there.
    if resolved_kind == "bank_statement" and isinstance(
        fields_model, BankStatementFields
    ):
        if not fields_model.account.strip():
            fields_model = fields_model.model_copy(
                update={
                    "account": suggest_account_label(filename, joined),
                }
            )
        else:
            upgraded = _prefer_numbered_label(
                fields_model.account, filename, joined
            )
            if upgraded != fields_model.account:
                fields_model = fields_model.model_copy(update={"account": upgraded})
        account_labels = [
            account for account, _group in _bank_account_groups(fields_model)
        ]
        account_matches = _match_account_labels(db, account_labels)
        suggested_kinds = _suggest_account_kinds(fields_model, account_labels)
    else:
        account_labels = []
        account_matches = []
        suggested_kinds = []

    preview = DocumentPreview(
        kind=resolved_kind,  # type: ignore[arg-type]
        filename=filename,
        source=source,  # type: ignore[arg-type]
        page_count=len(page_texts),
        duplicate=duplicate,
        duplicate_of=existing.filename if existing is not None else None,
        warnings=warnings,
        fields=_fields_payload(db, resolved_kind, fields_model),
        ocr_confidence=ocr_confidence,
        account_labels=account_labels,
        account_matches=account_matches,
        suggested_kinds=suggested_kinds,
    )
    return preview, fingerprint


def _match_account_labels(
    db: Session, labels: List[str]
) -> List[Optional[AccountResponse]]:
    """Match statement account labels to existing accounts rows (S1/D11).

    Deterministic, fail-safe: each label is matched by normalized
    ``(institution, account_number)`` when the label carries a 4+ digit
    number, else by the whole label as the institution. The first match
    wins; unmatched labels map to ``None`` (the user creates/chooses the
    account in the review UI). Never raises.
    """
    from api.services import accounts as accounts_service

    results: List[Optional[AccountResponse]] = []
    for label in labels:
        match: Optional[Account] = None
        digits = accounts_service.normalize_account_number(label)
        if len(digits) >= 4:
            for account in accounts_service.list_accounts(db):
                if accounts_service.normalize_account_number(
                    account.account_number
                ) == digits:
                    match = account
                    break
        if match is None:
            match = accounts_service.find_account(db, label, "")
        results.append(
            AccountResponse.model_validate(match) if match is not None else None
        )
    return results


#: §12.7zf: product-name phrases whose presence in the statement's
#: ``account_type`` implies a kind even when the phrase carries no generic
#: keyword — BOA's "Adv Plus Banking" is a CHECKING product, and the
#: digits-only label ("3340 2895 5110") gives the deterministic parser no
#: keyword to work with. Checked before the generic keywords so a product
#: name can never be misread.
_ACCOUNT_PRODUCT_KINDS: Tuple[Tuple[str, str], ...] = (
    ("adv plus banking", "checking"),
    ("advantage banking", "checking"),
    ("advantageplus banking", "checking"),
    ("interest checking", "checking"),
    ("premium banking", "checking"),
    ("relation banking", "checking"),
)


def _suggest_account_kinds(
    fields_model: BankStatementFields, labels: List[str]
) -> List[Optional[str]]:
    """§12.7zf: the suggested account kind per statement account label.

    The suggestion answers "what type of account is this?" when the
    deterministic label parser (``spec_from_label``) cannot: a digits-only
    BOA label carries no kind keyword, so the user had to pick "savings"
    manually. Two sources, in order:

    1. The statement's OWN product/type words (``account_type`` — e.g.
       "Adv Plus Banking", "EveryDay Checking", "Membership Savings").
       A product phrase in :data:`_ACCOUNT_PRODUCT_KINDS` wins, else the
       first generic kind keyword hit ("checking"/"savings"/"credit"/
       "investment" …).
    2. The label itself (the same keyword scan the D11 parser runs) — a
       combined statement's per-row section headings ("Navy Federal
       Membership Savings - …") carry their own kind words.

    Returns one entry per label (aligned 1:1 with ``labels``); ``None``
    when neither source identifies a kind (the form keeps its default).
    Never raises.
    """
    from api.services import accounts as accounts_service

    product_hint = _classify_account_type(fields_model.account_type or "")
    results: List[Optional[str]] = []
    for label in labels:
        suggestion: Optional[str] = None
        if product_hint is not None:
            suggestion = product_hint
        else:
            parsed = accounts_service.spec_from_label(label)
            if parsed is not None and parsed.kind != "other":
                suggestion = parsed.kind
            else:
                label_hint = _classify_account_type(label)
                if label_hint is not None:
                    suggestion = label_hint
        results.append(suggestion)
    return results


def _classify_account_type(text: str) -> Optional[str]:
    """Map free-text product/type words to an account kind, or None.

    Checks the product phrases first (``adv plus banking`` → checking),
    then the generic keyword scan (the accounts service's D11 keyword
    list, ordered most-specific first). Case-insensitive, fail-safe.
    """
    from api.services import accounts as accounts_service

    lowered = " ".join((text or "").lower().split())
    if not lowered:
        return None
    for phrase, kind in _ACCOUNT_PRODUCT_KINDS:
        if phrase in lowered:
            return kind
    for keyword, kind in accounts_service._ACCOUNT_KIND_KEYWORDS:
        if keyword in lowered:
            return kind
    return None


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


def duplicate_check(
    db: Session,
    *,
    filename: str,
    content_type: str,
    raw: bytes,
    provided_text: Optional[str],
    kind: Optional[str],
) -> DocumentDuplicateInfo:
    """§12.7zxc: the fingerprint-only duplicate check (NO LLM extraction).

    Prepares the document text (PDF parse / OCR / pasted text — the same
    chain the preview runs), computes the sha256 fingerprint and matches it
    against the committed audit rows. Returns the sniffed kind, the page
    count and the duplicate answer so the UI can ask "extract anyway?"
    BEFORE the expensive extraction fires; a "keep" answer re-runs the
    normal :func:`preview_document` (extraction included).
    """
    page_texts, _source, _ocr_confidences = prepare_document_text(
        filename=filename, content_type=content_type, raw=raw, provided_text=provided_text
    )
    joined = "\n\n".join(page_texts)
    resolved_kind = kind if kind is not None else sniff_pdf(joined)
    fingerprint = (
        hashlib.sha256(raw).hexdigest()
        if raw
        else hashlib.sha256(joined.encode("utf-8")).hexdigest()
    )
    existing = db.scalars(
        select(DocumentImport).where(DocumentImport.source_sha256 == fingerprint)
    ).first()
    return DocumentDuplicateInfo(
        kind=resolved_kind if resolved_kind in DOCUMENT_KINDS else "",
        fingerprint=fingerprint,
        page_count=len(page_texts),
        duplicate=existing is not None,
        duplicate_of=existing.filename if existing is not None else None,
    )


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


def _commit_mortgage(
    db: Session, fields: LoanFields, fingerprint: str
) -> int:
    """Upsert one MortgageStatement row keyed by its source fingerprint.

    §slice A: the statements table used to be insert-only — committing the
    same file twice doubled the row (while the W-2/1099 commits upserted by
    key). Now: a statement whose ``source_sha256`` matches the fingerprint
    is UPDATED in place (the same non-None-overwrites setattr pattern
    ``_upsert_w2_tax_document`` uses; ``lender``/``loan_number`` always
    overwrite — they are the row's identity, non-empty by contract) and its
    ``MortgageStatementPayment`` children are REPLACED (deleted, then the
    new history rows inserted); an unknown fingerprint inserts a fresh row
    plus its children.
    """
    statement_date: Optional[date] = None
    if fields.statement_date:
        try:
            statement_date = date.fromisoformat(fields.statement_date)
        except ValueError:
            statement_date = None

    existing = db.scalars(
        select(MortgageStatement).where(
            MortgageStatement.source_sha256 == fingerprint
        )
    ).first()

    if existing is None:
        row = MortgageStatement(
            lender=fields.lender.strip(),
            loan_number=fields.loan_number.strip(),
            # §12.7zpq (slice B): the loan family rides the row — the
            # coercion normalized it (an unknown word degraded to the
            # "mortgage" default, so it is never empty here).
            loan_type=fields.loan_type,
            statement_date=statement_date,
            due_day=fields.due_day,
            total_payment=fields.total_payment,
            principal=fields.principal,
            interest=fields.interest,
            escrow=fields.escrow,
            remaining_balance=fields.remaining_balance,
            interest_rate_percent=fields.interest_rate_percent,
            maturity_date=_parse_date(fields.maturity_date),
            source_sha256=fingerprint,
        )
        db.add(row)
        db.flush()
    else:
        # Non-None values overwrite the existing row's fields; the row's
        # identity fields (lender/loan_number) always overwrite.
        for name in (
            "statement_date",
            "due_day",
            "total_payment",
            "principal",
            "interest",
            "escrow",
            "remaining_balance",
            "interest_rate_percent",
            "maturity_date",
        ):
            value = statement_date if name == "statement_date" else (
                _parse_date(fields.maturity_date) if name == "maturity_date"
                else getattr(fields, name)
            )
            if value is not None:
                setattr(existing, name, value)
        existing.lender = fields.lender.strip()
        existing.loan_number = fields.loan_number.strip()
        # §12.7zpq (slice B): the family always overwrites — the
        # re-commit's extraction is the latest reading.
        existing.loan_type = fields.loan_type
        existing.source_sha256 = fingerprint
        row = existing
        # REPLACE the history + activity children: the parent upsert owns
        # them (they never upsert on their own).
        db.execute(
            delete(MortgageStatementPayment).where(
                MortgageStatementPayment.statement_id == row.id
            )
        )
        db.execute(
            delete(MortgageStatementActivity).where(
                MortgageStatementActivity.statement_id == row.id
            )
        )
        db.flush()

    for history_row in fields.payment_history:
        payment_date: Optional[date] = None
        if history_row.payment_date:
            try:
                payment_date = date.fromisoformat(history_row.payment_date)
            except ValueError:
                payment_date = None
        db.add(
            MortgageStatementPayment(
                statement_id=row.id,
                payment_date=payment_date,
                principal=history_row.principal,
                interest=history_row.interest,
                escrow=history_row.escrow,
                total=history_row.total,
                ytd_interest=history_row.ytd_interest,
                ytd_principal=history_row.ytd_principal,
                ytd_escrow=history_row.ytd_escrow,
                ytd_total=history_row.ytd_total,
            )
        )
    # §12.7zxn: the Transaction Activity lines ride the same replace-on-
    # upsert contract as the history children.
    for activity_row in fields.activity_rows:
        activity_date: Optional[date] = None
        if activity_row.date:
            try:
                activity_date = date.fromisoformat(activity_row.date)
            except ValueError:
                activity_date = None
        db.add(
            MortgageStatementActivity(
                statement_id=row.id,
                activity_date=activity_date,
                description=activity_row.description,
                charges=activity_row.charges,
                payments=activity_row.payments,
            )
        )
    db.flush()
    return row.id


def _parse_date(value: Optional[str]) -> Optional[date]:
    """Parse an ISO date string, degrading a bad value to ``None``."""
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _csv_quote(value: str) -> str:
    """Quote one CSV cell when it contains a comma, quote or newline."""
    if any(char in value for char in (",", '"', "\n")):
        return '"' + value.replace('"', '""') + '"'
    return value


def _bank_bridge_csv(rows: List[BankRow]) -> str:
    """Serialize bank-statement rows into the CSV the imports bridge parses.

    Shared by the preview path (:func:`_fields_payload`, which surfaces the
    bridge's per-row duplicate/error flags) and the commit path
    (:func:`_commit_bank`), so both always run the exact same rows through
    :func:`process_csv_service.preview_import`. The caller passes one effective-
    account group's rows (already capped at ``MAX_BANK_ROWS`` by
    :func:`_bank_account_groups`).

    The optional ``Category`` column (the user's per-row category choice in
    the review UI) rides the same bridge: a non-empty category arrives at
    the imports preview as a bank-provided category, which outranks the
    merchant rules and the sign fallback — so a per-row fix sticks. Empty
    keeps the old behavior (rules/fallback still suggest).
    """
    csv_lines = ["Date,Description,Amount,Category"]
    for row in rows:
        csv_lines.append(
            f"{_csv_quote(row.date)},{_csv_quote(row.description)},"
            f"{_csv_quote(row.amount)},{_csv_quote(row.category or '')}"
        )
    return "\n".join(csv_lines) + "\n"


def _resolve_group_account_ids(
    db: Session,
    fields: BankStatementFields,
    account_ids: Optional[List[int]],
    warnings: List[str],
) -> Dict[str, Optional[int]]:
    """Map each effective account label to its bound accounts row id (S1).

    ``account_ids`` (from the commit payload) aligns 1:1 with the account
    groups in first-appearance order. A missing/short list, a duplicate id
    or an unknown id degrades to ``None`` for that group (the rows stay
    unbound for the Banking-settings backfill) plus one warning — binding
    never fails a commit.
    """
    groups = [account for account, _group in _bank_account_groups(fields)]
    resolved: Dict[str, Optional[int]] = {}
    if account_ids is None:
        return {account: None for account in groups}
    seen: set[int] = set()
    for index, account in enumerate(groups):
        account_id: Optional[int] = None
        if index < len(account_ids):
            candidate = account_ids[index]
            if candidate in seen:
                warnings.append(
                    f"Account binding for '{account}' was skipped: account id "
                    f"{candidate} appears twice in account_ids."
                )
            elif db.get(Account, candidate) is None:
                warnings.append(
                    f"Account binding for '{account}' was skipped: account id "
                    f"{candidate} does not exist."
                )
            else:
                account_id = candidate
                seen.add(candidate)
        resolved[account] = account_id
    return resolved


def _account_spec_from_label(label: str) -> Optional[AccountSpec]:
    """Parse one statement account label into an :class:`AccountSpec` (D11).

    Thin wrapper over :func:`api.services.accounts.spec_from_label` — the
    parser itself lives in the accounts service (one home for the D11
    matching rules). ``None`` when the label carries no 4+ digit number.
    """
    from api.services import accounts as accounts_service

    return accounts_service.spec_from_label(label)


def _account_create_from_spec(spec: AccountSpec, notes: str) -> AccountCreate:
    """Build the create-account payload from a parsed :class:`AccountSpec`.

    The spec's institution/kind/number/label become the account's identity;
    ``display_name`` carries through so the user's chosen name shows on
    transfers; ``notes`` marks how the account came to exist.

    §12.7zm: the asset default is kind-aware — a credit card is a loan
    (money OWED, not cash on hand), so ``credit_card``/``mortgage`` specs
    create NON-asset accounts. Their stored balance reads as owed in the
    cash view instead of inflating recorded cash with a positive number.
    """
    return AccountCreate(
        institution=spec.institution,
        kind=spec.kind,  # type: ignore[arg-type]
        account_number=spec.account_number,
        label=spec.label,
        display_name=spec.display_name,
        is_asset=spec.kind not in ("credit_card", "mortgage"),
        notes=notes,
    )


def _create_from_spec(
    db: Session,
    spec: AccountSpec,
    warnings: List[str],
    accounts_service: Any,
) -> Optional[int]:
    """Create the account a commit spec names (the preview create-new flow).

    Returns the account's id, or ``None`` (the label falls back to the
    silent auto-create / stays unbound) when creation fails. An existing
    account whose normalized ``(institution, number)`` already matches the
    spec is reused — the create form's fingerprint, not a duplicate row.
    """
    number = accounts_service.normalize_account_number(spec.account_number)
    existing = accounts_service.find_account(db, spec.institution, number)
    if existing is not None:
        return int(existing.id)
    try:
        account = accounts_service.create_account(
            db,
            _account_create_from_spec(
                spec, "Created from the statement preview's create-new flow."
            ),
        )
    except ValueError as exc:
        warnings.append(f"Account creation for '{spec.label}' failed: {exc}")
        return None
    warnings.append(f"Created account '{spec.label}' from the preview's create-new flow.")
    return int(account.id)


def _auto_create_account(
    db: Session,
    label: str,
    warnings: List[str],
    accounts_service: Any,
) -> Optional[int]:
    """Silently create the account a statement label names (D11), fail-safe.

    Returns the new account's id, or ``None`` when the label carries no
    parsable spec (the rows stay unbound) or creation fails for any reason
    (one warning, never a failed commit). Existing-account resolution
    mirrors :func:`_match_account_labels` exactly: first by the label's
    4+ digit number, then by the whole label as the institution — so a
    label the preview already matched never duplicates.
    """
    spec = _account_spec_from_label(label)
    if spec is None:
        return None
    existing: Optional[Account] = None
    digits = accounts_service.normalize_account_number(spec.account_number)
    if len(digits) >= 4:
        for account in accounts_service.list_accounts(db):
            if (
                accounts_service.normalize_account_number(
                    account.account_number
                )
                == digits
            ):
                existing = account
                break
    if existing is None:
        # The account service normalizes BOTH sides, so the raw label and
        # the parsed number need no extra normalization here.
        existing = accounts_service.find_account(db, spec.institution, spec.account_number)
    if existing is None:
        existing = accounts_service.find_account(db, label, "")
    if existing is not None:
        return int(existing.id)
    try:
        account = accounts_service.create_account(
            db, _account_create_from_spec(spec, "Auto-created from an imported statement label.")
        )
    except ValueError as exc:
        warnings.append(
            f"Auto-create failed for '{label}': {exc} — its rows stay "
            f"unbound; create the account in Banking settings."
        )
        return None
    warnings.append(f"Auto-created account '{spec.label}' from the statement label.")
    return int(account.id)


class _BankCommitAccumulator:
    """Mutable counters for one ``_commit_bank`` run.

    ``commit_import`` runs with ``commit=False`` per account group, so the
    caller (``commit_document``) commits the imported transactions and the
    new ``DocumentImport`` audit row in one transaction — a failed audit
    insert rolls the whole thing back.
    """

    def __init__(self) -> None:
        self.imported = 0
        self.skipped_duplicates = 0
        self.batch_ids: List[int] = []
        self.fresh_legs: List[Transaction] = []


def _commit_bank_group(
    db: Session,
    account: str,
    account_id: Optional[int],
    commit_rows: List[ImportCommitRow],
    filename: str,
    target: _BankCommitAccumulator,
) -> None:
    """Feed one account group's rows through the imports commit bridge.

    Split out of :func:`_commit_bank` so the caller can tell whether this
    group actually inserted rows: a fully-duplicate group must NOT trigger
    the silent auto-create (its rows already exist under another commit).
    """
    result = process_csv_service.commit_import(
        db,
        ImportCommitRequest(
            account=account,
            account_id=account_id,
            filename=filename,
            rows=commit_rows,
            source=process_csv_service.STATEMENT_IMPORT_SOURCE,
        ),
        commit=False,
    )
    target.imported += result.imported
    target.skipped_duplicates += result.skipped_duplicates
    if result.batch_id is not None:
        target.batch_ids.append(result.batch_id)
    target.fresh_legs.extend(
        db.get(Transaction, transaction_id)
        for transaction_id in result.transaction_ids
    )


def _statement_balance(row: BankRow) -> Optional[Decimal]:
    """Parse one statement row's ``running_balance`` (slice A), or None.

    The statement's running-balance column is the only balance signal a
    bank statement carries; a blank or unparseable cell simply means this
    row contributes no balance (the caller keeps the last good one).
    """
    raw = (row.running_balance or "").strip()
    if not raw:
        return None
    try:
        return money(parse_decimal(raw, field="running_balance"), field="running_balance")
    except (ValueError, TypeError):
        return None


#: §12.7ze: the as-of date formats the ending-balance line can carry (BOA
#: prints "Ending balance on January 6, 2026 $2,532.23"; the LLM usually
#: normalizes to ISO, but the raw printed date is accepted too).
_ENDING_DATE_FORMATS = ("%Y-%m-%d", "%B %d, %Y", "%b %d, %Y")


def _ending_as_of_date(
    fields: BankStatementFields, group: List[Tuple[int, BankRow]]
) -> date:
    """The ending balance's as-of date: the field's date > last row date.

    The statement's ``ending_balance_date`` (when parseable) is the true
    as-of — BOA prints "Ending balance on January 6, 2026". When absent,
    the commit falls back to the last parseable row date (the existing
    behavior) so the balance still lands on a real date.
    """
    raw = (fields.ending_balance_date or "").strip()
    if raw:
        for fmt in _ENDING_DATE_FORMATS:
            try:
                return datetime.strptime(raw, fmt).date()
            except ValueError:
                continue
    return _statement_as_of_date(group)


def _parse_ending_balance(value: Optional[str]) -> Optional[Decimal]:
    """Parse the extracted ``ending_balance`` (§12.7ze), or None.

    Fail-safe per the AI contract: a blank/unparseable amount degrades to
    ``None`` (the commit keeps the running-balance path) rather than
    failing the whole extraction.
    """
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        return money(parse_decimal(raw, field="ending_balance"), field="ending_balance")
    except (ValueError, TypeError):
        return None


def _latest_statement_balance(group: List[Tuple[int, BankRow]]) -> Optional[Decimal]:
    """The last non-blank ``running_balance`` in an account's row group.

    Statement rows are chronological, so the LAST parsed running balance is
    the statement's ending balance for that account — the balance the commit
    stores on the bound account. Returns None when no row carries one.
    """
    latest: Optional[Decimal] = None
    for _index, row in group:
        parsed = _statement_balance(row)
        if parsed is not None:
            latest = parsed
    return latest


def _statement_as_of_date(group: List[Tuple[int, BankRow]]) -> date:
    """The balance's as-of date: the last parseable row date, else today."""
    for _index, row in reversed(group):
        raw = (row.date or "").strip()
        if not raw:
            continue
        try:
            return date.fromisoformat(raw)
        except ValueError:
            continue
    return date.today()


def _store_account_balance(
    db: Session,
    account_id: int,
    balance: Decimal,
    as_of: date,
) -> None:
    """Persist one statement-derived balance onto its bound account (A).

    Only moves the stored balance FORWARD: a re-commit of an older statement
    (or a newer one whose date is older) never overwrites a more recent
    balance. ``balance_as_of`` comes from the statement's last row date when
    the rows carry parseable dates, else today.
    """
    account = db.get(Account, account_id)
    if account is None:
        return
    if account.balance is not None and account.balance_as_of is not None:
        if account.balance_as_of > as_of:
            return
    account.balance = money(balance, field="balance")
    account.balance_as_of = as_of
    account.updated_at = datetime.now(UTC)


def _commit_bank(
    db: Session,
    fields: BankStatementFields,
    filename: str,
    warnings: List[str],
    account_ids: Optional[List[int]] = None,
    account_specs: Optional[List[Optional[AccountSpec]]] = None,
) -> Tuple[int, int, List[int], List[CommittedAccountLabel]]:
    """Feed extracted bank rows through the CSV imports preview/commit path.

    Rows are committed per effective account label: a combined multi-account
    statement (e.g. a Navy Federal PDF carrying checking + savings) lands as
    one import batch per account, so the ledger, the dedupe hash and the
    import history never mix two accounts. Single-account statements are one
    group, exactly as before.

    S1 binding: ``account_ids`` aligns 1:1 with the account groups (see
    :func:`_resolve_group_account_ids`); each group's rows carry its bound
    account id, and unresolvable bindings leave the rows unbound.

    ``account_specs`` (the preview's create-new flow) aligns 1:1 with the
    groups too: a group whose spec is not null gets an account created from
    the spec (reusing an existing one when the normalized
    ``(institution, number)`` already exists) and bound — the user's name
    and number choice wins over the silent auto-create for that label.

    Silent auto-create (user decision, 2026-12-21): a group whose label
    matches NO existing account AND carries no spec gets one created from
    the label (:func:`_account_spec_from_label`) and bound immediately —
    the rows are never left unbound when a deterministic spec exists. A
    fully-duplicate group (zero inserted rows) never auto-creates. The
    created/bound rows come back as :class:`CommittedAccountLabel` for the
    confirmation panel.

    Returns ``(imported, skipped_duplicates, batch_ids, bound_accounts)``;
    the batch ids are empty when no rows were inserted.
    """
    from api.services import accounts as accounts_service

    accumulator = _BankCommitAccumulator()
    group_account_ids = _resolve_group_account_ids(db, fields, account_ids, warnings)
    transfer_names = process_csv_service._transfer_categories(db)
    # §12.7ze: the statement's own ending-balance summary line (BOA carries
    # the balance ONLY here — its rows have no running-balance column).
    # Single-account statements: one balance for the whole statement.
    # Combined multi-account statements carry no per-account summary, so
    # the field is skipped there (the per-row running balances still apply).
    statement_ending = _parse_ending_balance(fields.ending_balance)
    if statement_ending is not None and len(_bank_account_groups(fields)) > 1:
        statement_ending = None
    bound_accounts: List[CommittedAccountLabel] = []
    for index, (account, group) in enumerate(_bank_account_groups(fields)):
        group_rows = [row for _index, row in group]
        preview = process_csv_service.preview_import(
            db,
            ImportPreviewRequest(
                csv_text=_bank_bridge_csv(group_rows), account=account
            ),
        )
        commit_rows: List[ImportCommitRow] = []
        # §12.7zo: the review-selected source ids ride the bridge commit.
        # The bridge CSV's line numbers are stable — the header is line 1
        # and group row ``i`` (0-based) lands on line ``i + 2`` — and
        # ``_read_csv`` only skips all-empty rows (which never appear in
        # ``preview.rows``), so keying by ``row.line`` keeps every preview
        # row aligned with its own group row even when one is skipped.
        group_row_by_line = {
            line_number: row for line_number, row in enumerate(group_rows, start=2)
        }
        for row in preview.rows:
            if row.errors:
                warnings.append(
                    f"Row {row.line} ({row.description or row.date}) was not "
                    f"imported: {'; '.join(row.errors)}"
                )
                continue
            source_row = group_row_by_line.get(row.line)
            commit_rows.append(
                ImportCommitRow(
                    line=row.line,
                    date=row.date,
                    description=row.description,
                    amount=row.amount,
                    category=row.category or "Other Expenses",
                    subcategory="",
                    notes="",
                    # The commit validates the id against the sources table;
                    # an unmatched line simply rides unassigned.
                    source_id=source_row.source_id if source_row is not None else None,
                    # §12.7zp: the row-level re-link (Edit Selected dialog)
                    # wins over the group's binding — the plan pre-computed
                    # the row's bucket from it, and the commit stamps the
                    # same value (validated against the accounts table).
                    account_id=(
                        source_row.account_id
                        if source_row is not None
                        else None
                    ),
                    # §12.7zr: the row-level leg override (Edit Selected
                    # dialog) wins the stamped direction — the pairing math
                    # still runs; only this row's direction is the user's.
                    leg=source_row.leg if source_row is not None else None,
                )
            )
        if not commit_rows:
            continue
        account_id = group_account_ids.get(account)
        spec = (
            account_specs[index]
            if account_specs is not None and index < len(account_specs)
            else None
        )
        if spec is not None:
            account_id = _create_from_spec(db, spec, warnings, accounts_service)
        if account_id is None:
            account_id = _auto_create_account(
                db, account, warnings, accounts_service
            )
        _commit_bank_group(
            db, account, account_id, commit_rows, filename, accumulator
        )
        # Slice A (§12.7l): store the statement's ending balance on the
        # bound account. The last row's running balance IS the statement's
        # ending balance; a fully-duplicate group (zero committed rows)
        # still carries the balance signal, so the store runs regardless.
        # §12.7ze: the extracted ``ending_balance`` summary field WINS over
        # the rows' running balances — BOA prints the balance only in the
        # summary, so its rows never carry one; the field's own date (when
        # parseable) is the as-of, else the last row's date.
        if account_id is not None:
            if statement_ending is not None:
                balance = statement_ending
                as_of = _ending_as_of_date(fields, group)
            else:
                balance = _latest_statement_balance(group)
                as_of = _statement_as_of_date(group)
            if balance is not None:
                _store_account_balance(db, account_id, balance, as_of)
        if account_id is not None:
            account_row = db.get(Account, account_id)
            if account_row is not None:
                bound_accounts.append(
                    CommittedAccountLabel(
                        label=account,
                        account=AccountResponse.model_validate(account_row),
                    )
                )
    # S2 cross-group pairing: a combined statement's transfer legs (e.g.
    # NFCU "Transfer From Shares" + "Transfer To Checking") land in
    # separate per-account commits, so pair the flushed legs here — the
    # caller's commit persists the Transfer rows with everything else.
    # §12.7zxh: the cross-account REPAIR — the per-group commits paired
    # greedily WITHIN each account; this pass makes the combined
    # statement's money move (savings outflow ↔ checking inflow) win the
    # key and leaves the displaced same-account leg unpaired for the
    # reconciliation section's auto-match.
    transfer_legs = [
        leg
        for leg in accumulator.fresh_legs
        if leg is not None and leg.category in transfer_names
    ]
    if transfer_legs:
        process_csv_service.pair_legs(db, transfer_legs, cross_account=True)
    return (
        accumulator.imported,
        accumulator.skipped_duplicates,
        accumulator.batch_ids,
        bound_accounts,
    )


def commit_document(
    db: Session, payload: DocumentCommitRequest
) -> DocumentCommitResult:
    """Re-validate and persist one confirmed document upload.

    When ``payload.fields`` is provided (the §11.5a edited-fields path) the
    LLM extraction is skipped: the client's full fields object is validated
    against the kind's model and put through the same coerce/warnings chain
    the preview uses. Everything else — text preparation, fingerprint,
    duplicate check, OCR/remote-LLM warnings, the bank rows_status bridge and
    the 1099-DIV ledger cross-check — runs identically on both paths.
    """
    raw = decode_raw_base64(payload.raw_base64)
    page_texts, source, ocr_confidences = prepare_document_text(
        filename=payload.filename,
        content_type=payload.content_type,
        raw=raw,
        provided_text=payload.text,
    )
    joined = "\n\n".join(page_texts)
    if len(joined) > MAX_TEXT_CHARS:
        raise DocumentPreviewError(
            f"Document text exceeds the {MAX_TEXT_CHARS} character limit"
        )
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
        low_flagged = 0
        for index, value in enumerate(ocr_confidences):
            if value is None or low_flagged >= _OCR_LOW_CONFIDENCE_WARNING_CAP:
                continue
            if value < _OCR_LOW_CONFIDENCE_THRESHOLD:
                low_flagged += 1
                warnings.append(
                    f"Low OCR confidence (page {index + 1}: "
                    f"{value:.1f}%) — verify the extracted text."
                )
    if not llm_host_is_local():
        warnings.append(
            "LLM_HOST is not local — document text was sent to a remote "
            "endpoint."
        )
    existing = db.scalars(
        select(DocumentImport).where(DocumentImport.source_sha256 == fingerprint)
    ).first()
    if existing is not None:
        warnings.append(
            f"This document matches previously imported file "
            f"'{existing.filename}'."
        )

    if payload.fields is not None:
        fields_model, field_warnings = _validate_edited_fields(
            payload.kind, payload.fields
        )
    else:
        fields_model, field_warnings = _extract_fields(payload.kind, joined)
        # The re-extract path upgrades a digitless bank account to the
        # statement's account-number line, exactly like the preview does —
        # an edited-fields commit keeps the client's account verbatim.
        if payload.kind == "bank_statement" and isinstance(
            fields_model, BankStatementFields
        ):
            if not fields_model.account.strip():
                fields_model = fields_model.model_copy(
                    update={
                        "account": suggest_account_label(
                            payload.filename, joined
                        ),
                    }
                )
            else:
                upgraded = _prefer_numbered_label(
                    fields_model.account, payload.filename, joined
                )
                if upgraded != fields_model.account:
                    fields_model = fields_model.model_copy(
                        update={"account": upgraded}
                    )
    warnings.extend(field_warnings)

    kind = payload.kind
    document_id: Optional[int] = None
    imported = 0
    skipped_duplicates = 0
    batch_ids: List[int] = []
    bound_accounts: List[CommittedAccountLabel] = []
    schedule_suggestion: Optional[MortgageSuggestionResponse] = None

    if kind == "w2":
        assert isinstance(fields_model, W2Fields)
        document_id = _upsert_w2_tax_document(db, fields_model, fingerprint)
    elif kind == "tax_1099":
        assert isinstance(fields_model, Tax1099Fields)
        document_id = _upsert_tax_document(db, fields_model, fingerprint)
        warnings.extend(_tax1099_commit_warnings(db, fields_model))
    elif kind == "mortgage":
        assert isinstance(fields_model, LoanFields)
        statement_id = _commit_mortgage(db, fields_model, fingerprint)
        document_id = statement_id
        # The schedule-seed offer (§12.7f follow-up): the commit response
        # carries the suggestion so the confirmation panel can offer
        # "seed the monthly schedule" in one step — no second navigation.
        statement = db.get(MortgageStatement, statement_id)
        if statement is not None:
            suggestion = mortgage_schedule_suggestion(db, statement)
            if suggestion is not None:
                schedule_suggestion = MortgageSuggestionResponse(
                    kind=suggestion["kind"],  # type: ignore[arg-type]
                    description=str(suggestion["description"]),
                    category=str(suggestion["category"]),
                    amount=suggestion["amount"],  # type: ignore[arg-type]
                    start_date=suggestion["start_date"],  # type: ignore[arg-type]
                    duration_months=int(suggestion["duration_months"]),  # type: ignore[arg-type]
                    cadence=str(suggestion["cadence"]),
                    notes=str(suggestion["notes"]),
                )
    else:
        assert isinstance(fields_model, BankStatementFields)
        if fields_model.rows:
            (
                imported,
                skipped_duplicates,
                batch_ids,
                bound_accounts,
            ) = _commit_bank(
                db,
                fields_model,
                payload.filename,
                warnings,
                payload.account_ids,
                payload.account_specs,
            )
        else:
            warnings.append("No transaction rows were found in the statement.")

    audit = DocumentImport(
        filename=payload.filename,
        source_sha256=fingerprint,
        kind=kind,
        status="committed",
        warnings="\n".join(warnings),
    )
    db.add(audit)
    db.flush()
    # §12.7zh: stamp every batch this commit created with the audit row's
    # id — the join key the consolidated history table renders on.
    for batch_id in batch_ids:
        batch = db.get(ImportBatch, batch_id)
        if batch is not None:
            batch.document_import_id = audit.id
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    return DocumentCommitResult(
        status="committed",
        document_id=document_id,
        audit_id=audit.id,
        imported=imported,
        skipped_duplicates=skipped_duplicates,
        batch_id=batch_ids[0] if batch_ids else None,
        batch_ids=batch_ids,
        bound_accounts=bound_accounts,
        schedule_suggestion=schedule_suggestion,
        warnings=warnings,
    )


def process_bank(
    db: Session, payload: DocumentCommitRequest
) -> ImportProcessResponse:
    """§12.7zp: the bank statement's processing dry run — no DB writes.

    The statement analogue of :func:`api.services.process_csv.process_import`:
    the review UI sends a bank statement to processing and gets back every
    row's FINAL shape (resolved category, bucket, account, transfer legs)
    before committing. The derivation chain mirrors ``_commit_bank`` so the
    processed grid shows exactly what the commit will do:

    - the edited ``fields`` validate through the SAME
      :func:`_validate_edited_fields` chain (missing/bad keys →
      ``EditedFieldsError``, a 422 at the router);
    - rows group by effective account label (``_bank_account_groups``);
      per-row ``category`` choices ride the bridge CSV exactly like the
      commit path, so a review-selected category outranks the rules;
    - each group's rows go through the imports bridge (``_bank_bridge_csv``
      → ``process_import``) with the group's effective account as the
      request-level bind — the SAME bridge ``_commit_bank`` runs, so the
      per-row category choices resolve exactly as the commit resolves them;
    - the plan rows merge back at their original statement row indexes, so
      the processed grid keeps the statement's own row order;
    - §12.7zv: the LAST group's plan call carries the enrichment gate
      (``enrich``) so the response carries the statement's validated
      suggestions + fail-safe error; earlier groups plan only.
    """
    if payload.fields is None:
        raise EditedFieldsError(
            "Invalid edited fields: the process payload carries no fields."
        )
    fields_model, field_warnings = _validate_edited_fields(
        payload.kind, payload.fields
    )
    assert isinstance(fields_model, BankStatementFields)
    warnings: List[str] = list(field_warnings)

    # S1 binding (same as the commit): the statement's account labels map
    # to bound accounts row-by-row — the request-level bind for every
    # group. The row-level re-link (``BankRow.account_id``) wins over the
    # group bind per row.
    group_account_ids = _resolve_group_account_ids(
        db, fields_model, payload.account_ids, warnings
    )
    transfer_names = process_csv_service._transfer_categories(db)

    planned_rows: List[ProcessedRow] = []
    importable = 0
    duplicates = 0
    # Cross-group transfer pairing: a combined statement splits its legs
    # into separate per-account plans, so the commit pairs them AFTER the
    # per-group commits (``pair_legs``). Mirror that here — collect every
    # group's planned transfer legs (with their statement row keys AND
    # the group's account identity) and re-pair the same
    # ``(date, abs(amount))`` keys across groups.
    legs: List[Tuple[ProcessedRow, Decimal, int, object]] = []
    groups = _bank_account_groups(fields_model)
    # §12.7zv: the enrichment half rides the LAST group's plan call — the
    # merged suggestions stay the single source (the inner calls with
    # ``enrich=False`` return empty fields and merge nothing).
    suggestions: List[AiCategorySuggestion] = []
    suggest_error = ""
    for index, (account, group) in enumerate(groups):
        group_rows = [row for _index, row in group]
        # The same bridge CSV + account the commit's bridge runs. The
        # bridge's line numbers are per-GROUP (its CSV header is line 1),
        # so they collide across groups; each planned row is keyed by the
        # statement-level row index instead (``group``'s index, 0-based,
        # over ``fields.rows``).
        bridge = process_csv_service.preview_import(
            db,
            ImportPreviewRequest(
                csv_text=_bank_bridge_csv(group_rows), account=account
            ),
        )
        # §12.7zo: the review-selected source ids ride the plan exactly
        # like the commit's bridge — keyed by the group CSV's line number
        # (the header is line 1, group row ``i`` lands on line ``i + 2``)
        # so every preview row finds its own group row's source.
        group_row_by_line = {
            line_number: row for line_number, row in enumerate(group_rows, start=2)
        }
        # Rows the bridge rejected (an unparseable date/amount) still ride
        # the plan as error-only rows: the commit would skip them, and the
        # processed grid must show them with their error. They bypass the
        # plan call (their cells fail ``ProcessedInputRow``'s own date/
        # amount validation), so build their planned rows directly.
        clean_rows = [
            ProcessedInputRow(
                line=preview_row.line,
                date=preview_row.date,
                description=preview_row.description,
                amount=preview_row.amount,
                # The review-selected category wins; the bridge's own
                # suggestion applies when the row carries none.
                category=preview_row.category or "Other Expenses",
                category_source=preview_row.category_source,
                source_id=(
                    group_row_by_line[preview_row.line].source_id
                    if preview_row.line in group_row_by_line
                    else None
                ),
                # §12.7zp: the Edit-Selected dialog's re-link rides the plan
                # (and the commit) — the row's bucket derives from it.
                account_id=(
                    group_row_by_line[preview_row.line].account_id
                    if preview_row.line in group_row_by_line
                    else None
                ),
                # §12.7zr: the row-level leg override rides the plan.
                leg=(
                    group_row_by_line[preview_row.line].leg
                    if preview_row.line in group_row_by_line
                    else None
                ),
            )
            for preview_row in bridge.rows
            if not preview_row.errors
        ]
        response = process_csv_service.process_import(
            db,
            ImportProcessRequest(
                account=account,
                # The S1 group bind (the commit's request-level bind for
                # this group); the row-level re-link wins over it.
                account_id=group_account_ids.get(account),
                rows=clean_rows,
                # §12.7zv: exactly ONE group's plan call carries the
                # enrichment gate — the last group. Each earlier group's
                # call plans only (the inner call merges nothing), so the
                # merged suggestions below stay the single source and the
                # gate runs once for the whole statement.
                enrich=(payload.enrich and index == len(groups) - 1),
            ),
        )
        if response.suggestions or response.suggest_error:
            suggestions = response.suggestions
            suggest_error = response.suggest_error
        planned_by_line: Dict[int, ProcessedRow] = {
            planned.line: planned for planned in response.rows
        }
        for preview_row in bridge.rows:
            statement_index = _group_row_index(group, preview_row.line)
            statement_line = statement_index + 2
            if preview_row.errors:
                # The row the commit would skip — the plan carries its
                # bridge error so the review grid shows it.
                planned_rows.append(
                    ProcessedRow(
                        line=statement_line,
                        date=preview_row.date,
                        description=preview_row.description,
                        amount=preview_row.amount,
                        category=preview_row.category,
                        category_source=preview_row.category_source,
                        bucket=None,
                        account_id=None,
                        account=None,
                        source_id=(
                            group_row_by_line[preview_row.line].source_id
                            if preview_row.line in group_row_by_line
                            else None
                        ),
                        leg=None,
                        leg_partner_line=None,
                        duplicate=False,
                        errors=list(preview_row.errors),
                    )
                )
                continue
            planned = planned_by_line[preview_row.line]
            # Re-stamp the plan row's line to the statement-level index —
            # the bridge's per-group lines collide across groups, and the
            # processed grid keys rows by this line. The line is
            # 1-based over the STATEMENT's rows (row 0 → line 2, matching
            # the preview convention: line 1 = the header).
            planned.line = statement_line
            planned_rows.append(planned)
            if not planned.errors and not planned.duplicate:
                importable += 1
            if planned.duplicate:
                duplicates += 1
            # EVERY transfer-category leg rides the cross-group pairing —
            # a single-account statement's legs are already paired within
            # the group's plan ("outflow"/"inflow"), and a combined
            # statement's legs split across the per-group plans stay
            # unpaired until this cross-group pass pairs them. The
            # account identity (§12.7zxh) is the row's resolved account
            # when bound, else the group's own label — the cross-account
            # preference needs SOMETHING that tells the two groups' legs
            # apart while the dry run is still unbound. A DUPLICATE leg
            # stays out (the commit skips the row — its counterpart
            # already carries the pair — so its leg never rides the
            # pairing).
            if planned.category in transfer_names and not planned.duplicate:
                legs.append(
                    (
                        planned,
                        parse_decimal(planned.amount, field="amount"),
                        statement_index,
                        planned.account_id if planned.account_id is not None else account,
                    )
                )
    # §12.7zxh: the cross-account REPAIR — mirrors the commit's
    # ``pair_legs(cross_account=True)``. The per-group plans paired
    # greedily WITHIN each account; this statement-level pass re-pairs
    # every multi-member ``(date, abs(amount))`` key so the combined
    # statement's money move (savings outflow ↔ checking inflow) wins
    # the key and the displaced same-account leg stays unpaired (the
    # neutral "transfer" stamp, its true counterpart landing on another
    # statement for the reconciliation section's auto-match).
    grouped: Dict[
        Tuple[date, Decimal], List[Tuple[ProcessedRow, Decimal, int, object]]
    ] = {}
    for planned, amount, statement_index, identity in legs:
        grouped.setdefault((planned.date, abs(amount)), []).append(
            # The partner line is the STATEMENT-level line (row 0 → line
            # 2), matching the plan rows' own re-stamped lines.
            (planned, amount, statement_index + 2, identity)
        )
    transfers_created = 0
    for (_day, _amount), members in grouped.items():
        if len(members) < 2:
            continue
        plans = derive.cross_account_pair_plan(
            [
                (
                    member[1],
                    member[3],
                    member[0].leg
                    if member[0].leg in (derive.LEG_OUTFLOW, derive.LEG_INFLOW)
                    else None,
                )
                for member in members
            ]
        )
        # Every member of a multi-member key re-derives its leg from THIS
        # pass — the group plan's stamps lose. Reset first (the displaced
        # legs keep the neutral stamp below); a USER-SEEDED leg keeps its
        # own value (``leg_seeded`` — ``stamp_pairs`` protects it). The
        # shared ``stamp_pairs`` then stamps the pairs (the unseeded
        # partner receives the pair's complement).
        for member in members:
            member[0].leg_partner_line = None
            if not member[0].leg_seeded:
                member[0].leg = derive.LEG_TRANSFER
        row_list = [member[0] for member in members]
        pair_plans = [
            derive.PairPlan(outflow_index=out_index, inflow_index=in_index)
            for out_index, in_index in plans
        ]
        partner_by_index = derive.stamp_pairs(row_list, pair_plans, transfer_names)
        for index, member in enumerate(members):
            partner = partner_by_index.get(index)
            if partner is not None:
                member[0].leg_partner_line = members[partner][2]
        transfers_created += len(pair_plans)
    return ImportProcessResponse(
        rows=planned_rows,
        importable=importable,
        duplicates=duplicates,
        transfers_created=transfers_created,
        warnings=warnings,
        suggestions=suggestions,
        suggest_error=suggest_error,
    )


def _group_row_index(group: List[Tuple[int, BankRow]], bridge_line: int) -> int:
    """The statement-level row index of one bridged group row.

    The bridge CSV's line numbers are per-group (the header is line 1), so
    the group CSV's line ``n`` maps to the group member at
    ``group[n - 2]`` — the member's own index over ``fields.rows``. A line
    outside the group's range degrades to the row's own position (the
    fail-safe keeps the merge deterministic).
    """
    offset = bridge_line - 2
    if 0 <= offset < len(group):
        return int(group[offset][0])
    return int(group[0][0]) if group else 0


def list_documents(db: Session) -> List[DocumentImport]:
    """Audit/history rows, newest first."""
    stmt = select(DocumentImport).order_by(
        DocumentImport.created_at.desc(), DocumentImport.id.desc()
    )
    return list(db.scalars(stmt).all())


def list_tax_documents(db: Session) -> List[TaxDocument]:
    """W-2 and 1099 tax records, newest tax year first (Tax Center feed)."""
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
        "duration_months": _payoff_duration_months(statement, start),
        "cadence": "monthly",
        "notes": f"Auto-filled from the {source} mortgage statement.",
    }


def _payoff_duration_months(
    statement: MortgageStatement, start: date
) -> int:
    """The remaining amortization horizon in months (0 = open-ended).

    Runs the deterministic payoff plan (balance → interest/principal
    amortization at the statement's rate) and returns the number of months
    until the balance hits zero. Returns ``0`` when the statement lacks a
    balance, rate or payment (the planner's own preconditions), so the
    suggestion degrades to open-ended instead of failing.
    """
    if (
        statement.remaining_balance is None
        or statement.total_payment is None
        or statement.interest_rate_percent is None
        or parse_decimal(statement.remaining_balance) <= Decimal("0")
        or parse_decimal(statement.total_payment) <= Decimal("0")
    ):
        return 0
    try:
        plan = mortgage_payoff_plan(statement, months=MORTGAGE_PLANNER_MAX_MONTHS)
    except ValueError:
        return 0
    points = plan.get("points") or []
    if not points:
        return 0
    # The payoff month is the last scheduled month; the horizon is the
    # month delta from the schedule's first month.
    first_month = points[0]["month"]
    last_month = points[-1]["month"]
    return _month_delta(first_month, last_month) + 1


def _month_delta(first: str, last: str) -> int:
    """Whole months between two ``YYYY-MM`` strings (last − first)."""
    first_year, first_month = (int(part) for part in first.split("-"))
    last_year, last_month = (int(part) for part in last.split("-"))
    return (last_year - first_year) * 12 + (last_month - first_month)


#: §11.9: planner horizon bounds (months).
MORTGAGE_PLANNER_MAX_MONTHS = 600
MORTGAGE_PLANNER_DEFAULT_MONTHS = 360
#: Monthly-rate quantization (12 decimal places, like the effective-rate
#: conversion in sections.py) — the rate is not money, everything else is.
_MONTHLY_RATE_SCALE = Decimal("0.000000000001")


def mortgage_payoff_plan(
    statement: MortgageStatement,
    *,
    extra_principal: Decimal = Decimal("0.00"),
    months: int = MORTGAGE_PLANNER_DEFAULT_MONTHS,
) -> Dict[str, Any]:
    """
    Deterministic month-by-month amortization of one committed statement.

    Every step: ``interest = balance × monthly_rate`` (monthly rate =
    ``interest_rate_percent / 100 / 12``, quantized to 12 decimal places);
    ``principal = payment + extra − interest`` floored at zero (an
    interest-only month when the payment does not cover the interest);
    ``balance −= principal``. The final month's principal is clamped to the
    remaining balance so the payoff never overshoots by a cent. All money
    math is Decimal with ROUND_HALF_UP to cents.

    Raises ``ValueError`` when the statement lacks a positive
    ``remaining_balance``/``total_payment`` or a non-negative
    ``interest_rate_percent`` (the planner needs all three), or when
    ``months`` is outside 1..600 or ``extra_principal`` is negative.

    The anchor month is the statement's ``statement_date`` month, else the
    current month (the same convention as ``mortgage_schedule_suggestion``);
    ``payoff_month`` is the anchor month + the payoff step index.
    """
    if months < 1 or months > MORTGAGE_PLANNER_MAX_MONTHS:
        raise ValueError(
            f"Planner months must be between 1 and {MORTGAGE_PLANNER_MAX_MONTHS}"
        )
    extra = money(extra_principal, field="extra_principal")
    if extra < Decimal("0"):
        raise ValueError("Extra principal must not be negative")
    if (
        statement.remaining_balance is None
        or parse_decimal(statement.remaining_balance, field="remaining_balance") <= Decimal("0")
    ):
        raise ValueError("The statement has no remaining balance to plan from.")
    if (
        statement.total_payment is None
        or parse_decimal(statement.total_payment, field="total_payment") <= Decimal("0")
    ):
        raise ValueError("The statement has no total payment to plan from.")
    if statement.interest_rate_percent is None:
        raise ValueError("The statement has no interest rate to plan from.")
    annual_rate = parse_decimal(
        statement.interest_rate_percent, field="interest_rate_percent"
    )
    if annual_rate < Decimal("0"):
        raise ValueError("The interest rate must not be negative.")

    balance = money(statement.remaining_balance, field="remaining_balance")
    payment = money(statement.total_payment, field="total_payment")
    monthly_rate = (annual_rate / Decimal("100") / Decimal("12")).quantize(
        _MONTHLY_RATE_SCALE, rounding=ROUND_HALF_UP
    )

    anchor = (
        statement.statement_date
        if statement.statement_date is not None
        else date.today()
    )

    points: List[Dict[str, Any]] = []
    total_interest = Decimal("0.00")
    total_principal = Decimal("0.00")
    paid_off = False
    payoff_month: Optional[str] = None
    interest_only_warned = False

    for step in range(months):
        month_index = anchor.year * 12 + (anchor.month - 1) + step + 1
        point_year, point_month0 = divmod(month_index - 1, 12)
        month_label = f"{point_year:04d}-{point_month0 + 1:02d}"

        interest = money(balance * monthly_rate, field="interest")
        if balance <= Decimal("0"):
            interest = Decimal("0.00")
        available = payment + extra
        principal = available - interest
        if principal < Decimal("0"):
            # Interest-only month: nothing goes to the balance.
            principal = Decimal("0.00")
            if not interest_only_warned:
                interest_only_warned = True
        if principal > balance:
            # The final month clamps to the remaining balance.
            principal = balance
        balance = money(balance - principal, field="balance")
        total_interest += interest
        total_principal += principal
        point_paid_off = balance <= Decimal("0")
        points.append(
            {
                "month": month_label,
                "interest": interest,
                "principal": principal,
                "extra": extra,
                "balance": balance,
                "paid_off": point_paid_off,
            }
        )
        if point_paid_off:
            paid_off = True
            payoff_month = month_label
            break

    warnings: List[str] = []
    if interest_only_warned:
        warnings.append(
            "Payment does not cover interest — no principal is paid until "
            "the balance falls below the interest cost."
        )
    if not paid_off:
        warnings.append(
            f"Not paid off within the {months}-month horizon — raise the "
            "payment, the extra principal, or the horizon."
        )

    return {
        "statement": statement,
        "monthly_rate_percent": monthly_rate,
        "scheduled_payment": payment,
        "extra_principal": extra,
        "months": months,
        "paid_off": paid_off,
        "payoff_month": payoff_month,
        "total_interest": money(total_interest, field="total_interest"),
        "total_principal": money(total_principal, field="total_principal"),
        "points": points,
        "warnings": warnings,
    }


def delete_document(db: Session, document_id: int) -> bool:
    """Delete one audit row (tax/mortgage rows are kept)."""
    row = db.get(DocumentImport, document_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def delete_mortgage_statement(db: Session, statement_id: int) -> bool:
    """Delete one mortgage statement row; ``False`` when missing.

    §12.7zg: the statements table was insert-only until now — the audit-row
    DELETE kept it alive (``delete_document`` only drops the
    ``document_imports`` row), so a stale statement could never leave the
    Payments views. This deletes the row itself; the user's recurring
    schedules and ledger rows survive (the schedule was seeded from the
    statement and lives on its own).
    """
    row = db.get(MortgageStatement, statement_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
