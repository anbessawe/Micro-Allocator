"""API integration tests for document extraction (W-2 / mortgage / bank).

Covers ``POST /api/documents/preview``, ``POST /api/documents/commit``,
``GET /api/documents`` and ``DELETE /api/documents/{id}``: auth gating, the
LLM extraction fail-safe (monkeypatched), deterministic decimal coercion,
W-2 upsert, mortgage warnings, bank-row dedupe through the imports path and
audit-row lifecycle. Runs against an in-memory SQLite database.
"""

from __future__ import annotations

import os
import subprocess
from datetime import date
from decimal import Decimal
from typing import Optional
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ops.security import hash_password

PASSWORD = "correct horse battery staple"
os.environ["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"
os.environ["APP_USERNAME"] = "owner"
os.environ["APP_PASSWORD_HASH"] = hash_password(
    PASSWORD, iterations=100_000, salt=b"0123456789abcdef"
)
os.environ["SESSION_SECRET"] = "test-session-secret"
os.environ["ALPACA_PAPER"] = "true"
os.environ["CONFIG_PATH"] = str(
    Path(__file__).resolve().parent.parent / "config.yaml"
)

import ai.extract as ai_extract
from api import models
from api.database import Base, engine, init_db
from api.main import app
from api.services import process_doc as process_doc_service
from api.services.process_doc import (
    ActivityRow,
    BankRow,
    BankStatementFields,
    LoanFields,
    PaymentHistoryRow,
    Tax1099Fields,
    W2Fields,
)
from api.services.process_doc import mortgage_prompt
from api.database import SessionLocal
from api.models import (
    MortgageStatement,
    MortgageStatementActivity,
    MortgageStatementPayment,
)
from api.services.process_doc import suggest_account_label
from tests.test_api_imports import _patch_gate

W2_TEXT = (
    "Form W-2 Wage and Earned Statement\n"
    "Employer: ACME ROBOTICS INC\n"
    "EIN: 12-3456789\n"
    "Box 1 wages: 85000.00\n"
    "Box 2 federal withheld: 12000.00\n"
    "Box 3 SS wages: 85000.00\n"
    "Box 4 SS tax: 5270.00\n"
    "Box 5 Medicare wages: 85000.00\n"
    "Box 6 Medicare tax: 1232.50\n"
    "Box 16 state wages: 85000.00\n"
    "Box 17 state tax: 3400.00\n"
    "State: GA\n"
)

#: Inconsistent SS tax: 6.2% of 85000 is 5270.00; 6000.00 must flag.
W2_BAD_SS_TAX_TEXT = W2_TEXT.replace("Box 4 SS tax: 5270.00", "Box 4 SS tax: 6000.00")


def _fake_extract(value):
    """Build a monkeypatch replacement returning a fixed ExtractResult."""

    def _run(prompt, schema_model, *, context="", model=None, timeout=None, reconcile=None):
        return ai_extract.ExtractResult(value, None)

    return _run


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    init_db()
    with TestClient(app) as test_client:
        yield test_client


def _login(client: TestClient) -> None:
    response = client.post(
        "/api/auth/login", json={"username": "owner", "password": PASSWORD}
    )
    assert response.status_code == 200, response.text


def _good_w2() -> W2Fields:
    return W2Fields(
        employer="ACME ROBOTICS INC",
        ein="12-3456789",
        tax_year=2025,
        box1_wages="85000.00",
        box2_federal_withheld="12000.00",
        box3_ss_wages="85000.00",
        box4_ss_tax="5270.00",
        box5_medicare_wages="85000.00",
        box6_medicare_tax="1232.50",
        box16_state_wages="85000.00",
        box17_state_tax="3400.00",
        state="GA",
    )


def _preview(
    client: TestClient, text: str, monkeypatch, value, **extra: object
) -> dict:
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(value))
    body: dict = {
        "filename": "w2.txt",
        "content_type": "text/plain",
        "text": text,
    }
    body.update(extra)
    response = client.post("/api/documents/preview", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_documents_require_auth(client: TestClient) -> None:
    assert (
        client.post(
            "/api/documents/preview",
            json={"filename": "x.txt", "text": "anything"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/documents/commit",
            json={"filename": "x.txt", "text": "anything", "kind": "w2"},
        ).status_code
        == 401
    )
    assert client.get("/api/documents").status_code == 401
    assert client.get("/api/documents/tax-documents").status_code == 401
    assert client.get("/api/documents/mortgage-statements").status_code == 401
    assert (
        client.delete("/api/documents/1").status_code == 401
    )
    # The new 1099 kind is auth-gated on the same endpoints.
    assert (
        client.post(
            "/api/documents/preview",
            json={"filename": "x.txt", "text": "anything", "kind": "tax_1099"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/documents/commit",
            json={
                "filename": "x.txt",
                "text": "anything",
                "kind": "tax_1099",
            },
        ).status_code
        == 401
    )


def test_preview_w2_extracts_and_quantizes(client: TestClient, monkeypatch) -> None:
    _login(client)
    preview = _preview(client, W2_TEXT, monkeypatch, _good_w2(), kind="w2")
    assert preview["kind"] == "w2"
    assert preview["source"] == "upload-text"
    assert preview["page_count"] == 1
    assert preview["duplicate"] is False
    assert preview["duplicate_of"] is None
    # Money is re-validated and quantized to cents, as decimal strings.
    assert preview["fields"]["employer"] == "ACME ROBOTICS INC"
    assert preview["fields"]["box1_wages"] == "85000.00"
    assert preview["fields"]["box4_ss_tax"] == "5270.00"
    assert preview["fields"]["box6_medicare_tax"] == "1232.50"
    assert preview["warnings"] == []
    # Preview writes nothing.
    assert client.get("/api/documents").json() == []


def test_preview_w2_flags_inconsistent_ss_tax(client: TestClient, monkeypatch) -> None:
    _login(client)
    bad = _good_w2().model_copy(update={"box4_ss_tax": "6000.00"})
    preview = _preview(client, W2_BAD_SS_TAX_TEXT, monkeypatch, bad, kind="w2")
    assert any("Box 4" in warning for warning in preview["warnings"])


def test_preview_pdf_without_text_layer_errors(client: TestClient, monkeypatch) -> None:
    _login(client)
    # No text layer and OCR produced nothing: the upload 400s with the
    # OCR-attempted message rather than crashing.
    monkeypatch.setattr(process_doc_service, "ocr_pdf_pages", lambda raw: ([], []))
    response = client.post(
        "/api/documents/preview",
        json={"filename": "scan.pdf", "content_type": "application/pdf"},
    )
    assert response.status_code == 400, response.text
    assert "No text layer found and OCR produced no text" in response.json()["detail"]


def test_preview_scanned_pdf_falls_back_to_ocr(client: TestClient, monkeypatch) -> None:
    """A PDF with no text layer is OCR'd; the preview flags it for review."""
    _login(client)
    monkeypatch.setattr(
        process_doc_service, "ocr_pdf_pages", lambda raw: (["scanned page text"], [None])
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(_good_w2()))
    response = client.post(
        "/api/documents/preview",
        json={"filename": "scan.pdf", "content_type": "application/pdf", "kind": "w2"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "pdf-ocr"
    assert body["page_count"] == 1
    assert any("OCR'd from a scanned PDF" in warning for warning in body["warnings"])


def _w2_tsv(words) -> str:
    """Build a realistic Tesseract TSV: header, layout rows, then word rows.

    ``words`` is a sequence of ``(word, conf)`` pairs; every word also gets a
    level-4 line row (conf -1) like real Tesseract output.
    """
    header = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num"
        "\tleft\ttop\twidth\theight\tconf\ttext"
    )
    rows = [header]
    for index, (word, conf) in enumerate(words):
        rows.append(
            f"1\t1\t1\t1\t1\t{index + 1}\t10\t10\t50\t20\t-1\t"
        )
        rows.append(f"4\t1\t1\t1\t1\t{index + 1}\t10\t10\t50\t20\t-1\t")
        rows.append(f"5\t1\t1\t1\t1\t{index + 1}\t10\t10\t50\t20\t{conf}\t{word}")
    return "\n".join(rows) + "\n"


def test_ocr_pdf_pages_handles_junk_bytes() -> None:
    """Junk input (or a missing tesseract binary) degrades to ([], []) — never raise."""
    assert process_doc_service.ocr_pdf_pages(b"junk bytes, not a pdf") == ([], [])


def test_parse_tesseract_tsv_confidence_means_word_rows(tmp_path) -> None:
    """Only level-5 word rows count; layout rows (-1 conf) and empty text are skipped."""
    tsv_path = tmp_path / "page.tsv"
    tsv_path.write_text(
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num"
        "\tleft\ttop\twidth\theight\tconf\ttext\n"
        "1\t1\t1\t1\t1\t0\t10\t10\t50\t20\t-1\t\n"
        "2\t1\t1\t1\t2\t0\t10\t10\t50\t20\t-1\t\n"
        "3\t1\t1\t2\t0\t10\t10\t50\t20\t-1\t\n"
        "4\t1\t1\t1\t1\t1\t10\t10\t50\t20\t-1\t\n"
        "4\t1\t1\t1\t1\t2\t60\t10\t50\t20\t-1\t\n"
        "5\t1\t1\t1\t1\t1\t10\t10\t50\t20\t90\tHELLO\n"
        "5\t1\t1\t1\t1\t2\t60\t10\t50\t20\t80\tWORLD\n"
        "5\t1\t1\t1\t1\t3\t110\t10\t50\t20\t-1\t\n",
        encoding="utf-8",
    )
    assert process_doc_service._parse_tesseract_tsv_confidence(
        str(tsv_path)
    ) == pytest.approx(85.0)
    # A missing file and a layout-only page both degrade to None.
    assert process_doc_service._parse_tesseract_tsv_confidence(
        str(tmp_path / "absent.tsv")
    ) is None
    layout_only = tmp_path / "layout-only.tsv"
    layout_only.write_text(
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num"
        "\tleft\ttop\twidth\theight\tconf\ttext\n"
        "1\t1\t1\t1\t1\t0\t10\t10\t50\t20\t-1\t\n"
        "4\t1\t1\t1\t1\t1\t10\t10\t50\t20\t-1\t\n",
        encoding="utf-8",
    )
    assert process_doc_service._parse_tesseract_tsv_confidence(str(layout_only)) is None


def _fake_gs_tesseract(monkeypatch, page_count: int, page_means: dict) -> None:
    """Patch ``subprocess.run`` so gs writes dummy PNGs and tesseract writes
    a real Tesseract TSV per page. ``page_means`` maps a 1-based page number
    to its mean word confidence (two words per page whose confidences average
    to that value)."""
    means = page_means

    def _fake_run(args, **kwargs):
        if args[0] == "gs":
            output_arg = next(a for a in args if a.startswith("-sOutputFile="))
            directory = os.path.dirname(output_arg.split("=", 1)[1])
            for page in range(1, page_count + 1):
                png_path = os.path.join(directory, f"page-{page:04d}.png")
                with open(png_path, "wb") as png_file:
                    png_file.write(b"\x89PNG fake")
        elif args[0] == "tesseract":
            image_path = args[1]
            output_base = args[2]
            page_number = int(os.path.basename(image_path).split("-")[1].split(".")[0])
            mean = means.get(page_number, 85.0)
            text_path = output_base + ".txt"
            with open(text_path, "w", encoding="utf-8") as txt_file:
                txt_file.write(f"scanned text from page {page_number}\n\n")
            # Two word rows whose confidences average to ``mean``.
            tsv_path = output_base + ".tsv"
            with open(tsv_path, "w", encoding="utf-8") as tsv_file:
                tsv_file.write(_w2_tsv([("WORD", mean), ("OTHER", mean)]))
        return subprocess.CompletedProcess(args=args, returncode=0)

    monkeypatch.setattr(process_doc_service.subprocess, "run", _fake_run)


def test_ocr_pdf_pages_rasterizes_and_parses_tesseract(monkeypatch) -> None:
    """The gs+tesseract pipeline returns page-aligned texts and mean confidences."""
    _fake_gs_tesseract(monkeypatch, 2, page_means={1: 85.0, 2: 50.0})
    texts, confidences = process_doc_service.ocr_pdf_pages(b"fake pdf")
    assert len(texts) == 2
    assert texts[0] == "scanned text from page 1"
    assert texts[1] == "scanned text from page 2"
    assert len(confidences) == 2
    assert confidences[0] == pytest.approx(85.0)
    assert confidences[1] == pytest.approx(50.0)


def test_ocr_pdf_pages_degrades_when_binaries_fail(monkeypatch) -> None:
    """A missing binary or a gs failure degrades to ([], []) — never raise."""

    def _missing(args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory", args[0])

    monkeypatch.setattr(process_doc_service.subprocess, "run", _missing)
    assert process_doc_service.ocr_pdf_pages(b"fake pdf") == ([], [])

    def _gs_fails(args, **kwargs):
        raise subprocess.CalledProcessError(1, "gs")

    monkeypatch.setattr(process_doc_service.subprocess, "run", _gs_fails)
    assert process_doc_service.ocr_pdf_pages(b"fake pdf") == ([], [])


def test_ocr_pdf_pages_enforces_page_cap(monkeypatch) -> None:
    """More rendered pages than MAX_PDF_PAGES degrades to ([], []) before OCR."""
    calls: list[str] = []

    def _fake_run(args, **kwargs):
        calls.append(args[0])
        if args[0] == "gs":
            output_arg = next(a for a in args if a.startswith("-sOutputFile="))
            directory = os.path.dirname(output_arg.split("=", 1)[1])
            for page in range(1, process_doc_service.MAX_PDF_PAGES + 2):
                png_path = os.path.join(directory, f"page-{page:04d}.png")
                with open(png_path, "wb") as png_file:
                    png_file.write(b"\x89PNG fake")
        return subprocess.CompletedProcess(args=args, returncode=0)

    monkeypatch.setattr(process_doc_service.subprocess, "run", _fake_run)
    assert process_doc_service.ocr_pdf_pages(b"fake pdf") == ([], [])
    # The cap fires after rasterizing; tesseract must never be invoked.
    assert calls == ["gs"]


def test_prepare_document_text_rejects_pdf_over_page_cap(monkeypatch) -> None:
    """pypdf reports one entry per page, so oversized PDFs are capped too."""
    monkeypatch.setattr(
        process_doc_service,
        "extract_pdf_text",
        lambda raw: [""] * (process_doc_service.MAX_PDF_PAGES + 1),
    )
    with pytest.raises(ValueError, match="page limit"):
        process_doc_service.prepare_document_text(
            filename="big.pdf",
            content_type="application/pdf",
            raw=b"%PDF-1.4",
            provided_text=None,
        )


def test_strip_boilerplate_drops_the_voucher_and_paperless_chrome() -> None:
    """§12.7zxg: the deposit-voucher / mail-instruction + paperless /
    marketing blocks are chrome — the stripper drops them and keeps the
    data lines (the account numbers, the statement period, the amounts)."""
    page = (
        'MARK "X" TO CHANGE \n'
        "ADDRESS/ORDER \n"
        "ITEMS ON REVERSE \n"
        "(FOR MAIL USE ONLY. DO NOT SEND CASH THROUGH THE MAIL \n"
        "DEPOSIT VOUCHER \n"
        "ACCOUNT NUMBER ACCOUNT TYPE AMOUNT ENCLOSED \n"
        'Say "Yes" to Paperless Statements \n'
        "If you haven't already, go paperless! You can access up to 36 months.\n"
        "Insured by NCUA. *Message and data rates may apply.\n"
        "7077096985            $0.00        $8,829.56        $8,829.56\n"
        "EveryDay Checking - 7077096985\n"
    )
    stripped = process_doc_service.strip_boilerplate([page])
    kept = stripped[0]
    # The chrome is gone.
    assert "DEPOSIT VOUCHER" not in kept
    assert "Paperless" not in kept
    assert "Insured by NCUA" not in kept
    # The data lines survive.
    assert "7077096985" in kept
    assert "EveryDay Checking - 7077096985" in kept


def test_strip_boilerplate_drops_the_barcode_and_coupon_rows() -> None:
    """§12.7zxg: the barcode / tracking strings and the payment-coupon
    trailing row are chrome — dropped; a digit-bearing account line is kept."""
    page = (
        "#BWNLLSV\n"
        "#000000Q1Y2XTQ9A2#000JMA90F\n"
        "43001618902294           0.00 10/11/2026\n"
        "Loan Number: 430016189022-94 Interest Rate 4.790 %\n"
    )
    stripped = process_doc_service.strip_boilerplate([page])
    kept = stripped[0]
    assert "#BWNLLSV" not in kept
    assert "43001618902294           0.00 10/11/2026" not in kept
    # The loan-number data line (carries a 4+ digit run + a keyword) stays.
    assert "Loan Number: 430016189022-94" in kept


def test_strip_boilerplate_keeps_a_page_that_strips_to_nothing() -> None:
    """§12.7zxg fail-safe: a page whose every line is chrome keeps its
    ORIGINAL text — the LLM never gets an empty context when the page had
    content."""
    page = "DEPOSIT VOUCHER\nSay \"Yes\" to Paperless Statements\n"
    stripped = process_doc_service.strip_boilerplate([page])
    assert stripped[0] == page


def test_strip_boilerplate_collapses_blank_line_runs() -> None:
    """§12.7zxg: consecutive blank lines collapse to one (the stripped
    context stays compact)."""
    page = "Account number: 1234\n\n\n\nEnding balance $5,000.00\n"
    stripped = process_doc_service.strip_boilerplate([page])
    assert "\n\n\n" not in stripped[0]
    assert "Account number: 1234" in stripped[0]
    assert "Ending balance $5,000.00" in stripped[0]


def test_extract_fields_uses_the_stripped_text(monkeypatch) -> None:
    """§12.7zxg: the extraction's context is the boilerplate-STRIPPED text
    — the chrome never reaches the LLM (the preview keeps the raw)."""
    captured: dict = {}

    def _capture(prompt, schema_model, *, context="", model=None, timeout=None, reconcile=None):
        captured["context"] = context
        return ai_extract.ExtractResult(_good_w2(), None)

    monkeypatch.setattr(ai_extract, "extract_structured", _capture)
    noisy = (
        "DEPOSIT VOUCHER\n"
        "Say \"Yes\" to Paperless Statements\n"
        "Employer: ACME ROBOTICS INC\n"
        "Box 1 wages: 85000.00\n"
    )
    process_doc_service._extract_fields("w2", noisy)
    assert "DEPOSIT VOUCHER" not in captured["context"]
    assert "Paperless" not in captured["context"]
    assert "ACME ROBOTICS INC" in captured["context"]
    assert "85000.00" in captured["context"]


def test_extract_fields_passes_configured_model_and_timeout(monkeypatch) -> None:
    """_extract_fields forwards settings.llm_model / settings.llm_timeout."""
    monkeypatch.setenv("LLM_MODEL", "custom-model")
    monkeypatch.setenv("LLM_TIMEOUT", "12.5")
    captured: dict = {}

    def _capture(prompt, schema_model, *, context="", model=None, timeout=None, reconcile=None):
        captured["schema_model"] = schema_model
        captured["model"] = model
        captured["timeout"] = timeout
        return ai_extract.ExtractResult(_good_w2(), None)

    monkeypatch.setattr(ai_extract, "extract_structured", _capture)
    process_doc_service._extract_fields("w2", W2_TEXT)
    assert captured["model"] == "custom-model"
    assert captured["timeout"] == 12.5
    assert captured["schema_model"] is process_doc_service.W2Fields


def test_extract_fields_warns_on_unparseable_mortgage_statement_date(
    monkeypatch,
) -> None:
    """A mortgage statement_date the coercion cannot parse is surfaced as a warning."""
    bad_date = LoanFields(
        lender="ACME MORTGAGE CO",
        loan_number="LN-123",
        statement_date="01/15/2026",
        total_payment="2000.00",
        principal="1200.00",
        interest="700.00",
        escrow="100.00",
    )
    monkeypatch.setattr(
        ai_extract, "extract_structured", _fake_extract(bad_date)
    )
    coerced, warnings = process_doc_service._extract_fields("mortgage", "stmt text")
    assert isinstance(coerced, LoanFields)
    assert coerced.statement_date is None
    assert warnings
    assert "01/15/2026" in warnings[0]
    assert "could not be parsed" in warnings[0]


def test_bank_warnings_flags_rows_over_cap() -> None:
    """A bank statement with more rows than MAX_BANK_ROWS warns about truncation."""
    over_cap = BankStatementFields(
        account="Checking",
        rows=[
            BankRow(date="2026-01-15", description="STORE", amount="-1.00")
            for _ in range(process_doc_service.MAX_BANK_ROWS + 1)
        ],
    )
    warnings = process_doc_service.bank_warnings(over_cap)
    cap_warnings = [
        warning for warning in warnings if "are imported" in warning
    ]
    assert len(cap_warnings) == 1
    assert str(process_doc_service.MAX_BANK_ROWS) in cap_warnings[0]

    at_cap = BankStatementFields(
        account="Checking",
        rows=[
            BankRow(date="2026-01-15", description="STORE", amount="-1.00")
            for _ in range(process_doc_service.MAX_BANK_ROWS)
        ],
    )
    cap_warnings = [
        warning for warning in process_doc_service.bank_warnings(at_cap)
        if "are imported" in warning
    ]
    assert cap_warnings == []


def test_preview_ocr_low_confidence_warns_and_exposes_minimum(
    client: TestClient, monkeypatch
) -> None:
    """Low-confidence OCR pages flag warnings + the minimum ocr_confidence."""
    _login(client)
    monkeypatch.setattr(
        process_doc_service, "ocr_pdf_pages", lambda raw: (["blurry page"], [42.0])
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(_good_w2()))
    response = client.post(
        "/api/documents/preview",
        json={"filename": "scan.pdf", "content_type": "application/pdf", "kind": "w2"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "pdf-ocr"
    assert body["ocr_confidence"] == pytest.approx(42.0)
    low_warnings = [
        warning
        for warning in body["warnings"]
        if warning.startswith("Low OCR confidence")
    ]
    assert len(low_warnings) == 1
    assert "page 1" in low_warnings[0]
    assert "42.0%" in low_warnings[0]


def test_preview_ocr_missing_tsv_confidence_is_null(
    client: TestClient, monkeypatch
) -> None:
    """OCR returned no confidence for the page → ocr_confidence null, no low warning."""
    _login(client)
    monkeypatch.setattr(
        process_doc_service, "ocr_pdf_pages", lambda raw: (["scanned page"], [None])
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(_good_w2()))
    response = client.post(
        "/api/documents/preview",
        json={"filename": "scan.pdf", "content_type": "application/pdf", "kind": "w2"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ocr_confidence"] is None
    assert not any(
        warning.startswith("Low OCR confidence") for warning in body["warnings"]
    )


def test_llm_host_guard_warns_for_remote_hosts(
    client: TestClient, monkeypatch
) -> None:
    _login(client)
    monkeypatch.setenv("LLM_HOST", "http://cloud.example:11434")
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(_good_w2()))
    preview = _preview(client, W2_TEXT, monkeypatch, _good_w2(), kind="w2")
    assert any("LLM_HOST is not local" in warning for warning in preview["warnings"])


def test_llm_host_guard_silent_for_local_hosts(
    client: TestClient, monkeypatch
) -> None:
    _login(client)
    monkeypatch.setenv("LLM_HOST", "http://host.docker.internal:11434")
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(_good_w2()))
    preview = _preview(client, W2_TEXT, monkeypatch, _good_w2(), kind="w2")
    assert not any("LLM_HOST is not local" in warning for warning in preview["warnings"])


def test_llm_host_guard_silent_for_tailscale_hosts(
    client: TestClient, monkeypatch
) -> None:
    _login(client)
    # m4-max runs the omlx LLM server on a Tailscale CGNAT address; prod
    # reaches it over the tailnet, so it must NOT warn as "remote".
    monkeypatch.setenv("LLM_HOST", "http://100.92.57.68:11434")
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(_good_w2()))
    preview = _preview(client, W2_TEXT, monkeypatch, _good_w2(), kind="w2")
    assert not any("LLM_HOST is not local" in warning for warning in preview["warnings"])


def test_commit_w2_twice_upserts(client: TestClient, monkeypatch) -> None:
    from api.database import SessionLocal

    _login(client)
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(_good_w2()))
    first = client.post(
        "/api/documents/commit",
        json={
            "filename": "w2.txt",
            "content_type": "text/plain",
            "text": W2_TEXT,
            "kind": "w2",
        },
    )
    assert first.status_code == 201, first.text
    result = first.json()
    assert result["status"] == "committed"
    assert result["document_id"] is not None
    assert result["imported"] == 0

    # Second commit: same year + issuer updates the existing row.
    updated_w2 = _good_w2().model_copy(update={"box2_federal_withheld": "13000.00"})
    monkeypatch.setattr(
        ai_extract, "extract_structured", _fake_extract(updated_w2)
    )
    second = client.post(
        "/api/documents/commit",
        json={
            "filename": "w2-v2.txt",
            "content_type": "text/plain",
            "text": W2_TEXT,
            "kind": "w2",
        },
    )
    assert second.status_code == 201, second.text
    assert second.json()["document_id"] == result["document_id"]

    # Exactly one tax_documents row exists, with the updated box values.
    with SessionLocal() as db:
        rows = db.query(models.TaxDocument).all()
        assert len(rows) == 1
        assert rows[0].tax_year == 2025
        assert rows[0].issuer == "ACME ROBOTICS INC"
        assert rows[0].box2_federal_withheld == Decimal("13000.00")

    # The audit history lists both commits.
    audit = client.get("/api/documents")
    assert audit.status_code == 200
    filenames = [row["filename"] for row in audit.json()]
    assert filenames == ["w2-v2.txt", "w2.txt"]


def test_commit_mortgage_and_warnings(client: TestClient, monkeypatch) -> None:
    _login(client)
    good = LoanFields(
        lender="PIEDMONT MORTGAGE",
        loan_number="PM-99001",
        statement_date="2026-11-01",
        due_day=1,
        total_payment="1850.00",
        principal="900.00",
        interest="650.00",
        escrow="300.00",
        remaining_balance="240000.00",
        interest_rate_percent="6.5000",
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(good))
    consistent = client.post(
        "/api/documents/commit",
        json={
            "filename": "mortgage.txt",
            "content_type": "text/plain",
            "text": "Mortgage statement from PIEDMONT MORTGAGE",
            "kind": "mortgage",
        },
    )
    assert consistent.status_code == 201, consistent.text
    assert consistent.json()["document_id"] is not None
    assert consistent.json()["warnings"] == []

    bad_split = good.model_copy(
        update={
            "total_payment": "1900.00",
            "remaining_balance": "-100.00",
            "interest_rate_percent": "25.0",
            "due_day": 40,
        }
    )
    monkeypatch.setattr(
        ai_extract, "extract_structured", _fake_extract(bad_split)
    )
    inconsistent = client.post(
        "/api/documents/commit",
        json={
            "filename": "mortgage-bad.txt",
            "content_type": "text/plain",
            "text": "Mortgage statement with odd numbers",
            "kind": "mortgage",
        },
    )
    assert inconsistent.status_code == 201, inconsistent.text
    warnings = inconsistent.json()["warnings"]
    assert any("does not equal the total payment" in w for w in warnings)
    assert any("negative" in w for w in warnings)
    assert any("outside 1-31" in w for w in warnings)
    assert any("0-20%" in w for w in warnings)


def test_mortgage_preview_captures_the_payment_history(
    client: TestClient, monkeypatch
) -> None:
    """§slice A: the Payment History / Transaction Ledger section lands in
    ``fields.payment_history`` — its own home — instead of year-to-date
    history sums masquerading as the current payment's breakdown (the
    reported bug). The due-payment fields sum to the total (the warning
    stays silent); the history rows ride the preview payload."""
    _login(client)
    fields = LoanFields(
        lender="NAVY FEDERAL CREDIT UNION",
        loan_number="8050512014",
        statement_date="2026-12-18",
        due_day=1,
        total_payment="2511.13",
        principal="828.14",
        interest="1004.39",
        escrow="678.60",
        remaining_balance="198000.00",
        interest_rate_percent="4.7500",
        payment_history=[
            PaymentHistoryRow(
                payment_date="2026-11-01",
                principal="1800.00",
                interest="11000.00",
                escrow="700.00",
                total="2500.00",
                ytd_interest="1000.00",
                ytd_principal="17935.77",
                ytd_escrow="8112.90",
                ytd_total="31016.90",
            ),
            PaymentHistoryRow(
                payment_date="2026-12-01",
                principal="1800.00",
                interest="12000.00",
                escrow="700.00",
                total="2500.00",
            ),
        ],
        maturity_date="2049-12-01",
        activity_rows=[
            ActivityRow(
                date="2026-12-01",
                description="Regular Payment - (Due 12/1/2026)",
                charges="0.00",
                payments="1721.50",
            ),
        ],
    )
    preview = _preview(
        client,
        "Mortgage statement — Loan number 8050512014, escrow analysis",
        monkeypatch,
        fields,
    )
    history = preview["fields"]["payment_history"]
    assert len(history) == 2
    assert history[0]["payment_date"] == "2026-11-01"
    assert history[0]["principal"] == "1800.00"
    assert history[1]["interest"] == "12000.00"
    # §12.7zvw: the YTD breakdown figures (incl. the YTD interest) ride the
    # preview payload.
    assert history[0]["ytd_interest"] == "1000.00"
    assert history[0]["ytd_principal"] == "17935.77"
    assert history[0]["ytd_escrow"] == "8112.90"
    assert history[0]["ytd_total"] == "31016.90"
    # The due-payment fields carry the CURRENT payment (the sum matches
    # the total — no warning).
    assert preview["fields"]["total_payment"] == "2511.13"
    # §12.7zxn: the maturity date + the Transaction Activity lines ride
    # the preview payload too.
    assert preview["fields"]["maturity_date"] == "2049-12-01"
    activity = preview["fields"]["activity_rows"]
    assert len(activity) == 1
    assert activity[0]["date"] == "2026-12-01"
    assert activity[0]["description"] == "Regular Payment - (Due 12/1/2026)"
    assert activity[0]["payments"] == "1721.50"
    assert preview["warnings"] == []


def test_mortgage_commit_fingerprint_upserts(
    client: TestClient, monkeypatch
) -> None:
    """§slice A: the mortgage commit is a fingerprint UPSERT — committing
    the same document twice updates ONE statement row (the statements
    table used to be insert-only and doubled the row) and REPLACES the
    history children instead of appending a second copy."""
    _login(client)
    fields = LoanFields(
        lender="NAVY FEDERAL CREDIT UNION",
        loan_number="8050512014",
        statement_date="2026-12-18",
        due_day=1,
        total_payment="2511.13",
        principal="828.14",
        interest="1004.39",
        escrow="678.60",
        remaining_balance="198000.00",
        interest_rate_percent="4.7500",
        payment_history=[
            PaymentHistoryRow(
                payment_date="2026-11-01",
                principal="1800.00",
                interest="11000.00",
                escrow="700.00",
                total="2500.00",
                ytd_interest="1000.00",
                ytd_principal="17935.77",
                ytd_escrow="8112.90",
                ytd_total="31016.90",
            ),
        ],
        maturity_date="2049-12-01",
        activity_rows=[
            ActivityRow(
                date="2026-12-01",
                description="Regular Payment - (Due 12/1/2026)",
                charges="0.00",
                payments="1721.50",
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(fields))
    first = client.post(
        "/api/documents/commit",
        json={
            "filename": "mortgage.txt",
            "content_type": "text/plain",
            "text": "Mortgage statement from NFCU",
            "kind": "mortgage",
        },
    )
    assert first.status_code == 201, first.text
    second = client.post(
        "/api/documents/commit",
        json={
            "filename": "mortgage.txt",
            "content_type": "text/plain",
            "text": "Mortgage statement from NFCU",
            "kind": "mortgage",
        },
    )
    assert second.status_code == 201, second.text

    with SessionLocal() as db:
        statements = db.query(MortgageStatement).all()
        assert len(statements) == 1  # the upsert did NOT double the row
        assert statements[0].maturity_date is not None
        assert statements[0].maturity_date.isoformat() == "2049-12-01"
        payments = db.query(MortgageStatementPayment).all()
        assert len(payments) == 1  # the history was replaced, not appended
        # §12.7zvw: the last-month legs ride their true column names and
        # the YTD interest has a home.
        assert str(payments[0].principal) == "1800.00"
        assert str(payments[0].interest) == "11000.00"
        assert str(payments[0].ytd_interest) == "1000.00"
        # §12.7zxn: the YTD breakdown columns are committed.
        assert str(payments[0].ytd_principal) == "17935.77"
        assert str(payments[0].ytd_escrow) == "8112.90"
        assert str(payments[0].ytd_total) == "31016.90"
        activities = db.query(MortgageStatementActivity).all()
        assert len(activities) == 1  # the activity lines ride the upsert
        assert activities[0].description == "Regular Payment - (Due 12/1/2026)"
        assert str(activities[0].payments) == "1721.50"

    listed = client.get("/api/documents/mortgage-statements")
    assert listed.status_code == 200
    rows = listed.json()
    assert len(rows) == 1
    assert len(rows[0]["payments"]) == 1
    assert rows[0]["payments"][0]["principal"] == "1800.00"
    # §12.7zvw: the list response carries the interest legs under their
    # true names.
    assert rows[0]["payments"][0]["interest"] == "11000.00"
    assert rows[0]["payments"][0]["ytd_interest"] == "1000.00"
    # §12.7zxn: the list response carries the YTD columns + the activity
    # lines + the maturity date.
    assert rows[0]["payments"][0]["ytd_principal"] == "17935.77"
    assert rows[0]["maturity_date"] == "2049-12-01"
    assert len(rows[0]["activity"]) == 1
    assert rows[0]["activity"][0]["payments"] == "1721.50"


def test_commit_bank_statement_dedupes(client: TestClient, monkeypatch) -> None:
    _login(client)
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(
                date="2026-01-15",
                description="ACME PAYROLL",
                amount="2500.00",
                running_balance="3500.00",
            ),
            BankRow(
                date="2026-01-16",
                description="COFFEE SHOP",
                amount="-4.50",
                running_balance="3495.50",
            ),
        ],
    )
    monkeypatch.setattr(
        ai_extract, "extract_structured", _fake_extract(bank)
    )
    body = {
        "filename": "statement.txt",
        "content_type": "text/plain",
        "text": "Bank statement for January 2026",
        "kind": "bank_statement",
    }
    first = client.post("/api/documents/commit", json=body)
    assert first.status_code == 201, first.text
    assert first.json()["imported"] == 2
    assert first.json()["skipped_duplicates"] == 0
    assert first.json()["document_id"] is None

    again = client.post("/api/documents/commit", json=body)
    assert again.status_code == 201, again.text
    assert again.json()["imported"] == 0
    assert again.json()["skipped_duplicates"] == 2


def test_commit_bank_rolls_back_when_the_audit_row_fails(
    client: TestClient, monkeypatch
) -> None:
    """A failed audit insert must roll the imported rows back with it.

    The bank bridge runs ``commit_import`` with ``commit=False``, so the
    transactions and the ImportBatch are only flushed. When the
    ``DocumentImport`` audit row then raises, ``commit_document``'s
    rollback must discard the flushed rows too — leaving no ``Transaction``
    and no ``ImportBatch`` behind.

    The failure is injected by patching ``DocumentImport.__init__`` so
    construction raises only when the audit row is built (``status ==
    "committed"``); the duplicate-check select only reads the class's
    columns, so it is unaffected. A second client with
    ``raise_server_exceptions=False`` surfaces the portal-thread exception
    as a 500 response instead of re-raising through the POST call.
    """
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(
                date="2026-01-15", description="ACME PAYROLL", amount="2500.00"
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    real_document_import = process_doc_service.DocumentImport
    real_init = real_document_import.__init__

    def _raising_init(self: object, **kwargs: object) -> None:
        """Raise only for the audit row; every other use stays real."""
        if kwargs.get("status") == "committed":
            raise RuntimeError("audit row exploded")
        real_init(self, **kwargs)

    monkeypatch.setattr(real_document_import, "__init__", _raising_init)
    # raise_server_exceptions=False: the app raises inside the portal
    # worker thread, which surfaces as a 500 response instead of
    # propagating through the POST call.
    with TestClient(app, raise_server_exceptions=False) as quiet_client:
        _login(quiet_client)
        result = quiet_client.post(
            "/api/documents/commit", json=_bank_preview_body(bank)
        )
    assert result.status_code == 500, result.text
    assert result.text  # ServerErrorMiddleware's plain-text 500 body.

    # Restore the real constructor, then prove nothing was committed:
    # the flushed transactions and batch rolled back with the audit row.
    monkeypatch.setattr(real_document_import, "__init__", real_init)
    with SessionLocal() as db:
        assert db.query(models.Transaction).count() == 0
        assert db.query(models.ImportBatch).count() == 0
        assert db.query(models.DocumentImport).count() == 0


#: §12.7zzz: the staged table's flag map the exact-shape rows_status pins
#: carry — an UNBOUND row flags its account ("pick or create") and its
#: unassigned source ("Unassigned"); the bucket flag never fires when the
#: derive stage tagged a bucket (the unbound category fallback).
UNBOUND_ROW_FLAGS = {
    "account": "Unbound — pick or create an account",
    "source": "Unassigned",
}

#: §12.7zzz: the same map for the UNPAIRED transfer row — the leg flag
#: joins (the counterpart leg is missing).
UNPAIRED_ROW_FLAGS = {
    **UNBOUND_ROW_FLAGS,
    "leg": "Unpaired — the counterpart leg is missing",
}


def _bank_preview_body(bank: BankStatementFields) -> dict:
    return {
        "filename": "status-statement.txt",
        "content_type": "text/plain",
        "text": "Bank statement for status testing",
        "kind": "bank_statement",
    }


def test_bank_preview_surfaces_rows_status_aligned_with_rows(
    client: TestClient, monkeypatch
) -> None:
    """The bank preview's fields carry a rows_status list 1:1 with rows.

    The second commit pre-records an identical row, so the preview's
    duplicate-detection bridge must flag the first occurrence as a
    duplicate — proving rows_status runs the same imports bridge the
    commit uses.
    """
    _login(client)
    row = BankRow(
        date="2026-01-15", description="ACME PAYROLL", amount="2500.00"
    )
    bank = BankStatementFields(account="checking", rows=[row])
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    first_preview = client.post(
        "/api/documents/preview", json=_bank_preview_body(bank)
    )
    assert first_preview.status_code == 200, first_preview.text
    fields = first_preview.json()["fields"]
    assert len(fields["rows_status"]) == len(fields["rows"])
    assert fields["rows_status"][0] == {
        "duplicate": False,
        "errors": [],
        # §12.7zw-next: the bridge's derived category + its source ride the
        # status (an unruled positive payroll row falls back to Other
        # Income).
        "category": "Other Income",
        "category_source": "fallback",
        # §12.7zs: the derive stage's tags ride the bridge status too —
        # an unbound checking row with a positive payroll amount tags
        # ``deposit``; no leg (not a transfer row).
        "bucket": "deposit",
        "leg": None,
        "source_id": None,
        "leg_partner_line": None,
        # §12.7zzz: the staged table's flag map rides the status — the
        # unbound row flags its account + unassigned source.
        "flags": UNBOUND_ROW_FLAGS,
    }

    # Commit the row, then re-preview: the same row is now a duplicate.
    committed = client.post("/api/documents/commit", json=_bank_preview_body(bank))
    assert committed.status_code == 201, committed.text
    assert committed.json()["imported"] == 1

    second_preview = client.post(
        "/api/documents/preview", json=_bank_preview_body(bank)
    )
    assert second_preview.status_code == 200, second_preview.text
    fields = second_preview.json()["fields"]
    assert len(fields["rows_status"]) == len(fields["rows"])
    assert fields["rows_status"][0]["duplicate"] is True
    assert fields["rows_status"][0]["errors"] == []


def test_bank_preview_rows_status_carries_the_derived_source(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zu: the bank preview's bridge status carries the derive
    stage's source match — a positive payroll row whose family label
    matches an existing source shows its id before the commit."""
    _login(client)
    employer = client.post(
        "/api/incomes/sources", json={"name": "Acme Corp", "kind": "salary"}
    )
    assert employer.status_code == 201, employer.text
    employer_id = employer.json()["id"]

    row = BankRow(
        date="2026-01-15",
        description="DEPOSIT - ACH PAID FROM 81581 ACME CORP PAYROLL 01AFD1",
        amount="2500.00",
    )
    bank = BankStatementFields(account="checking", rows=[row])
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    preview = client.post("/api/documents/preview", json=_bank_preview_body(bank))
    assert preview.status_code == 200, preview.text
    fields = preview.json()["fields"]
    assert fields["rows_status"][0]["source_id"] == employer_id


def test_bank_preview_rows_status_flags_unparseable_rows(
    client: TestClient, monkeypatch
) -> None:
    """An unparseable amount surfaces as a per-row error, aligned 1:1."""
    _login(client)
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(date="2026-01-15", description="GOOD ROW", amount="10.00"),
            BankRow(date="2026-01-16", description="BAD ROW", amount="oops"),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    response = client.post(
        "/api/documents/preview", json=_bank_preview_body(bank)
    )
    assert response.status_code == 200, response.text
    fields = response.json()["fields"]
    statuses = fields["rows_status"]
    assert len(statuses) == len(fields["rows"]) == 2
    assert statuses[0] == {
        "duplicate": False,
        "errors": [],
        # §12.7zw-next: the bridge's derived category + its source ride the
        # status (an unruled positive row falls back to Other Income).
        "category": "Other Income",
        "category_source": "fallback",
        "bucket": "deposit",
        "leg": None,
        "source_id": None,
        "leg_partner_line": None,
        # §12.7zzz: the staged table's flag map rides the status.
        "flags": UNBOUND_ROW_FLAGS,
    }
    assert statuses[1]["errors"] == ["Amount could not be parsed"]
    assert statuses[1]["duplicate"] is False


def test_bank_row_tolerates_null_cells_from_the_llm() -> None:
    """A JSON null cell never fails validation.

    The LLM intermittently emits ``amount: null`` for balance-summary rows;
    that used to raise a Pydantic ValidationError and fail the whole
    preview. Null cells coerce to "" so ``bank_warnings`` can flag them and
    the commit skips the row instead.
    """
    bank = BankStatementFields.model_validate_json(
        '{"account": "checking", "rows": ['
        '{"date": "2026-01-15", "description": "ACME PAYROLL", "amount": "2500.00"},'
        '{"date": null, "description": "Beginning Balance", "amount": null}'
        "]}"
    )
    assert bank.rows[0].amount == "2500.00"
    assert bank.rows[1].description == "Beginning Balance"
    assert bank.rows[1].date == ""
    assert bank.rows[1].amount == ""
    assert bank.rows[1].account == ""


def test_bank_preview_survives_a_null_amount_row(
    client: TestClient, monkeypatch
) -> None:
    """A null-amount summary row is flagged + skipped, never a 400."""
    _login(client)
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(date="2026-01-15", description="ACME PAYROLL", amount="2500.00"),
            BankRow(date="", description="Beginning Balance", amount=""),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    response = client.post(
        "/api/documents/preview", json=_bank_preview_body(bank)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    fields = body["fields"]
    assert len(fields["rows"]) == 2
    assert fields["rows_status"][0] == {
        "duplicate": False,
        "errors": [],
        # §12.7zw-next: the derived category + its source ride the status.
        "category": "Other Income",
        "category_source": "fallback",
        "bucket": "deposit",
        "leg": None,
        "source_id": None,
        "leg_partner_line": None,
        # §12.7zzz: the staged table's flag map rides the status — the
        # unbound row flags its account + unassigned source.
        "flags": UNBOUND_ROW_FLAGS,
    }
    assert fields["rows_status"][1]["errors"]
    assert any(
        "Beginning Balance" in warning and "amount" in warning
        for warning in body["warnings"]
    ), body["warnings"]


def test_bank_commit_fields_from_preview_import_rows(
    client: TestClient, monkeypatch
) -> None:
    """The preview → commit roundtrip (the review UI's edited-fields shape)
    imports the rows.

    Regression: the review UI posted only ``{"account": ...}`` for a bank
    statement, so the backend validated an empty ``rows`` list and the
    commit returned "No transaction rows were found in the statement." with
    zero transactions. The commit fields must carry the preview's rows.
    """
    _login(client)
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(date="2026-01-15", description="ACME PAYROLL", amount="2500.00"),
            BankRow(date="2026-01-16", description="COFFEE SHOP", amount="-4.50"),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    preview = client.post(
        "/api/documents/preview", json=_bank_preview_body(bank)
    )
    assert preview.status_code == 200, preview.text
    preview_fields = preview.json()["fields"]
    response, calls = _commit_with_fields(
        client,
        monkeypatch,
        kind="bank_statement",
        text="Bank statement for status testing",
        filename="status-statement.txt",
        fields={"account": "Navy Checking", "rows": preview_fields["rows"]},
    )
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["imported"] == 2
    assert result["skipped_duplicates"] == 0
    assert result["batch_id"] is not None
    assert result["batch_ids"] == [result["batch_id"]]
    assert calls["count"] == 0
    with SessionLocal() as db:
        assert db.query(models.Transaction).count() == 2
        batch = db.get(models.ImportBatch, result["batch_id"])
        assert batch is not None
        assert batch.account == "Navy Checking"


def test_commit_edited_bank_cleared_account_is_null(
    client: TestClient, monkeypatch
) -> None:
    """A cleared account field arrives as JSON null and is treated as ""."""
    _login(client)
    response, _calls = _commit_with_fields(
        client,
        monkeypatch,
        kind="bank_statement",
        text="Cleared account statement",
        filename="cleared-account.txt",
        fields={
            "account": None,
            "rows": [
                {
                    "date": "2026-01-15",
                    "description": "ACME PAYROLL",
                    "amount": "2500.00",
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["imported"] == 1


def test_commit_bank_rows_carry_the_review_source_id(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zo: a bank row's review-selected ``source_id`` rides the imports
    bridge onto the committed transaction — and only the selected row."""
    from api.database import SessionLocal

    _login(client)
    employer = client.post(
        "/api/incomes/sources", json={"name": "Acme Corp", "kind": "w2_employer"}
    )
    assert employer.status_code == 201, employer.text
    employer_id = employer.json()["id"]

    response, _calls = _commit_with_fields(
        client,
        monkeypatch,
        kind="bank_statement",
        text="Source-id bank statement",
        filename="source-statement.txt",
        fields={
            "account": "Navy Checking",
            "rows": [
                {
                    "date": "2026-01-15",
                    "description": "ACME PAYROLL",
                    "amount": "2500.00",
                    "category": "Salary",
                    "source_id": employer_id,
                },
                {
                    "date": "2026-01-16",
                    "description": "COFFEE SHOP",
                    "amount": "-4.50",
                    "category": "Food & Dining",
                },
            ],
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["imported"] == 2
    with SessionLocal() as db:
        rows = db.query(models.Transaction).order_by(models.Transaction.id).all()
        by_description = {row.description: row for row in rows}
        assert by_description["ACME PAYROLL"].source_id == employer_id
        assert by_description["COFFEE SHOP"].source_id is None


def test_commit_bank_rows_carry_the_review_bucket_override(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zzz16: a bank row's review-selected ``bucket`` (the edit
    dialogs' Bucket select) rides the imports bridge onto the committed
    transaction — the override WINS the sign/kind derivation — and only
    the selected row carries it."""
    from api.database import SessionLocal

    _login(client)
    response, _calls = _commit_with_fields(
        client,
        monkeypatch,
        kind="bank_statement",
        text="Bucket-override bank statement",
        filename="bucket-statement.txt",
        fields={
            "account": "Navy Checking",
            "rows": [
                {
                    "date": "2026-01-15",
                    "description": "ACME PAYROLL",
                    "amount": "2500.00",
                    "category": "Salary",
                    "bucket": "loan",
                },
                {
                    "date": "2026-01-16",
                    "description": "COFFEE SHOP",
                    "amount": "-4.50",
                    "category": "Food & Dining",
                },
            ],
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["imported"] == 2
    with SessionLocal() as db:
        rows = db.query(models.Transaction).order_by(models.Transaction.id).all()
        by_description = {row.description: row for row in rows}
        # The override wins the sign-derived tag (a positive salary row
        # would derive "deposit").
        assert by_description["ACME PAYROLL"].bucket == "loan"
        # The row WITHOUT the override keeps the derived tag.
        assert by_description["COFFEE SHOP"].bucket == "payment"


def test_commit_combined_statement_splits_accounts_into_batches(
    client: TestClient, monkeypatch
) -> None:
    """Rows labelled per account commit as one import batch per account."""
    _login(client)
    checking = "EveryDay Checking - 7077096985"
    savings = "Membership Savings - 3097190072"
    bank = BankStatementFields(
        account="Navy Federal Checking + Savings",
        rows=[
            BankRow(
                date="2025-12-15",
                description="Transfer From Shares",
                amount="6087.02",
                account=checking,
            ),
            BankRow(
                date="2025-12-15",
                description="Paid To - Capital One Mobile Pmt Chk 5607361",
                amount="-6087.02",
                account=checking,
            ),
            BankRow(
                date="2025-12-15",
                description="Deposit - Assurecare Payroll",
                amount="3519.08",
                account=savings,
            ),
            BankRow(
                date="2025-12-15",
                description="Transfer To Checking",
                amount="-6087.02",
                account=savings,
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    result = client.post("/api/documents/commit", json=_bank_preview_body(bank))
    assert result.status_code == 201, result.text
    body = result.json()
    assert body["imported"] == 4
    assert body["skipped_duplicates"] == 0
    assert len(body["batch_ids"]) == 2
    assert body["batch_id"] == body["batch_ids"][0]
    with SessionLocal() as db:
        batches = [db.get(models.ImportBatch, bid) for bid in body["batch_ids"]]
        assert [batch.account for batch in batches if batch is not None] == [
            checking,
            savings,
        ]
        assert [batch.transaction_count for batch in batches if batch is not None] == [2, 2]
        transactions = db.query(models.Transaction).all()
        assert len(transactions) == 4
        # Every transaction is grouped under its own account's batch only.
        assert {tx.import_batch_id for tx in transactions} == set(body["batch_ids"])
        assert len({tx.import_hash for tx in transactions}) == 4


def test_bank_preview_rows_status_is_per_account(
    client: TestClient, monkeypatch
) -> None:
    """Duplicate flags hash each row against its own effective account.

    A row already recorded under the checking account is a duplicate only
    for the checking-labelled row — an identical row labelled with the
    savings account is new.
    """
    _login(client)
    checking = "EveryDay Checking - 7077096985"
    savings = "Membership Savings - 3097190072"
    first = BankStatementFields(
        account=checking,
        rows=[
            BankRow(
                date="2025-12-15",
                description="Transfer From Shares",
                amount="6087.02",
            )
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(first))
    committed = client.post("/api/documents/commit", json=_bank_preview_body(first))
    assert committed.status_code == 201, committed.text
    assert committed.json()["imported"] == 1

    combined = BankStatementFields(
        account="Navy Federal Checking + Savings",
        rows=[
            BankRow(
                date="2025-12-15",
                description="Transfer From Shares",
                amount="6087.02",
                account=checking,
            ),
            BankRow(
                date="2025-12-15",
                description="Transfer From Shares",
                amount="6087.02",
                account=savings,
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(combined))
    preview = client.post(
        "/api/documents/preview", json=_bank_preview_body(combined)
    )
    assert preview.status_code == 200, preview.text
    statuses = preview.json()["fields"]["rows_status"]
    # §12.7zs: the derive stage stamps the unpaired transfer leg with the
    # neutral "transfer" direction (the preview shows it before commit).
    # §12.7zxh: the duplicate checking leg never rides the statement-level
    # re-pair (the commit skips it — its counterpart already carries the
    # pair), so the remaining single member keeps the neutral stamp.
    assert statuses[0] == {
        "duplicate": True,
        "errors": [],
        # §12.7zw-next: the derived category + its source ride the status
        # (the transfer row resolves through the Transfers merchant rule).
        "category": "Transfers",
        "category_source": "rule",
        "bucket": "deposit",
        "leg": None,
        "source_id": None,
        "leg_partner_line": None,
        # §12.7zzz: the staged table's flag map rides the status — this
        # row is BOUND (the committed checking account) so the account
        # flag never fires; the unpaired transfer row flags its missing
        # counterpart leg + the unassigned source.
        "flags": {
            "leg": "Unpaired — the counterpart leg is missing",
            "source": "Unassigned",
        },
    }
    assert statuses[1] == {
        "duplicate": False,
        "errors": [],
        # §12.7zw-next: the derived category + its source ride the status.
        "category": "Transfers",
        "category_source": "rule",
        # The savings-labelled row matches no existing account (only the
        # checking one was committed) → unbound → the Transfers category's
        # own bucket (§12.7zs: the derive stage's unbound fallback).
        "bucket": "payment",
        "leg": "transfer",
        "source_id": None,
        "leg_partner_line": None,
        # §12.7zzz: the staged table's flag map — the unpaired savings row
        # flags its account, its missing counterpart leg + unassigned
        # source.
        "flags": UNPAIRED_ROW_FLAGS,
    }


def test_bank_preview_repair_gates_on_the_effective_category(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zxi: the preview re-pair's leg collection uses the row's
    EFFECTIVE category — a row carrying a review category override
    (``fields.rows``' ``category``) exits the pairing when the override is
    NOT a transfer category, exactly like the PROCESS stage
    (``preview_row.category or "Other Expenses"``) and the COMMIT's bridge
    (``_bank_bridge_csv``) already do.

    The gpc checking row (−112.64) matches the transfer-keyed pair by
    amount, but the user re-categorised it to "Utilities": the grid must
    show NO leg for it (the stale transfer leg bug) and the cross-account
    pair forms between the savings outflow and the checking "Transfer From
    Shares" inflow."""
    _login(client)
    checking = "EveryDay Checking - 7077096985"
    savings = "Membership Savings - 3097190072"
    bank = BankStatementFields(
        account="Navy Federal Checking + Savings",
        rows=[
            BankRow(
                date="2026-06-05",
                description="Transfer From Shares",
                amount="112.64",
                account=checking,
            ),
            BankRow(
                date="2026-06-05",
                description="Paid To - Gpc Gpc EFT Chk 11100001",
                amount="-112.64",
                account=checking,
                # The user's review override — NOT a transfer category.
                category="Utilities",
            ),
            BankRow(
                date="2026-06-05",
                description="Transfer To Checking",
                amount="-112.64",
                account=savings,
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    preview = client.post("/api/documents/preview", json=_bank_preview_body(bank))
    assert preview.status_code == 200, preview.text
    statuses = preview.json()["fields"]["rows_status"]
    # The gpc row exits the pairing: its status carries the DERIVED
    # category (the grid renders the row's own override), but the leg is
    # None — the cross-account pair forms between the OTHER two rows
    # instead. (The row's review override rides the bridge CSV's Category
    # column, so the derived status is the override's own category with
    # ``category_source`` "bank" — the pairing decision reads the EFFECTIVE
    # category either way, and the override is a non-transfer category, so
    # the row is OUT of the leg collection.)
    assert statuses[1] == {
        "duplicate": False,
        "errors": [],
        "category": "Utilities",
        "category_source": "bank",
        "bucket": "payment",
        "leg": None,
        "source_id": None,
        "leg_partner_line": None,
        # §12.7zzz: the staged table's flag map — the unbound row flags
        # its account + unassigned source.
        "flags": UNBOUND_ROW_FLAGS,
    }
    # The cross-account money move pairs: the checking inflow (line 2)
    # ↔ the savings outflow (line 4).
    assert statuses[0]["leg"] == "inflow"
    assert statuses[0]["leg_partner_line"] == 4
    assert statuses[2]["leg"] == "outflow"
    assert statuses[2]["leg_partner_line"] == 2


def test_commit_edited_fields_accept_null_optional_text(
    client: TestClient, monkeypatch
) -> None:
    """Clearing an optional text field (sent as JSON null) still commits."""
    _login(client)
    edited = _good_w2().model_dump(mode="json")
    edited["ein"] = None
    edited["state"] = None
    response, _calls = _commit_with_fields(
        client,
        monkeypatch,
        kind="w2",
        text=W2_TEXT,
        filename="w2-null-text.txt",
        fields=edited,
    )
    assert response.status_code == 201, response.text
    from api.database import SessionLocal

    with SessionLocal() as db:
        document = db.query(models.TaxDocument).one()
        assert document.ein == ""


def test_commit_bank_rows_carry_statement_import_source(
    client: TestClient, monkeypatch
) -> None:
    """Bank-statement commits label their transactions "Statement Import"."""
    _login(client)
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(
                date="2026-01-15", description="ACME PAYROLL", amount="2500.00"
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    result = client.post(
        "/api/documents/commit",
        json=_bank_preview_body(bank),
    )
    assert result.status_code == 201, result.text
    assert result.json()["imported"] == 1
    from api.database import SessionLocal

    with SessionLocal() as db:
        transactions = db.query(models.Transaction).all()
        assert len(transactions) == 1
        assert transactions[0].source == "Statement Import"


def test_commit_bank_statement_creates_a_statement_batch(
    client: TestClient, monkeypatch
) -> None:
    """A bank-statement commit records a ``statement``-kind batch."""
    _login(client)
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(
                date="2026-01-15", description="ACME PAYROLL", amount="2500.00"
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    result = client.post("/api/documents/commit", json=_bank_preview_body(bank))
    assert result.status_code == 201, result.text
    batch_id = result.json()["batch_id"]
    assert batch_id is not None

    from api.database import SessionLocal

    with SessionLocal() as db:
        batch = db.get(models.ImportBatch, batch_id)
        assert batch is not None
        assert batch.source_kind == "statement"
        assert batch.source_label == "Statement Import"
        assert batch.transaction_count == 1
        assert batch.filename == "status-statement.txt"

    listed = client.get("/api/imports/batches").json()
    assert len(listed) == 1
    assert listed[0]["id"] == batch_id
    assert listed[0]["source_kind"] == "statement"


def test_document_commit_stamps_batch_with_document_link(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zh: every batch a document commit creates carries the audit
    row's id, so the consolidated history table can join batches to their
    document; the standalone CSV path leaves it null."""
    _login(client)
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(
                date="2026-01-15", description="ACME PAYROLL", amount="2500.00"
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    result = client.post("/api/documents/commit", json=_bank_preview_body(bank))
    assert result.status_code == 201, result.text
    batch_id = result.json()["batch_id"]
    assert batch_id is not None

    listed = client.get("/api/imports/batches").json()
    assert listed[0]["document_import_id"] is not None
    documents = client.get("/api/documents").json()
    assert documents[0]["id"] == listed[0]["document_import_id"]
    assert documents[0]["filename"] == "status-statement.txt"


def test_csv_commit_batch_has_no_document_link(client: TestClient) -> None:
    """The standalone CSV path has no document audit row — its batch's
    ``document_import_id`` stays null."""
    _login(client)
    preview = client.post(
        "/api/imports/preview",
        json={
            "csv_text": (
                "Date,Description,Amount,Balance\n"
                "02/10/2026,GROCERY MART,-60.00,1000.00\n"
            ),
            "account": "checking",
        },
    )
    assert preview.status_code == 200, preview.text
    rows = [
        {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        for row in preview.json()["rows"]
        if not row["errors"] and not row["duplicate"]
    ]
    commit = client.post(
        "/api/imports/commit",
        json={"account": "checking", "filename": "feb.csv", "rows": rows},
    )
    assert commit.status_code == 201, commit.text
    batch_id = commit.json()["batch_id"]
    assert batch_id is not None

    listed = client.get("/api/imports/batches").json()
    assert listed[0]["id"] == batch_id
    assert listed[0]["document_import_id"] is None


def test_commit_bank_quotes_comma_descriptions(client: TestClient, monkeypatch) -> None:
    """Descriptions containing commas survive the CSV bridge unsplit."""
    _login(client)
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(
                date="2026-02-01",
                description="SMITH, JONES & CO",
                amount="-12.00",
                running_balance=None,
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    result = client.post(
        "/api/documents/commit",
        json={
            "filename": "comma-statement.txt",
            "content_type": "text/plain",
            "text": "Bank statement with a comma in a description",
            "kind": "bank_statement",
        },
    )
    assert result.status_code == 201, result.text
    assert result.json()["imported"] == 1
    from api.database import SessionLocal

    with SessionLocal() as db:
        descriptions = [
            row.description for row in db.query(models.Transaction).all()
        ]
        assert descriptions == ["SMITH, JONES & CO"]


def test_preview_flags_duplicate_of_previously_committed_file(
    client: TestClient, monkeypatch
) -> None:
    """Re-uploading the same text flags the prior import by filename."""
    _login(client)
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(_good_w2()))
    committed = client.post(
        "/api/documents/commit",
        json={
            "filename": "w2-original.txt",
            "content_type": "text/plain",
            "text": W2_TEXT,
            "kind": "w2",
        },
    )
    assert committed.status_code == 201, committed.text

    # Same content under a new filename: the sha256 fingerprint matches the
    # committed audit row, so the preview flags the duplicate.
    preview = client.post(
        "/api/documents/preview",
        json={
            "filename": "w2-reupload.txt",
            "content_type": "text/plain",
            "text": W2_TEXT,
            "kind": "w2",
        },
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["duplicate"] is True
    assert body["duplicate_of"] == "w2-original.txt"
    assert any("w2-original.txt" in warning for warning in body["warnings"])


def test_duplicate_check_flags_previously_committed_file(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zxc: the fingerprint-only check (no LLM) flags a prior import.

    The check must run WITHOUT extraction: a counting extractor proves the
    check itself stays unspent, and a fresh (never committed) document
    answers ``duplicate=False``.
    """
    _login(client)
    calls = {"count": 0}

    def counting_extract(prompt, schema_model, *, context="", model=None, timeout=None, reconcile=None):
        calls["count"] += 1
        return ai_extract.ExtractResult(_good_w2(), None)

    monkeypatch.setattr(ai_extract, "extract_structured", counting_extract)
    committed = client.post(
        "/api/documents/commit",
        json={
            "filename": "w2-original.txt",
            "content_type": "text/plain",
            "text": W2_TEXT,
            "kind": "w2",
        },
    )
    assert committed.status_code == 201, committed.text

    # Same content under a new filename: the fingerprint matches the
    # committed audit row — the check flags it before any extraction.
    check = client.post(
        "/api/documents/duplicate-check",
        json={
            "filename": "w2-reupload.txt",
            "content_type": "text/plain",
            "text": W2_TEXT,
            "kind": "w2",
        },
    )
    assert check.status_code == 200, check.text
    body = check.json()
    assert body["duplicate"] is True
    assert body["duplicate_of"] == "w2-original.txt"
    assert body["kind"] == "w2"
    assert body["fingerprint"] != ""
    assert body["page_count"] == 1
    # The extraction stays unspent: only the commit's fake extract fired —
    # the check added no calls of its own.
    assert calls["count"] == 1

    # A fresh document (never committed) answers duplicate=False — the
    # check runs with the same kind-independent fingerprint chain.
    fresh = client.post(
        "/api/documents/duplicate-check",
        json={
            "filename": "never-seen.txt",
            "content_type": "text/plain",
            "text": W2_TEXT + "\n\nfresh content",
            "kind": "w2",
        },
    )
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["duplicate"] is False
    assert fresh.json()["duplicate_of"] is None
    # Still unspent after the second check.
    assert calls["count"] == 1


def test_duplicate_check_sniffs_kind_without_an_explicit_one(
    client: TestClient,
) -> None:
    """§12.7zxc: the check sniffs the kind so the UI can show it while the
    ask renders (an explicit kind rides through unchanged)."""
    _login(client)
    check = client.post(
        "/api/documents/duplicate-check",
        json={
            "filename": "statement.txt",
            "content_type": "text/plain",
            "text": "Bank of the Sierra\nAccount Number: 1234567890\nStatement period\n",
        },
    )
    assert check.status_code == 200, check.text
    body = check.json()
    # A bank-statement text sniffs to bank_statement; the fingerprint still
    # computes (a fresh document is not a duplicate).
    assert body["kind"] == "bank_statement"
    assert body["duplicate"] is False
    assert body["fingerprint"] != ""

    # An explicit kind rides through: the check reports it unchanged.
    explicit = client.post(
        "/api/documents/duplicate-check",
        json={
            "filename": "mystery.txt",
            "content_type": "text/plain",
            "text": "some puzzling document text",
            "kind": "mortgage",
        },
    )
    assert explicit.status_code == 200, explicit.text
    assert explicit.json()["kind"] == "mortgage"


def test_list_and_delete_document_audit_rows(client: TestClient, monkeypatch) -> None:
    _login(client)
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(_good_w2()))
    committed = client.post(
        "/api/documents/commit",
        json={
            "filename": "w2.txt",
            "content_type": "text/plain",
            "text": W2_TEXT,
            "kind": "w2",
        },
    )
    assert committed.status_code == 201, committed.text

    listed = client.get("/api/documents")
    assert listed.status_code == 200
    rows = listed.json()
    assert len(rows) == 1
    assert rows[0]["filename"] == "w2.txt"
    assert rows[0]["kind"] == "w2"
    assert rows[0]["status"] == "committed"
    assert rows[0]["warnings"] == []
    assert len(rows[0]["source_sha256"]) == 64

    deleted = client.delete(f"/api/documents/{rows[0]['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True}
    assert client.delete(f"/api/documents/{rows[0]['id']}").status_code == 404
    assert client.get("/api/documents").json() == []


def test_tax_documents_list_newest_first_with_decimal_strings(
    client: TestClient, monkeypatch
) -> None:
    _login(client)

    def _commit(filename: str, value: W2Fields) -> dict:
        monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(value))
        response = client.post(
            "/api/documents/commit",
            json={
                "filename": filename,
                "content_type": "text/plain",
                "text": W2_TEXT,
                "kind": "w2",
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    _commit("w2-2025.txt", _good_w2())
    older = _good_w2().model_copy(update={"tax_year": 2024, "box2_federal_withheld": None})
    _commit("w2-2024.txt", older)

    listed = client.get("/api/documents/tax-documents")
    assert listed.status_code == 200
    rows = listed.json()
    # Newest tax year first.
    assert [row["tax_year"] for row in rows] == [2025, 2024]
    newest = rows[0]
    assert newest["issuer"] == "ACME ROBOTICS INC"
    assert newest["ein"] == "12-3456789"
    assert newest["state"] == "GA"
    # Money travels as decimal strings end to end.
    assert newest["box1_wages"] == "85000.00"
    assert newest["box2_federal_withheld"] == "12000.00"
    assert newest["box16_state_wages"] == "85000.00"
    assert newest["box17_state_tax"] == "3400.00"
    # Absent boxes stay null rather than zero.
    assert rows[1]["box2_federal_withheld"] is None
    assert rows[1]["box1_wages"] == "85000.00"


TAX_1099_INT_TEXT = (
    "Form 1099-INT\n"
    "Payer: PIEDMONT BROKERAGE\n"
    "Box 1 interest income: 412.50\n"
    "Box 4 federal tax withheld: 62.00\n"
)

TAX_1099_DIV_TEXT = (
    "Form 1099-DIV\n"
    "Payer: PIEDMONT BROKERAGE\n"
    "Box 1a ordinary dividends: 1234.56\n"
    "Box 2a qualified dividends: 900.00\n"
    "Box 7 federal tax withheld: 15.00\n"
)


def _good_1099_int() -> Tax1099Fields:
    return Tax1099Fields(
        form="1099-INT",
        payer="PIEDMONT BROKERAGE",
        tin="98-7654321",
        tax_year=2025,
        interest_income="412.50",
        federal_withheld="62.00",
    )


def _good_1099_div() -> Tax1099Fields:
    return Tax1099Fields(
        form="1099-DIV",
        payer="PIEDMONT BROKERAGE",
        tin="98-7654321",
        tax_year=2025,
        ordinary_dividends="1234.56",
        qualified_dividends="900.00",
        federal_withheld="15.00",
    )


def _commit_1099(
    client: TestClient,
    monkeypatch,
    value: Tax1099Fields,
    *,
    text: str,
    filename: str,
) -> dict:
    """Commit one 1099 extraction and return the commit result JSON."""
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(value))
    response = client.post(
        "/api/documents/commit",
        json={
            "filename": filename,
            "content_type": "text/plain",
            "text": text,
            "kind": "tax_1099",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_sniff_pdf_detects_1099_kinds() -> None:
    assert process_doc_service.sniff_pdf([TAX_1099_INT_TEXT]) == "tax_1099"
    assert process_doc_service.sniff_pdf([TAX_1099_DIV_TEXT]) == "tax_1099"


def test_sniff_pdf_accepts_joined_string_form() -> None:
    """Regression: the preview/commit paths pass the already-joined text.

    ``sniff_pdf`` joins a list with ``\\n``; a bare string would be joined
    character-by-character (``\\n`` between every character), so a mortgage
    hint like "escrow" would never match and every PDF would sniff as
    ``bank_statement``. The string form must match identically.
    """
    mortgage_text = "MORTGAGE STATEMENT\nAccount 0580112914\nEscrow analysis\nLoan Number 8050512014"
    joined = "\n\n".join(mortgage_text.split("\n"))
    assert process_doc_service.sniff_pdf(mortgage_text) == "mortgage"
    assert process_doc_service.sniff_pdf([mortgage_text]) == "mortgage"
    assert process_doc_service.sniff_pdf(joined) == "mortgage"
    assert process_doc_service.sniff_pdf("Bank of America checking statement") == "bank_statement"
    assert process_doc_service.sniff_pdf(["form w-2", "wage and earnings"]) == "w2"


def test_preview_tax_1099_extracts_and_quantizes(
    client: TestClient, monkeypatch
) -> None:
    _login(client)
    preview = _preview(
        client, TAX_1099_INT_TEXT, monkeypatch, _good_1099_int(), kind="tax_1099"
    )
    assert preview["kind"] == "tax_1099"
    assert preview["fields"]["form"] == "1099-INT"
    assert preview["fields"]["payer"] == "PIEDMONT BROKERAGE"
    assert preview["fields"]["tin"] == "98-7654321"
    assert preview["fields"]["tax_year"] == 2025
    # Money is re-validated and quantized to cents, as decimal strings.
    assert preview["fields"]["interest_income"] == "412.50"
    assert preview["fields"]["federal_withheld"] == "62.00"
    assert preview["warnings"] == []
    # Preview writes nothing.
    assert client.get("/api/documents").json() == []


def test_commit_tax_1099_int_maps_boxes_and_lists_form_type(
    client: TestClient, monkeypatch
) -> None:
    _login(client)
    result = _commit_1099(
        client,
        monkeypatch,
        _good_1099_int(),
        text=TAX_1099_INT_TEXT,
        filename="1099-int.txt",
    )
    assert result["status"] == "committed"
    assert result["document_id"] is not None

    listed = client.get("/api/documents/tax-documents")
    assert listed.status_code == 200
    rows = listed.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["form_type"] == "1099-INT"
    assert row["issuer"] == "PIEDMONT BROKERAGE"
    assert row["ein"] == "98-7654321"
    # The INT boxes reuse the W-2 columns: interest -> box1_wages,
    # withheld -> box2_federal_withheld, as decimal strings.
    assert row["box1_wages"] == "412.50"
    assert row["box2_federal_withheld"] == "62.00"
    # Unused boxes stay null rather than zero.
    assert row["box3_ss_wages"] is None
    assert row["box17_state_tax"] is None


def test_commit_tax_1099_div_maps_boxes_and_lists_form_type(
    client: TestClient, monkeypatch
) -> None:
    _login(client)
    result = _commit_1099(
        client,
        monkeypatch,
        _good_1099_div(),
        text=TAX_1099_DIV_TEXT,
        filename="1099-div.txt",
    )
    assert result["document_id"] is not None

    listed = client.get("/api/documents/tax-documents")
    rows = listed.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["form_type"] == "1099-DIV"
    # DIV boxes reuse the W-2 columns: ordinary -> box1_wages,
    # qualified -> box3_ss_wages, withheld -> box2_federal_withheld.
    assert row["box1_wages"] == "1234.56"
    assert row["box3_ss_wages"] == "900.00"
    assert row["box2_federal_withheld"] == "15.00"


def _add_ledger_dividend(db, usd: str, ts: str) -> None:
    db.add(
        models.LedgerEntry(
            ts=ts,
            kind="DIVIDEND",
            ticker="VTI",
            engine="manual",
            usd=usd,
            shares="10",
            pnl="0.00",
            ref_id="",
        )
    )
    # Committed so the request session (get_db's own SessionLocal) sees it.
    db.commit()


def test_commit_1099_div_cross_checks_ledger_dividends(
    client: TestClient, monkeypatch
) -> None:
    """The DIV cross-check fires only on a mismatch greater than a cent."""
    from api.database import SessionLocal

    _login(client)

    # Ledger: 1234.56 of 2025 dividends (plus a 2024 entry that must not
    # count for the 2025 cross-check).
    with SessionLocal() as db:
        _add_ledger_dividend(db, "1234.56", "2025-06-15T00:00:00+00:00")
        _add_ledger_dividend(db, "50.00", "2024-06-15T00:00:00+00:00")

    # Matching ordinary dividends: no cross-check warning.
    matching = _commit_1099(
        client,
        monkeypatch,
        _good_1099_div(),
        text=TAX_1099_DIV_TEXT,
        filename="1099-div-ok.txt",
    )
    cross_checks = [
        warning
        for warning in matching["warnings"]
        if "differ from the ledger" in warning
    ]
    assert cross_checks == []

    # Sub-cent difference (0.005 quantizes the reported figure to 1234.56):
    # still no warning.
    sub_cent = _good_1099_div().model_copy(update={"ordinary_dividends": "1234.555"})
    sub_cent_result = _commit_1099(
        client,
        monkeypatch,
        sub_cent,
        text=TAX_1099_DIV_TEXT,
        filename="1099-div-subcent.txt",
    )
    assert (
        [
            warning
            for warning in sub_cent_result["warnings"]
            if "differ from the ledger" in warning
        ]
        == []
    )

    # Mismatch greater than a cent: the warning mentions both amounts.
    mismatched = _good_1099_div().model_copy(update={"ordinary_dividends": "1300.00"})
    mismatch_result = _commit_1099(
        client,
        monkeypatch,
        mismatched,
        text=TAX_1099_DIV_TEXT,
        filename="1099-div-bad.txt",
    )
    cross_check = [
        warning
        for warning in mismatch_result["warnings"]
        if "differ from the ledger" in warning
    ]
    assert len(cross_check) == 1
    assert "$1,300.00" in cross_check[0]
    assert "$1,234.56" in cross_check[0]
    assert "2025" in cross_check[0]


def test_commit_1099_div_missing_ledger_year_warns_zero(
    client: TestClient, monkeypatch
) -> None:
    """A year with no DIVIDEND entries sums to zero: any dividends warn."""
    _login(client)
    result = _commit_1099(
        client,
        monkeypatch,
        _good_1099_div(),
        text=TAX_1099_DIV_TEXT,
        filename="1099-div-noledger.txt",
    )
    cross_check = [
        warning
        for warning in result["warnings"]
        if "differ from the ledger" in warning
    ]
    assert len(cross_check) == 1
    assert "$0.00" in cross_check[0]


def test_commit_w2_and_1099_same_year_issuer_coexist(
    client: TestClient, monkeypatch
) -> None:
    """Same year + issuer, W-2 then 1099-DIV: two distinct rows."""
    from api.database import SessionLocal

    _login(client)

    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(_good_w2()))
    w2_commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "w2.txt",
            "content_type": "text/plain",
            "text": W2_TEXT,
            "kind": "w2",
        },
    )
    assert w2_commit.status_code == 201, w2_commit.text

    # Same issuer as the W-2 above: without the (tax_year, issuer,
    # form_type) constraint the second commit would collide.
    same_issuer_div = _good_1099_div().model_copy(update={"payer": "ACME ROBOTICS INC"})
    div_commit = _commit_1099(
        client,
        monkeypatch,
        same_issuer_div,
        text=TAX_1099_DIV_TEXT,
        filename="1099-div.txt",
    )
    assert div_commit["document_id"] is not None
    assert div_commit["document_id"] != w2_commit.json()["document_id"]

    listed = client.get("/api/documents/tax-documents")
    rows = listed.json()
    assert len(rows) == 2
    forms = {row["form_type"] for row in rows}
    assert forms == {"W-2", "1099-DIV"}

    # Re-committing the W-2 updates the W-2 row only — the 1099 row is never
    # touched by a W-2 commit and vice versa.
    updated_w2 = _good_w2().model_copy(update={"box2_federal_withheld": "13000.00"})
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(updated_w2))
    again = client.post(
        "/api/documents/commit",
        json={
            "filename": "w2-v2.txt",
            "content_type": "text/plain",
            "text": W2_TEXT,
            "kind": "w2",
        },
    )
    assert again.status_code == 201, again.text
    assert again.json()["document_id"] == w2_commit.json()["document_id"]

    with SessionLocal() as db:
        tax_rows = db.query(models.TaxDocument).all()
        assert len(tax_rows) == 2
        by_form = {row.form_type: row for row in tax_rows}
        assert by_form["W-2"].box2_federal_withheld == Decimal("13000.00")
        assert by_form["1099-DIV"].box1_wages == Decimal("1234.56")


def test_commit_1099_twice_upserts_same_form(
    client: TestClient, monkeypatch
) -> None:
    """A re-committed 1099 updates the same (year, issuer, form_type) row."""
    from api.database import SessionLocal

    _login(client)
    first = _commit_1099(
        client,
        monkeypatch,
        _good_1099_int(),
        text=TAX_1099_INT_TEXT,
        filename="1099-int.txt",
    )
    updated = _good_1099_int().model_copy(update={"interest_income": "500.00"})
    second = _commit_1099(
        client,
        monkeypatch,
        updated,
        text=TAX_1099_INT_TEXT,
        filename="1099-int-v2.txt",
    )
    assert second["document_id"] == first["document_id"]

    with SessionLocal() as db:
        rows = db.query(models.TaxDocument).all()
        assert len(rows) == 1
        assert rows[0].form_type == "1099-INT"
        assert rows[0].box1_wages == Decimal("500.00")


def test_mortgage_statements_list_newest_first(
    client: TestClient, monkeypatch
) -> None:
    _login(client)
    statement = LoanFields(
        lender="PIEDMONT MORTGAGE",
        loan_number="PM-99001",
        statement_date="2026-11-01",
        due_day=1,
        total_payment="1850.00",
        principal="900.00",
        interest="650.00",
        escrow="300.00",
        remaining_balance="240000.00",
        interest_rate_percent="6.5000",
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(statement))
    committed = client.post(
        "/api/documents/commit",
        json={
            "filename": "mortgage.txt",
            "content_type": "text/plain",
            "text": "Mortgage statement",
            "kind": "mortgage",
        },
    )
    assert committed.status_code == 201, committed.text

    listed = client.get("/api/documents/mortgage-statements")
    assert listed.status_code == 200
    rows = listed.json()
    assert len(rows) == 1
    assert rows[0]["lender"] == "PIEDMONT MORTGAGE"
    assert rows[0]["statement_date"] == "2026-11-01"
    assert rows[0]["total_payment"] == "1850.00"
    assert rows[0]["remaining_balance"] == "240000.00"
    assert rows[0]["interest_rate_percent"] == "6.5000"


def test_mortgage_statement_delete_removes_the_row(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zg: the statements table was insert-only — the audit-row delete
    kept it alive forever. The new DELETE removes the row itself."""
    _login(client)
    statement = LoanFields(
        lender="PIEDMONT MORTGAGE",
        loan_number="PM-99001",
        statement_date="2026-11-01",
        due_day=1,
        total_payment="1850.00",
        principal="900.00",
        interest="650.00",
        escrow="300.00",
        remaining_balance="240000.00",
        interest_rate_percent="6.5000",
    )
    row = _commit_mortgage_statement(client, monkeypatch, statement, "mortgage.txt")
    deleted = client.delete(f"/api/documents/mortgage-statements/{row['id']}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"deleted": True}
    remaining = client.get("/api/documents/mortgage-statements").json()
    assert remaining == []


def test_mortgage_statement_delete_keeps_recurring_schedules(
    client: TestClient, monkeypatch
) -> None:
    """The schedule seeded from a statement lives on its own — deleting the
    statement never touches the recurring entries."""
    _login(client)
    statement = LoanFields(
        lender="PIEDMONT MORTGAGE",
        loan_number="PM-99001",
        statement_date="2026-11-01",
        due_day=1,
        total_payment="1850.00",
        principal="900.00",
        interest="650.00",
        escrow="300.00",
        remaining_balance="240000.00",
        interest_rate_percent="6.5000",
    )
    row = _commit_mortgage_statement(client, monkeypatch, statement, "mortgage.txt")
    suggestion = client.get(
        f"/api/documents/mortgage-statements/{row['id']}/schedule-suggestion"
    ).json()
    seeded = client.post("/api/tracker/recurring", json=suggestion)
    assert seeded.status_code == 201, seeded.text

    deleted = client.delete(f"/api/documents/mortgage-statements/{row['id']}")
    assert deleted.status_code == 200, deleted.text

    recurring = client.get("/api/tracker/recurring").json()
    assert len(recurring) == 1
    assert recurring[0]["description"] == suggestion["description"]


def test_mortgage_statement_delete_unknown_404(client: TestClient) -> None:
    _login(client)
    response = client.delete("/api/documents/mortgage-statements/9999")
    assert response.status_code == 404, response.text


def test_mortgage_statement_delete_requires_auth(client: TestClient) -> None:
    response = client.delete("/api/documents/mortgage-statements/1")
    assert response.status_code == 401


def _commit_mortgage_statement(
    client: TestClient, monkeypatch, statement: LoanFields, filename: str
) -> dict:
    """Commit one mortgage statement and return its list row (newest first)."""
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(statement))
    committed = client.post(
        "/api/documents/commit",
        json={
            "filename": filename,
            "content_type": "text/plain",
            "text": "Mortgage statement",
            "kind": "mortgage",
        },
    )
    assert committed.status_code == 201, committed.text
    listed = client.get("/api/documents/mortgage-statements")
    assert listed.status_code == 200
    rows = listed.json()
    assert len(rows) >= 1
    return rows[0]


def test_mortgage_schedule_suggestion_seeds_payment_payload(
    client: TestClient, monkeypatch
) -> None:
    _login(client)
    statement = LoanFields(
        lender="PIEDMONT MORTGAGE",
        loan_number="PM-99001",
        statement_date="2026-11-01",
        due_day=15,
        total_payment="1850.00",
        principal="900.00",
        interest="650.00",
        escrow="300.00",
        remaining_balance="240000.00",
        interest_rate_percent="6.5000",
    )
    row = _commit_mortgage_statement(client, monkeypatch, statement, "mortgage.txt")

    response = client.get(
        f"/api/documents/mortgage-statements/{row['id']}/schedule-suggestion"
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["kind"] == "payment"
    assert "PIEDMONT MORTGAGE" in payload["description"]
    assert payload["category"] == "Mortgage"
    # Money stays a decimal string end to end.
    assert payload["amount"] == "1850.00"
    # The due day is clamped into the statement's month.
    assert payload["start_date"] == "2026-11-15"
    assert payload["cadence"] == "monthly"
    # The suggestion now carries the remaining amortization horizon (the
    # payoff plan runs the statement's rate/payment): 240k @ 6.5% @ 1850
    # amortizes in 225 months (2026-11 → 2045-03).
    assert payload["duration_months"] == 225
    assert "2026-11-01" in payload["notes"]


def test_commit_mortgage_carries_schedule_suggestion(
    client: TestClient, monkeypatch
) -> None:
    """The mortgage commit response offers the schedule-seed suggestion.

    §12.7f follow-up: the commit result now carries the suggestion (the
    same payload GET .../schedule-suggestion returns) so the confirmation
    panel can seed the schedule in one step.
    """
    _login(client)
    statement = LoanFields(
        lender="PIEDMONT MORTGAGE",
        loan_number="PM-99001",
        statement_date="2026-11-01",
        due_day=15,
        total_payment="1850.00",
        principal="900.00",
        interest="650.00",
        escrow="300.00",
        remaining_balance="240000.00",
        interest_rate_percent="6.5000",
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(statement))
    committed = client.post(
        "/api/documents/commit",
        json={
            "filename": "mortgage.txt",
            "content_type": "text/plain",
            "text": "Mortgage statement",
            "kind": "mortgage",
        },
    )
    assert committed.status_code == 201, committed.text
    body = committed.json()
    suggestion = body["schedule_suggestion"]
    assert suggestion is not None
    assert suggestion["kind"] == "payment"
    assert "PIEDMONT MORTGAGE" in suggestion["description"]
    assert suggestion["category"] == "Mortgage"
    assert suggestion["amount"] == "1850.00"
    assert suggestion["start_date"] == "2026-11-15"
    assert suggestion["cadence"] == "monthly"
    assert suggestion["duration_months"] == 225
    # The committed statement id matches the suggestion's source statement.
    assert body["document_id"] is not None


def test_commit_mortgage_without_total_payment_has_no_suggestion(
    client: TestClient, monkeypatch
) -> None:
    """A statement without a usable payment carries no schedule suggestion."""
    _login(client)
    statement = LoanFields(
        lender="PIEDMONT MORTGAGE",
        loan_number="PM-99001",
        statement_date="2026-11-01",
        due_day=15,
        total_payment=None,
        principal=None,
        interest=None,
        escrow=None,
        remaining_balance=None,
        interest_rate_percent=None,
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(statement))
    committed = client.post(
        "/api/documents/commit",
        json={
            "filename": "mortgage-no-payment.txt",
            "content_type": "text/plain",
            "text": "Mortgage statement",
            "kind": "mortgage",
        },
    )
    assert committed.status_code == 201, committed.text
    assert committed.json()["schedule_suggestion"] is None


def test_commit_w2_has_no_schedule_suggestion(
    client: TestClient, monkeypatch
) -> None:
    """Non-mortgage kinds never carry a schedule suggestion."""
    _login(client)
    w2 = W2Fields(
        employer="ACME ROBOTICS INC",
        ein="12-3456789",
        tax_year=2025,
        box1_wages="85000.00",
        box2_federal_withheld="12000.00",
        box3_ss_wages="85000.00",
        box4_ss_tax="5270.00",
        box5_medicare_wages="85000.00",
        box6_medicare_tax="1232.50",
        box16_state_wages="85000.00",
        box17_state_tax="3400.00",
        state="GA",
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(w2))
    committed = client.post(
        "/api/documents/commit",
        json={
            "filename": "w2.txt",
            "content_type": "text/plain",
            "text": "W-2",
            "kind": "w2",
        },
    )
    assert committed.status_code == 201, committed.text
    assert committed.json()["schedule_suggestion"] is None


def test_mortgage_schedule_suggestion_clamps_out_of_range_due_day(
    client: TestClient, monkeypatch
) -> None:
    _login(client)
    statement = LoanFields(
        lender="PIEDMONT MORTGAGE",
        loan_number="PM-99002",
        statement_date="2026-02-01",
        due_day=40,
        total_payment="1850.00",
    )
    row = _commit_mortgage_statement(client, monkeypatch, statement, "mortgage-b.txt")

    response = client.get(
        f"/api/documents/mortgage-statements/{row['id']}/schedule-suggestion"
    )
    assert response.status_code == 200, response.text
    # Due day 40 clamps to the 31st of the statement month (February).
    assert response.json()["start_date"] == "2026-02-28"


def test_mortgage_schedule_suggestion_requires_total_payment(
    client: TestClient, monkeypatch
) -> None:
    _login(client)
    statement = LoanFields(
        lender="PIEDMONT MORTGAGE",
        loan_number="PM-99003",
        statement_date="2026-11-01",
        due_day=1,
        total_payment=None,
    )
    row = _commit_mortgage_statement(client, monkeypatch, statement, "mortgage-c.txt")

    response = client.get(
        f"/api/documents/mortgage-statements/{row['id']}/schedule-suggestion"
    )
    assert response.status_code == 422, response.text
    assert "no total payment" in response.json()["detail"]


def test_mortgage_fields_accept_the_lender_name_alias() -> None:
    """§12.7zxd → §12.7zxf: the LLM intermittently emits ``lender_name``
    instead of ``lender`` — the reconciler's alias table maps it (the
    per-kind model validator that used to own this is retired; the alias
    family is keyed by target field and shared across kinds), never failing
    the whole extraction on a renamed key (the fail-safe never emits
    partials)."""
    reconciled, repairs = process_doc_service._reconcile_shape(
        {
            "lender_name": "Navy Federal Credit Union",
            "loan_number": "430016189022-94",
            "statement_date": "2025-10-11",
            "due_day": 11,
            "total_payment": "1857.79",
            "interest": "0.00",
            "remaining_balance": "21728.61",
            "interest_rate_percent": "4.79",
        },
        LoanFields,
    )
    fields = LoanFields.model_validate(reconciled)
    assert fields.lender == "Navy Federal Credit Union"
    assert fields.total_payment == Decimal("1857.79")
    assert fields.interest == Decimal("0.00")
    assert any("lender_name" in r for r in repairs)
    # A lender the model emitted correctly stays untouched.
    direct, direct_repairs = process_doc_service._reconcile_shape(
        {"lender": "PIEDMONT MORTGAGE", "loan_number": "PM-1"},
        LoanFields,
    )
    assert direct["lender"] == "PIEDMONT MORTGAGE"
    assert direct_repairs == []


def test_mortgage_prompt_names_the_consumer_loan_bill_amounts() -> None:
    """§12.7zxd: the statement's own amount wording rides the prompt — the
    bare field descriptions left the model guessing null for the
    'Regular Monthly Payment' / 'Current Year Interest Paid' lines a
    consumer-loan bill prints. §12.7zpq (slice B): the prompt names the
    LOAN family (mortgage/auto/student/card) and the ``loan_type``
    capture."""
    prompt = mortgage_prompt()
    assert "Regular Monthly Payment" in prompt
    assert "Current Year Interest Paid" in prompt
    # §12.7zpq: the family wording + the loan_type contract.
    assert "loan family" in prompt
    assert "loan_type" in prompt
    # The money-encoding convention survives the addition.
    assert "decimal string" in prompt


def test_coerce_mortgage_normalizes_the_loan_type() -> None:
    """§12.7zpq (slice B): the loan family normalizes deterministically —
    a case/whitespace variant reads as that kind; an unknown word
    degrades to the "mortgage" default (the extraction never fails). The
    construction goes through ``model_validate`` because the LLM's raw
    string is untrusted input — the ``Literal`` narrows the validated
    model, not the coerce path."""
    known = process_doc_service._coerce_mortgage(
        LoanFields.model_validate({"lender": "NFCU", "loan_type": "Auto"})
    )
    assert known.loan_type == "auto"
    spaced = process_doc_service._coerce_mortgage(
        LoanFields.model_validate({"lender": "FedLoan", "loan_type": " student "})
    )
    assert spaced.loan_type == "student"
    unknown = process_doc_service._coerce_mortgage(
        LoanFields.model_validate({"lender": "Servicer", "loan_type": "boat"})
    )
    assert unknown.loan_type == "mortgage"
    # The default never ships empty.
    assert LoanFields(lender="X").loan_type == "mortgage"


def test_commit_records_the_loan_type(client: TestClient, monkeypatch) -> None:
    """§12.7zpq (slice B): the committed statement row carries the
    extracted family — the list response ships ``loan_type`` (an auto
    loan's statement reads "auto", not a silent mortgage)."""
    _login(client)
    monkeypatch.setattr(
        ai_extract,
        "extract_structured",
        _fake_extract(LoanFields(lender="Auto Finance", loan_type="auto")),
    )
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "auto-loan-stmt.txt",
            "content_type": "text/plain",
            "text": "Auto loan statement from Auto Finance",
            "kind": "mortgage",
        },
    )
    assert commit.status_code == 201, commit.text
    listed = client.get("/api/documents/mortgage-statements")
    assert listed.status_code == 200
    row = next(
        item for item in listed.json() if item["lender"] == "Auto Finance"
    )
    assert row["loan_type"] == "auto"


def test_mortgage_prompt_names_the_paid_last_month_breakdown() -> None:
    """§12.7zxl: the user's NFCU statement prints its past-payments
    breakdown as a "Paid Last Month" / "Paid Year to Date" table (per
    component: Principal / Interest / Escrow / Fees / Total) — the map's
    heading + feed text must name that shape and spell out the column →
    field mapping, so the extraction fills principal / interest / escrow /
    total instead of shipping empty rows (the reported bug: statement 46's
    rows had money in the wrong columns). §12.7zvw: the last-month legs
    ride their true names (``principal`` / ``interest``)."""
    prompt = mortgage_prompt()
    assert "Past Payments Breakdown" in prompt
    assert "Paid Last Month" in prompt
    assert "Paid Year to Date" in prompt
    # The column → field mapping + the empty-list rule.
    assert "principal" in prompt
    assert "interest" in prompt
    assert "ytd_interest" in prompt
    assert "EMPTY list" in prompt


def test_mortgage_prompt_names_the_ytd_and_activity_sections() -> None:
    """§12.7zxn: the NewRez statement prints BOTH breakdown columns —
    "Paid Last Month" AND "Paid Year to Date" (the user: "you can see the
    YTD is 17,935.77 and it's ignoring that") — plus a Transaction
    Activity ledger and an Account Information maturity date. The map must
    name all three so the extraction fills them instead of dropping the
    YTD column and the activity lines. §12.7zvw: the YTD column's
    interest figure rides ``ytd_interest`` too."""
    prompt = mortgage_prompt()
    # The YTD column → field mapping (ytd_principal / ytd_interest /
    # ytd_escrow / ytd_total — never their own row, never the due fields).
    assert "ytd_principal" in prompt
    assert "ytd_interest" in prompt
    assert "ytd_escrow" in prompt
    assert "ytd_total" in prompt
    # The Transaction Activity section + its empty-list rule.
    assert "Transaction Activity" in prompt
    assert "activity_rows" in prompt
    # The maturity date + its section.
    assert "maturity_date" in prompt
    assert "Maturity Date" in prompt


def test_mortgage_prompt_ships_the_section_map() -> None:
    """The section map rides the prompt (render_sections) — the map's
    entries ARE the extraction contract alongside the field descriptions."""
    prompt = mortgage_prompt()
    assert "Payment Summary" in prompt
    assert "Account Summary" in prompt


# ---------------------------------------------------------------------------
# §12.7zxf — the shape reconciler: the deterministic normalization layer
# ---------------------------------------------------------------------------


def test_reconcile_shape_maps_the_servicer_name_alias() -> None:
    """§12.7zxf: the NewReZ mortgage emits ``servicer_name`` (and
    ``outstanding_principal``) instead of ``lender`` / ``remaining_balance``
    — the reconciler maps both, so the whole extraction no longer dies on a
    renamed key. Repairs ride the result for the preview's warnings."""
    reconciled, repairs = process_doc_service._reconcile_shape(
        {
            "servicer_name": "NEWREZ LLC",
            "outstanding_principal": "123169.96",
            "total_payment": "1721.52",
            "interest": "384.91",
        },
        LoanFields,
    )
    assert reconciled["lender"] == "NEWREZ LLC"
    assert reconciled["remaining_balance"] == "123169.96"
    assert any("servicer_name" in r for r in repairs)
    assert any("outstanding_principal" in r for r in repairs)


def test_reconcile_shape_never_overwrites_a_correct_field() -> None:
    """A target the model already set correctly stays untouched — the alias
    only fires when the target is absent."""
    reconciled, repairs = process_doc_service._reconcile_shape(
        {"lender": "PIEDMONT MORTGAGE", "servicer_name": "SHOULD NOT WIN"},
        LoanFields,
    )
    assert reconciled["lender"] == "PIEDMONT MORTGAGE"
    assert "servicer_name" not in reconciled
    assert repairs == []


def test_reconcile_shape_hoists_a_nested_employer() -> None:
    """§12.7zxf: a W-2's ``employer: {name, ein}`` dict is pulled onto the
    flat ``employer`` / ``ein`` fields — the fail-safe no longer dies on a
    nested container where a scalar was declared."""
    reconciled, repairs = process_doc_service._reconcile_shape(
        {
            "employer": {"name": "ACME ROBOTICS INC", "ein": "12-3456789"},
            "tax_year": 2025,
        },
        W2Fields,
    )
    assert reconciled["employer"] == "ACME ROBOTICS INC"
    assert reconciled["ein"] == "12-3456789"
    assert any("employer" in r for r in repairs)


def test_reconcile_shape_hoists_bank_transactions_and_stamps_account() -> None:
    """§12.7zxf: the combined NFCU statement's nested
    ``accounts[].transactions`` tree is flattened into ``rows``, each row's
    ``account`` stamped from its section heading — the '0 rows' escape
    closes deterministically."""
    reconciled, repairs = process_doc_service._reconcile_shape(
        {
            "accounts": [
                {
                    "account_name": "EveryDay Checking - 7077096985",
                    "transactions": [
                        {"date": "2025-12-15", "description": "Payroll", "amount": "3519.08"}
                    ],
                }
            ]
        },
        BankStatementFields,
    )
    rows = reconciled["rows"]
    assert len(rows) == 1
    assert rows[0]["account"] == "EveryDay Checking - 7077096985"
    assert rows[0]["amount"] == "3519.08"
    assert any("transaction" in r for r in repairs)


def test_reconcile_shape_flattens_box_dicts() -> None:
    """§12.7zxf: a W-2's ``boxes: {box_1_wages: …}`` dict is hoisted and
    ``box_N_x`` canonicalized to ``boxN_x``."""
    reconciled, repairs = process_doc_service._reconcile_shape(
        {
            "employer": "ACME ROBOTICS INC",
            "tax_year": 2025,
            "boxes": {"box_1_wages": "85000.00", "box_2_federal_withheld": "12000.00"},
        },
        W2Fields,
    )
    assert reconciled["box1_wages"] == "85000.00"
    assert reconciled["box2_federal_withheld"] == "12000.00"
    assert any("box_1_wages" in r for r in repairs)


def test_reconcile_and_validate_returns_the_model_and_repairs() -> None:
    """§12.7zxf: the hook returns ``(model, repairs, None)`` on a repaired
    reply — the preview rides the repairs into its warnings."""
    model, repairs, error = process_doc_service._reconcile_and_validate(
        {"servicer_name": "NEWREZ LLC", "total_payment": "1721.52", "interest": "384.91"},
        LoanFields,
    )
    assert error is None
    assert model is not None
    assert model.lender == "NEWREZ LLC"
    assert any("servicer_name" in r for r in repairs)


def test_reconcile_and_validate_reports_the_pydantic_error() -> None:
    """§12.7zxf: an unrepairable reply returns ``(None, repairs, error)`` —
    the corrective retry feeds the error back as its second chance."""
    model, _repairs, error = process_doc_service._reconcile_and_validate(
        {"totally_wrong_key": "x"},
        LoanFields,
    )
    assert model is None
    assert error is not None
    assert "lender" in error


def test_extract_fields_surfaces_shape_repairs_as_warnings(monkeypatch) -> None:
    """§12.7zxf: the preview's warnings carry the reconciler's repairs, so
    the user sees what was fixed rather than a silent correction."""
    def _repairing(parsed, schema_model):
        return process_doc_service._reconcile_and_validate(
            {"servicer_name": "NEWREZ LLC", "total_payment": "1721.52", "interest": "384.91"},
            schema_model,
        )

    def _run(prompt, schema_model, *, context="", model=None, timeout=None, reconcile=None):
        value, repairs, _error = _repairing({}, schema_model)
        return ai_extract.ExtractResult(value, None, repairs)

    monkeypatch.setattr(ai_extract, "extract_structured", _run)
    _coerced, warnings = process_doc_service._extract_fields("mortgage", "stmt text")
    assert any("Shape repair" in w for w in warnings)
    assert any("servicer_name" in w for w in warnings)


def test_mortgage_schedule_suggestion_unknown_statement_404(
    client: TestClient,
) -> None:
    _login(client)
    response = client.get(
        "/api/documents/mortgage-statements/999/schedule-suggestion"
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Mortgage statement not found"


def test_mortgage_schedule_suggestion_requires_auth(client: TestClient) -> None:
    assert (
        client.get("/api/documents/mortgage-statements/1/schedule-suggestion").status_code
        == 401
    )
    _login(client)
    bad_kind = client.post(
        "/api/documents/preview",
        json={
            "filename": "x.txt",
            "text": "anything",
            "kind": "kitchen-sink",
        },
    )
    assert bad_kind.status_code == 422

    bad_commit_kind = client.post(
        "/api/documents/commit",
        json={"filename": "x.txt", "text": "anything", "kind": "nope"},
    )
    assert bad_commit_kind.status_code == 422

    blank_filename = client.post(
        "/api/documents/preview",
        json={"filename": "   ", "text": "anything"},
    )
    # The schema min_length passes but the service strips it to blank.
    assert blank_filename.status_code == 400

    missing_filename = client.post(
        "/api/documents/preview", json={"text": "anything"}
    )
    assert missing_filename.status_code == 422


def test_preview_llm_failure_maps_to_400(client: TestClient, monkeypatch) -> None:
    _login(client)

    def _fail(prompt, schema_model, *, context="", model=None, timeout=None, reconcile=None):
        return ai_extract.ExtractResult(None, "Fail-safe: URLError - down")

    monkeypatch.setattr(ai_extract, "extract_structured", _fail)
    response = client.post(
        "/api/documents/preview",
        json={"filename": "w2.txt", "text": W2_TEXT},
    )
    assert response.status_code == 400, response.text
    assert "Extraction failed" in response.json()["detail"]


def test_preview_rejects_oversized_text(client: TestClient) -> None:
    _login(client)
    # MAX_DOCUMENT_TEXT_CHARS is enforced by the request schema itself.
    response = client.post(
        "/api/documents/preview",
        json={
            "filename": "big.txt",
            "text": "x" * (process_doc_service.MAX_TEXT_CHARS + 1),
        },
    )
    assert response.status_code == 422, response.text
    assert "at most 400000 characters" in response.text

    # Just inside the schema bound, an empty non-PDF upload is a 400 error.
    too_small = client.post(
        "/api/documents/preview",
        json={"filename": "blank.txt", "content_type": "text/plain"},
    )
    assert too_small.status_code == 400, too_small.text
    assert "Provide document text" in too_small.json()["detail"]


# ---------------------------------------------------------------------------
# §11.5a — edited fields before commit
# ---------------------------------------------------------------------------


def _commit_with_fields(
    client: TestClient,
    monkeypatch,
    *,
    kind: str,
    text: str,
    filename: str,
    fields: dict,
    extract_value=None,
):
    """Commit with an edited ``fields`` object; the LLM extractor is patched
    with a counter so tests can prove it is skipped on the edited path."""
    calls = {"count": 0}
    original = ai_extract.extract_structured

    def counting_extract(prompt, schema_model, *, context="", model=None, timeout=None, reconcile=None):
        calls["count"] += 1
        return original(prompt, schema_model, context=context, model=model, timeout=timeout)

    monkeypatch.setattr(ai_extract, "extract_structured", counting_extract)
    response = client.post(
        "/api/documents/commit",
        json={
            "filename": filename,
            "content_type": "text/plain",
            "text": text,
            "kind": kind,
            "fields": fields,
        },
    )
    return response, calls


def test_commit_edited_fields_persists_and_skips_llm(
    client: TestClient, monkeypatch
) -> None:
    """Edited fields persist verbatim (coerced), the audit row keeps the raw
    fingerprint, and the LLM extractor is never called."""
    from api.database import SessionLocal

    _login(client)
    edited = _good_w2().model_dump(mode="json")
    edited["employer"] = "ACME CORP"
    edited["box1_wages"] = "90000.00"
    response, calls = _commit_with_fields(
        client,
        monkeypatch,
        kind="w2",
        text=W2_TEXT,
        filename="w2-edited.txt",
        fields=edited,
    )
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["status"] == "committed"
    assert result["document_id"] is not None
    assert calls["count"] == 0

    with SessionLocal() as db:
        rows = db.query(models.TaxDocument).all()
        assert len(rows) == 1
        assert rows[0].issuer == "ACME CORP"
        assert rows[0].box1_wages == Decimal("90000.00")
        audit = db.query(models.DocumentImport).one()
        assert audit.source_sha256  # fingerprint from the raw/text, not fields
        assert audit.kind == "w2"


def test_commit_edited_fields_re_run_warnings(client: TestClient, monkeypatch) -> None:
    """The edited path runs the same deterministic warnings chain: an
    inconsistent Box 4 (SS tax) still flags on commit."""
    _login(client)
    edited = _good_w2().model_dump(mode="json")
    edited["box4_ss_tax"] = "6000.00"
    response, _calls = _commit_with_fields(
        client,
        monkeypatch,
        kind="w2",
        text=W2_BAD_SS_TAX_TEXT,
        filename="w2-badss.txt",
        fields=edited,
    )
    assert response.status_code == 201, response.text
    warnings = response.json()["warnings"]
    assert any("Box 4" in warning or "SS" in warning for warning in warnings), warnings


def test_commit_edited_fields_missing_key_is_422(client: TestClient, monkeypatch) -> None:
    """A fields object missing a required key fails validation with 422."""
    _login(client)
    edited = _good_w2().model_dump(mode="json")
    del edited["employer"]
    response, _calls = _commit_with_fields(
        client,
        monkeypatch,
        kind="w2",
        text=W2_TEXT,
        filename="w2-missing.txt",
        fields=edited,
    )
    assert response.status_code == 422, response.text
    assert "Invalid edited fields" in response.json()["detail"]


def test_commit_edited_bank_account_only(
    client: TestClient, monkeypatch
) -> None:
    """Bank statements commit through the edited path with only the account
    changed; the rows still go through dedupe/batch (batch_id present)."""
    from api.database import SessionLocal

    _login(client)
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(
                date="2026-01-15",
                description="ACME PAYROLL",
                amount="2500.00",
                running_balance="3500.00",
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    response, calls = _commit_with_fields(
        client,
        monkeypatch,
        kind="bank_statement",
        text="Bank statement for January 2026",
        filename="statement-edited.txt",
        fields={"account": "savings", "rows": bank.model_dump(mode="json")["rows"]},
    )
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["imported"] == 1
    assert result["batch_id"] is not None
    assert calls["count"] == 0
    with SessionLocal() as db:
        batch = db.get(models.ImportBatch, result["batch_id"])
        assert batch is not None
        assert batch.account == "savings"


def test_commit_edited_bank_carries_ending_balance(
    client: TestClient, monkeypatch
) -> None:
    """§12.7ze: the review UI's edited-fields commit must carry the
    preview's ending-balance summary fields — the client dropped them
    (only ``account`` + ``rows``), so a BOA statement (balance printed
    ONLY in its summary block) stored NO balance on the account."""
    from api.database import SessionLocal
    from api.models import Account

    _login(client)
    bank = BankStatementFields(
        account="3340 2895 5110",
        rows=[
            BankRow(
                date="2026-01-02",
                description='Zelle payment from SELAMAWIT G TEKESTE for "rent"',
                amount="2000.00",
            ),
        ],
        ending_balance="2532.23",
        ending_balance_date="2026-01-06",
        account_type="Adv Plus Banking",
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    response, calls = _commit_with_fields(
        client,
        monkeypatch,
        kind="bank_statement",
        text="Bank statement",
        filename="boa-edited.txt",
        fields={
            "account": "3340 2895 5110",
            "rows": bank.model_dump(mode="json")["rows"],
            "ending_balance": "2532.23",
            "ending_balance_date": "2026-01-06",
            "account_type": "Adv Plus Banking",
        },
    )
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["imported"] == 1
    assert calls["count"] == 0
    with SessionLocal() as db:
        txn = (
            db.query(models.Transaction)
            .where(models.Transaction.import_batch_id == result["batch_id"])
            .first()
        )
        assert txn is not None
        assert txn.account_id is not None
        account = db.get(Account, txn.account_id)
        assert account is not None
        assert account.balance is not None
        assert str(account.balance) == "2532.23"
        assert account.balance_as_of is not None
        assert account.balance_as_of.isoformat() == "2026-01-06"


def test_commit_edited_1099_div_still_cross_checks(
    client: TestClient, monkeypatch
) -> None:
    """The edited 1099-DIV path still fires the ledger-dividend warning."""
    from api.database import SessionLocal

    _login(client)
    db = SessionLocal()
    _add_ledger_dividend(db, "1234.56", "2025-06-15T00:00:00+00:00")
    db.commit()
    db.close()

    edited = _good_1099_div().model_dump(mode="json")
    edited["ordinary_dividends"] = "1300.00"
    response, calls = _commit_with_fields(
        client,
        monkeypatch,
        kind="tax_1099",
        text=TAX_1099_DIV_TEXT,
        filename="1099-div-edited.txt",
        fields=edited,
    )
    assert response.status_code == 201, response.text
    warnings = response.json()["warnings"]
    assert any("differ from the ledger" in warning for warning in warnings), warnings
    assert calls["count"] == 0


def test_commit_without_fields_re_extracts(client: TestClient, monkeypatch) -> None:
    """Regression: fields null keeps the original re-extract-from-bytes path
    and calls the LLM extractor exactly once."""
    _login(client)
    monkeypatch.setattr(
        ai_extract, "extract_structured", _fake_extract(_good_w2())
    )
    response = client.post(
        "/api/documents/commit",
        json={
            "filename": "w2-noedit.txt",
            "content_type": "text/plain",
            "text": W2_TEXT,
            "kind": "w2",
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "committed"

# ---------------------------------------------------------------------------
# §12.2 — bank account-label fallback + bank prompt sign guidance
# ---------------------------------------------------------------------------

#: Realistic BOA eStmt text: legal boilerplate mentioning the account
#: keywords appears BEFORE the account-number line, so the keyword scan
#: alone would grab the wrong line.
BOA_STATEMENT_TEXT = (
    "Bank of America eStatement\n"
    "Learn more about spending, saving and budgeting on the go —\n"
    "credit cards stored within a digital wallet.\n"
    "Enjoy free online banking with an eligible U.S. checking or savings\n"
    "account.\n"
    "\n"
    "Account Number:   3340    2895   5110\n"
    "For the statement period December 7, 2025 - January 6, 2026\n"
)


def test_suggest_account_label_prefers_account_number_line() -> None:
    """The account-number line wins over earlier keyword/boilerplate lines."""
    label = suggest_account_label("eStmt_2026-01-06.pdf", BOA_STATEMENT_TEXT)
    # Whitespace is collapsed to single spaces; the rest is verbatim.
    assert label == "Account Number: 3340 2895 5110"
    assert "3340" in label and "5110" in label


def test_suggest_account_label_matches_hash_spelling() -> None:
    """``Account#`` / ``Account #`` (no colon) are matched too."""
    assert (
        suggest_account_label("n.pdf", "Monthly summary\nAccount# 7077096985\n")
        == "Account# 7077096985"
    )
    assert (
        suggest_account_label("n.pdf", "Account # 3097190072\n")
        == "Account # 3097190072"
    )


def test_suggest_account_label_keyword_line_fallback() -> None:
    """Without an account-number line, the first keyword line is used."""
    text = (
        "Monthly statement\n"
        "Navy Federal Credit Union\n"
        "\n"
        "  EveryDay   Checking \n"
        "APY on savings grows with your balance.\n"
    )
    label = suggest_account_label("statement.txt", text)
    assert label == "EveryDay Checking"


#: The page-1/page-2 lines of a Navy Federal combined statement
#: (`*_STMSSCM.pdf`) that matter to the account-label fallback: the
#: deposit-voucher header row, a bare ``Checking`` column heading, a
#: date-bearing transaction line, and the per-account section headings.
NAVY_COMBINED_TEXT = (
    "DEPOSIT VOUCHER\n"
    "ACCOUNT NUMBER ACCOUNT TYPE AMOUNT ENCLOSED\n"
    "Summary of your deposit accounts\n"
    "Statement Period\n"
    "7077096985            $0.00        $8,829.56\n"
    "3097190072       $10,860.58       $12,291.48\n"
    "Checking \n"
    "Savings \n"
    "Statement of Account\n"
    "EveryDay Checking \n"
    "Membership Savings \n"
    "12-15 Transfer To Checking\n"
    "EveryDay Checking - 7077096985 \n"
    "Membership Savings - 3097190072 \n"
)


def test_suggest_account_label_skips_the_voucher_header_row() -> None:
    """Navy's deposit-voucher header is not an account line.

    ``ACCOUNT NUMBER ACCOUNT TYPE AMOUNT ENCLOSED`` matches the label
    pattern's words but carries no number after the label, so it must not
    become the account label. The keyword scan then prefers the section
    heading that includes the account number over the bare ``Checking``
    heading and the date-bearing ``12-15 Transfer To Checking`` row.
    """
    label = suggest_account_label("2026-01-11_STMSSCM.pdf", NAVY_COMBINED_TEXT)
    assert label == "EveryDay Checking - 7077096985"


def test_suggest_account_label_voucher_header_alone_falls_back() -> None:
    """A statement with only the voucher header labels from its filename."""
    assert (
        suggest_account_label(
            "combined.pdf",
            "ACCOUNT NUMBER ACCOUNT TYPE AMOUNT ENCLOSED\n"
            "ACCOUNT NUMBER ACCOUNT TYPE AMOUNT ENCLOSED\n",
        )
        == "combined"
    )


def test_suggest_account_label_filename_stem_fallback() -> None:
    """No text lines at all: the filename stem (extension stripped)."""
    assert (
        suggest_account_label("navy-checking-2026-11.csv", "")
        == "navy-checking-2026-11"
    )
    # Extensionless names keep the full name; dotted names strip only the
    # final extension; Windows separators and a bare path tail work too.
    assert suggest_account_label("Monthly Statement", "") == "Monthly Statement"
    assert suggest_account_label("a.b.txt", "") == "a.b"
    assert suggest_account_label("folder/statement.pdf", "") == "statement"


def test_suggest_account_label_handles_crlf_and_blank_lines() -> None:
    """CRLF endings and blank lines are handled in both scans."""
    text = (
        "Some header\r\n"
        "\r\n"
        "Your   savings   account\r\n"
        "\r\n"
        "\n"
        "Account number: 3340 2895 5110\r\n"
    )
    assert (
        suggest_account_label("stmt.pdf", text)
        == "Account number: 3340 2895 5110"
    )
    assert suggest_account_label("stmt.pdf", "Your   savings   account\r\n") == (
        "Your savings account"
    )


def test_suggest_account_label_truncates_to_eighty_chars() -> None:
    """Both text-derived labels and filename stems cap at 80 characters."""
    label = suggest_account_label(
        "n.pdf", "Account Number: " + "9" * 200 + "\n"
    )
    assert len(label) == process_doc_service.ACCOUNT_LABEL_MAX_CHARS == 80
    stem = suggest_account_label("x" * 200 + ".pdf", "")
    assert len(stem) == 80


def test_suggest_account_label_empty_everything_returns_empty_string() -> None:
    assert suggest_account_label("", "") == ""
    assert suggest_account_label(".pdf", "") == ""


def test_bank_prompt_documents_credit_card_sign_convention() -> None:
    """Credit-card guidance: purchases negative, payments positive (§12.7zw:
    the convention stays in the prompt; the field semantics ride the
    schema's field descriptions)."""
    prompt = process_doc_service.bank_prompt()
    assert "NEGATIVE" in prompt
    assert "POSITIVE" in prompt
    assert "Purchases and Adjustments" in prompt


def test_bank_prompt_pins_the_flat_shape_contract() -> None:
    """§12.7zxe: the flat-shape contract rides the prompt — a combined
    multi-account statement's two columns once tempted the model into a
    nested ``institution``/``statement`` shape with zero rows; the
    explicit top-level-field sentence keeps it on the schema's shape."""
    prompt = process_doc_service.bank_prompt()
    # The contract names BOTH top-level fields + forbids the nesting.
    assert '"account"' in prompt
    assert '"rows"' in prompt
    assert "Do NOT nest" in prompt
    assert "BankRow" in prompt


# ---------------------------------------------------------------------------
# §12.7zw — canonical items: the field descriptions ARE the extraction contract
# ---------------------------------------------------------------------------


def test_bank_row_schema_describes_the_item_semantics() -> None:
    """§12.7zw: the BankRow schema's field descriptions carry the item's
    semantics (one economic event; a summary block / heading / duplicate
    echo is NOT an instance) — they ride ``model_json_schema()`` into the
    LLM's format, so the ghost suppression is the SHAPE, not a prompt
    sentence."""
    row_schema = process_doc_service.BankRow.model_json_schema()
    assert "description" in row_schema["properties"]["description"]
    assert "description" in row_schema["properties"]["amount"]
    # The duplicate-echo principle is stated on the rows field itself.
    rows_schema = process_doc_service.BankStatementFields.model_json_schema()
    rows_description = rows_schema["properties"]["rows"]["description"]
    assert "economic event" in rows_description.lower()
    assert "duplicat" in rows_description.lower()
    assert "summary" in rows_description.lower()


def test_bank_row_schema_describes_amount_sign_convention() -> None:
    """§12.7zw: the negative = debit convention + the credit-card sign
    flip ride the BankRow.amount field description."""
    schema = process_doc_service.BankRow.model_json_schema()
    description = schema["properties"]["amount"]["description"]
    assert "negative" in description.lower()
    assert "credit" in description.lower()


def test_every_kind_fields_model_carries_field_descriptions() -> None:
    """§12.7zw: every AI-filled canonical item documents its fields — the
    W-2 / 1099 / mortgage / bank-statement schemas all carry descriptions
    on their money + identity fields (the extraction contract lives in the
    schema, not the prompt)."""
    for model in (
        process_doc_service.W2Fields,
        process_doc_service.Tax1099Fields,
        process_doc_service.LoanFields,
        process_doc_service.BankStatementFields,
        process_doc_service.BankRow,
    ):
        schema = model.model_json_schema()
        described = [
            name
            for name, prop in schema.get("properties", {}).items()
            if "description" in prop
        ]
        assert described, f"{model.__name__} carries no field descriptions"


def test_bank_warnings_flags_duplicate_echo_rows() -> None:
    """§12.7zw: a row that merely duplicates an earlier row's date + amount
    + description (the bare-\"ACH\" ghost shape) is flagged — the
    deterministic guard for a missed extraction echo, so it surfaces in
    review instead of importing silently."""
    fields = BankStatementFields(
        account="Checking",
        rows=[
            BankRow(date="2026-01-05", description="ACH", amount="-6087.02"),
            BankRow(date="2026-01-05", description="ACH", amount="-6087.02"),
            BankRow(date="2026-01-06", description="COFFEE SHOP", amount="-4.50"),
        ],
    )
    warnings = process_doc_service.bank_warnings(fields)
    echo_warnings = [w for w in warnings if "duplicates an earlier row" in w]
    assert len(echo_warnings) == 1
    assert "ACH" in echo_warnings[0]


def test_bank_warnings_does_not_flag_legit_same_day_rows() -> None:
    """§12.7zw: two DIFFERENT transactions on the same day (different
    amounts/descriptions) are not echoes — the guard compares the full
    (date, amount, description) triple."""
    fields = BankStatementFields(
        account="Checking",
        rows=[
            BankRow(date="2026-01-05", description="COFFEE SHOP", amount="-4.50"),
            BankRow(date="2026-01-05", description="GAS STATION", amount="-32.10"),
            BankRow(date="2026-01-05", description="COFFEE SHOP", amount="-5.00"),
        ],
    )
    warnings = process_doc_service.bank_warnings(fields)
    assert [w for w in warnings if "duplicates an earlier row" in w] == []


def test_bank_warnings_flags_duplicate_with_unparseable_amount() -> None:
    """§12.7zw: an echo whose amount failed to parse still compares by its
    raw text — the guard never loses a duplicate to a bad amount cell."""
    fields = BankStatementFields(
        account="Checking",
        rows=[
            BankRow(date="2026-01-05", description="ACH", amount="???"),
            BankRow(date="2026-01-05", description="ACH", amount="???"),
        ],
    )
    warnings = process_doc_service.bank_warnings(fields)
    assert len([w for w in warnings if "duplicates an earlier row" in w]) == 1


def test_bank_prompt_pins_ending_balance_and_account_type() -> None:
    """§12.7ze/§12.7zf + §12.7zw: the ending-balance + account-type
    semantics moved from the prompt prose into the schema's field
    descriptions (the BOA balance lives ONLY in the summary; the
    digits-only label carries no kind keyword) — pin them THERE.
    §12.7zpq: ``BANK_MAP`` is load-bearing, so the ending-balance
    contract ALSO rides the prompt (the map's section entry) — the pin
    checks the map's wording instead of its absence."""
    prompt = process_doc_service.bank_prompt()
    # §12.7zpq: the section map names the ending-balance block's feed.
    assert "ending_balance" in prompt
    assert "never a row" in prompt
    schema = process_doc_service.BankStatementFields.model_json_schema()
    properties = schema["properties"]
    ending_description = properties["ending_balance"]["description"]
    assert "ENDING balance" in ending_description
    assert "Ending balance on January 6, 2026" in ending_description
    account_type_description = properties["account_type"]["description"]
    assert "product/type" in account_type_description.lower()


def test_preview_bank_suggests_kind_from_account_type(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zf: a digits-only BOA label ("3340 2895 5110" — no kind
    keyword) gets its kind suggestion from the statement's OWN product
    words ("Your Adv Plus Banking" → checking), so the create form shows a
    suggestion instead of forcing the user to pick manually."""
    _login(client)
    bank = BankStatementFields(
        account="Account Number: 3340 2895 5110",
        rows=[
            BankRow(
                date="2026-01-02", description="ACME PAYROLL", amount="2500.00"
            ),
        ],
        account_type="Adv Plus Banking",
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    response = client.post(
        "/api/documents/preview",
        json={
            "filename": "eStmt_2026-01-06.txt",
            "content_type": "text/plain",
            "text": "Your Adv Plus Banking\n" + BOA_STATEMENT_TEXT,
            "kind": "bank_statement",
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["account_labels"] == ["Account Number: 3340 2895 5110"]
    assert data["suggested_kinds"] == ["checking"]


def test_preview_bank_suggests_kind_from_label_keyword(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zf: a label that DOES carry a kind keyword ("Navy Federal
    Membership Savings") gets the same suggestion from the label itself —
    the per-row section headings of a combined statement."""
    _login(client)
    bank = BankStatementFields(
        account="Navy Federal Membership Savings - 3097190072",
        rows=[
            BankRow(
                date="2026-01-02", description="TRANSFER TO CHECKING",
                amount="100.00",
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    response = client.post(
        "/api/documents/preview",
        json={
            "filename": "nfcu.txt",
            "content_type": "text/plain",
            "text": "Navy Federal statement",
            "kind": "bank_statement",
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["account_labels"] == ["Navy Federal Membership Savings - 3097190072"]
    assert data["suggested_kinds"] == ["savings"]


def test_preview_bank_suggested_kinds_null_when_no_signal(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zf: a label with no kind keyword and no account_type hint gets
    a null suggestion (the form keeps its default — no false guess)."""
    _login(client)
    bank = BankStatementFields(
        account="3340 2895 5110",
        rows=[
            BankRow(
                date="2026-01-02", description="ACME PAYROLL", amount="2500.00"
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    response = client.post(
        "/api/documents/preview",
        json={
            "filename": "digits-only.txt",
            "content_type": "text/plain",
            "text": "Statement with no product words",
            "kind": "bank_statement",
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["suggested_kinds"] == [None]


def test_preview_bank_blank_account_falls_back_to_number_line(
    client: TestClient, monkeypatch
) -> None:
    """A blank extracted account is filled from the statement's
    account-number line before the fields payload is built."""
    _login(client)
    bank = BankStatementFields(
        account="",
        rows=[
            BankRow(
                date="2026-01-15", description="ACME PAYROLL", amount="2500.00"
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    response = client.post(
        "/api/documents/preview",
        json={
            "filename": "eStmt_2026-01-06.txt",
            "content_type": "text/plain",
            "text": BOA_STATEMENT_TEXT,
            "kind": "bank_statement",
        },
    )
    assert response.status_code == 200, response.text
    fields = response.json()["fields"]
    assert fields["account"] == "Account Number: 3340 2895 5110"
    # The filled account flows through the bridge identically: the row
    # status is computed for the same statement the commit will run.
    # §12.7zs: the derive stage's tags ride the status too.
    assert fields["rows_status"] == [
        {
            "duplicate": False,
            "errors": [],
            # §12.7zw-next: the derived category + its source ride the
            # status (an unruled positive payroll row falls back to Other
            # Income).
            "category": "Other Income",
            "category_source": "fallback",
            "bucket": "deposit",
            "leg": None,
            "leg_partner_line": None,
            "source_id": None,
            # §12.7zzz: the staged table's flag map rides the status.
            "flags": UNBOUND_ROW_FLAGS,
        }
    ]


def test_preview_bank_blank_account_keyword_fallback(
    client: TestClient, monkeypatch
) -> None:
    """No account-number line: the first keyword line fills the account."""
    _login(client)
    bank = BankStatementFields(account="")
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    response = client.post(
        "/api/documents/preview",
        json={
            "filename": "statement.txt",
            "content_type": "text/plain",
            "text": "EveryDay Checking\nAPY statement",
            "kind": "bank_statement",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["fields"]["account"] == "EveryDay Checking"


def test_preview_bank_non_blank_account_is_kept(client: TestClient, monkeypatch) -> None:
    """A non-blank extracted account is never overridden."""
    _login(client)
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(
                date="2026-01-15", description="ACME PAYROLL", amount="2500.00"
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    response = client.post(
        "/api/documents/preview", json=_bank_preview_body(bank)
    )
    assert response.status_code == 200, response.text
    assert response.json()["fields"]["account"] == "checking"


def test_commit_edited_fields_keeps_client_account_verbatim(
    client: TestClient, monkeypatch
) -> None:
    """The §11.5a ``fields`` commit path never overrides the client's
    account: a blank supplied account stays blank (no fallback fill), and
    a supplied account is stored verbatim even when the text carries a
    different account-number line."""
    from api.database import SessionLocal

    _login(client)
    rows = [
        BankRow(
            date="2026-01-15", description="ACME PAYROLL", amount="2500.00"
        ),
        BankRow(
            date="2026-01-16", description="BILLS", amount="-2500.00"
        ),
    ]
    blank_response, _calls = _commit_with_fields(
        client,
        monkeypatch,
        kind="bank_statement",
        text=BOA_STATEMENT_TEXT,
        filename="eStmt-blank.txt",
        fields={"account": "", "rows": [row.model_dump(mode="json") for row in rows]},
    )
    assert blank_response.status_code == 201, blank_response.text
    assert blank_response.json()["imported"] == 2
    with SessionLocal() as db:
        blank_batch = db.get(models.ImportBatch, blank_response.json()["batch_id"])
        assert blank_batch is not None
        # A blank supplied account stays blank — the preview fill never
        # reaches the edited commit path.
        assert blank_batch.account == ""

    # Distinct rows (no dedupe collision): a supplied account is stored
    # verbatim even when the text carries a different account-number line.
    supplied_response, _calls2 = _commit_with_fields(
        client,
        monkeypatch,
        kind="bank_statement",
        text=BOA_STATEMENT_TEXT,
        filename="eStmt-verbatim.txt",
        fields={
            "account": "  3340 2895 5110  ",
            "rows": [row.model_dump(mode="json") for row in rows],
        },
    )
    assert supplied_response.status_code == 201, supplied_response.text
    assert supplied_response.json()["imported"] == 2
    with SessionLocal() as db:
        supplied_batch = db.get(
            models.ImportBatch, supplied_response.json()["batch_id"]
        )
        assert supplied_batch is not None
        # Verbatim client edit (coerced only by the shared strip), not the
        # statement's full account-number line.
        assert supplied_batch.account == "3340 2895 5110"

# ---------------------------------------------------------------------------
# §11.9 — mortgage payoff planner
# ---------------------------------------------------------------------------

PLANNER_URL = "/api/documents/payments/mortgage-planner"


def _seed_statement(
    *,
    lender: str = "TEST BANK",
    statement_date: str = "2026-01-01",
    total_payment: Optional[str] = "1199.10",
    remaining_balance: Optional[str] = "200000.00",
    interest_rate_percent: Optional[str] = "6.0000",
) -> MortgageStatement:
    """Insert one mortgage statement directly; return the ORM row."""
    row = MortgageStatement(
        lender=lender,
        loan_number="PL-1",
        statement_date=date.fromisoformat(statement_date),
        total_payment=Decimal(total_payment) if total_payment is not None else None,
        remaining_balance=(
            Decimal(remaining_balance) if remaining_balance is not None else None
        ),
        interest_rate_percent=(
            Decimal(interest_rate_percent)
            if interest_rate_percent is not None
            else None
        ),
        source_sha256="d" * 64,
    )
    db = SessionLocal()
    try:
        db.add(row)
        db.commit()
        db.refresh(row)
        return row
    finally:
        db.close()


def test_mortgage_planner_requires_auth(client: TestClient) -> None:
    assert client.get(PLANNER_URL + "?statement_id=1").status_code == 401


def test_mortgage_planner_unknown_statement_404(client: TestClient) -> None:
    _login(client)
    response = client.get(PLANNER_URL + "?statement_id=999")
    assert response.status_code == 404, response.text


def test_mortgage_planner_amortizes_classic_loan(client: TestClient) -> None:
    _login(client)
    statement = _seed_statement()
    response = client.get(
        PLANNER_URL + f"?statement_id={statement.id}&months=400"
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["paid_off"] is True
    # $200k @ 6% / $1,199.10 pays off in 361 months (anchored at 2026-01).
    assert data["payoff_month"] == "2056-01"
    assert data["months"] == 400
    assert data["scheduled_payment"] == "1199.10"
    assert data["extra_principal"] == "0.00"
    assert data["monthly_rate_percent"] == "0.005000000000"
    points = data["points"]
    assert len(points) == 361
    first = points[0]
    assert first["month"] == "2026-01"
    assert first["interest"] == "1000.00"
    assert first["principal"] == "199.10"
    assert first["balance"] == "199800.90"
    assert first["paid_off"] is False
    last = points[-1]
    assert last["paid_off"] is True
    assert last["balance"] == "0.00"
    # Totals reconcile: principal sums to the balance; interest is the rest.
    principal_sum = sum(
        (Decimal(point["principal"]) for point in points), Decimal("0.00")
    )
    interest_sum = sum(
        (Decimal(point["interest"]) for point in points), Decimal("0.00")
    )
    assert principal_sum == Decimal("200000.00")
    assert Decimal(data["total_principal"]) == principal_sum
    assert Decimal(data["total_interest"]) == interest_sum
    # Every money value is a decimal string.
    for key in (
        "scheduled_payment",
        "extra_principal",
        "total_interest",
        "total_principal",
    ):
        assert isinstance(data[key], str), f"{key} must be a decimal string"
    assert data["statement"]["lender"] == "TEST BANK"


def test_mortgage_planner_extra_principal_shortens(client: TestClient) -> None:
    _login(client)
    statement = _seed_statement()
    base = client.get(PLANNER_URL + f"?statement_id={statement.id}&months=400")
    with_extra = client.get(
        PLANNER_URL
        + f"?statement_id={statement.id}&months=400&extra_principal=200.00"
    )
    assert base.status_code == 200, base.text
    assert with_extra.status_code == 200, with_extra.text
    base_data = base.json()
    extra_data = with_extra.json()
    assert extra_data["extra_principal"] == "200.00"
    assert extra_data["paid_off"] is True
    # 200/month extra pays the loan off sooner with less total interest.
    assert extra_data["payoff_month"] < base_data["payoff_month"]
    assert Decimal(extra_data["total_interest"]) < Decimal(
        base_data["total_interest"]
    )


def test_mortgage_planner_interest_only_month(client: TestClient) -> None:
    _login(client)
    # A $500 payment against $1,000 monthly interest: no principal until the
    # balance falls enough for the interest to drop below the payment.
    statement = _seed_statement(
        total_payment="500.00", remaining_balance="200000.00"
    )
    response = client.get(PLANNER_URL + f"?statement_id={statement.id}&months=3")
    assert response.status_code == 200, response.text
    data = response.json()
    first = data["points"][0]
    assert first["interest"] == "1000.00"
    assert first["principal"] == "0.00"
    assert first["balance"] == "200000.00"
    assert any("does not cover interest" in warning for warning in data["warnings"])


def test_mortgage_planner_zero_rate_loan(client: TestClient) -> None:
    _login(client)
    statement = _seed_statement(
        total_payment="1000.00",
        remaining_balance="3000.00",
        interest_rate_percent="0.0000",
    )
    response = client.get(PLANNER_URL + f"?statement_id={statement.id}")
    assert response.status_code == 200, response.text
    data = response.json()
    assert Decimal(data["monthly_rate_percent"]) == Decimal("0")
    assert data["paid_off"] is True
    assert data["payoff_month"] == "2026-03"
    assert data["total_interest"] == "0.00"
    assert data["total_principal"] == "3000.00"
    assert [point["balance"] for point in data["points"]] == [
        "2000.00",
        "1000.00",
        "0.00",
    ]


def test_mortgage_planner_missing_inputs_400(client: TestClient) -> None:
    _login(client)
    no_balance = _seed_statement(remaining_balance="0.00")
    response = client.get(PLANNER_URL + f"?statement_id={no_balance.id}")
    assert response.status_code == 400, response.text
    no_payment = _seed_statement(total_payment="0.00")
    response = client.get(PLANNER_URL + f"?statement_id={no_payment.id}")
    assert response.status_code == 400, response.text
    no_rate = _seed_statement(interest_rate_percent=None)
    response = client.get(PLANNER_URL + f"?statement_id={no_rate.id}")
    assert response.status_code == 400, response.text
    negative_extra = client.get(
        PLANNER_URL + f"?statement_id={no_rate.id}&extra_principal=-5.00"
    )
    assert negative_extra.status_code == 400, negative_extra.text
    bad_extra = client.get(
        PLANNER_URL + f"?statement_id={no_rate.id}&extra_principal=abc"
    )
    assert bad_extra.status_code == 400, bad_extra.text


def test_mortgage_planner_horizon_truncation(client: TestClient) -> None:
    _login(client)
    statement = _seed_statement()
    response = client.get(PLANNER_URL + f"?statement_id={statement.id}&months=12")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["paid_off"] is False
    assert data["payoff_month"] is None
    assert len(data["points"]) == 12
    assert any("horizon" in warning for warning in data["warnings"])
    assert client.get(
        PLANNER_URL + f"?statement_id={statement.id}&months=601"
    ).status_code == 422


# ---------------------------------------------------------------------------
# §12.7zp: the bank statement's processing stage (POST /api/documents/process)
# ---------------------------------------------------------------------------


def _create_account(client: TestClient, kind: str, label: str) -> dict:
    """Create one account and return its response row."""
    response = client.post(
        "/api/accounts",
        json={
            "institution": "Test Bank",
            "kind": kind,
            # The duplicate key is (institution, digits-only number) — an
            # empty number is one shared bucket per institution, so each
            # fixture account gets its own distinct digits.
            "account_number": str(2000 + abs(hash(label)) % 7999),
            "label": label,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _process_bank(
    client: TestClient,
    monkeypatch=None,
    *,
    fields: dict,
    kind: str = "bank_statement",
    enrich: bool = True,
) -> object:
    """POST /api/documents/process with edited fields (dry run)."""
    return client.post(
        "/api/documents/process",
        json={
            "filename": "process-statement.txt",
            "content_type": "text/plain",
            "text": "Bank statement for processing testing",
            "kind": kind,
            "fields": fields,
            "enrich": enrich,
        },
    )


def test_process_bank_returns_the_planned_shape(
    client: TestClient, monkeypatch
) -> None:
    """The dry run returns every row's final shape WITHOUT inserting.

    The plan rows carry the resolved category (the review-selected one
    wins over the merchant rules), the bucket (unbound rows fall to the
    category's bucket — §12.7zq) and no leg for a non-transfer row —
    exactly what the commit will stamp. Nothing lands in the DB (no
    batch, no transaction).
    """
    from api.database import SessionLocal

    _login(client)
    response = _process_bank(
        client,
        monkeypatch,
        fields={
            "account": "checking",
            "rows": [
                {
                    "date": "2026-01-15",
                    "description": "ACME PAYROLL",
                    "amount": "2500.00",
                    "category": "Salary",
                },
                {
                    "date": "2026-01-16",
                    "description": "COFFEE SHOP",
                    "amount": "-4.50",
                    "category": "Food & Dining",
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["importable"] == 2
    assert body["duplicates"] == 0
    assert body["transfers_created"] == 0
    assert len(body["rows"]) == 2
    payroll, coffee = body["rows"]
    # The plan's rows keep the statement's own row order (line 2 = the
    # first statement row, line 3 = the second).
    assert payroll["line"] == 2
    assert coffee["line"] == 3
    assert payroll["category"] == "Salary"
    assert coffee["category"] == "Food & Dining"
    # §12.7zq: the generic-label layer is gone — unbound rows fall to the
    # category's bucket. The statement label "checking" no longer forces
    # payment: a positive Salary row tags deposit, a negative Food &
    # Dining row tags payment.
    assert payroll["bucket"] == "deposit"
    assert coffee["bucket"] == "payment"
    assert payroll["leg"] is None
    assert payroll["leg_partner_line"] is None
    assert payroll["account_id"] is None
    assert payroll["account"] is None
    assert payroll["duplicate"] is False
    assert payroll["errors"] == []
    # The process is a dry run: nothing was inserted.
    with SessionLocal() as db:
        assert db.query(models.Transaction).count() == 0
        assert db.query(models.ImportBatch).count() == 0


def test_process_bank_flags_duplicates_and_errors(
    client: TestClient, monkeypatch
) -> None:
    """A row already recorded is flagged duplicate; a bad-date row carries
    the bridge's error (the commit would skip it)."""

    _login(client)
    # Record the row once so the process run sees it as a duplicate.
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(
                date="2026-01-15", description="ACME PAYROLL", amount="2500.00"
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    committed = client.post("/api/documents/commit", json=_bank_preview_body(bank))
    assert committed.status_code == 201, committed.text

    response = _process_bank(
        client,
        monkeypatch,
        fields={
            "account": "checking",
            "rows": [
                {
                    "date": "2026-01-15",
                    "description": "ACME PAYROLL",
                    "amount": "2500.00",
                },
                {
                    "date": "not-a-date",
                    "description": "MYSTERY CHARGE",
                    "amount": "10.00",
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["importable"] == 0
    assert body["duplicates"] == 1
    duplicate_row, bad_row = body["rows"]
    assert duplicate_row["duplicate"] is True
    assert duplicate_row["errors"] == []
    assert bad_row["duplicate"] is False
    assert bad_row["errors"] == ["Invalid or missing date"]
    assert any("not-a-date" in warning for warning in body["warnings"])


def test_process_bank_pairs_cross_account_transfer_legs(
    client: TestClient, monkeypatch
) -> None:
    """A combined statement's checking/savings transfer legs pair ACROSS
    the per-account plans — the same cross-group pairing ``pair_legs``
    applies at commit (``pair_legs``), surfaced in the plan.

    The negative leg (money leaves) is the outflow/from leg; each leg
    carries the partner's line.
    """
    from api.database import SessionLocal

    _login(client)
    checking = "EveryDay Checking - 7077096985"
    savings = "Membership Savings - 3097190072"
    response = _process_bank(
        client,
        monkeypatch,
        fields={
            "account": "Navy Federal Checking + Savings",
            "rows": [
                {
                    "date": "2025-12-15",
                    "description": "Transfer From Shares",
                    "amount": "6087.02",
                    "account": checking,
                },
                {
                    "date": "2025-12-15",
                    "description": "Transfer To Checking",
                    "amount": "-6087.02",
                    "account": savings,
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transfers_created"] == 1
    assert body["importable"] == 2
    first, second = body["rows"]
    # The checking row (line 2) is the inflow; the savings row (line 3)
    # is the outflow (money leaves the savings account).
    assert first["line"] == 2
    assert first["leg"] == "inflow"
    assert first["leg_partner_line"] == 3
    assert second["line"] == 3
    assert second["leg"] == "outflow"
    assert second["leg_partner_line"] == 2
    # The dry run inserted nothing.
    with SessionLocal() as db:
        assert db.query(models.Transaction).count() == 0


def test_process_bank_duplicate_transfer_echoes_the_original_leg(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zzz20 (the duplicate-echo gap's LEG half, the statement
    path): a re-committed statement's transfer legs are duplicates — they
    skip the pairing pass (their counterpart already carries the pair),
    so the process response ECHOES each leg's recorded direction (the
    original commit paired them) instead of leaving the legs blank."""
    from api.database import SessionLocal

    _login(client)
    checking = "EveryDay Checking - 7077096985"
    savings = "Membership Savings - 3097190072"
    bank = BankStatementFields(
        account="Navy Federal Checking + Savings",
        rows=[
            BankRow(
                date="2025-12-15",
                description="Transfer From Shares",
                amount="6087.02",
                account=checking,
            ),
            BankRow(
                date="2025-12-15",
                description="Transfer To Checking",
                amount="-6087.02",
                account=savings,
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    committed = client.post("/api/documents/commit", json=_bank_preview_body(bank))
    assert committed.status_code == 201, committed.text
    # The commit recorded the pair's legs: the checking inflow (money
    # arrives) and the savings outflow (money leaves).
    with SessionLocal() as db:
        legs = {
            tx.description: tx.direction
            for tx in db.query(models.Transaction).all()
        }
    assert legs["Transfer From Shares"] == "inflow"
    assert legs["Transfer To Checking"] == "outflow"

    # The re-committed statement: both rows are duplicates — the process
    # response ECHOES the recorded legs (the commit paired them).
    response = _process_bank(
        client,
        fields={
            "account": "Navy Federal Checking + Savings",
            "rows": [
                {
                    "date": "2025-12-15",
                    "description": "Transfer From Shares",
                    "amount": "6087.02",
                    "account": checking,
                },
                {
                    "date": "2025-12-15",
                    "description": "Transfer To Checking",
                    "amount": "-6087.02",
                    "account": savings,
                },
            ],
        },
        enrich=False,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["duplicates"] == 2
    assert body["importable"] == 0
    first, second = body["rows"]
    assert first["duplicate"] is True
    assert first["leg"] == "inflow"
    assert second["duplicate"] is True
    assert second["leg"] == "outflow"


def test_process_bank_missing_fields_is_422(client: TestClient) -> None:
    """The process payload requires the edited fields object — a missing
    ``fields`` fails like the commit's edited-fields validation."""
    _login(client)
    response = client.post(
        "/api/documents/process",
        json={
            "filename": "process-statement.txt",
            "content_type": "text/plain",
            "kind": "bank_statement",
        },
    )
    assert response.status_code == 422, response.text
    assert "Invalid edited fields" in response.json()["detail"]


def test_process_bank_rows_carry_the_edit_selected_relink(
    client: TestClient,
) -> None:
    """§12.7zp: a row carrying its own ``account_id`` (the Edit Selected
    dialog's re-link) resolves to THAT account — the bucket and the
    resolved account row follow the re-link, and the request-level
    ``account_ids`` bind loses for that row."""
    from api.database import SessionLocal

    _login(client)
    checking = _create_account(client, "checking", "Process Checking")
    savings = _create_account(client, "savings", "Process Savings")
    response = client.post(
        "/api/documents/process",
        json={
            "filename": "process-statement.txt",
            "content_type": "text/plain",
            "kind": "bank_statement",
            "fields": {
                "account": "Process Checking",
                "rows": [
                    {
                        "date": "2026-01-15",
                        "description": "ACME PAYROLL",
                        "amount": "2500.00",
                        # The row-level re-link: the row belongs to the
                        # savings account, not the statement's label.
                        "account_id": savings["id"],
                    },
                ],
                # The request-level bind for the statement's label.
                "account_ids": [checking["id"]],
            },
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    planned = body["rows"][0]
    assert planned["account_id"] == savings["id"]
    assert planned["account"] is not None
    assert planned["account"]["id"] == savings["id"]
    # Savings kind + a positive row → deposit bucket (the re-link drives
    # the derivation; §12.7zq — the sign is part of the derivation).
    assert planned["bucket"] == "deposit"
    with SessionLocal() as db:
        assert db.query(models.Transaction).count() == 0


def test_process_bank_pairs_within_a_single_account_statement(
    client: TestClient,
) -> None:
    """A single-account statement's transfer legs pair within its own
    group plan (the same pair the commit stamps), and each leg carries
    the partner's line — no cross-group pairing needed."""
    _login(client)
    response = _process_bank(
        client,
        fields={
            "account": "EveryDay Checking - 7077096985",
            "rows": [
                {
                    "date": "2025-12-15",
                    "description": "Transfer From Shares",
                    "amount": "6087.02",
                },
                {
                    "date": "2025-12-15",
                    "description": "Transfer To Checking",
                    "amount": "-6087.02",
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transfers_created"] == 1
    first, second = body["rows"]
    # The positive leg is the inflow (money arrives); each leg carries the
    # partner's line.
    assert first["leg"] == "inflow"
    assert first["leg_partner_line"] == 3
    assert second["leg"] == "outflow"
    assert second["leg_partner_line"] == 2


def test_process_bank_cross_account_preference_defeats_the_group_plan(
    client: TestClient,
) -> None:
    """§12.7zxh: a 3-member ``(date, |amount|)`` key — the checking
    account's own coincidence ("Paid To - Capital One") matched the
    checking inflow within the group plan, but the statement-level pass
    re-pairs: the savings outflow takes the checking inflow and the
    displaced same-account leg stays unpaired (the neutral stamp). Its
    true counterpart lands on another statement for the reconciliation
    section's auto-match."""
    _login(client)
    checking = "EveryDay Checking - 7077096985"
    savings = "Membership Savings - 3097190072"
    response = _process_bank(
        client,
        fields={
            "account": "Navy Federal Checking + Savings",
            "rows": [
                {
                    "date": "2025-12-15",
                    "description": "Transfer From Shares",
                    "amount": "6087.02",
                    "account": checking,
                },
                {
                    "date": "2025-12-15",
                    "description": "Paid To - Capital One",
                    "amount": "-6087.02",
                    "account": checking,
                },
                {
                    "date": "2025-12-15",
                    "description": "Transfer To Checking",
                    "amount": "-6087.02",
                    "account": savings,
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # ONE transfer forms — the cross-account money move.
    assert body["transfers_created"] == 1
    assert body["importable"] == 3
    inflow_row, displaced, outflow_row = body["rows"]
    # The checking inflow (line 2) pairs with the savings outflow (line
    # 4); the displaced checking outflow (line 3) keeps the neutral
    # stamp and NO partner.
    assert inflow_row["line"] == 2
    assert inflow_row["leg"] == "inflow"
    assert inflow_row["leg_partner_line"] == 4
    assert displaced["line"] == 3
    assert displaced["leg"] == "transfer"
    assert displaced["leg_partner_line"] is None
    assert outflow_row["line"] == 4
    assert outflow_row["leg"] == "outflow"
    assert outflow_row["leg_partner_line"] == 2


def test_commit_bank_cross_account_preference_repoints_the_transfer(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zxh commit side: the statement's cross-group repair steals the
    checking account's within-group pair — the savings outflow + checking
    inflow become ONE Transfer (from = savings, to = checking) and the
    displaced "Paid To - Capital One" leg stays unpaired (neutral)."""
    from api.database import SessionLocal

    _login(client)
    checking = "EveryDay Checking - 7077096985"
    savings = "Membership Savings - 3097190072"
    bank = BankStatementFields(
        account="Navy Federal Checking + Savings",
        rows=[
            BankRow(
                date="2026-01-02",
                description="Transfer From Shares",
                amount="6087.02",
                account=checking,
            ),
            BankRow(
                date="2026-01-02",
                description="Paid To - Capital One",
                amount="-6087.02",
                account=checking,
            ),
            BankRow(
                date="2026-01-02",
                description="Transfer To Checking",
                amount="-6087.02",
                account=savings,
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    commit = client.post("/api/documents/commit", json=_bank_preview_body(bank))
    assert commit.status_code == 201, commit.text
    with SessionLocal() as db:
        transfers = db.query(models.Transfer).all()
        # ONE transfer for the key — the repointed row, no orphan.
        assert len(transfers) == 1
        transfer = transfers[0]
        assert transfer.note == "Transfer To Checking"
        assert str(transfer.amount) == "6087.02"
        from_account = db.get(models.Account, transfer.from_account_id)
        to_account = db.get(models.Account, transfer.to_account_id)
        assert from_account is not None
        assert to_account is not None
        # Money leaves the SAVINGS account and enters the checking one.
        assert from_account.label == savings
        assert to_account.label == checking
        legs = (
            db.query(models.Transaction)
            .where(models.Transaction.transfer_pair_id == transfer.id)
            .all()
        )
        assert len(legs) == 2
        directions = {leg.description: leg.direction for leg in legs}
        assert directions["Transfer To Checking"] == "outflow"
        assert directions["Transfer From Shares"] == "inflow"
        # The displaced checking outflow: unpaired, neutral stamp.
        displaced = (
            db.query(models.Transaction)
            .filter(models.Transaction.description == "Paid To - Capital One")
            .one()
        )
        assert displaced.transfer_pair_id is None
        assert displaced.direction == "transfer"


def test_process_bank_respects_the_row_level_leg_override(
    client: TestClient,
) -> None:
    """§12.7zr: a bank row carrying an explicit ``leg`` (the Edit Selected
    dialog's Leg select) keeps it through the cross-group pairing — the
    pair still forms (``transfers_created`` counts it) and the unseeded
    partner receives the pair's complement."""
    _login(client)
    checking = "EveryDay Checking - 7077096985"
    savings = "Membership Savings - 3097190072"
    response = _process_bank(
        client,
        fields={
            "account": "Navy Federal Checking + Savings",
            "rows": [
                {
                    "date": "2025-12-15",
                    "description": "Transfer From Shares",
                    "amount": "6087.02",
                    "account": checking,
                    # The user's explicit leg: the positive leg is the
                    # outflow (money leaves THIS account's view).
                    "leg": "outflow",
                },
                {
                    "date": "2025-12-15",
                    "description": "Transfer To Checking",
                    "amount": "-6087.02",
                    "account": savings,
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transfers_created"] == 1
    first, second = body["rows"]
    # The user's leg wins the direction; the partner receives the
    # complement. The partner lines still stamp both legs.
    assert first["leg"] == "outflow"
    assert first["leg_partner_line"] == 3
    assert second["leg"] == "inflow"
    assert second["leg_partner_line"] == 2


def test_process_bank_carries_suggestions_for_unruled_rows(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zv: the bank statement's Enrich half — the last group's plan
    call runs the gate, and the response carries the validated proposals
    for the statement's unruled rows."""
    _login(client)
    _patch_gate(
        monkeypatch,
        [
            {
                "pattern": "some unrulled merchant",
                "category": "Food & Dining",
                "create_category": False,
                "is_income": False,
                "examples": ["SOME UNRULLED MERCHANT"],
                "reason": "grocery-style merchant",
            },
        ],
    )
    response = _process_bank(
        client,
        monkeypatch,
        fields={
            "account": "checking",
            "rows": [
                {
                    "date": "2026-01-15",
                    "description": "SOME UNRULLED MERCHANT",
                    "amount": "-9.99",
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["suggestions"] == [
        {
            "pattern": "some unrulled merchant",
            "category": "Food & Dining",
            "create_category": False,
            "is_income": False,
            "examples": ["SOME UNRULLED MERCHANT"],
            "reason": "grocery-style merchant",
        }
    ]
    assert body["suggest_error"] == ""


def test_process_bank_enrichment_fails_safe_without_llm(
    client: TestClient,
) -> None:
    """No LLM host configured → the bank enrichment fail-safes: empty
    suggestions + the fail-safe error (never an exception)."""
    _login(client)
    response = _process_bank(
        client,
        fields={
            "account": "checking",
            "rows": [
                {
                    "date": "2026-01-15",
                    "description": "SOME UNRULLED MERCHANT",
                    "amount": "-9.99",
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["suggestions"] == []
    assert "Fail-safe" in body["suggest_error"]


def test_process_bank_with_enrich_false_skips_the_gate(
    client: TestClient, monkeypatch
) -> None:
    """``enrich=False`` keeps the bank process deterministic: no gate
    call, no suggestions."""
    _login(client)
    calls: list = []

    def _counting_gate(summary: str, model: str = "m", timeout: float = 60.0):
        calls.append(summary)
        from ai.gate import CategorySuggestionResult

        return CategorySuggestionResult(suggestions=[], error=None)

    from ai import gate as ai_gate

    monkeypatch.setattr(ai_gate, "ask_category_gate", _counting_gate)
    response = _process_bank(
        client,
        fields={
            "account": "checking",
            "rows": [
                {
                    "date": "2026-01-15",
                    "description": "SOME UNRULLED MERCHANT",
                    "amount": "-9.99",
                },
            ],
        },
        enrich=False,
    )
    assert response.status_code == 200, response.text
    assert calls == []
    body = response.json()
    assert body["suggestions"] == []
    assert body["suggest_error"] == ""
