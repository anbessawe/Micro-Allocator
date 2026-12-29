"""API integration tests for CSV bank imports and merchant rules.

Covers ``POST /api/imports/preview``, ``POST /api/imports/commit`` and
``/api/imports/rules``: auth gating, CSV parsing (dates, amounts, split
debit/credit, mapping), category suggestions, validation errors, multiset
dedupe semantics on re-upload and rule CRUD. Runs against an in-memory SQLite
database.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from api import models
from api.database import engine
from tests.support import login as _login

SAMPLE_CSV = (
    "Date,Description,Amount,Balance\n"
    "01/15/2026,TRADER JOE'S #123,-45.67,1000.00\n"
    "2026-01-20,ACME PAYROLL,2500.00,3500.00\n"
    "2026-01-21,BAD ROW,not-a-number,3500.00\n"
    "not-a-date,MYSTERY CHARGE,10.00,3510.00\n"
)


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
    # The seed inserts the D10 transfer-family defaults (mobile pmt /
    # paid to → Transfers) + the §12.7zd withdrawal family (withdrwl /
    # atm → Withdrawals) + the Zelle-deposit income rule, plus the §12.7x
    # spend families (publix → Groceries et al.); everything else is
    # user-made.
    seeded = {item["pattern"] for item in client.get("/api/imports/rules").json()}
    assert {"atm", "mobile pmt", "paid to", "withdrwl", "zelle payment from"} <= seeded
    assert {"publix", "kroger", "qt ", "lowes", "dillards", "comcast"} <= seeded
    # §12.7zi: the BOA card-payment family is seeded (Transfers), so a
    # fresh DB never files "PAYMENT FROM CHK …" under a payment category.
    assert {"payment from chk", "recurring from chk"} <= seeded
    # §12.7zm: the NewRez mortgage ACH family is seeded (Mortgage), so the
    # real "Paid To - NewRez-Shellpoin ACH Pmt" rows stop filing under
    # Transfers via the "paid to" rule.
    assert "newrez-shellpoin" in seeded
    # §12.7zj: the prod vocabulary's manual rules are seeded too — a fresh
    # DB rebuilds the exact vocabulary ("keep" and "rebuild" agree).
    assert {
        "chestnut place", "7-eleven", "cash app", "homegoods", "kinder care",
        "american airlines", "late fee", "globalblue",
    } <= seeded

    invalid = client.post(
        "/api/imports/rules",
        json={"pattern": "x", "category": "Nope"},
    )
    assert invalid.status_code == 400, invalid.text
    assert "Unknown category" in invalid.json()["detail"]

    created = client.post(
        "/api/imports/rules",
        json={"pattern": "  Zzz Shop  ", "category": "Entertainment"},
    )
    assert created.status_code == 201, created.text
    rule = created.json()
    assert rule["pattern"] == "zzz shop"
    assert rule["category"] == "Entertainment"
    assert rule["priority"] == 0

    duplicate = client.post(
        "/api/imports/rules",
        json={"pattern": "ZZZ SHOP", "category": "Food & Dining"},
    )
    assert duplicate.status_code == 409, duplicate.text

    second = client.post(
        "/api/imports/rules",
        json={"pattern": "zzz cafe", "category": "Food & Dining"},
    )
    assert second.status_code == 201, second.text

    # Higher priority wins over a longer pattern.
    high = client.post(
        "/api/imports/rules",
        json={"pattern": "zzz", "category": "Entertainment", "priority": 5},
    )
    assert high.status_code == 201, high.text

    listed = client.get("/api/imports/rules")
    assert listed.status_code == 200
    # Ordering contract: priority desc, then pattern asc, then id — so the
    # high-priority "zzz" (5) leads, the seeded priority-1 "gpc" (§12.7zxi
    # — the priority beats the "paid to" length tiebreak) sits next, and
    # the priority-0 zzz siblings sit in the alphabetical slot of the
    # seeded block (right after "withdrwl").
    names = [item["pattern"] for item in listed.json()]
    assert names[0] == "zzz"
    # §12.7zxi: the priority-1 "gpc" rule leads the priority-0 block —
    # priority desc puts it right after the user's priority-5 "zzz".
    assert names[1] == "gpc"
    user_patterns = {"zzz", "zzz cafe", "zzz shop"}
    assert user_patterns <= set(names)
    # All priority-0 rules (seeded + the zzz siblings) sort by pattern.
    assert names[2:] == sorted(name for name in names[2:])

    preview = _preview(
        client,
        "Date,Description,Amount\n2026-01-05,ZZZ CAFE #42,-4.50\n",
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
        "Date,Description,Amount\n2026-01-05,ZZZ CAFE #42,-4.50\n",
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
        json={"pattern": "ZZZ SHOP"},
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
    "2026-02-10,GROCERY MART,-60.00,Food & Dining\n"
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
        "Date,Description,Amount,Category\n2026-02-12,COFFEE,-6.00,Food & Dining\n",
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


def test_purge_requires_auth(client: TestClient) -> None:
    assert client.post("/api/imports/batches/purge").status_code == 401


def test_purge_removes_reverted_batches_and_keeps_active(client: TestClient) -> None:
    """Purge deletes the reverted ghost rows; active batches survive."""
    _login(client)
    first = _commit_csv(client, BATCH_CSV, "feb.csv")
    second = _commit_csv(
        client,
        "Date,Description,Amount,Category\n2026-02-12,COFFEE,-6.00,Food & Dining\n",
        "march.csv",
    )
    assert client.post(
        f"/api/imports/batches/{first['batch_id']}/revert"
    ).status_code == 200

    purged = client.post("/api/imports/batches/purge")
    assert purged.status_code == 200, purged.text
    assert purged.json() == {"purged": 1}

    remaining = client.get("/api/imports/batches").json()
    assert [batch["id"] for batch in remaining] == [second["batch_id"]]
    assert remaining[0]["reverted_at"] is None


def test_purge_with_no_reverted_batches_is_a_bad_request(
    client: TestClient,
) -> None:
    _login(client)
    _commit_csv(client, BATCH_CSV, "feb.csv")
    response = client.post("/api/imports/batches/purge")
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "No reverted batches to remove"


def test_reverted_batch_can_be_purged_then_reimported_cleanly(
    client: TestClient,
) -> None:
    """After a purge the history is empty, but the file still re-imports."""
    _login(client)
    first = _commit_csv(client, BATCH_CSV, "feb.csv")
    assert client.post(
        f"/api/imports/batches/{first['batch_id']}/revert"
    ).status_code == 200
    assert client.post("/api/imports/batches/purge").json() == {"purged": 1}

    assert client.get("/api/imports/batches").json() == []
    reimported = _commit_csv(client, BATCH_CSV, "feb.csv")
    assert reimported["imported"] == 2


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
        "Date,Description,Amount,Category\n2026-02-12,COFFEE,-6.00,Food & Dining\n",
        "march.csv",
    )
    batches = client.get("/api/imports/batches").json()
    assert [batch["id"] for batch in batches] == [
        second["batch_id"],
        first["batch_id"],
    ]
    assert batches[0]["filename"] == "march.csv"


def test_batch_unbound_count_reflects_the_bind_state(client: TestClient) -> None:
    """``unbound_count`` is the bind-batch card's feed: unbound rows count,
    binding the batch zeroes it, and a revert empties it."""
    _login(client)
    account = client.post(
        "/api/accounts",
        json={
            "institution": "Navy Federal",
            "kind": "checking",
            "account_number": "3340",
            "label": "NFCU Checking",
            "is_asset": True,
            "interest_rate_percent": None,
            "lender": "",
            "loan_number": "",
            "notes": "",
        },
    )
    assert account.status_code == 201, account.text
    account_id = account.json()["id"]

    # §12.7zxy: the commit's mandatory label binding resolves "checking"
    # by kind to the fixture account — an UNPARSABLE label is the escape
    # hatch that keeps the rows unbound, which is exactly what this
    # card's feed pins (the bind-at-commit path gets its own test).
    first = _commit_csv(client, BATCH_CSV, "feb.csv", account="weird export")
    batches = client.get("/api/imports/batches").json()
    by_id = {batch["id"]: batch for batch in batches}
    assert by_id[first["batch_id"]]["unbound_count"] == 2

    bind = client.post(
        "/api/accounts/bind",
        json={"account_id": account_id, "import_batch_id": first["batch_id"]},
    )
    assert bind.status_code == 200, bind.text
    assert bind.json()["bound"] == 2
    batches = client.get("/api/imports/batches").json()
    by_id = {batch["id"]: batch for batch in batches}
    assert by_id[first["batch_id"]]["unbound_count"] == 0

    # A second unbound batch still reports its own count independently.
    second = _commit_csv(
        client,
        "Date,Description,Amount,Category\n2026-02-12,COFFEE,-6.00,Food & Dining\n",
        "march.csv",
        account="weird export",
    )
    batches = client.get("/api/imports/batches").json()
    by_id = {batch["id"]: batch for batch in batches}
    assert by_id[first["batch_id"]]["unbound_count"] == 0
    assert by_id[second["batch_id"]]["unbound_count"] == 1

    # Reverting the second batch empties its rows — its unbound count is 0.
    assert (
        client.post(f"/api/imports/batches/{second['batch_id']}/revert").status_code
        == 200
    )
    batches = client.get("/api/imports/batches").json()
    by_id = {batch["id"]: batch for batch in batches}
    assert by_id[second["batch_id"]]["unbound_count"] == 0


# ---------------------------------------------------------------------------
# Bank-category resolution (§12.1)
# ---------------------------------------------------------------------------


from api.services.process_csv import (
    category_alias_key,
    normalize_category_label,
    squash_label,
)


def test_category_label_normalization_units() -> None:
    assert normalize_category_label("Food & Dining") == "food dining"
    assert normalize_category_label("  payments AND credits  ") == "payments credits"
    assert normalize_category_label("Office of Technology") == "office technology"
    assert normalize_category_label("A THE OF") == ""
    assert normalize_category_label("Health Care") == "health care"

    # Squashing makes "Health Care" equal to "Healthcare".
    assert squash_label("Health Care") == "healthcare"
    assert squash_label("healthCARE!") == "healthcare"
    assert squash_label("Payments and Credits") == "paymentscredits"

    # Alias slugs join the normalized tokens with dashes.
    assert category_alias_key("Payment/Credit") == "payment-credit"
    assert category_alias_key("  Other   Services ") == "other-services"
    assert category_alias_key("Fee/Interest Charge") == "fee-interest-charge"
    assert category_alias_key("!!!") == ""


def test_bank_category_resolution_matches_and_new_proposals(client: TestClient) -> None:
    _login(client)
    # The §12.7y seeded rules resolve AMAZON → Shopping, so the new-category
    # proposals need a merchant WITHOUT a seeded rule: COFFEE SHOP (no
    # coffee rule — it collided with the precedence test in §12.7x) keeps
    # the label a genuine proposal. §12.7zj: Merchandise is now a seeded
    # category, so the proposal uses "Hobby Supplies" (also label-less —
    # no token-subset match among the seeded categories).
    csv_text = (
        "Date,Description,Amount,Category\n"
        "2026-03-29,COFFEE SHOP,-105.82,Hobby Supplies\n"
        "2026-12-11,Payment received. Thank y,3500.00,Payment/Credit\n"
        "2026-03-01,DINER,-18.00,Dining\n"
        "2026-03-02,CLINIC,-40.00,Health Care\n"
        "2026-03-03,STREAMING,-9.99,Entertainment\n"
        "2026-03-04,INSURANCE,-80.00,Insurance\n"
    )
    preview = _preview(client, csv_text)
    by_description = {row["description"]: row for row in preview["rows"]}

    amazon = by_description["COFFEE SHOP"]
    assert amazon["category_source"] == "new"
    assert amazon["category"] == "Hobby Supplies"
    assert amazon["bank_category"] == "Hobby Supplies"

    credit = by_description["Payment received. Thank y"]
    # The seeded Payment/Credit → Transfers alias maps it (transfer
    # targets are sign-agnostic, so the positive row resolves too).
    assert credit["category_source"] == "mapped"
    assert credit["category"] == "Transfers"
    assert credit["bank_category"] == "Payment/Credit"

    dining = by_description["DINER"]
    assert dining["category_source"] == "mapped"
    assert dining["category"] == "Food & Dining"
    assert dining["bank_category"] == "Dining"

    clinic = by_description["CLINIC"]
    assert clinic["category_source"] == "mapped"
    assert clinic["category"] == "Healthcare"

    exact = by_description["STREAMING"]
    assert exact["category_source"] == "bank"
    assert exact["category"] == "Entertainment"
    assert exact["bank_category"] == "Entertainment"
    assert by_description["INSURANCE"]["category_source"] == "bank"
    assert by_description["INSURANCE"]["category"] == "Insurance"

    # One new row: "Hobby Supplies" (payment) needs a decision before
    # importing; the seeded Payment/Credit alias already resolves.
    assert preview["new_category_rows"] == 1
    warnings = [w for w in preview["warnings"] if "new bank category" in w]
    assert len(warnings) == 1
    assert warnings[0] == (
        "1 row(s) use a new bank category (Hobby Supplies) — "
        "create the category or map it to an existing one before importing."
    )


def test_bank_category_resolution_is_sign_aware(client: TestClient) -> None:
    _login(client)
    csv_text = (
        "Date,Description,Amount,Category\n"
        "2026-03-05,MISC CHARGE,-20.00,Other\n"
        "2026-03-06,MISC CREDIT,50.00,Other\n"
        "2026-03-07,COPY CENTER,-12.00,Health Care\n"
        "2026-03-08,FEE REVERSAL,15.00,Health Care\n"
    )
    preview = _preview(client, csv_text)
    by_description = {row["description"]: row for row in preview["rows"]}

    debit = by_description["MISC CHARGE"]
    assert debit["category_source"] == "mapped"
    assert debit["category"] == "Other Expenses"

    credit = by_description["MISC CREDIT"]
    assert credit["category_source"] == "mapped"
    assert credit["category"] == "Other Income"

    # "Health Care" squashes to "healthcare" (a payment category), so the
    # debit maps but the credit has no sign-compatible match → §12.7c the
    # positive row resolves to the seeded Refund sink instead of proposing
    # a duplicate "Health Care" income category.
    assert by_description["COPY CENTER"]["category_source"] == "mapped"
    assert by_description["COPY CENTER"]["category"] == "Healthcare"
    health_credit = by_description["FEE REVERSAL"]
    assert health_credit["category_source"] == "mapped"
    assert health_credit["category"] == "Refund"
    assert preview["new_category_rows"] == 0


def test_alias_pointing_at_an_incompatible_category_is_ignored(
    client: TestClient,
) -> None:
    """Step 1b: a payment-target alias cannot map a positive row."""
    _login(client)
    mapped = client.post(
        "/api/imports/aliases",
        json={"bank_category": "Dining", "category": "Debt Payments"},
    )
    assert mapped.status_code == 200, mapped.text

    preview = _preview(
        client,
        "Date,Description,Amount,Category\n"
        "2026-03-09,DINNER WITH FRIENDS,45.00,Dining\n",
    )
    row = preview["rows"][0]
    # The alias target (Debt Payments) is a payment category but the row is
    # positive, so the alias is ignored. No sign-compatible close match
    # exists, but the label DOES match the opposite-sign "Food & Dining"
    # category — §12.7c the refund sink wins over a duplicate proposal.
    assert row["category_source"] == "mapped"
    assert row["category"] == "Refund"
    assert preview["new_category_rows"] == 0

    # The same alias maps the sign-compatible (negative) Dining rows, which
    # proves the alias itself is stored and only the sign filtered it out.
    debit = _preview(
        client,
        "Date,Description,Amount,Category\n"
        "2026-03-10,LUNCH,-12.00,Dining\n",
    )
    debit_row = debit["rows"][0]
    assert debit_row["category_source"] == "mapped"
    assert debit_row["category"] == "Debt Payments"


def test_merchant_rule_beats_a_new_category_proposal(client: TestClient) -> None:
    """Step 4 runs after the close match but before the new proposal."""
    _login(client)
    # A user rule for a merchant no seeded rule covers ("amazon" now does,
    # §12.7y — it resolves to Shopping before any custom rule is created).
    rule = client.post(
        "/api/imports/rules",
        json={"pattern": "coffee shop", "category": "Entertainment"},
    )
    assert rule.status_code == 201, rule.text
    preview = _preview(
        client,
        "Date,Description,Amount,Category\n"
        "2026-03-29,COFFEE SHOP,-105.82,Hobby Supplies\n",
    )
    row = preview["rows"][0]
    assert row["category_source"] == "rule"
    assert row["category"] == "Entertainment"
    assert row["bank_category"] == "Hobby Supplies"
    assert preview["new_category_rows"] == 0


def test_alias_round_trip_maps_then_unmaps(client: TestClient) -> None:
    _login(client)
    # A labeled row for a merchant with NO seeded rule (the §12.7y "amazon"
    # rule resolves AMAZON to Shopping, so this uses COFFEE SHOP to keep the
    # label a genuine "new" proposal). §12.7zj: Merchandise is now a seeded
    # category, so the test uses "Hobby Supplies" (label-less, no token-subset
    # match) — the alias round-trip semantics are unchanged.
    csv_text = (
        "Date,Description,Amount,Category\n"
        "2026-03-29,COFFEE SHOP,-105.82,Hobby Supplies\n"
    )
    before = _preview(client, csv_text)
    assert before["rows"][0]["category_source"] == "new"

    mapped = client.post(
        "/api/imports/aliases",
        json={"bank_category": "  Hobby Supplies  ", "category": "Debt Payments"},
    )
    assert mapped.status_code == 200, mapped.text
    aliases = mapped.json()["aliases"]
    # The list includes the seeded Payment/Credit → Transfers alias
    # (sorted by bank category: "Hobby Supplies" < "Payment/Credit").
    assert aliases == [
        {
            "key": "hobby-supplies",
            "bank_category": "Hobby Supplies",
            "category": "Debt Payments",
        },
        {
            "key": "payment-credit",
            "bank_category": "Payment/Credit",
            "category": "Transfers",
        },
    ]

    after = _preview(client, csv_text)
    assert after["rows"][0]["category_source"] == "mapped"
    assert after["rows"][0]["category"] == "Debt Payments"
    assert after["new_category_rows"] == 0

    deleted = client.delete("/api/imports/aliases/hobby-supplies")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"deleted": True}
    remaining = client.get("/api/imports/aliases").json()
    assert [entry["key"] for entry in remaining["aliases"]] == ["payment-credit"]

    removed = _preview(client, csv_text)
    assert removed["rows"][0]["category_source"] == "new"
    assert removed["new_category_rows"] == 1


def test_sign_mismatched_bank_label_resolves_to_refund(client: TestClient) -> None:
    """§12.7c: a bank label whose app category carries the OPPOSITE sign of
    the row lands in the seeded Refund category (no duplicate proposal).

    Mirrors the real Capital One export: the CSV's ``Airfare`` rows are
    expenses while the app's ``Airfare`` category is income-signed — the
    row must resolve to ``Refund`` (mapped), not propose a second
    income-signed "Airfare".
    """
    _login(client)
    created = client.post(
        "/api/tracker/categories",
        json={"name": "Airfare", "is_income": True},
    )
    assert created.status_code == 201, created.text

    preview = _preview(
        client,
        "Date,Description,Amount,Category\n"
        "2026-03-05,FRONTIER AI IFSMRJ,-318.00,Airfare\n",
    )
    row = preview["rows"][0]
    assert row["category_source"] == "mapped"
    assert row["category"] == "Refund"
    assert preview["new_category_rows"] == 0

    # The same label with a positive amount still matches the income
    # Airfare category (sign-compatible) — Refund is the mismatch sink,
    # not a replacement for the real match.
    positive = _preview(
        client,
        "Date,Description,Amount,Category\n"
        "2026-03-06,TURKISH AIRLINES,1169.01,Airfare\n",
    )
    assert positive["rows"][0]["category"] == "Airfare"
    assert positive["rows"][0]["category_source"] == "bank"

    # The Refund row commits with its negative amount (sign-agnostic).
    committed = client.post(
        "/api/imports/commit",
        json={
            "rows": [
                {
                    "line": row["line"],
                    "date": row["date"],
                    "description": row["description"],
                    "amount": row["amount"],
                    "category": row["category"],
                }
            ],
        },
    )
    assert committed.status_code == 201, committed.text
    assert committed.json()["imported"] == 1


def test_refund_category_is_seeded_and_sign_agnostic(client: TestClient) -> None:
    """The Refund sink is seeded on a fresh DB and carries the
    sign-agnostic flag (a refund is money back INTO the card — income-side
    even when the export signs it negative; reports count it as income)."""
    _login(client)
    categories = client.get("/api/tracker/categories").json()
    refund = next(
        (entry for entry in categories if entry["name"] == "Refund"), None
    )
    assert refund is not None
    assert refund["is_income"] is True
    assert refund["sign_agnostic"] is True


def test_refund_missing_falls_back_to_new_proposal(client: TestClient) -> None:
    """When the Refund category was deleted, the mismatched row goes back
    to the plain new-category proposal (fail-safe)."""
    _login(client)
    refund = next(
        entry
        for entry in client.get("/api/tracker/categories").json()
        if entry["name"] == "Refund"
    )
    deleted = client.request(
        "DELETE",
        f"/api/tracker/categories/{refund['id']}",
        json={"replacement": None},
    )
    assert deleted.status_code == 200, deleted.text

    preview = _preview(
        client,
        "Date,Description,Amount,Category\n"
        "2026-03-05,FRONTIER AI IFSMRJ,-318.00,Airfare\n",
    )
    row = preview["rows"][0]
    assert row["category_source"] == "new"
    assert row["category"] == "Airfare"
    assert preview["new_category_rows"] == 1


def test_new_category_rows_commits_only_after_creation(client: TestClient) -> None:
    _login(client)
    # A labeled row for a merchant with NO seeded rule (the §12.7y "amazon"
    # rule resolves AMAZON to Shopping, so this uses COFFEE SHOP to keep the
    # label a genuine "new" proposal). §12.7zj: Merchandise is now a seeded
    # category, so the test creates "Hobby Supplies" instead — the
    # create-then-commit semantics are unchanged.
    csv_text = (
        "Date,Description,Amount,Category\n"
        "2026-03-29,COFFEE SHOP,-105.82,Hobby Supplies\n"
    )
    preview = _preview(client, csv_text, account="checking")
    row = preview["rows"][0]
    assert row["category_source"] == "new"

    # The proposed name is unknown until the category is created → 400.
    rejected = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "rows": [
                {
                    "line": row["line"],
                    "date": row["date"],
                    "description": row["description"],
                    "amount": row["amount"],
                    "category": row["category"],
                }
            ],
        },
    )
    assert rejected.status_code == 400, rejected.text
    assert "unknown category" in rejected.json()["detail"]

    created = client.post(
        "/api/tracker/categories",
        json={"name": "Hobby Supplies", "is_income": False},
    )
    assert created.status_code == 201, created.text

    repreviewed = _preview(client, csv_text, account="checking")
    resolved = repreviewed["rows"][0]
    assert resolved["category_source"] == "bank"
    assert resolved["category"] == "Hobby Supplies"
    assert repreviewed["new_category_rows"] == 0

    committed = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "rows": [
                {
                    "line": resolved["line"],
                    "date": resolved["date"],
                    "description": resolved["description"],
                    "amount": resolved["amount"],
                    "category": resolved["category"],
                }
            ],
        },
    )
    assert committed.status_code == 201, committed.text
    assert committed.json()["imported"] == 1


def test_alias_routes_validation_and_auth(client: TestClient) -> None:
    assert client.get("/api/imports/aliases").status_code == 401
    assert (
        client.post(
            "/api/imports/aliases",
            json={"bank_category": "Dining", "category": "Food & Dining"},
        ).status_code
        == 401
    )
    assert client.delete("/api/imports/aliases/dining").status_code == 401

    _login(client)

    # Pydantic's strip validator runs before min_length, so a
    # whitespace-only value trips the service's blank guard → 400.
    blank = client.post(
        "/api/imports/aliases", json={"bank_category": "Dining", "category": "   "}
    )
    assert blank.status_code == 400, blank.text
    assert "blank" in blank.json()["detail"]

    unknown = client.post(
        "/api/imports/aliases", json={"bank_category": "Dining", "category": "Nope"}
    )
    assert unknown.status_code == 400, unknown.text
    assert "Unknown category" in unknown.json()["detail"]

    # The seeded Payment/Credit → Transfers alias is already present.
    assert [
        entry["key"] for entry in client.get("/api/imports/aliases").json()["aliases"]
    ] == ["payment-credit"]
    missing = client.delete("/api/imports/aliases/never-saved")
    assert missing.status_code == 404, missing.text

    # The list is sorted by bank category, independent of insertion order.
    assert client.post(
        "/api/imports/aliases",
        json={"bank_category": "Zoo", "category": "Other Expenses"},
    ).status_code == 200
    assert client.post(
        "/api/imports/aliases",
        json={"bank_category": "Airfare", "category": "Transportation"},
    ).status_code == 200
    listed = client.get("/api/imports/aliases").json()["aliases"]
    assert [entry["bank_category"] for entry in listed] == [
        "Airfare",
        "Payment/Credit",
        "Zoo",
    ]


def test_alias_pointing_at_a_deleted_category_is_dropped(
    client: TestClient,
) -> None:
    """A dangling alias target disappears from reads (fail-safe)."""
    _login(client)
    saved = client.post(
        "/api/imports/aliases",
        json={"bank_category": "Dining", "category": "Debt Payments"},
    )
    assert saved.status_code == 200, saved.text

    from api.database import SessionLocal

    with SessionLocal() as db:
        category = db.query(models.FinancialCategory).filter_by(
            name="Debt Payments"
        ).one()
        db.delete(category)
        db.commit()

    listed = client.get("/api/imports/aliases").json()["aliases"]
    # Only the seeded Payment/Credit → Transfers alias survives (its
    # target still exists); the deleted target dropped Dining.
    assert listed == [
        {
            "key": "payment-credit",
            "bank_category": "Payment/Credit",
            "category": "Transfers",
        }
    ]

    # A row carrying that bank label no longer resolves through the alias.
    preview = _preview(
        client,
        "Date,Description,Amount,Category\n"
        "2026-03-10,DINNER OUT,-25.00,Dining\n",
    )
    row = preview["rows"][0]
    assert row["category_source"] == "mapped"
    assert row["category"] == "Food & Dining"


def test_transfer_pattern_covers_nfcu_card_payment(client: TestClient) -> None:
    """The NFCU export spells the card payment "Mobile Pmt" (not "Pymt");
    the seeded pattern + merchant rule both catch it → Transfers."""
    _login(client)
    preview = _preview(
        client,
        "Date,Description,Amount\n"
        "2025-12-15,Paid To - Capital One Mobile Pmt Chk 5607361,-6087.02\n",
    )
    row = preview["rows"][0]
    assert row["category_source"] == "rule"
    assert row["category"] == "Transfers"

    # The seeded rules are present for every new pattern family.
    rules = client.get("/api/imports/rules").json()
    patterns = {item["pattern"] for item in rules}
    assert {"mobile pmt", "paid to", "withdrwl", "atm"} <= patterns


def test_transfer_pattern_covers_atm_withdrawal(client: TestClient) -> None:
    """A BOA ATM withdrawal ("WITHDRWL") is cash the user takes out for
    spending — §12.7zd files it under the Withdrawals category, never a
    transfer between own accounts."""
    _login(client)
    preview = _preview(
        client,
        "Date,Description,Amount\n"
        "2025-12-18,BKOFAMERICA ATM 12/18 #000007555 WITHDRWL,-1200.00\n",
    )
    row = preview["rows"][0]
    assert row["category_source"] == "rule"
    assert row["category"] == "Withdrawals"


def test_withdrawal_pattern_falls_back_without_rules(client: TestClient) -> None:
    """§12.7zd: with the seeded rules deleted, an ATM/withdrwl row still
    files under Withdrawals via the built-in pattern — never Transfers."""
    _login(client)
    rules = client.get("/api/imports/rules").json()
    for rule in rules:
        if rule["pattern"] in ("atm", "withdrwl"):
            response = client.request("DELETE", f"/api/imports/rules/{rule['id']}")
            assert response.status_code == 200, response.text
    preview = _preview(
        client,
        "Date,Description,Amount\n"
        "2025-12-18,BKOFAMERICA ATM 12/18 #000007555 WITHDRWL,-1200.00\n",
    )
    row = preview["rows"][0]
    assert row["category"] == "Withdrawals"
    assert row["category_source"] == "rule"


def test_sign_aware_rule_chain_prevents_commit_400(client: TestClient) -> None:
    """§12.7zi: a rule whose target carries the OPPOSITE sign of the row
    never wins — the commit path 400s the cross-sign pair, so the preview
    must downgrade the match instead of showing a row that cannot commit.

    The real failures: a positive ``HOMEGOODS …`` row matched the
    payment-side Shopping rule (created here — the seed has no HomeGoods
    family), and a positive ``…RECURRING FROM CHK…`` row matched the
    payment-side Transfers rule via the built-in pattern. Both must
    resolve commit-safe: the first sign-compatible rule match wins, and a
    sign-incompatible match falls to the sign fallback / Refund sink.
    """
    _login(client)
    # A payment-side rule the row can mismatch against.
    client.post(
        "/api/imports/rules",
        json={"pattern": "homegoods", "category": "Shopping"},
    )
    # A positive row on a payment-side rule target → the Refund sink
    # (sign-agnostic — the commit accepts), never the opposite-signed
    # Shopping category.
    preview = _preview(
        client,
        "Date,Description,Amount\n"
        "2026-06-28,HOMEGOODS #1031 CHAMBLEE GA,64.79\n",
    )
    row = preview["rows"][0]
    assert row["category"] == "Refund"
    assert row["category_source"] == "mapped"
    committed = client.post(
        "/api/imports/commit",
        json={
            "rows": [
                {
                    "line": row["line"],
                    "date": row["date"],
                    "description": row["description"],
                    "amount": row["amount"],
                    "category": row["category"],
                }
            ],
        },
    )
    assert committed.status_code == 201, committed.text

    # The same description NEGATIVE stays on its rule target (the normal
    # spend shape — the sign-aware chain only downgrades mismatches).
    negative = _preview(
        client,
        "Date,Description,Amount\n"
        "2026-06-29,HOMEGOODS #1031 CHAMBLEE GA,-64.79\n",
    )
    assert negative["rows"][0]["category"] == "Shopping"
    assert negative["rows"][0]["category_source"] == "rule"

    # An income-family rule target on a NEGATIVE row downgrades the same
    # way ("zelle payment from" → Other Income vs a negative Zelle row):
    # the built-in transfer detection claims it first (sign-safe), so the
    # commit accepts — the row never lands on an opposite-signed category.
    refund_row = _preview(
        client,
        "Date,Description,Amount\n"
        "2026-07-02,Zelle payment from DAMTE HAILE Conf# abc123,-25.00\n",
    )
    assert refund_row["rows"][0]["category"] == "Transfers"
    assert refund_row["rows"][0]["category_source"] == "rule"


def test_boa_card_payment_family_is_seed_transfers(client: TestClient) -> None:
    """§12.7zi: the BOA card's own payment rows (checking paying the card
    down) resolve to Transfers — a transfer accepts either sign, so the
    commit never 400s them."""
    _login(client)
    for description, amount in [
        ("PAYMENT FROM CHK 5110 CONF#eysx4ox2z", "483.33"),
        ("ONLINE/MOBILE RECURRING FROM CHK 5110", "127.00"),
        ("PAYMENT FROM CHK 5110 CONF#1g9tgozkv", "2147.00"),
    ]:
        preview = _preview(
            client, f"Date,Description,Amount\n2026-04-17,{description},{amount}\n"
        )
        row = preview["rows"][0]
        assert row["category"] == "Transfers", (description, row)
        assert row["category_source"] == "rule"
        committed = client.post(
            "/api/imports/commit",
            json={
                "rows": [
                    {
                        "line": row["line"],
                        "date": row["date"],
                        "description": row["description"],
                        "amount": row["amount"],
                        "category": row["category"],
                    }
                ],
            },
        )
        assert committed.status_code == 201, (description, committed.text)


def test_seed_gpc_rule_priority_beats_the_paid_to_tiebreak(client: TestClient) -> None:
    """§12.7zxi: the real GPC checking rows read "Paid To - Gpc Gpc EFT
    Chk …" — they match BOTH the "paid to" → Transfers rule (7 chars) and
    the "gpc" → Utilities rule (3 chars). The rule sort tiebreaks equal
    priority by pattern length descending, so the SHORTER "gpc" pattern
    used to lose and the utility row derived as Transfers (then the pairing
    pass stamped it "Transfer (unpaired)"). The seed now carries "gpc" at
    priority 1 — priority beats the length tiebreak, the row derives as
    Utilities (category_source "rule")."""
    _login(client)
    rules = client.get("/api/imports/rules").json()
    by_pattern = {rule["pattern"]: rule for rule in rules}
    assert by_pattern["gpc"]["category"] == "Utilities"
    assert by_pattern["gpc"]["priority"] == 1
    assert by_pattern["paid to"]["category"] == "Transfers"
    assert by_pattern["paid to"]["priority"] == 0
    preview = _preview(
        client,
        "Date,Description,Amount\n2026-06-05,Paid To - Gpc Gpc EFT Chk 11100001,-112.64\n",
    )
    row = preview["rows"][0]
    assert row["category"] == "Utilities"
    assert row["category_source"] == "rule"
    # The utility expense never rides the transfer pairing (no leg).
    assert row["leg"] is None


def test_seed_gpc_priority_repoint_is_idempotent(client: TestClient) -> None:
    """§12.7zxi legacy re-point: a production DB whose existing gpc row
    still carries the OLD seeded shape (category Utilities at priority 0)
    gets its priority bumped to 1 on the next ``seed_defaults`` run — but
    a USER-EDITED row (any other priority) is kept as-is."""
    from api.backfills import run_backfills
    from api.seed import seed_defaults
    from api.database import SessionLocal

    _login(client)

    def _gpc_rule() -> dict:
        rules = client.get("/api/imports/rules").json()
        return next(rule for rule in rules if rule["pattern"] == "gpc")

    # The fresh seed inserts the priority-1 row.
    assert _gpc_rule()["priority"] == 1

    # Simulate the legacy production row: the old seeded shape
    # (Utilities @ priority 0). One seed run must bump it back to 1.
    legacy = _gpc_rule()
    edited = client.put(
        f"/api/imports/rules/{legacy['id']}",
        json={"category": "Utilities", "priority": 0},
    )
    assert edited.status_code == 200, edited.text
    assert _gpc_rule()["priority"] == 0
    with SessionLocal() as db:
        seed_defaults(db)
        run_backfills(db)
        db.commit()
    assert _gpc_rule()["priority"] == 1

    # A user-edited priority (2) is NOT the old seeded shape → kept.
    current = _gpc_rule()
    edited = client.put(
        f"/api/imports/rules/{current['id']}",
        json={"priority": 2},
    )
    assert edited.status_code == 200, edited.text
    with SessionLocal() as db:
        seed_defaults(db)
        run_backfills(db)
        db.commit()
    assert _gpc_rule()["priority"] == 2
    assert _gpc_rule()["category"] == "Utilities"


def test_atm_deposit_row_sinks_to_refund(client: TestClient) -> None:
    """§12.7zi: the BOA debit statements carry positive ``BKOFAMERICA ATM
    … DEPOSIT`` rows — cash ARRIVING at the ATM (the bank's deposit line),
    not a withdrawal. The built-in Withdrawals fallback is payment-side, so
    the positive row would 400 at commit; the §12.7c sign-mismatch sink
    takes it instead (Refund, sign-agnostic). A NEGATIVE ATM row (the real
    withdrawal shape) still files under Withdrawals."""
    _login(client)
    deposit = _preview(
        client,
        "Date,Description,Amount\n"
        "2026-09-10,BKOFAMERICA ATM 09/10 #000005243 DEPOSIT BUFORD HW,5000.00\n",
    )
    row = deposit["rows"][0]
    assert row["category"] == "Refund", row
    assert row["category_source"] == "mapped"
    committed = client.post(
        "/api/imports/commit",
        json={
            "rows": [
                {
                    "line": row["line"],
                    "date": row["date"],
                    "description": row["description"],
                    "amount": row["amount"],
                    "category": row["category"],
                }
            ],
        },
    )
    assert committed.status_code == 201, committed.text

    withdrawal = _preview(
        client,
        "Date,Description,Amount\n"
        "2026-09-18,BKOFAMERICA ATM 09/18 #000007555 WITHDRWL,-120.00\n",
    )
    assert withdrawal["rows"][0]["category"] == "Withdrawals"
    assert withdrawal["rows"][0]["category_source"] == "rule"
_SEED_RULE_GOLDEN_ROWS = [
    ("PUBLIX #1777 CHAMBLEE GA", "Groceries"),
    ("H MART DORAVILLE INC DORAVILLE GA", "Groceries"),
    ("MERKATO MARKET LLC ATLANTA GA", "Groceries"),
    ("YESHI MART CLARKSTON GA", "Groceries"),
    ("KROGER #695 ATLANTA GA", "Groceries"),
    ("QT 709 ATLANTA GA", "Transportation"),
    ("QT 795 STONE MOUNTAIN GA", "Transportation"),
    ("CHEVRON 0207762", "Transportation"),
    ("LOWES #01119* CHAMBLEE GA", "Clothing"),
    ("DILLARDS 264 PERIMETER ATLANTA GA", "Clothing"),
    ("T.J. MAXX #1553 CHAMBLEE GA", "Clothing"),
    ("MACYS 0362 DORAVILLE GA", "Clothing"),
    ("MCDONALD'S F36882 DORAVILLE GA", "Food & Dining"),
    ("TST*SIAM THAI RESTAURANT Decatur GA", "Food & Dining"),
    ("TOUS LES JOURS DORAVILLE DORAVILLE GA", "Food & Dining"),
    ("COMCAST / XFINITY 800-266-2278 GA", "Utilities"),
    ("GEORGIA NATURAL DES:UTIL PAYMT ID:051543525132432", "Utilities"),
    ("DEKALB CO GA DES:UTL WTRSWR ID:3135229", "Utilities"),
    ("GPC DES:GPC EFT ID:3261796073CHM", "Utilities"),
    # §12.7zxi: the real GPC checking row reads "Paid To - Gpc Gpc EFT
    # Chk …" — it matches BOTH the "paid to" (7 chars) and "gpc" (3
    # chars) rules; the priority-1 "gpc" rule beats the length tiebreak,
    # so the utility expense must NOT file under Transfers.
    ("Paid To - Gpc Gpc EFT Chk 11100001", "Utilities"),
    # §12.7y (the full statement scan): the new-category families, one row
    # per family from the user's real data.
    ("AMAZON RETA* BC16870J2", "Shopping"),
    ("AMAZON MKTPL*P21EH9DB3", "Shopping"),
    ("BEST BUY 00002345", "Shopping"),
    ("SPOTIFY USA", "Subscriptions"),
    ("KINDERCARE", "Kids"),
    ("AIRBNB HMSTAY", "Travel"),
    ("TURKISH AIRLINES 0980337", "Travel"),
    ("SPIRIT AIRLINES 4021", "Travel"),
    ("MARTA- BREEZE MOBILE", "Transportation"),
    ("ZELLE PAYMENT SENT", "Transfers"),
    # §12.7zd: the Zelle DEPOSIT shape (the user's real rent/family rows)
    # is money arriving — income, never a transfer.
    ("Zelle payment from DAMTE HAILE Conf# fmo5y3dhl", "Other Income"),
    (
        'Zelle payment from  SELAMAWIT G TEKESTE for "rent"; Conf# 99c0ixklw',
        "Other Income",
    ),
    # §12.7zd: the real ATM rows file under Withdrawals (the same rows the
    # "atm"/"withdrwl" patterns above claim).
    ("BKOFAMERICA ATM 12/18 #000007555 WITHDRWL", "Withdrawals"),
    ("BKOFAMERICA ATM 12/24 #000005341 WITHDRWL", "Withdrawals"),
    # §12.7zm: the real NewRez mortgage ACH rows file under Mortgage, not
    # Transfers — "paid to" alone would claim them (it's a substring of the
    # description), so the longer "newrez-shellpoin" pattern must win the
    # equal-priority length tiebreak.
    ("Paid To - NewRez-Shellpoin ACH Pmt Chk 2800008", "Mortgage"),
    ("PMNT SENT TO WU VISAAFT LLC", "Debt Payments"),
    ("ONLINE SCHEDULED PAYMENT", "Transfers"),
    ("OVERDRAFT FEE", "Bank Fees"),
    ("MONTHLY MAINTENANCE FEE", "Bank Fees"),
    ("BANA CLASS ACTION SETTLEMENT", "Other Income"),
    # §12.7zj: the promoted prod-vocabulary families — one row per family,
    # the real descriptions from the user's statements.
    ("CHESTNUT PLACE DES:CHESTNUT P ID:ST-U5X5G9F7L8E0", "Housing"),
    ("7-ELEVEN #24416 ATLANTA GA", "Food & Dining"),
    ("CASH APP TRANSFER FROM DAMTE HAILE", "Transfers"),
    ("HOMEGOODS #1031 CHAMBLEE GA", "Shopping"),
    ("KINDER CARE ATLANTA GA", "Kids"),
    ("AMERICAN AIRLINES 0283476543210", "Travel"),
    ("LATE FEE", "Fee/Interest Charge"),
    ("INTEREST CHARGED ON PURCHASES", "Fee/Interest Charge"),
    ("GLOBALBLUE CHARGES", "Refund"),
    ("SUNOCO STATION 10001", "Gas/Automotive"),
    ("CNFC MEMBERSHIP", "Other Services"),
]


@pytest.mark.parametrize("description,expected", _SEED_RULE_GOLDEN_ROWS)
def test_seeded_merchant_rules_cover_real_import_descriptions(
    client: TestClient, description: str, expected: str
) -> None:
    """Every real BofA/Capital One merchant description resolves through a
    seeded rule to its intended category (table-driven golden test).

    §12.7zi: the amount's sign follows the family — an income family's real
    rows are CREDITS (positive), a payment family's are debits. The old
    blanket ``-12.34`` let income-family rows pin a sign the sign-aware
    chain (correctly) demotes to the Refund sink; each income row here now
    carries its real positive shape.
    """
    _login(client)
    #: §12.7zj: Refund is sign-agnostic — its golden row keeps the sign the
    #: family actually carries (a refund credit on the card statement).
    income_families = {"Other Income"}
    sign_agnostic = {"Refund"}
    if expected in income_families:
        amount = "12.34"
    elif expected in sign_agnostic:
        amount = "-12.34"
    else:
        amount = "-12.34"
    preview = _preview(
        client,
        f"Date,Description,Amount\n2026-01-05,{description},{amount}\n",
    )
    row = preview["rows"][0]
    assert row["category_source"] == "rule"
    assert row["category"] == expected


@pytest.mark.parametrize(
    "description,amount,expected",
    [
        # §12.7zi: the real BOA eStmt payment family — positive amounts on
        # Transfers targets (sign-agnostic via is_transfer).
        ("PAYMENT FROM CHK 5110 CONF#eysx4ox2z", "483.33", "Transfers"),
        ("ONLINE/MOBILE RECURRING FROM CHK 5110", "127.00", "Transfers"),
        ("PAYMENT FROM CHK 5110 CONF#1g9tgozkv", "2147.00", "Transfers"),
        # §12.7zi: a POSITIVE row on a payment-side spend family (the
        # HomeGoods credit shape) downgrades to the Refund sign — the
        # preview's "rule" source becomes "mapped" and the commit accepts.
        ("HOMEGOODS #1031 CHAMBLEE GA", "64.79", "Refund"),
        ("LOWES #01119* CHAMBLEE GA", "0.73", "Refund"),
    ],
)
def test_sign_mismatch_rows_resolve_commit_safe(
    client: TestClient, description: str, amount: str, expected: str
) -> None:
    """§12.7zi: sign-mismatched rows never suggest a category the commit
    would 400 — transfer targets stay "rule", spend families sink to the
    Refund sign ("mapped")."""
    _login(client)
    # The HomeGoods/Lowes spend families the mismatch tests rely on.
    client.post(
        "/api/imports/rules",
        json={"pattern": "homegoods", "category": "Shopping"},
    )
    preview = _preview(
        client, f"Date,Description,Amount\n2026-04-17,{description},{amount}\n"
    )
    row = preview["rows"][0]
    assert row["category"] == expected, (description, row)
    assert row["category_source"] == ("rule" if expected == "Transfers" else "mapped")


def test_recategorize_moves_rows_in_bulk(client: TestClient) -> None:
    """PUT /transactions/recategorize re-tags every row of a category."""
    _login(client)
    # Create two mis-filed rows, then move them.
    for index in range(2):
        created = client.post(
            "/api/tracker/transactions",
            json={
                "date": f"2026-01-0{index + 1}T00:00:00Z",
                "description": f"MISC PAYMENT {index}",
                "amount": "-50.00",
                "category": "Other Expenses",
            },
        )
        assert created.status_code == 201, created.text

    response = client.put(
        "/api/tracker/transactions/recategorize",
        json={"source": "Other Expenses", "target": "Debt Payments"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["categorized"] >= 2
    assert "Debt Payments" in body["message"]

    transactions = client.get("/api/tracker/transactions").json()
    assert all(row["category"] == "Debt Payments" for row in transactions)

    # Unknown target → 400; a no-op move → 0.
    missing = client.put(
        "/api/tracker/transactions/recategorize",
        json={"source": "Debt Payments", "target": "Nope"},
    )
    assert missing.status_code == 400, missing.text
    noop = client.put(
        "/api/tracker/transactions/recategorize",
        json={"source": "Debt Payments", "target": "Debt Payments"},
    )
    assert noop.status_code == 200
    assert noop.json()["categorized"] == 0


def test_recategorize_description_filter_narrows_the_move(client: TestClient) -> None:
    """The description filter moves only matching rows of the category."""
    _login(client)
    for description, amount in [
        ("CHESTNUT PLACE", "-4487.54"),
        ("PUBLIX #1777 CHAMBLEE GA", "-9.63"),
        ("MISC PAYMENT", "-25.00"),
    ]:
        created = client.post(
            "/api/tracker/transactions",
            json={
                "date": "2026-01-01T00:00:00Z",
                "description": description,
                "amount": amount,
                "category": "Other Expenses",
            },
        )
        assert created.status_code == 201, created.text

    response = client.put(
        "/api/tracker/transactions/recategorize",
        json={
            "source": "Other Expenses",
            "target": "Mortgage",
            "description_contains": "chestnut",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["categorized"] == 1

    transactions = client.get("/api/tracker/transactions").json()
    moved = [row for row in transactions if row["description"] == "CHESTNUT PLACE"]
    assert moved and moved[0]["category"] == "Mortgage"
    others = [
        row for row in transactions if row["description"] != "CHESTNUT PLACE"
    ]
    assert all(row["category"] == "Other Expenses" for row in others)


# ---------------------------------------------------------------------------
# §12.7z: the re-run rule engine (POST /api/imports/rules/rerun)
# ---------------------------------------------------------------------------


def test_rerun_rule_engine_re_tags_rule_matched_rows(client: TestClient) -> None:
    """The engine re-applies seeded rules to already-imported rows.

    A row imported before the rule existed (or with a mis-filed category)
    is re-categorised when the rule matches its description — the
    Banking-settings "Re-run rules" action, without re-importing.
    """
    _login(client)
    _commit_csv(
        client,
        "Date,Description,Amount,Category\n"
        "2026-01-15,PUBLIX #1777 CHAMBLEE GA,-42.10,Other Expenses\n"
        "2026-01-16,SPOTIFY USA,-11.99,Other Expenses\n",
        "jan.csv",
    )
    # The rows sit in Other Expenses (the pre-rule import); the seeded
    # publix/spotify rules now claim them.
    result = client.post("/api/imports/rules/rerun")
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["updated"] == 2
    assert body["rules_evaluated"] > 0
    assert body["message"]

    transactions = client.get("/api/tracker/transactions").json()
    by_description = {row["description"]: row for row in transactions}
    assert by_description["PUBLIX #1777 CHAMBLEE GA"]["category"] == "Groceries"
    assert by_description["SPOTIFY USA"]["category"] == "Subscriptions"

    # A second run is a no-op: every row already carries the rule category.
    again = client.post("/api/imports/rules/rerun")
    assert again.json()["updated"] == 0


def test_rerun_rule_engine_keeps_manual_choices(client: TestClient) -> None:
    """The engine only asserts rules: a row whose category the user set by
    hand (or via a per-row override) keeps it — no rule overwrite."""
    _login(client)
    _commit_csv(
        client,
        "Date,Description,Amount,Category\n"
        "2026-01-15,PUBLIX #1777 CHAMBLEE GA,-42.10,Housing\n",
        "jan.csv",
    )
    result = client.post("/api/imports/rules/rerun")
    assert result.status_code == 200, result.text
    # The publix rule suggests Groceries, but the row was committed under
    # the deliberate "Housing" choice — the engine skips it.
    assert result.json()["updated"] == 0
    transactions = client.get("/api/tracker/transactions").json()
    assert transactions[0]["category"] == "Housing"


def test_rerun_rule_engine_single_rule_path(client: TestClient) -> None:
    """POST /rules/rerun/{rule_id} narrows the run to one rule's pattern."""
    _login(client)
    _commit_csv(
        client,
        "Date,Description,Amount,Category\n"
        "2026-01-15,PUBLIX #1777 CHAMBLEE GA,-42.10,Other Expenses\n"
        "2026-01-16,SPOTIFY USA,-11.99,Other Expenses\n",
        "jan.csv",
    )
    publix = next(
        row
        for row in client.get("/api/imports/rules").json()
        if row["pattern"] == "publix"
    )
    result = client.post(f"/api/imports/rules/rerun/{publix['id']}")
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["rules_evaluated"] == 1
    assert body["updated"] == 1

    transactions = client.get("/api/tracker/transactions").json()
    by_description = {row["description"]: row for row in transactions}
    assert by_description["PUBLIX #1777 CHAMBLEE GA"]["category"] == "Groceries"
    # The spotify row was outside the single-rule run.
    assert by_description["SPOTIFY USA"]["category"] == "Other Expenses"

    # Unknown rule → 404.
    missing = client.post("/api/imports/rules/rerun/999999")
    assert missing.status_code == 404


def test_rerun_rule_engine_requires_auth(client: TestClient) -> None:
    assert client.post("/api/imports/rules/rerun").status_code == 401
    assert client.post("/api/imports/rules/rerun/1").status_code == 401


# ---------------------------------------------------------------------------
# §12.7y-next: the AI-proposes-a-category-and-rule approval flow
# ---------------------------------------------------------------------------


def _fake_category_gate(items: list):
    """A stand-in ``ask_category_gate`` returning the given suggestion items."""

    def _fake(summary: str, model: str = "m", timeout: float = 60.0):
        from ai.gate import CategorySuggestion, CategorySuggestionResult

        return CategorySuggestionResult(
            suggestions=[CategorySuggestion(**item) for item in items],
            error=None,
        )

    return _fake


def _patch_gate(monkeypatch, items: list) -> None:
    from ai import gate as ai_gate

    monkeypatch.setattr(ai_gate, "ask_category_gate", _fake_category_gate(items))


def test_suggest_requires_auth(client: TestClient) -> None:
    assert (
        client.post(
            "/api/imports/rules/suggest",
            json={"csv_text": "Date,Description,Amount\n2026-01-01,X,-1.00\n"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/imports/rules/suggestions/accept",
            json={"patterns": ["x"], "category": "X"},
        ).status_code
        == 401
    )


def test_suggest_empty_when_everything_is_ruleed(client: TestClient) -> None:
    """No unruled rows → no gate call, no suggestions, no error."""
    _login(client)
    response = client.post(
        "/api/imports/rules/suggest",
        json={
            "csv_text": (
                "Date,Description,Amount\n"
                "2026-01-15,PUBLIX #1777 CHAMBLEE GA,-42.10\n"
            ),
            "account": "checking",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["suggestions"] == []
    assert body["error"] == ""


def test_suggest_fails_safe_without_llm(client: TestClient) -> None:
    """No LLM host configured → the gate fail-safes: empty + the error."""
    _login(client)
    response = client.post(
        "/api/imports/rules/suggest",
        json={
            "csv_text": (
                "Date,Description,Amount\n"
                "2026-01-15,SOME UNRULLED MERCHANT,-9.99\n"
            ),
            "account": "checking",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["suggestions"] == []
    assert "Fail-safe" in body["error"]


def test_suggest_returns_validated_proposals(client: TestClient, monkeypatch) -> None:
    """The gate proposes a rule; the service validates it against the rows."""
    _login(client)
    _patch_gate(
        monkeypatch,
        [
            {
                "pattern": "some unrulled merchant",
                "category": "Food & Dining",
                "create_category": False,
                "is_income": False,
                "reason": "It is a merchant.",
            }
        ],
    )
    response = client.post(
        "/api/imports/rules/suggest",
        json={
            "csv_text": (
                "Date,Description,Amount\n"
                "2026-01-15,SOME UNRULLED MERCHANT,-9.99\n"
            ),
            "account": "checking",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["error"] == ""
    assert len(body["suggestions"]) == 1
    suggestion = body["suggestions"][0]
    assert suggestion["pattern"] == "some unrulled merchant"
    assert suggestion["category"] == "Food & Dining"
    assert suggestion["create_category"] is False
    assert suggestion["is_income"] is False
    assert suggestion["examples"] == ["SOME UNRULLED MERCHANT"]


def test_suggest_drops_an_invented_pattern(client: TestClient, monkeypatch) -> None:
    """A pattern no description contains is dropped — never surfaced."""
    _login(client)
    _patch_gate(
        monkeypatch,
        [
            {
                "pattern": "totally invented token",
                "category": "Food & Dining",
                "create_category": False,
                "is_income": False,
                "reason": "Hallucinated.",
            },
            {
                "pattern": "some unrulled merchant",
                "category": "Food & Dining",
                "create_category": False,
                "is_income": False,
                "reason": "Real token.",
            },
        ],
    )
    response = client.post(
        "/api/imports/rules/suggest",
        json={
            "csv_text": (
                "Date,Description,Amount\n"
                "2026-01-15,SOME UNRULLED MERCHANT,-9.99\n"
            ),
            "account": "checking",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["suggestions"]) == 1
    assert body["suggestions"][0]["pattern"] == "some unrulled merchant"


def test_suggest_drops_a_wrong_sign_category(client: TestClient, monkeypatch) -> None:
    """A payment rule aimed at an income category is dropped (the commit 400s it)."""
    _login(client)
    _patch_gate(
        monkeypatch,
        [
            {
                "pattern": "some unrulled merchant",
                "category": "Salary",
                "create_category": False,
                "is_income": False,
                "reason": "Wrong sign.",
            }
        ],
    )
    response = client.post(
        "/api/imports/rules/suggest",
        json={
            "csv_text": (
                "Date,Description,Amount\n"
                "2026-01-15,SOME UNRULLED MERCHANT,-9.99\n"
            ),
            "account": "checking",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["suggestions"] == []


def test_accept_seeds_the_category_and_rule(client: TestClient) -> None:
    """Accept: creates the new category, seeds the rule, re-runs the engine."""
    _login(client)
    # A committed row sitting in the catchall the new rule will claim.
    # §12.7zj: Merchandise is now a seeded category, so the accept test uses
    # "Hobby Supplies" (unseeded) — create_category must still be True.
    _commit_csv(
        client,
        "Date,Description,Amount,Category\n"
        "2026-01-15,SOME UNRULLED MERCHANT,-9.99,Other Expenses\n",
        "jan.csv",
    )
    response = client.post(
        "/api/imports/rules/suggestions/accept",
        json={
            "patterns": ["SOME UNRULLED MERCHANT"],
            "category": "Hobby Supplies",
            "create_category": True,
            "is_income": False,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["category_created"] is True
    assert body["category"] == "Hobby Supplies"
    assert body["rule"] is not None
    assert body["rule"]["pattern"] == "some unrulled merchant"
    assert body["rule"]["category"] == "Hobby Supplies"
    # The engine re-categorized the catchall row with the new rule.
    assert body["rerun_updated"] == 1

    categories = {row["name"] for row in client.get("/api/tracker/categories").json()}
    assert "Hobby Supplies" in categories
    transactions = client.get("/api/tracker/transactions").json()
    assert transactions[0]["category"] == "Hobby Supplies"


def test_accept_is_idempotent(client: TestClient) -> None:
    """A second accept: the category exists, the rule exists — no duplicates."""
    _login(client)
    _commit_csv(
        client,
        "Date,Description,Amount,Category\n"
        "2026-01-15,SOME UNRULLED MERCHANT,-9.99,Other Expenses\n",
        "jan.csv",
    )
    first = client.post(
        "/api/imports/rules/suggestions/accept",
        json={
            "patterns": ["SOME UNRULLED MERCHANT"],
            "category": "Hobby Supplies",
            "create_category": True,
            "is_income": False,
        },
    )
    assert first.status_code == 201, first.text
    second = client.post(
        "/api/imports/rules/suggestions/accept",
        json={
            "patterns": ["SOME UNRULLED MERCHANT"],
            "category": "Hobby Supplies",
            "create_category": True,
            "is_income": False,
        },
    )
    assert second.status_code == 201, second.text
    body = second.json()
    # No second category, no second rule (the pattern is taken), nothing to re-run.
    assert body["category_created"] is False
    assert body["rule"] is None
    assert body["rerun_updated"] == 0
    categories = [
        row["name"] for row in client.get("/api/tracker/categories").json()
    ]
    assert categories.count("Hobby Supplies") == 1


def test_accept_seeds_multiple_patterns(client: TestClient) -> None:
    """One accept may seed several patterns (a family's description variants)."""
    _login(client)
    _commit_csv(
        client,
        "Date,Description,Amount,Category\n"
        "2026-01-15,SOME UNRULLED MERCHANT,-9.99,Other Expenses\n"
        "2026-01-16,SOME UNRULLED MERCHANT LLC,-9.99,Other Expenses\n",
        "jan.csv",
    )
    response = client.post(
        "/api/imports/rules/suggestions/accept",
        json={
            "patterns": [
                "SOME UNRULLED MERCHANT",
                "SOME UNRULLED MERCHANT LLC",
            ],
            "category": "Hobby Supplies",
            "create_category": True,
            "is_income": False,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["category_created"] is True
    assert body["rule"] is not None
    # Both rows were in the catchall; the engine re-tagged both.
    assert body["rerun_updated"] == 2
    transactions = client.get("/api/tracker/transactions").json()
    assert {row["category"] for row in transactions} == {"Hobby Supplies"}


def test_accept_rejects_an_unknown_category(client: TestClient) -> None:
    """create_category false + a missing category → 400 (the rule needs a target)."""
    _login(client)
    response = client.post(
        "/api/imports/rules/suggestions/accept",
        json={
            "patterns": ["some merchant"],
            "category": "Nope",
            "create_category": False,
            "is_income": False,
        },
    )
    assert response.status_code == 400, response.text
    assert "Unknown category" in response.json()["detail"]


def test_accept_keeps_deliberate_choices(client: TestClient) -> None:
    """The engine's catchall/orphan guard: a row outside a catchall keeps its category."""
    _login(client)
    _commit_csv(
        client,
        "Date,Description,Amount,Category\n"
        "2026-01-15,SOME UNRULLED MERCHANT,-9.99,Housing\n",
        "jan.csv",
    )
    response = client.post(
        "/api/imports/rules/suggestions/accept",
        json={
            "patterns": ["SOME UNRULLED MERCHANT"],
            "category": "Merchandise",
            "create_category": True,
            "is_income": False,
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["rerun_updated"] == 0
    transactions = client.get("/api/tracker/transactions").json()
    assert transactions[0]["category"] == "Housing"


def test_suggest_skips_ruled_rows(client: TestClient, monkeypatch) -> None:
    """A row a seeded rule already claims is NOT part of the unruled families."""
    _login(client)
    # "publix" is a seeded rule → Groceries; it must never reach the gate.
    _patch_gate(
        monkeypatch,
        [
            {
                "pattern": "some unrulled merchant",
                "category": "Food & Dining",
                "create_category": False,
                "is_income": False,
                "reason": "Real token.",
            }
        ],
    )
    response = client.post(
        "/api/imports/rules/suggest",
        json={
            "csv_text": (
                "Date,Description,Amount\n"
                "2026-01-15,PUBLIX #1777 CHAMBLEE GA,-42.10\n"
                "2026-01-15,SOME UNRULLED MERCHANT,-9.99\n"
            ),
            "account": "checking",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # Only the unrulled merchant's family reached the gate.
    assert len(body["suggestions"]) == 1
    assert body["suggestions"][0]["examples"] == ["SOME UNRULLED MERCHANT"]


# ---------------------------------------------------------------------------
# §12.7zh-next: the statements-pipeline AI suggestions (rows variant)
# ---------------------------------------------------------------------------


def test_suggest_rows_requires_auth(client: TestClient) -> None:
    assert (
        client.post(
            "/api/imports/rules/suggest",
            json={
                "rows": [
                    {
                        "date": "2026-01-15",
                        "description": "SOME UNRULLED MERCHANT",
                        "amount": "-9.99",
                    }
                ]
            },
        ).status_code
        == 401
    )


def test_suggest_rows_requires_exactly_one_source(client: TestClient) -> None:
    """Neither source AND both sources are 422 — exactly one must carry rows."""
    _login(client)
    assert (
        client.post("/api/imports/rules/suggest", json={"account": "checking"}).status_code
        == 422
    )
    assert (
        client.post(
            "/api/imports/rules/suggest",
            json={
                "csv_text": "Date,Description,Amount\n2026-01-15,X,-1.00\n",
                "rows": [
                    {"date": "2026-01-15", "description": "X", "amount": "-1.00"}
                ],
            },
        ).status_code
        == 422
    )


def test_suggest_rows_returns_validated_proposals(client: TestClient, monkeypatch) -> None:
    """The statements rows reach the gate and validate like the CSV path."""
    _login(client)
    _patch_gate(
        monkeypatch,
        [
            {
                "pattern": "some unrulled merchant",
                "category": "Food & Dining",
                "create_category": False,
                "is_income": False,
                "reason": "It is a merchant.",
            }
        ],
    )
    response = client.post(
        "/api/imports/rules/suggest",
        json={
            "rows": [
                {
                    "date": "2026-01-15",
                    "description": "SOME UNRULLED MERCHANT",
                    "amount": "-9.99",
                }
            ],
            "account": "checking",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["error"] == ""
    assert len(body["suggestions"]) == 1
    suggestion = body["suggestions"][0]
    assert suggestion["pattern"] == "some unrulled merchant"
    assert suggestion["category"] == "Food & Dining"
    assert suggestion["examples"] == ["SOME UNRULLED MERCHANT"]


def test_suggest_rows_skips_the_row_category_override(client: TestClient, monkeypatch) -> None:
    """A row with the user's per-row category choice is CLAIMED, not re-proposed.

    The override rides as a bank-provided category (the same step that
    outranks the merchant rules), so the row is no longer unruled — the
    gate only sees the rows still without a decision.
    """
    _login(client)
    _patch_gate(
        monkeypatch,
        [
            {
                "pattern": "another unruled shop",
                "category": "Food & Dining",
                "create_category": False,
                "is_income": False,
                "reason": "Real token.",
            }
        ],
    )
    response = client.post(
        "/api/imports/rules/suggest",
        json={
            "rows": [
                {
                    "date": "2026-01-15",
                    "description": "SOME UNRULLED MERCHANT",
                    "amount": "-9.99",
                    "category": "Food & Dining",
                },
                {
                    "date": "2026-01-16",
                    "description": "ANOTHER UNRULED SHOP",
                    "amount": "-4.00",
                },
            ],
            "account": "checking",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # Only the override-less row's family reached the gate.
    assert len(body["suggestions"]) == 1
    assert body["suggestions"][0]["examples"] == ["ANOTHER UNRULED SHOP"]


def test_suggest_rows_empty_when_everything_is_ruleed(client: TestClient) -> None:
    """Every row claimed (a seeded rule) → no gate call, empty answer."""
    _login(client)
    response = client.post(
        "/api/imports/rules/suggest",
        json={
            "rows": [
                {
                    "date": "2026-01-15",
                    "description": "PUBLIX #1777 CHAMBLEE GA",
                    "amount": "-42.10",
                }
            ],
            "account": "checking",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["suggestions"] == []
    assert body["error"] == ""
# ---------------------------------------------------------------------------
# §12.7zo: main-category buckets + review-selected income sources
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
            "account_number": str(1000 + abs(hash(label)) % 8999),
            "label": label,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


BUCKET_CSV = (
    "Date,Description,Amount,Category\n"
    "2026-03-10,ACME PAYROLL,2500.00,Salary\n"
    "2026-03-12,COFFEE SHOP,-4.50,Food & Dining\n"
)


def _commit_bucket_rows(
    client: TestClient, csv_text: str, account: str, **extra: object
) -> dict:
    """Preview + commit every valid row of ``csv_text`` under ``account``."""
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
    body: dict = {"account": account, "filename": "bucket.csv", "rows": rows}
    body.update(extra)
    response = client.post("/api/imports/commit", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _transactions_by_description(client: TestClient) -> dict:
    listed = client.get("/api/tracker/transactions")
    assert listed.status_code == 200, listed.text
    return {tx["description"]: tx for tx in listed.json()}


def test_commit_tags_buckets_from_bound_account_kind(client: TestClient) -> None:
    """§12.7zq: the bound account's kind + the row's SIGN drive the
    commit-time bucket tag — a checking-bound salary (positive) tags
    deposit, a checking-bound coffee (negative) tags payment, a
    mortgage-bound servicing row (negative) tags loan."""
    _login(client)
    checking = _create_account(client, "checking", "Test Checking")
    mortgage = _create_account(client, "mortgage", "NFCU Mortgage")

    # Checking-bound rows: the sign decides (positive → deposit, negative
    # → payment).
    _commit_bucket_rows(client, BUCKET_CSV, "checking", account_id=checking["id"])
    # Mortgage-bound servicing rows tag loan.
    _commit_bucket_rows(
        client,
        "Date,Description,Amount,Category\n2026-03-11,NEWREZ ACH,-1850.00,Mortgage\n",
        "mortgage",
        account_id=mortgage["id"],
    )

    by_description = _transactions_by_description(client)
    assert by_description["ACME PAYROLL"]["bucket"] == "deposit"
    assert by_description["COFFEE SHOP"]["bucket"] == "payment"
    assert by_description["NEWREZ ACH"]["bucket"] == "loan"


def test_commit_tags_buckets_from_generic_statement_label(client: TestClient) -> None:
    """§12.7zq: the generic-label layer is GONE — an unbound row's bucket
    falls straight to its category's bucket (Debit/Credit Card/Mortgage
    labels no longer influence the tag): a negative Food & Dining row tags
    payment, a negative Shopping row tags payment, a negative Mortgage row
    tags loan."""
    _login(client)
    _commit_bucket_rows(
        client,
        "Date,Description,Amount,Category\n2026-03-10,GROCERY MART,-60.00,Food & Dining\n",
        "Debit",
    )
    _commit_bucket_rows(
        client,
        "Date,Description,Amount,Category\n2026-03-11,AMZN,-12.99,Shopping\n",
        "Credit Card",
    )
    _commit_bucket_rows(
        client,
        "Date,Description,Amount,Category\n2026-03-12,NEWREZ ACH,-1850.00,Mortgage\n",
        "Mortgage",
    )

    by_description = _transactions_by_description(client)
    assert by_description["GROCERY MART"]["bucket"] == "payment"
    assert by_description["AMZN"]["bucket"] == "payment"
    assert by_description["NEWREZ ACH"]["bucket"] == "loan"


def test_commit_bucket_falls_back_to_the_category_bucket(client: TestClient) -> None:
    """Unknown label + no bound account → the category's own bucket."""
    _login(client)
    # "Weird Export" is not a known label; the Mortgage category is the loan
    # bucket, so the row still tags loan.
    _commit_bucket_rows(
        client,
        "Date,Description,Amount,Category\n2026-03-12,NEWREZ ACH,-1850.00,Mortgage\n",
        "Weird Export",
    )
    by_description = _transactions_by_description(client)
    assert by_description["NEWREZ ACH"]["bucket"] == "loan"


def test_commit_writes_review_selected_source_id(client: TestClient) -> None:
    """``ImportCommitRow.source_id`` lands on the committed transaction."""
    _login(client)
    employer = client.post(
        "/api/incomes/sources", json={"name": "Acme Corp", "kind": "w2_employer"}
    )
    assert employer.status_code == 201, employer.text
    employer_id = employer.json()["id"]

    preview = _preview(client, BUCKET_CSV, account="checking")
    rows = []
    for row in preview["rows"]:
        if row["errors"] or row["duplicate"]:
            continue
        entry = {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        if row["category"] == "Salary":
            entry["source_id"] = employer_id
        rows.append(entry)
    response = client.post(
        "/api/imports/commit",
        json={"account": "checking", "filename": "src.csv", "rows": rows},
    )
    assert response.status_code == 201, response.text

    by_description = _transactions_by_description(client)
    assert by_description["ACME PAYROLL"]["source_id"] == employer_id
    assert by_description["COFFEE SHOP"]["source_id"] is None


def test_commit_respects_the_row_level_bucket_override(client: TestClient) -> None:
    """§12.7zzz16: ``ImportCommitRow.bucket`` (the edit dialogs' Bucket
    select) WINS the derive stage's sign/kind derivation — a checking-bound
    negative (sign-derived "payment") row stamps the user's "loan" instead,
    and a row WITHOUT the override keeps the derived tag."""
    _login(client)
    checking = _create_account(client, "checking", "Bucket Checking")
    preview = _preview(
        client,
        "Date,Description,Amount,Category\n"
        "2026-03-10,COFFEE SHOP,-4.50,Food & Dining\n"
        "2026-03-11,GAS STATION,-40.00,Food & Dining\n",
        account="checking",
    )
    rows = []
    for row in preview["rows"]:
        entry = {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        if row["description"] == "COFFEE SHOP":
            # The user's explicit override wins the sign-derived payment.
            entry["bucket"] = "loan"
        rows.append(entry)
    response = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "account_id": checking["id"],
            "filename": "bucket-override.csv",
            "rows": rows,
        },
    )
    assert response.status_code == 201, response.text
    by_description = _transactions_by_description(client)
    assert by_description["COFFEE SHOP"]["bucket"] == "loan"
    # The row WITHOUT the override keeps the sign-derived tag.
    assert by_description["GAS STATION"]["bucket"] == "payment"


def test_process_respects_the_row_level_bucket_override(
    client: TestClient,
) -> None:
    """§12.7zzz16: the PROCESSING stage's dry run carries a row's explicit
    ``bucket`` (the edit dialogs' Bucket select) onto the planned row —
    the plan shows exactly what the commit will stamp; a row without the
    override keeps the derived bucket."""
    _login(client)
    body = _process_rows(
        client,
        [
            {
                "line": 2,
                "date": "2026-03-10",
                "description": "COFFEE SHOP",
                "amount": "-4.50",
                "category": "Food & Dining",
                # The user's explicit override wins the sign-derived tag.
                "bucket": "loan",
            },
            {
                "line": 3,
                "date": "2026-03-11",
                "description": "GAS STATION",
                "amount": "-40.00",
                "category": "Food & Dining",
            },
        ],
    )
    assert body["importable"] == 2
    first, second = body["rows"]
    assert first["bucket"] == "loan"
    # Unbound checking-free rows: the derive stage's sign fallback still
    # tags the row without an override (the unbound sign bucket is
    # "payment" for a negative row).
    assert second["bucket"] is not None


def test_commit_respects_the_row_level_leg_override(client: TestClient) -> None:
    """§12.7zr: ``ImportCommitRow.leg`` (the Edit Selected dialog's Leg
    select) wins the committed transaction's ``direction`` — the pairing
    math still ran (the Transfer row forms, ``transfers_created`` counts
    it) but the user's leg is the stamped direction, and the unseeded
    partner receives the pair's complement."""
    from api.database import SessionLocal

    _login(client)
    checking = _create_account(client, "checking", "Leg Checking")
    _create_account(client, "savings", "Leg Savings")
    preview = _preview(
        client,
        "Date,Description,Amount,Category\n"
        "2026-03-10,Transfer From Shares,6087.02,Transfers\n"
        "2026-03-10,Transfer To Checking,-6087.02,Transfers\n",
        account="checking",
    )
    rows = []
    for row in preview["rows"]:
        entry = {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        if row["description"] == "Transfer From Shares":
            # The user's explicit leg: the POSITIVE leg is the outflow.
            entry["leg"] = "outflow"
        rows.append(entry)
    response = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "account_id": checking["id"],
            "filename": "leg.csv",
            "rows": rows,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["transfers_created"] == 1
    with SessionLocal() as db:
        transfers = db.query(models.Transfer).all()
        assert len(transfers) == 1
        txs = {
            tx.description: tx
            for tx in db.query(models.Transaction).all()
        }
        # The user's leg is the outflow (money leaves); the unseeded
        # partner receives the complement (the inflow).
        assert txs["Transfer From Shares"].direction == "outflow"
        assert txs["Transfer To Checking"].direction == "inflow"
        assert txs["Transfer From Shares"].account_id == checking["id"]


def test_commit_rejects_an_unknown_source_id(client: TestClient) -> None:
    """A bad source id fails the whole commit with a 400 — not a silent
    unbound row."""
    _login(client)
    preview = _preview(client, BUCKET_CSV, account="checking")
    rows = [
        {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
            "source_id": 999,
        }
        for row in preview["rows"]
        if not row["errors"] and not row["duplicate"]
    ]
    response = client.post(
        "/api/imports/commit",
        json={"account": "checking", "filename": "bad.csv", "rows": rows},
    )
    assert response.status_code == 400, response.text
    assert "Unknown income source '999'" in response.json()["detail"]


def test_preview_carries_the_staged_flags(client: TestClient) -> None:
    """§12.7zzz: the preview rows carry the STAGED table's per-cell flag
    map — each flag answers "what is missing, and what fixes it". The
    flags derive from the same values that fill the cells: an unbound row
    flags the account, an untagged row flags the bucket, an unpaired
    transfer row flags the leg, an unassigned row flags the source — and a
    filled cell never flags."""
    _login(client)
    account = client.post(
        "/api/accounts",
        json={
            "institution": "Capital One",
            "kind": "credit_card",
            "account_number": "20261220",
            "label": "Capital One Credit Card",
        },
    )
    assert account.status_code == 201, account.text

    preview = _preview(
        client,
        "Date,Description,Amount\n"
        "2026-03-10,CAPITAL ONE MOBILE PYMT,2000.00\n"
        "2026-03-12,PURCHASE ADJUSTMENT,25.91\n",
        account="credit card",
    )
    payment, adjustment = preview["rows"]
    # Both rows resolve their category (the seeded mobile-pmt rule / the
    # refund sink) and bind to the matched card account — so the
    # account/category/bucket flags never fire; the unpaired transfer row
    # flags its leg, the adjustment row flags its unassigned source.
    assert "account" not in payment["flags"]
    assert "category" not in payment["flags"]
    assert "bucket" not in payment["flags"]
    assert "leg" in payment["flags"]  # unpaired transfer row
    assert "source" in payment["flags"]  # unassigned
    assert "account" not in adjustment["flags"]
    assert "leg" not in adjustment["flags"]  # not a transfer row
    assert "source" in adjustment["flags"]


def test_preview_flags_a_row_nothing_classified(client: TestClient) -> None:
    """§12.7zzz: an UNBOUND row with no category carries the fix prompts
    — the staged table renders them so the user knows what to fix before
    processing."""
    _login(client)
    preview = _preview(client, "Date,Description,Amount\n2026-03-10,MYSTERY ROW,10.00\n")
    row = preview["rows"][0]
    # The row resolves the income fallback category (the sign split) and
    # binds nothing (the label matches no account) — the account flag
    # fires; the bucket falls back to the category's own (the fallback
    # category carries none here → the bucket flag fires too).
    assert row["category"] is not None
    assert "account" in row["flags"]
    assert row["flags"]["account"].startswith("Unbound")


def test_preview_derives_the_source_from_existing_sources(
    client: TestClient,
) -> None:
    """§12.7zu: the preview derives the source per row — a positive
    non-transfer row whose family label matches an existing source shows
    it (the Source column is never silently "—"), everything else stays
    Unassigned."""
    _login(client)
    employer = client.post(
        "/api/incomes/sources", json={"name": "Acme Corp", "kind": "salary"}
    )
    assert employer.status_code == 201, employer.text
    employer_id = employer.json()["id"]

    preview = _preview(
        client,
        "Date,Description,Amount,Category\n"
        "2026-03-10,Deposit - ACH Paid From 81581 Acme Corp Payroll 01Afd1,2500.00,Salary\n"
        "2026-03-12,COFFEE SHOP,-4.50,Food & Dining\n",
        account="checking",
    )
    payroll, coffee = preview["rows"]
    # The family-label normalization strips the boilerplate + the digit
    # tokens + the trailing role → "Acme Corp" matches the source.
    assert payroll["source_id"] == employer_id
    # A payment row never sources (a source is a SOURCE OF INCOME).
    assert coffee["source_id"] is None


def test_preview_duplicate_row_echoes_the_original_source(
    client: TestClient,
) -> None:
    """§12.7zu (the duplicate-echo gap): a re-imported duplicate shows
    the ORIGINAL commit's source — the user's earlier binding wins over
    the fresh derivation, so the preview shows what the commit did."""
    _login(client)
    employer = client.post(
        "/api/incomes/sources", json={"name": "Acme Corp", "kind": "salary"}
    )
    assert employer.status_code == 201, employer.text
    employer_id = employer.json()["id"]

    csv_text = (
        "Date,Description,Amount,Category\n"
        "2026-03-10,DEPOSIT - ACH PAID FROM 81581 ACME CORP PAYROLL 01AFD1,2500.00,Salary\n"
    )
    # First pass: unbound — the derivation claims the source.
    preview = _preview(client, csv_text, account="checking")
    assert preview["rows"][0]["source_id"] == employer_id
    # Commit the row (no explicit source — the commit's own plan derives
    # the same id).
    commit = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "filename": "echo.csv",
            "rows": [
                {
                    "line": row["line"],
                    "date": row["date"],
                    "description": row["description"],
                    "amount": row["amount"],
                    "category": row["category"],
                }
                for row in preview["rows"]
                if not row["errors"]
            ],
        },
    )
    assert commit.status_code == 201, commit.text
    # Second pass: the row is now a duplicate — the preview ECHOES the
    # original commit's source.
    re_preview = _preview(client, csv_text, account="checking")
    assert re_preview["rows"][0]["duplicate"] is True
    assert re_preview["rows"][0]["source_id"] == employer_id


#: §12.7zzz20: the transfer pair the leg-echo pins commit (opposite signs,
#: same date — the pairing's sign-driven key).
LEG_ECHO_PAIR_CSV = (
    "Date,Description,Amount,Category\n"
    "2026-03-10,Transfer From Shares,6087.02,Transfers\n"
    "2026-03-10,Transfer To Checking,-6087.02,Transfers\n"
)


def _commit_leg_echo_pair(client: TestClient) -> None:
    """Commit the pair — the recorded transactions carry the pair legs."""
    preview = _preview(client, LEG_ECHO_PAIR_CSV, account="checking")
    commit = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "filename": "leg-echo.csv",
            "rows": [
                {
                    "line": row["line"],
                    "date": row["date"],
                    "description": row["description"],
                    "amount": row["amount"],
                    "category": row["category"],
                }
                for row in preview["rows"]
                if not row["errors"]
            ],
        },
    )
    assert commit.status_code == 201, commit.text


def test_preview_duplicate_transfer_echoes_the_original_leg(
    client: TestClient,
) -> None:
    """§12.7zzz20 (the duplicate-echo gap's LEG half): a re-imported
    duplicate transfer row shows the ORIGINAL commit's leg — the duplicate
    skips the pairing pass (its counterpart already carries the pair), so
    without the echo the grid would show "Unpaired" for a row the commit
    DID pair. The leg flag never fires on the echoed row either."""
    _login(client)
    _commit_leg_echo_pair(client)

    # Second pass: both rows are now duplicates — the preview ECHOES the
    # original commit's legs (the positive row was the pair's inflow, the
    # negative its outflow) and neither fires the "Unpaired" flag.
    re_preview = _preview(client, LEG_ECHO_PAIR_CSV, account="checking")
    positive, negative = re_preview["rows"]
    assert positive["duplicate"] is True
    assert negative["duplicate"] is True
    assert positive["leg"] == "inflow"
    assert negative["leg"] == "outflow"
    assert "leg" not in positive["flags"]
    assert "leg" not in negative["flags"]


def test_process_rows_echo_the_leg_on_a_skipped_duplicate(
    client: TestClient,
) -> None:
    """§12.7zzz20: the PROCESS stage (the planned rows) echoes the leg on
    a skipped duplicate exactly like the preview — the processed grid shows
    "Paired" for a row the original commit paired, while a NEW in-file
    transfer row still pairs normally (the echo is a record, never a
    replacement for the pairing)."""
    _login(client)
    _commit_leg_echo_pair(client)

    # The process run re-sends the pair plus a NEW transfer row — the
    # duplicates echo their recorded legs; the new row is untouched by the
    # echo (the sign-driven pairing derives its leg).
    body = _process_rows(
        client,
        [
            {
                "line": 2,
                "date": "2026-03-10",
                "description": "Transfer From Shares",
                "amount": "6087.02",
                "category": "Transfers",
            },
            {
                "line": 3,
                "date": "2026-03-10",
                "description": "Transfer To Checking",
                "amount": "-6087.02",
                "category": "Transfers",
            },
            {
                "line": 4,
                "date": "2026-03-11",
                "description": "Transfer To Savings",
                "amount": "100.00",
                "category": "Transfers",
            },
            {
                "line": 5,
                "date": "2026-03-11",
                "description": "Transfer From Savings",
                "amount": "-100.00",
                "category": "Transfers",
            },
        ],
    )
    echo_positive, echo_negative, new_positive, new_negative = body["rows"]
    assert echo_positive["duplicate"] is True
    assert echo_negative["duplicate"] is True
    assert echo_positive["leg"] == "inflow"
    assert echo_negative["leg"] == "outflow"
    # The echo is a RECORD, not the user's choice: leg_seeded stays false
    # (a later in-file pair of the same key can still re-derive it).
    assert echo_positive["leg_partner_line"] is None
    assert echo_negative["leg_partner_line"] is None
    # The NEW pair pairs normally — the sign-driven pairing stamps the
    # negative leg the outflow (the plan's own behavior, untouched).
    assert new_positive["duplicate"] is False
    assert new_negative["duplicate"] is False
    assert new_positive["leg"] == "inflow"
    assert new_negative["leg"] == "outflow"
    assert new_positive["leg_partner_line"] == 5
    assert new_negative["leg_partner_line"] == 4


def test_process_rows_carry_the_derived_source_name(
    client: TestClient,
) -> None:
    """§12.7zu: the process response carries the derived source's name —
    the processed grid shows the derived source without a round-trip."""
    _login(client)
    employer = client.post(
        "/api/incomes/sources", json={"name": "Acme Corp", "kind": "salary"}
    )
    assert employer.status_code == 201, employer.text
    employer_id = employer.json()["id"]

    body = _process_rows(
        client,
        [
            {
                "line": 2,
                "date": "2026-03-10",
                "description": "DEPOSIT - ACH PAID FROM 81581 ACME CORP PAYROLL 01AFD1",
                "amount": "2500.00",
                "category": "Salary",
            },
        ],
    )
    planned = body["rows"][0]
    # No explicit source on the input row — the plan derives it.
    assert planned["source_id"] == employer_id
    assert planned["source_name"] == "Acme Corp"


def test_commit_stamps_the_derived_source_without_an_override(
    client: TestClient,
) -> None:
    """§12.7zu: the commit's plan derives the source when the row carries
    no override — the committed transaction is bound WITHOUT a post-commit
    bind round-trip."""
    _login(client)
    employer = client.post(
        "/api/incomes/sources", json={"name": "Acme Corp", "kind": "salary"}
    )
    assert employer.status_code == 201, employer.text
    employer_id = employer.json()["id"]

    response = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "filename": "derive.csv",
            "rows": [
                {
                    "line": 2,
                    "date": "2026-03-10",
                    "description": "DEPOSIT - ACH PAID FROM 81581 ACME CORP PAYROLL 01AFD1",
                    "amount": "2500.00",
                    "category": "Salary",
                },
            ],
        },
    )
    assert response.status_code == 201, response.text
    by_description = _transactions_by_description(client)
    assert by_description["DEPOSIT - ACH PAID FROM 81581 ACME CORP PAYROLL 01AFD1"][
        "source_id"
    ] == employer_id


def test_refund_category_row_claims_the_seeded_refund_source(
    client: TestClient,
) -> None:
    """§12.7zxm: a Refund-category row's preview derives the seeded
    "Refund" income source — EITHER SIGN (the sink is sign-agnostic), so
    the negative refund export shape claims it too; the committed row
    carries the binding."""
    _login(client)
    sources = client.get("/api/incomes/sources").json()
    refund_source = next(
        source for source in sources["sources"] if source["name"] == "Refund"
    )
    assert refund_source["kind"] == "refund"

    preview = _preview(
        client,
        "Date,Description,Amount,Category\n"
        "2026-03-10,PURCHASE ADJUSTMENT,12.50,Refund\n"
        "2026-03-12,AMZ*Woot LLC,-8.00,Refund\n",
        account="checking",
    )
    # Both rows sink to the sign-agnostic Refund category; both claim the
    # seeded source (the negative one bypasses the sign guard).
    for row in preview["rows"]:
        assert row["category"] == "Refund", row
        assert row["source_id"] == refund_source["id"], row

    commit = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "filename": "refund.csv",
            "rows": [
                {
                    "line": row["line"],
                    "date": row["date"],
                    "description": row["description"],
                    "amount": row["amount"],
                    "category": row["category"],
                }
                for row in preview["rows"]
                if not row["errors"]
            ],
        },
    )
    assert commit.status_code == 201, commit.text
    by_description = _transactions_by_description(client)
    assert by_description["PURCHASE ADJUSTMENT"]["source_id"] == refund_source["id"]
    assert by_description["AMZ*Woot LLC"]["source_id"] == refund_source["id"]


def test_seed_defaults_binds_legacy_refund_rows(client: TestClient) -> None:
    """§12.7zxm: the backfill — a legacy Refund-category row committed
    BEFORE the source column existed gets bound to the seeded "Refund"
    source on the next ``seed_defaults`` run; a bound row keeps the
    user's binding."""
    from api.database import SessionLocal

    _login(client)
    refund = client.post(
        "/api/tracker/transactions",
        json={
            "date": "2026-03-10T00:00:00",
            "description": "PURCHASE ADJUSTMENT",
            "amount": "12.50",
            "category": "Refund",
            "source": "Manual",
        },
    )
    assert refund.status_code == 201, refund.text

    with SessionLocal() as db:
        tx = db.query(models.Transaction).filter_by(description="PURCHASE ADJUSTMENT").one()
        # Simulate the legacy state: the row predates the source column.
        tx.source_id = None
        db.commit()

    from api.backfills import run_backfills
    from api.seed import seed_defaults

    with SessionLocal() as db:
        seed_defaults(db)
        run_backfills(db)
        db.commit()
        refund_source = db.query(models.IncomeSource).filter_by(name="Refund").one()
        tx = db.query(models.Transaction).filter_by(description="PURCHASE ADJUSTMENT").one()
        assert tx.source_id == refund_source.id
        # Idempotent: a second run never rewrites the binding.
        seed_defaults(db)
        run_backfills(db)
        db.commit()
        assert tx.source_id == refund_source.id


def _seed_transaction_row(client: TestClient, **fields: object) -> dict:
    """Insert one ledger row through the tracker API (the row's payload),
    then stamp ``financial_institution_id`` in-session when the payload
    carried one — ``TransactionCreate`` has no institution field (the
    COMMIT path stamps it off the resolved account; a manual row's stamp
    rides the binding re-stamp in ``update_transaction``). The return is
    the API's row."""
    response = client.post("/api/tracker/transactions", json=fields)
    assert response.status_code == 201, response.text
    body = response.json()
    institution_id = fields.get("financial_institution_id")
    if institution_id is not None:
        from api.database import SessionLocal

        with SessionLocal() as db:
            tx = db.query(models.Transaction).filter_by(id=body["id"]).one()
            tx.financial_institution_id = institution_id
            db.commit()
    return body


def _seed_transaction_state(description: str) -> tuple[object, object]:
    """The row's ``(account_id, bucket)`` after a seed run (fresh session —
    the seed commits, the values must read back off the database)."""
    from api.database import SessionLocal

    with SessionLocal() as db:
        tx = db.query(models.Transaction).filter_by(description=description).one()
        return tx.account_id, tx.bucket


def test_seed_defaults_keeps_unpaired_transfer_rows_bound(client: TestClient) -> None:
    """§12.7zzy: the unpaired transfer rows KEEP their account (the user's
    2026-12-27 reversal — "I was expecting to always have an account no
    matter what"). A transfer-category row with no pair link retains its
    binding through ``seed_defaults``; the transfer status reads off the
    STRUCTURE (``transfer_pair_id`` null → the grid's Unpaired labels),
    not off a cleared binding."""
    _login(client)
    account = client.post(
        "/api/accounts",
        json={
            "institution": "Capital One",
            "kind": "checking",
            "label": "Cap One Checking",
        },
    )
    assert account.status_code == 201, account.text
    account_id = account.json()["id"]

    _seed_transaction_row(
        client,
        date="2026-05-13T00:00:00",
        description="CAPITAL ONE MOBILE PYMT",
        amount="-500.00",
        category="Transfers",
        account_id=account_id,
        source="Statement",
    )

    from api.database import SessionLocal
    from api.backfills import run_backfills
    from api.seed import seed_defaults

    # The still-UNPAIRED row keeps its binding through TWO seed runs —
    # a second run is a no-op (the binding is retained, never re-cleared).
    for _ in range(2):
        with SessionLocal() as db:
            seed_defaults(db)
            run_backfills(db)
            db.commit()
        account_id_kept, _ = _seed_transaction_state("CAPITAL ONE MOBILE PYMT")
        assert account_id_kept == account_id


def test_seed_defaults_rebinds_the_unpaired_rows_by_institution(
    client: TestClient,
) -> None:
    """§12.7zzy: the re-bind backfill — prod's 20 unpaired Capital One
    rows predate the reversal, so a still-unpaired transfer row whose
    institution FK names an institution with EXACTLY ONE account re-binds
    to it (the card-payment family: Capital One institution → the single
    Capital One account). An ambiguous institution (several accounts) or
    a missing one leaves the row unbound — the Banking-settings card is
    the escape hatch, never a guess."""
    _login(client)
    institution = client.post(
        "/api/accounts/institutions",
        json={"canonical_name": "Capital One", "aliases": []},
    )
    assert institution.status_code == 201, institution.text
    account = client.post(
        "/api/accounts",
        json={
            "institution": "Capital One",
            "kind": "credit_card",
            "account_number": "20261220",
            "label": "Cap One Card",
        },
    )
    assert account.status_code == 201, account.text

    # The unpaired transfer row: institution-stamped, NO binding.
    row = _seed_transaction_row(
        client,
        date="2026-05-13T00:00:00",
        description="CAPITAL ONE MOBILE PYMT",
        amount="2000.00",
        category="Transfers",
        financial_institution_id=institution.json()["id"],
        source="Statement",
    )
    assert row["account_id"] is None

    from api.database import SessionLocal
    from api.backfills import run_backfills
    from api.seed import seed_defaults

    with SessionLocal() as db:
        seed_defaults(db)
        run_backfills(db)
        db.commit()

    account_id_rebound, bucket = _seed_transaction_state("CAPITAL ONE MOBILE PYMT")
    assert account_id_rebound == account.json()["id"]
    # The re-bind also tags the bucket from the NEW binding's kind +
    # sign (a card inflow is a deposit — the same derivation the commit
    # uses, so the report grids agree).
    assert bucket == "deposit"

    # Idempotent: a second run keeps the binding.
    with SessionLocal() as db:
        seed_defaults(db)
        run_backfills(db)
        db.commit()
    account_id_again, _ = _seed_transaction_state("CAPITAL ONE MOBILE PYMT")
    assert account_id_again == account.json()["id"]


def test_seed_defaults_leaves_an_ambiguous_institution_unbound(
    client: TestClient,
) -> None:
    """§12.7zzy: the re-bind never guesses — an institution with SEVERAL
    accounts leaves the still-unpaired row unbound (the Banking-settings
    bind-batch card decides)."""
    _login(client)
    institution = client.post(
        "/api/accounts/institutions",
        json={"canonical_name": "Capital One", "aliases": []},
    )
    assert institution.status_code == 201, institution.text
    first = client.post(
        "/api/accounts",
        json={
            "institution": "Capital One",
            "kind": "credit_card",
            "account_number": "20261220",
            "label": "Cap One Card",
        },
    )
    second = client.post(
        "/api/accounts",
        json={
            "institution": "Capital One",
            "kind": "checking",
            "account_number": "334028955110",
            "label": "Cap One Checking",
        },
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    _seed_transaction_row(
        client,
        date="2026-05-13T00:00:00",
        description="CAPITAL ONE MOBILE PYMT",
        amount="2000.00",
        category="Transfers",
        financial_institution_id=institution.json()["id"],
        source="Statement",
    )

    from api.database import SessionLocal
    from api.backfills import run_backfills
    from api.seed import seed_defaults

    with SessionLocal() as db:
        seed_defaults(db)
        run_backfills(db)
        db.commit()

    account_id_left, _ = _seed_transaction_state("CAPITAL ONE MOBILE PYMT")
    assert account_id_left is None


# ---------------------------------------------------------------------------
# §12.7zp: the processing stage (POST /api/imports/process)
# ---------------------------------------------------------------------------


def _process_rows(
    client: TestClient, rows: list, **extra: object
) -> dict:
    """POST /api/imports/process with the given rows (dry run)."""
    body: dict = {"account": "checking", "rows": rows}
    body.update(extra)
    response = client.post("/api/imports/process", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_process_returns_the_planned_shape(client: TestClient) -> None:
    """The dry run returns every row's final shape WITHOUT inserting.

    The plan rows carry the resolved category + its suggestion source, the
    bucket (the bound savings account + the row's sign — a positive row
    tags deposit), and no leg for a non-transfer row — exactly what the
    commit will stamp. The process is read-only: no transaction lands.
    """
    from api.database import SessionLocal

    _login(client)
    savings = _create_account(client, "savings", "Process Savings")
    response = client.post(
        "/api/imports/process",
        json={
            "account": "checking",
            "account_id": savings["id"],
            "rows": [
                {
                    "line": 2,
                    "date": "2026-03-10",
                    "description": "ACME PAYROLL",
                    "amount": "2500.00",
                    "category": "Salary",
                    "category_source": "bank",
                },
                {
                    "line": 3,
                    "date": "2026-03-12",
                    "description": "COFFEE SHOP",
                    "amount": "-4.50",
                    "category": "Food & Dining",
                    "category_source": "bank",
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
    assert payroll["line"] == 2
    assert payroll["category"] == "Salary"
    assert payroll["category_source"] == "bank"
    # The bound savings account + a positive row → deposit bucket (the
    # plan shows it).
    assert payroll["bucket"] == "deposit"
    assert payroll["account_id"] == savings["id"]
    assert payroll["account"] is not None
    assert payroll["account"]["id"] == savings["id"]
    assert payroll["leg"] is None
    assert payroll["leg_partner_line"] is None
    assert payroll["duplicate"] is False
    assert payroll["errors"] == []
    # §12.7zq: the bound savings account + the row's sign — a negative row
    # tags payment (the plan shows the direction-truthful tag).
    assert coffee["bucket"] == "payment"
    with SessionLocal() as db:
        assert db.query(models.Transaction).count() == 0


def test_process_flags_duplicates_and_errors(client: TestClient) -> None:
    """A row already recorded is flagged duplicate; an unknown category
    rides the row's own error (the commit would 400 on it)."""

    _login(client)
    # Record the payroll row once so the process run sees it as a
    # duplicate (the same import_hash the commit would compute).
    preview = _preview(client, BUCKET_CSV, account="checking")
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
        json={"account": "checking", "filename": "proc.csv", "rows": rows},
    )
    assert committed.status_code == 201, committed.text

    body = _process_rows(
        client,
        [
            {
                "line": 2,
                "date": "2026-03-10",
                "description": "ACME PAYROLL",
                "amount": "2500.00",
                "category": "Salary",
            },
            {
                "line": 3,
                "date": "2026-03-12",
                # A row the commit never saw (its own hash), so the only
                # failure here is the unknown category.
                "description": "GROCERY MART",
                "amount": "-60.00",
                "category": "Not A Category",
            },
        ],
    )
    assert body["importable"] == 0
    assert body["duplicates"] == 1
    duplicate_row, bad_row = body["rows"]
    assert duplicate_row["duplicate"] is True
    assert duplicate_row["errors"] == []
    assert bad_row["duplicate"] is False
    assert any("unknown category" in error for error in bad_row["errors"])
    assert any("Not A Category" in warning for warning in body["warnings"])


def test_process_rejects_an_unknown_account(client: TestClient) -> None:
    """A bad request-level account id 400s the whole payload (the commit's
    behavior), not a silent unbound row."""
    _login(client)
    response = client.post(
        "/api/imports/process",
        json={
            "account": "checking",
            "account_id": 999,
            "rows": [
                {
                    "line": 2,
                    "date": "2026-03-10",
                    "description": "ACME PAYROLL",
                    "amount": "2500.00",
                    "category": "Salary",
                },
            ],
        },
    )
    assert response.status_code == 400, response.text
    assert "Unknown account '999'" in response.json()["detail"]


def test_process_pairs_transfer_legs_and_stamps_the_partner_line(
    client: TestClient,
) -> None:
    """Two same-date opposite-sign transfer rows pair in the plan: each
    leg carries ``outflow``/``inflow`` and the partner's line, and the
    response counts the pair."""
    _login(client)
    body = _process_rows(
        client,
        [
            {
                "line": 2,
                "date": "2026-03-10",
                "description": "Transfer From Shares",
                "amount": "6087.02",
                "category": "Transfers",
            },
            {
                "line": 3,
                "date": "2026-03-10",
                "description": "Transfer To Checking",
                "amount": "-6087.02",
                "category": "Transfers",
            },
        ],
    )
    assert body["transfers_created"] == 1
    assert body["importable"] == 2
    first, second = body["rows"]
    # The negative leg is the outflow (money leaves); each carries the
    # other's line.
    assert first["leg"] == "inflow"
    assert first["leg_partner_line"] == 3
    assert second["leg"] == "outflow"
    assert second["leg_partner_line"] == 2


def test_process_respects_the_row_level_leg_override(
    client: TestClient,
) -> None:
    """§12.7zr: a row carrying an explicit ``leg`` (the Edit Selected
    dialog's Leg select) keeps it — the pairing math still runs (the pair
    forms, ``transfers_created`` counts it, the partner lines stamp),
    only the stamped direction is the user's."""
    _login(client)
    body = _process_rows(
        client,
        [
            {
                "line": 2,
                "date": "2026-03-10",
                "description": "Transfer From Shares",
                "amount": "6087.02",
                "category": "Transfers",
                # The user's explicit override wins the stamp.
                "leg": "outflow",
            },
            {
                "line": 3,
                "date": "2026-03-10",
                "description": "Transfer To Checking",
                "amount": "-6087.02",
                "category": "Transfers",
            },
        ],
    )
    assert body["transfers_created"] == 1
    assert body["importable"] == 2
    first, second = body["rows"]
    # The override decides the DIRECTION: the positive leg is the user's
    # outflow (not the pair's derived inflow); the partner line still
    # stamps both legs.
    assert first["leg"] == "outflow"
    assert first["leg_partner_line"] == 3
    assert second["leg"] == "inflow"
    assert second["leg_partner_line"] == 2


def test_process_per_row_account_relink_wins_over_the_request_bind(
    client: TestClient,
) -> None:
    """A row carrying its own ``account_id`` (the Edit Selected dialog's
    re-link) resolves to THAT account — the bucket and the resolved
    account row follow the re-link, not the request-level bind."""
    from api.database import SessionLocal

    _login(client)
    savings = _create_account(client, "savings", "Relink Savings")
    mortgage = _create_account(client, "mortgage", "Relink Mortgage")
    response = client.post(
        "/api/imports/process",
        json={
            "account": "checking",
            "account_id": savings["id"],
            "rows": [
                {
                    "line": 2,
                    "date": "2026-03-10",
                    "description": "NEWREZ ACH",
                    "amount": "-1850.00",
                    "category": "Mortgage",
                    # The row-level re-link: this row belongs to the
                    # mortgage account, not the request-level bind.
                    "account_id": mortgage["id"],
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    planned = body["rows"][0]
    assert planned["account_id"] == mortgage["id"]
    assert planned["account"] is not None
    assert planned["account"]["id"] == mortgage["id"]
    # Mortgage kind + a negative row → loan bucket (the re-link drives the
    # derivation; §12.7zq — the sign is part of the derivation).
    assert planned["bucket"] == "loan"
    with SessionLocal() as db:
        assert db.query(models.Transaction).count() == 0


def test_process_carries_the_review_selected_source_id(
    client: TestClient,
) -> None:
    """§12.7zo: the review-selected income source rides the process row
    (the commit stamps the same id on the transaction)."""
    _login(client)
    employer = client.post(
        "/api/incomes/sources", json={"name": "Acme Corp", "kind": "w2_employer"}
    )
    assert employer.status_code == 201, employer.text
    employer_id = employer.json()["id"]
    body = _process_rows(
        client,
        [
            {
                "line": 2,
                "date": "2026-03-10",
                "description": "ACME PAYROLL",
                "amount": "2500.00",
                "category": "Salary",
                "source_id": employer_id,
            },
        ],
    )
    planned = body["rows"][0]
    assert planned["source_id"] == employer_id


def test_process_requires_a_row(client: TestClient) -> None:
    """An empty rows list 422s at the schema (the commit's guard)."""
    _login(client)
    response = client.post(
        "/api/imports/process", json={"account": "checking", "rows": []}
    )
    assert response.status_code == 422, response.text


def test_process_carries_suggestions_for_unruled_rows(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zv: the process response's Enrich half — the same validated
    gate the rules-suggest endpoint runs rides the dry run: a row no rule/
    alias/label/transfer claimed yields a proposal (pattern + category)."""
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
    body = _process_rows(
        client,
        [
            {
                "line": 2,
                "date": "2026-03-12",
                "description": "SOME UNRULLED MERCHANT",
                "amount": "-9.99",
                "category": "Other Expenses",
                # A fallback-row choice never claims the row at the chain's
                # bank step — the gate still proposes for it.
                "category_source": "fallback",
            },
        ],
    )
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


def test_process_enrichment_fails_safe_without_llm(client: TestClient) -> None:
    """No LLM host configured → the enrichment fail-safes: empty
    suggestions + the fail-safe error (never an exception)."""
    _login(client)
    body = _process_rows(
        client,
        [
            {
                "line": 2,
                "date": "2026-03-12",
                "description": "SOME UNRULLED MERCHANT",
                "amount": "-9.99",
                "category": "Other Expenses",
                "category_source": "fallback",
            },
        ],
    )
    assert body["suggestions"] == []
    assert "Fail-safe" in body["suggest_error"]


def test_process_with_enrich_false_skips_the_gate(
    client: TestClient, monkeypatch
) -> None:
    """``enrich=False`` keeps the process deterministic: no gate call, no
    suggestions (the commit path's contract)."""
    _login(client)
    calls: list = []

    def _counting_gate(summary: str, model: str = "m", timeout: float = 60.0):
        calls.append(summary)
        from ai.gate import CategorySuggestionResult

        return CategorySuggestionResult(suggestions=[], error=None)

    from ai import gate as ai_gate

    monkeypatch.setattr(ai_gate, "ask_category_gate", _counting_gate)
    body = _process_rows(
        client,
        [
            {
                "line": 2,
                "date": "2026-03-12",
                "description": "SOME UNRULLED MERCHANT",
                "amount": "-9.99",
                "category": "Other Expenses",
                "category_source": "fallback",
            },
        ],
        enrich=False,
    )
    assert calls == []
    assert body["suggestions"] == []
    assert body["suggest_error"] == ""


# ---------------------------------------------------------------------------
# §12.7zxy: the commit's mandatory label binding (auto-resolve)
# ---------------------------------------------------------------------------


def test_commit_resolves_the_label_and_binds_the_rows(client: TestClient) -> None:
    """§12.7zxy: an import label the preview matched NO account and that
    carries a parsable spec resolves-or-creates at COMMIT time — the rows
    bind immediately to the new account, and the bucket derivation rides
    the bound account's kind (checking: positive → deposit, negative →
    payment)."""
    _login(client)
    result = _commit_csv(
        client,
        "Date,Description,Amount,Category\n"
        "2026-03-10,ACME PAYROLL,2500.00,Salary\n"
        "2026-03-12,COFFEE SHOP,-4.50,Food & Dining\n",
        "auto.csv",
        account="EveryDay Checking - 7077096985",
    )
    assert result["imported"] == 2

    listed = client.get("/api/accounts").json()["accounts"]
    assert len(listed) == 1, listed
    account = listed[0]
    assert account["institution"] == "EveryDay"
    assert account["kind"] == "checking"
    assert account["account_number"] == "7077096985"
    assert account["label"] == "EveryDay Checking - 7077096985"

    by_description = _transactions_by_description(client)
    assert by_description["ACME PAYROLL"]["account_id"] == account["id"]
    assert by_description["COFFEE SHOP"]["account_id"] == account["id"]
    # The bound account's kind drives the bucket tag (§12.7zq unchanged).
    assert by_description["ACME PAYROLL"]["bucket"] == "deposit"
    assert by_description["COFFEE SHOP"]["bucket"] == "payment"


def test_commit_reuses_the_existing_account_the_label_matches(
    client: TestClient,
) -> None:
    """§12.7zxy: a label whose number matches an EXISTING account binds to
    it — the commit never duplicates an account the match chain resolves."""
    _login(client)
    created = _create_account(client, "checking", "Test Checking")
    result = _commit_csv(
        client,
        "Date,Description,Amount,Category\n"
        "2026-03-10,ACME PAYROLL,2500.00,Salary\n",
        "reuse.csv",
        account="Test Checking",
    )
    assert result["imported"] == 1

    listed = client.get("/api/accounts").json()["accounts"]
    assert len(listed) == 1, listed
    assert listed[0]["id"] == created["id"]

    by_description = _transactions_by_description(client)
    assert by_description["ACME PAYROLL"]["account_id"] == created["id"]


def test_commit_unparsable_label_leaves_the_rows_unbound(
    client: TestClient,
) -> None:
    """§12.7zxy: the escape hatch — a label the match chain AND the D11
    parser cannot place leaves the rows unbound (the Banking-settings
    backfill surface) and never fails the commit."""
    _login(client)
    result = _commit_csv(client, BATCH_CSV, "unbound.csv", account="weird export")
    assert result["imported"] == 2

    # No account was created for the unparsable label.
    assert client.get("/api/accounts").json()["accounts"] == []

    by_description = _transactions_by_description(client)
    assert by_description["GROCERY MART"]["account_id"] is None
    assert by_description["GAS STATION"]["account_id"] is None
    # The bucket still derives from the category (the unbound fallback).
    assert by_description["GROCERY MART"]["bucket"] == "payment"
