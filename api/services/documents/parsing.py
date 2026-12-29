"""File sniffing, text extraction and OCR (deterministic; degrades fail-safe).

§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the PDF/
text triage chain (``sniff_pdf``, ``extract_pdf_text``,
``ocr_pdf_pages``, ``prepare_document_text``), the account-label
suggestion + ``suggest_account_label``, the boilerplate stripper
and the local-LLM-host probe.
"""

from __future__ import annotations


import csv
import io
import logging
import os
import re
import subprocess
import tempfile
from decimal import Decimal, InvalidOperation
from typing import List, Optional, Tuple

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
        # §12.7zzz12: resolve the two PDF hooks through the process_doc
        # facade — the tests monkeypatch ``process_doc_service.<hook>``,
        # and pre-split THIS module was the facade (name resolution went
        # through the patched module). Falls back to this module's own
        # globals when the facade is not loaded.
        import sys

        _facade = sys.modules.get("api.services.process_doc")
        _extract_hook = (
            getattr(_facade, "extract_pdf_text", None) or extract_pdf_text
        )
        _ocr_hook = getattr(_facade, "ocr_pdf_pages", None) or ocr_pdf_pages
        page_texts = _extract_hook(raw)
        if len(page_texts) > MAX_PDF_PAGES:
            raise ValueError(f"PDF exceeds the {MAX_PDF_PAGES}-page limit")
        if not any(page.strip() for page in page_texts):
            # Scanned/image-only PDF: try OCR (fail-safe degrades to []).
            ocr_texts, ocr_confidences = _ocr_hook(raw)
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
