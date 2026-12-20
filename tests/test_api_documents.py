"""API integration tests for document extraction (W-2 / mortgage / bank).

Covers ``POST /api/documents/preview``, ``POST /api/documents/commit``,
``GET /api/documents`` and ``DELETE /api/documents/{id}``: auth gating, the
LLM extraction fail-safe (monkeypatched), deterministic decimal coercion,
W-2 upsert, mortgage warnings, bank-row dedupe through the imports path and
audit-row lifecycle. Runs against an in-memory SQLite database.
"""

from __future__ import annotations

import os
from decimal import Decimal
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

import ai.extract as ai_extract  # noqa: E402
from api import models  # noqa: E402,F401  (register ORM models)
from api.database import Base, engine, init_db  # noqa: E402
from api.main import app  # noqa: E402
from api.services import documents as documents_service  # noqa: E402
from api.services.documents import (  # noqa: E402
    BankRow,
    BankStatementFields,
    MortgageFields,
    W2Fields,
)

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

    def _run(prompt, schema_model, *, context="", model=None, timeout=None):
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
    assert client.delete("/api/documents/1").status_code == 401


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
    monkeypatch.setattr(documents_service, "ocr_pdf_pages", lambda raw: [])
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
        documents_service, "ocr_pdf_pages", lambda raw: ["scanned page text"]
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


def test_ocr_pdf_pages_degrades_when_import_fails(monkeypatch) -> None:
    """A missing ocrmypdf (lazy import failure) degrades to [] — never raise."""

    class _Boom:
        def __getattr__(self, name: str):
            raise ModuleNotFoundError("No module named 'ocrmypdf'")

    import sys

    monkeypatch.setitem(sys.modules, "ocrmypdf", _Boom())
    assert documents_service.ocr_pdf_pages(b"junk bytes, not a pdf") == []


def test_ocr_pdf_pages_handles_junk_bytes() -> None:
    """Junk input (or a missing tesseract binary) degrades to [] — never raise."""
    assert documents_service.ocr_pdf_pages(b"junk bytes, not a pdf") == []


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
    good = MortgageFields(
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


def test_mortgage_statements_list_newest_first(
    client: TestClient, monkeypatch
) -> None:
    _login(client)
    statement = MortgageFields(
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


def _commit_mortgage_statement(
    client: TestClient, monkeypatch, statement: MortgageFields, filename: str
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
    statement = MortgageFields(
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
    assert payload["duration_months"] == 0
    assert "2026-11-01" in payload["notes"]


def test_mortgage_schedule_suggestion_clamps_out_of_range_due_day(
    client: TestClient, monkeypatch
) -> None:
    _login(client)
    statement = MortgageFields(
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
    statement = MortgageFields(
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

    def _fail(prompt, schema_model, *, context="", model=None, timeout=None):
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
            "text": "x" * (documents_service.MAX_TEXT_CHARS + 1),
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