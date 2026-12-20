"""API integration tests for CSV bank imports and merchant rules.

Covers ``POST /api/imports/preview``, ``POST /api/imports/commit`` and
``/api/imports/rules``: auth gating, CSV parsing (dates, amounts, split
debit/credit, mapping), category suggestions, validation errors, multiset
dedupe semantics on re-upload and rule CRUD. Runs against an in-memory SQLite
database.
"""

from __future__ import annotations

import os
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

from api import models  # noqa: E402,F401  (register ORM models)
from api.database import Base, engine, init_db  # noqa: E402
from api.main import app  # noqa: E402
from sqlalchemy import event  # noqa: E402

SAMPLE_CSV = (
    "Date,Description,Amount,Balance\n"
    "01/15/2026,TRADER JOE'S #123,-45.67,1000.00\n"
    "2026-01-20,ACME PAYROLL,2500.00,3500.00\n"
    "2026-01-21,BAD ROW,not-a-number,3500.00\n"
    "not-a-date,MYSTERY CHARGE,10.00,3510.00\n"
)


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


def _preview(
    client: TestClient, csv_text: str, **extra: object
) -> dict:
    body: dict = {"csv_text": csv_text}
    body.update(extra)
    response = client.post("/api/imports/preview", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_imports_require_auth(client: TestClient) -> None:
    assert (
        client.post(
            "/api/imports/preview", json={"csv_text": SAMPLE_CSV}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/imports/commit",
            json={
                "rows": [
                    {
                        "line": 2,
                        "date": "2026-01-15",
                        "description": "X",
                        "amount": "-1.00",
                        "category": "Food & Dining",
                    }
                ]
            },
        ).status_code
        == 401
    )
    assert client.get("/api/imports/rules").status_code == 401
    assert (
        client.post(
            "/api/imports/rules",
            json={"pattern": "x", "category": "Food & Dining"},
        ).status_code
        == 401
    )
    assert (
        client.put("/api/imports/rules/1", json={"priority": 2}).status_code
        == 401
    )
    assert client.delete("/api/imports/rules/1").status_code == 401


def test_preview_parses_rows_and_flags_errors(client: TestClient) -> None:
    _login(client)

    # A merchant rule suggests a category for matching descriptions.
    rule = client.post(
        "/api/imports/rules",
        json={"pattern": "  Trader Joe's  ", "category": "Food & Dining"},
    )
    assert rule.status_code == 201, rule.text
    assert rule.json()["pattern"] == "trader joe's"

    preview = _preview(client, SAMPLE_CSV)
    assert preview["columns"] == ["Date", "Description", "Amount", "Balance"]
    assert preview["mapping"]["date"] == "Date"
    assert preview["mapping"]["description"] == "Description"
    assert preview["mapping"]["amount"] == "Amount"
    assert preview["mapping"]["debit"] is None
    assert preview["total_rows"] == 4
    assert preview["valid_rows"] == 2
    assert preview["duplicate_rows"] == 0
    assert preview["invalid_rows"] == 2

    rows = preview["rows"]
    assert rows[0]["line"] == 2
    assert rows[0]["date"] == "2026-01-15"
    assert rows[0]["amount"] == "-45.67"
    assert rows[0]["category"] == "Food & Dining"
    assert rows[0]["category_source"] == "rule"
    assert rows[0]["errors"] == []
    assert rows[0]["duplicate"] is False

    # Positive sign falls back to the income fallback category for review.
    assert rows[1]["date"] == "2026-01-20"
    assert rows[1]["amount"] == "2500.00"
    assert rows[1]["category"] == "Other Income"
    assert rows[1]["category_source"] == "fallback"

    assert rows[2]["errors"] == ["Amount could not be parsed"]
    assert rows[2]["amount"] == ""
    assert rows[3]["errors"] == ["Invalid or missing date"]
    assert rows[3]["date"] == ""

    assert any("fallback" in warning for warning in preview["warnings"])
    assert any("could not be parsed" in warning for warning in preview["warnings"])

    # Previews are read-only.
    listed = client.get("/api/tracker/transactions")
    assert listed.status_code == 200
    assert listed.json() == []


def test_preview_split_debit_credit_and_bank_category(client: TestClient) -> None:
    _login(client)
    csv_text = (
        "Posting Date,Payee,Debit,Credit,Category\n"
        "01/05/2026,Coffee Shop,4.50,,Utilities\n"
        "01/06/2026,Employer,,1200.00,Salary\n"
        "01/07/2026,Refund,,,Entertainment\n"
    )
    preview = _preview(client, csv_text, account="checking")
    assert preview["mapping"]["amount"] is None
    assert preview["mapping"]["debit"] == "Debit"
    assert preview["mapping"]["credit"] == "Credit"
    assert preview["mapping"]["category"] == "Category"

    rows = preview["rows"]
    assert rows[0]["date"] == "2026-01-05"
    assert rows[0]["amount"] == "-4.50"
    assert rows[0]["category"] == "Utilities"
    assert rows[0]["category_source"] == "bank"
    assert rows[1]["amount"] == "1200.00"
    assert rows[1]["category"] == "Salary"
    assert rows[1]["category_source"] == "bank"
    # No amount in either column → parse error.
    assert any("Missing amount" in error for error in rows[2]["errors"])
    assert preview["valid_rows"] == 2
    assert preview["invalid_rows"] == 1


def test_preview_handles_currency_parentheses_and_quotes(client: TestClient) -> None:
    _login(client)
    csv_text = (
        "Date,Description,Amount\n"
        '2026-02-01,"SHOP, INC.","($1,234.56)"\n'
        '2026-02-02,PAYROLL,"$2,000.00"\n'
        "2026-02-03,EMPTY,\n"
    )
    preview = _preview(client, csv_text)
    rows = preview["rows"]
    assert rows[0]["description"] == "SHOP, INC."
    assert rows[0]["amount"] == "-1234.56"
    assert rows[1]["amount"] == "2000.00"
    assert rows[2]["amount"] == ""
    assert rows[2]["errors"] == ["Missing amount"]


def test_preview_mapping_override_and_missing_columns(client: TestClient) -> None:
    _login(client)
    csv_text = (
        "When,What,Value\n"
        "01/05/2026,Coffee Shop,-4.50\n"
    )
    unknown = client.post("/api/imports/preview", json={"csv_text": csv_text})
    assert unknown.status_code == 400, unknown.text
    assert "date column" in unknown.json()["detail"]

    preview = _preview(
        client,
        csv_text,
        mapping={"date": "When", "description": "What", "amount": "Value"},
    )
    assert preview["valid_rows"] == 1
    assert preview["rows"][0]["amount"] == "-4.50"
    assert preview["mapping"]["date"] == "When"

    bad_mapping = client.post(
        "/api/imports/preview",
        json={
            "csv_text": csv_text,
            "mapping": {"date": "Nope", "description": "What", "amount": "Value"},
        },
    )
    assert bad_mapping.status_code == 400, bad_mapping.text
    assert "unknown column" in bad_mapping.json()["detail"]

    empty = client.post("/api/imports/preview", json={"csv_text": "Date,Desc\n"})
    assert empty.status_code == 400, empty.text
    assert "no data rows" in empty.json()["detail"]


def test_commit_inserts_dedupes_and_respects_sign_rules(client: TestClient) -> None:
    _login(client)
    csv_text = (
        "Date,Description,Amount,Category\n"
        "2026-01-15,Salary,2500.00,Salary\n"
        "2026-01-16,Child support,-300.00,Child Support\n"
    )
    preview = _preview(client, csv_text, account="checking")
    assert preview["valid_rows"] == 2
    rows = [
        {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        for row in preview["rows"]
        if not row["errors"] and not row["duplicate"]
    ]
    first = client.post(
        "/api/imports/commit",
        json={"account": "checking", "filename": "jan.csv", "rows": rows},
    )
    assert first.status_code == 201, first.text
    result = first.json()
    assert result["imported"] == 2
    assert result["skipped_duplicates"] == 0
    assert len(result["transaction_ids"]) == 2
    assert result["skipped_lines"] == []

    listed = client.get("/api/tracker/transactions")
    assert listed.status_code == 200
    transactions = listed.json()
    assert len(transactions) == 2
    by_description = {tx["description"]: tx for tx in transactions}
    assert by_description["Salary"]["amount"] == "2500.00"
    assert by_description["Salary"]["source"] == "CSV Import"
    assert by_description["Salary"]["notes"] == "Imported from jan.csv"
    assert by_description["Salary"]["is_child_support"] is False
    assert by_description["Child support"]["amount"] == "-300.00"
    assert by_description["Child support"]["is_child_support"] is True

    # Re-committing the same rows is idempotent and reports skipped lines.
    again = client.post(
        "/api/imports/commit",
        json={"account": "checking", "filename": "jan.csv", "rows": rows},
    )
    assert again.status_code == 201, again.text
    assert again.json()["imported"] == 0
    assert again.json()["skipped_duplicates"] == 2
    assert again.json()["skipped_lines"] == [2, 3]

    # A fresh preview now marks the same rows as duplicates.
    reprocessed = _preview(client, csv_text, account="checking")
    assert reprocessed["valid_rows"] == 0
    assert reprocessed["duplicate_rows"] == 2
    assert all(row["duplicate"] for row in reprocessed["rows"])
    # A different account produces a different hash, so nothing is a duplicate.
    other_account = _preview(client, csv_text, account="savings")
    assert other_account["duplicate_rows"] == 0
    assert other_account["valid_rows"] == 2


def test_commit_honors_a_custom_source_label(client: TestClient) -> None:
    """A non-default source (e.g. the statement path's "Statement Import")
    labels the committed transactions instead of falling back to "CSV Import".
    """
    _login(client)
    csv_text = "Date,Description,Amount,Category\n2026-03-01,Salary,1000.00,Salary\n"
    preview = _preview(client, csv_text, account="checking")
    rows = [
        {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        for row in preview["rows"]
        if not row["errors"] and not row["duplicate"]
    ]
    committed = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "filename": "mar.csv",
            "rows": rows,
            "source": "Statement Import",
        },
    )
    assert committed.status_code == 201, committed.text
    assert committed.json()["imported"] == 1

    listed = client.get("/api/tracker/transactions")
    assert listed.status_code == 200
    transactions = listed.json()
    assert len(transactions) == 1
    assert transactions[0]["source"] == "Statement Import"


def test_commit_blank_source_falls_back_to_csv_import(client: TestClient) -> None:
    """A whitespace-only source strips down to the "CSV Import" default."""
    _login(client)
    csv_text = "Date,Description,Amount,Category\n2026-04-01,Salary,1000.00,Salary\n"
    preview = _preview(client, csv_text, account="checking")
    rows = [
        {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        for row in preview["rows"]
        if not row["errors"] and not row["duplicate"]
    ]
    committed = client.post(
        "/api/imports/commit",
        json={"account": "checking", "rows": rows, "source": "   "},
    )
    assert committed.status_code == 201, committed.text
    listed = client.get("/api/tracker/transactions")
    assert listed.status_code == 200
    transactions = listed.json()
    assert len(transactions) == 1
    assert transactions[0]["source"] == "CSV Import"


def test_commit_multiset_dedupe_preserves_identical_rows(
    client: TestClient,
) -> None:
    _login(client)
    csv_text = (
        "Date,Description,Amount\n"
        "2026-02-02,Coffee Shop,-4.50\n"
        "2026-02-02,Coffee Shop,-4.50\n"
    )
    rows = [
        {
            "line": 2,
            "date": "2026-02-02",
            "description": "Coffee Shop",
            "amount": "-4.50",
            "category": "Food & Dining",
        },
        {
            "line": 3,
            "date": "2026-02-02",
            "description": "Coffee Shop",
            "amount": "-4.50",
            "category": "Food & Dining",
        },
    ]
    initial = client.post(
        "/api/imports/commit", json={"account": "checking", "rows": rows}
    )
    assert initial.status_code == 201, initial.text
    assert initial.json()["imported"] == 2

    # Three occurrences in a new file: two are duplicates, one is new.
    three = _preview(
        client,
        csv_text + "2026-02-02,Coffee Shop,-4.50\n",
        account="checking",
    )
    assert three["duplicate_rows"] == 2
    assert three["valid_rows"] == 1
    flags = [row["duplicate"] for row in three["rows"]]
    assert flags == [True, True, False]


def test_commit_validation_rejects_bad_rows(client: TestClient) -> None:
    _login(client)
    base_row = {
        "line": 2,
        "date": "2026-01-15",
        "description": "Test",
        "amount": "-10.00",
        "category": "Food & Dining",
    }

    unknown_category = client.post(
        "/api/imports/commit",
        json={"rows": [{**base_row, "category": "Not A Category"}]},
    )
    assert unknown_category.status_code == 400, unknown_category.text
    assert "unknown category" in unknown_category.json()["detail"]

    bad_sign_income = client.post(
        "/api/imports/commit",
        json={"rows": [{**base_row, "category": "Salary"}]},
    )
    assert bad_sign_income.status_code == 400, bad_sign_income.text
    assert "income categories require a positive amount" in (
        bad_sign_income.json()["detail"]
    )

    bad_sign_payment = client.post(
        "/api/imports/commit",
        json={"rows": [{**base_row, "amount": "10.00"}]},
    )
    assert bad_sign_payment.status_code == 400, bad_sign_payment.text
    assert "payment categories require a negative amount" in (
        bad_sign_payment.json()["detail"]
    )

    # Zero, floats, empty rows and oversized CSVs are rejected at the schema.
    assert (
        client.post(
            "/api/imports/commit",
            json={"rows": [{**base_row, "amount": "0.00"}]},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/imports/commit",
            json={"rows": [{**base_row, "amount": -10.5}]},
        ).status_code
        == 422
    )
    assert client.post("/api/imports/commit", json={"rows": []}).status_code == 422
    assert (
        client.post(
            "/api/imports/preview", json={"csv_text": "x" * 2_000_001}
        ).status_code
        == 422
    )

    # No transaction was written by any failed attempt.
    assert client.get("/api/tracker/transactions").json() == []


def test_preview_rejects_oversized_row_counts(client: TestClient) -> None:
    _login(client)
    lines = ["Date,Description,Amount"] + [
        f"2026-01-01,Row {index},-1.00" for index in range(5001)
    ]
    response = client.post(
        "/api/imports/preview", json={"csv_text": "\n".join(lines)}
    )
    assert response.status_code == 400, response.text
    assert "more than 5000" in response.json()["detail"]


def test_merchant_rules_crud_and_precedence(client: TestClient) -> None:
    _login(client)
    assert client.get("/api/imports/rules").json() == []

    invalid = client.post(
        "/api/imports/rules",
        json={"pattern": "x", "category": "Nope"},
    )
    assert invalid.status_code == 400, invalid.text
    assert "Unknown category" in invalid.json()["detail"]

    created = client.post(
        "/api/imports/rules",
        json={"pattern": "  Shop  ", "category": "Entertainment"},
    )
    assert created.status_code == 201, created.text
    rule = created.json()
    assert rule["pattern"] == "shop"
    assert rule["category"] == "Entertainment"
    assert rule["priority"] == 0

    duplicate = client.post(
        "/api/imports/rules",
        json={"pattern": "SHOP", "category": "Food & Dining"},
    )
    assert duplicate.status_code == 409, duplicate.text

    second = client.post(
        "/api/imports/rules",
        json={"pattern": "coffee shop", "category": "Food & Dining"},
    )
    assert second.status_code == 201, second.text

    # Higher priority wins over a longer pattern.
    high = client.post(
        "/api/imports/rules",
        json={"pattern": "coffee", "category": "Entertainment", "priority": 5},
    )
    assert high.status_code == 201, high.text

    listed = client.get("/api/imports/rules")
    assert listed.status_code == 200
    names = [item["pattern"] for item in listed.json()]
    assert names == ["coffee", "coffee shop", "shop"]

    preview = _preview(
        client,
        "Date,Description,Amount\n2026-01-05,COFFEE SHOP #42,-4.50\n",
    )
    assert preview["rows"][0]["category"] == "Entertainment"
    assert preview["rows"][0]["category_source"] == "rule"

    # Removing the high-priority rule falls back to the longest matching one.
    deleted = client.delete(f"/api/imports/rules/{high.json()['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True}
    assert client.delete(f"/api/imports/rules/{high.json()['id']}").status_code == 404

    preview = _preview(
        client,
        "Date,Description,Amount\n2026-01-05,COFFEE SHOP #42,-4.50\n",
    )
    assert preview["rows"][0]["category"] == "Food & Dining"

    updated = client.put(
        f"/api/imports/rules/{rule['id']}",
        json={"category": "Other Expenses", "priority": 9},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["category"] == "Other Expenses"
    assert updated.json()["priority"] == 9

    conflict_update = client.put(
        f"/api/imports/rules/{second.json()['id']}",
        json={"pattern": "SHOP"},
    )
    assert conflict_update.status_code == 409, conflict_update.text

    empty_update = client.put(
        f"/api/imports/rules/{rule['id']}", json={}
    )
    assert empty_update.status_code == 400, empty_update.text

    missing = client.put("/api/imports/rules/999999", json={"priority": 1})
    assert missing.status_code == 404, missing.text
    assert client.delete("/api/imports/rules/999999").status_code == 404


def test_preview_queries_merchant_rules_once(client: TestClient) -> None:
    """The preview loads merchant_rules exactly once, not per CSV row (N+1)."""
    _login(client)

    csv_lines = ["Date,Description,Amount"]
    for day in range(1, 31):
        csv_lines.append(f"2026-01-{day:02d},SHOP {day},-{10 + day}.00")
    csv_text = "\n".join(csv_lines) + "\n"

    merchant_rule_queries = 0

    def listener(conn: object, cursor: object, statement: str, *rest: object) -> None:
        nonlocal merchant_rule_queries
        if "merchant_rules" in statement.lower():
            merchant_rule_queries += 1

    event.listen(engine, "before_cursor_execute", listener)
    try:
        merchant_rule_queries = 0
        response = client.post("/api/imports/preview", json={"csv_text": csv_text})
    finally:
        event.remove(engine, "before_cursor_execute", listener)

    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["total_rows"] == 30
    assert preview["invalid_rows"] == 0
    assert merchant_rule_queries == 1


# ---------------------------------------------------------------------------
# Import batch history + revert (§11.3)
# ---------------------------------------------------------------------------


def _commit_csv(
    client: TestClient, csv_text: str, filename: str, account: str = "checking"
) -> dict:
    preview = _preview(client, csv_text, account=account)
    rows = [
        {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        for row in preview["rows"]
        if not row["errors"] and not row["duplicate"]
    ]
    response = client.post(
        "/api/imports/commit",
        json={"account": account, "filename": filename, "rows": rows},
    )
    assert response.status_code == 201, response.text
    return response.json()


BATCH_CSV = (
    "Date,Description,Amount,Category\n"
    "2026-02-10,GROCERY MART,-60.00,Groceries\n"
    "2026-02-11,GAS STATION,-35.00,Transportation\n"
)


def test_import_batches_require_auth(client: TestClient) -> None:
    assert client.get("/api/imports/batches").status_code == 401
    assert (
        client.post("/api/imports/batches/1/revert").status_code == 401
    )


def test_commit_creates_a_linked_batch(client: TestClient) -> None:
    """A commit records one batch with the right count and links its rows."""
    _login(client)
    result = _commit_csv(client, BATCH_CSV, "feb.csv")
    assert result["imported"] == 2
    assert result["batch_id"] is not None

    from api.database import SessionLocal

    with SessionLocal() as db:
        batch = db.get(models.ImportBatch, result["batch_id"])
        assert batch is not None
        assert batch.filename == "feb.csv"
        assert batch.account == "checking"
        assert batch.source_label == "CSV Import"
        assert batch.source_kind == "csv"
        assert batch.transaction_count == 2
        assert batch.reverted_at is None
        linked = (
            db.query(models.Transaction)
            .filter(models.Transaction.import_batch_id == batch.id)
            .all()
        )
        assert {row.description for row in linked} == {
            "GROCERY MART",
            "GAS STATION",
        }


def test_fully_duplicate_commit_creates_no_batch(client: TestClient) -> None:
    """Re-committing only duplicates inserts nothing and creates no batch."""
    _login(client)
    first = _commit_csv(client, BATCH_CSV, "feb.csv")
    # A fully-duplicate commit still posts the (all-duplicate) rows; the
    # service inserts nothing and records no batch.
    preview = _preview(client, BATCH_CSV, account="checking")
    rows = [
        {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        for row in preview["rows"]
    ]
    assert rows, "preview should still return the rows for re-commit"
    again = client.post(
        "/api/imports/commit",
        json={"account": "checking", "filename": "feb.csv", "rows": rows},
    )
    assert again.status_code == 201, again.text
    assert again.json()["imported"] == 0
    assert again.json()["batch_id"] is None

    listed = client.get("/api/imports/batches")
    assert listed.status_code == 200
    batches = listed.json()
    assert len(batches) == 1
    assert batches[0]["id"] == first["batch_id"]


def test_revert_deletes_only_that_batch_rows(client: TestClient) -> None:
    """Revert removes the batch's transactions and stamps ``reverted_at``."""
    _login(client)
    first = _commit_csv(client, BATCH_CSV, "feb.csv")
    second = _commit_csv(
        client,
        "Date,Description,Amount,Category\n2026-02-12,COFFEE,-6.00,Dining Out\n",
        "march.csv",
    )

    reverted = client.post(f"/api/imports/batches/{first['batch_id']}/revert")
    assert reverted.status_code == 200, reverted.text
    assert reverted.json() == {
        "batch_id": first["batch_id"],
        "reverted": 2,
    }

    listed = client.get("/api/tracker/transactions")
    transactions = listed.json()
    assert [row["description"] for row in transactions] == ["COFFEE"]

    batches = client.get("/api/imports/batches").json()
    by_id = {batch["id"]: batch for batch in batches}
    assert by_id[first["batch_id"]]["reverted_at"] is not None
    assert by_id[first["batch_id"]]["transaction_count"] == 2
    assert by_id[second["batch_id"]]["reverted_at"] is None


def test_revert_twice_is_a_bad_request(client: TestClient) -> None:
    _login(client)
    first = _commit_csv(client, BATCH_CSV, "feb.csv")
    assert (
        client.post(f"/api/imports/batches/{first['batch_id']}/revert").status_code
        == 200
    )
    again = client.post(f"/api/imports/batches/{first['batch_id']}/revert")
    assert again.status_code == 400, again.text
    assert again.json()["detail"] == "Import batch was already reverted"


def test_revert_unknown_batch_is_a_not_found(client: TestClient) -> None:
    _login(client)
    response = client.post("/api/imports/batches/999999/revert")
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Import batch not found"


def test_reverted_file_reimports_cleanly(client: TestClient) -> None:
    """After a revert the dedupe hash multiset no longer blocks the file."""
    _login(client)
    first = _commit_csv(client, BATCH_CSV, "feb.csv")
    assert client.post(
        f"/api/imports/batches/{first['batch_id']}/revert"
    ).status_code == 200

    # The same CSV now previews as fresh (not duplicate) and commits again.
    reimported = _commit_csv(client, BATCH_CSV, "feb.csv")
    assert reimported["imported"] == 2
    assert reimported["batch_id"] != first["batch_id"]
    assert len(client.get("/api/imports/batches").json()) == 2


def test_batch_list_is_newest_first(client: TestClient) -> None:
    _login(client)
    first = _commit_csv(client, BATCH_CSV, "feb.csv")
    second = _commit_csv(
        client,
        "Date,Description,Amount,Category\n2026-02-12,COFFEE,-6.00,Dining Out\n",
        "march.csv",
    )
    batches = client.get("/api/imports/batches").json()
    assert [batch["id"] for batch in batches] == [
        second["batch_id"],
        first["batch_id"],
    ]
    assert batches[0]["filename"] == "march.csv"
