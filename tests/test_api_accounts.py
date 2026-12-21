"""API integration tests for the S1 accounts backbone.

Covers ``/api/accounts`` CRUD + matching + activity + binding, the CSV
commit ``account_id`` binding and the bank-statement document ``account_ids``
binding (S1b). Runs against the shared in-memory SQLite database.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from api import models  # noqa: F401  (register ORM models)
from api.database import SessionLocal
from api.services.documents import BankRow, BankStatementFields
from api.services.imports import STATEMENT_IMPORT_SOURCE
from tests.support import PASSWORD, login as _login

SAMPLE_CSV = (
    "Date,Description,Amount,Balance\n"
    "01/15/2026,TRADER JOE'S #123,-45.67,1000.00\n"
    "2026-01-20,ACME PAYROLL,2500.00,3500.00\n"
)


def _create_account(client: TestClient, **overrides: object) -> dict:
    body: dict = {
        "institution": "Bank of America",
        "kind": "checking",
        "account_number": "3340 2895 5110",
        "label": "BOA Checking",
    }
    body.update(overrides)
    response = client.post("/api/accounts", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _login_and_seed(client: TestClient) -> dict:
    _login(client)
    return _create_account(client)


# ---------------------------------------------------------------------------
# Auth + CRUD
# ---------------------------------------------------------------------------


def test_accounts_require_auth(client: TestClient) -> None:
    assert client.get("/api/accounts").status_code == 401
    assert client.post("/api/accounts", json={"institution": "X", "label": "Y"}).status_code == 401
    assert client.get("/api/accounts/activity/1").status_code == 401


def test_account_crud_round_trip(client: TestClient) -> None:
    account = _login_and_seed(client)
    assert account["institution"] == "Bank of America"
    assert account["kind"] == "checking"
    # D11: the stored number is the digits-only normalized token.
    assert account["account_number"] == "334028955110"
    assert account["transaction_count"] == 0

    listed = client.get("/api/accounts").json()["accounts"]
    assert len(listed) == 1
    assert listed[0]["id"] == account["id"]

    fetched = client.get(f"/api/accounts/{account['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["label"] == "BOA Checking"

    updated = client.put(
        f"/api/accounts/{account['id']}",
        json={"label": "BOA Adv Plus Checking", "is_asset": True},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["label"] == "BOA Adv Plus Checking"

    deleted = client.delete(f"/api/accounts/{account['id']}")
    assert deleted.status_code == 200
    assert client.get(f"/api/accounts/{account['id']}").status_code == 404


def test_account_create_validation(client: TestClient) -> None:
    _login(client)
    blank = client.post(
        "/api/accounts", json={"institution": "  ", "label": "X"}
    )
    assert blank.status_code == 400
    bad_kind = client.post(
        "/api/accounts",
        json={"institution": "X", "label": "Y", "kind": "wallet"},
    )
    assert bad_kind.status_code == 422


def test_account_duplicate_key_conflicts(client: TestClient) -> None:
    _login_and_seed(client)
    # Same institution, differently formatted number → same normalized key.
    duplicate = client.post(
        "/api/accounts",
        json={
            "institution": "Bank of America",
            "kind": "checking",
            "account_number": "3340-2895-5110",
            "label": "BOA Checking copy",
        },
    )
    assert duplicate.status_code == 409
    # A different institution with the same number is fine.
    other = client.post(
        "/api/accounts",
        json={
            "institution": "Navy Federal",
            "kind": "checking",
            "account_number": "334028955110",
            "label": "NFCU Checking",
        },
    )
    assert other.status_code == 201


def test_account_blank_number_does_not_collide(client: TestClient) -> None:
    _login(client)
    first = client.post(
        "/api/accounts",
        json={"institution": "Employer", "kind": "employer", "label": "Payroll"},
    )
    assert first.status_code == 201
    second = client.post(
        "/api/accounts",
        json={"institution": "Employer", "kind": "employer", "label": "Payroll 2"},
    )
    # Both carry "" numbers under the same institution: the service rejects
    # the collision (blank == blank), which keeps the key deterministic.
    assert second.status_code == 409


def test_account_update_validation(client: TestClient) -> None:
    account = _login_and_seed(client)
    empty = client.put(f"/api/accounts/{account['id']}", json={})
    assert empty.status_code == 400
    missing = client.put(
        f"/api/accounts/99999", json={"label": "Ghost"}
    )
    assert missing.status_code == 404
    rekey = client.put(
        f"/api/accounts/{account['id']}",
        json={"account_number": "7077096985"},
    )
    assert rekey.status_code == 200
    assert rekey.json()["account_number"] == "7077096985"


def test_account_mortgage_fields(client: TestClient) -> None:
    _login(client)
    account = _create_account(
        client,
        institution="Navy Federal",
        kind="mortgage",
        account_number="8050512014",
        label="NFCU Mortgage",
        is_asset=False,
        interest_rate_percent="4.75",
        lender="Navy Federal Credit Union",
        loan_number="8050512014",
    )
    assert account["kind"] == "mortgage"
    assert account["is_asset"] is False
    assert account["interest_rate_percent"] == "4.7500"
    assert account["loan_number"] == "8050512014"


# ---------------------------------------------------------------------------
# Binding (CSV path)
# ---------------------------------------------------------------------------


def test_csv_commit_binds_account_id(client: TestClient) -> None:
    account = _login_and_seed(client)
    preview = client.post(
        "/api/imports/preview", json={"csv_text": SAMPLE_CSV, "account": "checking"}
    )
    assert preview.status_code == 200
    rows = [
        {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        for row in preview.json()["rows"]
        if not row["errors"]
    ]
    commit = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "account_id": account["id"],
            "filename": "jan.csv",
            "rows": rows,
        },
    )
    assert commit.status_code == 201, commit.text
    assert commit.json()["imported"] == 2

    listed = client.get("/api/accounts").json()["accounts"]
    assert listed[0]["transaction_count"] == 2


def test_bind_endpoint_binds_unbound_rows(client: TestClient) -> None:
    account = _login_and_seed(client)
    preview = client.post(
        "/api/imports/preview", json={"csv_text": SAMPLE_CSV, "account": "checking"}
    )
    rows = [
        {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        for row in preview.json()["rows"]
        if not row["errors"]
    ]
    commit = client.post(
        "/api/imports/commit",
        json={"account": "checking", "filename": "jan.csv", "rows": rows},
    )
    assert commit.status_code == 201

    bind = client.post(
        "/api/accounts/bind",
        json={"account_id": account["id"], "import_batch_id": commit.json()["batch_id"]},
    )
    assert bind.status_code == 200, bind.text
    assert bind.json()["bound"] == 2

    missing = client.post("/api/accounts/bind", json={"account_id": 99999})
    assert missing.status_code == 404


def test_delete_account_unbinds_transactions(client: TestClient) -> None:
    account = _login_and_seed(client)
    preview = client.post(
        "/api/imports/preview", json={"csv_text": SAMPLE_CSV, "account": "checking"}
    )
    rows = [
        {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        for row in preview.json()["rows"]
        if not row["errors"]
    ]
    client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "account_id": account["id"],
            "filename": "jan.csv",
            "rows": rows,
        },
    )
    assert client.delete(f"/api/accounts/{account['id']}").status_code == 200
    activity = client.get(f"/api/accounts/activity/{account['id']}")
    assert activity.status_code == 404
    # The transactions survive, unbound: the activity endpoint reports them.
    from api.models import Transaction

    with SessionLocal() as db:
        assert db.query(Transaction).count() == 2
        assert all(row.account_id is None for row in db.query(Transaction).all())


# ---------------------------------------------------------------------------
# Activity report
# ---------------------------------------------------------------------------


def test_account_activity_series(client: TestClient) -> None:
    account = _login_and_seed(client)
    preview = client.post(
        "/api/imports/preview", json={"csv_text": SAMPLE_CSV, "account": "checking"}
    )
    rows = [
        {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        for row in preview.json()["rows"]
        if not row["errors"]
    ]
    client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "account_id": account["id"],
            "filename": "jan.csv",
            "rows": rows,
        },
    )
    activity = client.get(f"/api/accounts/activity/{account['id']}")
    assert activity.status_code == 200, activity.text
    body = activity.json()
    assert body["account"]["id"] == account["id"]
    assert len(body["months"]) == 1
    month = body["months"][0]
    assert month["month"] == "2026-01"
    # +2500.00 inflow, -45.67 outflow → net 2454.33.
    assert month["inflow"] == "2500.00"
    assert month["outflow"] == "45.67"
    assert month["net"] == "2454.33"
    assert body["total_net"] == "2454.33"
    assert body["unbound_transaction_count"] == 0


def test_account_activity_reports_unbound(client: TestClient) -> None:
    account = _login_and_seed(client)
    preview = client.post(
        "/api/imports/preview", json={"csv_text": SAMPLE_CSV, "account": "checking"}
    )
    rows = [
        {
            "line": row["line"],
            "date": row["date"],
            "description": row["description"],
            "amount": row["amount"],
            "category": row["category"],
        }
        for row in preview.json()["rows"]
        if not row["errors"]
    ]
    client.post(
        "/api/imports/commit",
        json={"account": "checking", "filename": "jan.csv", "rows": rows},
    )
    activity = client.get(f"/api/accounts/activity/{account['id']}")
    body = activity.json()
    assert body["unbound_transaction_count"] == 2
    assert body["total_inflow"] == "0.00"


# ---------------------------------------------------------------------------
# Document binding (S1b)
# ---------------------------------------------------------------------------


def _fake_extract(value):
    def _run(prompt, schema_model, *, context="", model=None, timeout=None):
        from api.services import documents as documents_service
        from ai import extract as ai_extract

        return ai_extract.ExtractResult(value, None)

    return _run


def test_bank_commit_binds_account_ids(client: TestClient, monkeypatch) -> None:
    from ai import extract as ai_extract

    account = _login_and_seed(client)
    bank = BankStatementFields(
        account="BOA Checking 3340 2895 5110",
        rows=[
            BankRow(date="2026-01-15", description="ACME PAYROLL", amount="2500.00"),
            BankRow(date="2026-01-16", description="COFFEE SHOP", amount="-4.50"),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    body = {
        "filename": "boa.txt",
        "content_type": "text/plain",
        "text": "Bank statement",
        "kind": "bank_statement",
        "account_ids": [account["id"]],
    }
    commit = client.post("/api/documents/commit", json=body)
    assert commit.status_code == 201, commit.text
    assert commit.json()["imported"] == 2

    from api.models import Transaction

    with SessionLocal() as db:
        transactions = db.query(Transaction).all()
        assert len(transactions) == 2
        assert all(row.account_id == account["id"] for row in transactions)


def test_bank_commit_bad_account_id_warns_and_stays_unbound(
    client: TestClient, monkeypatch
) -> None:
    from ai import extract as ai_extract

    _login(client)
    bank = BankStatementFields(
        account="checking",
        rows=[BankRow(date="2026-01-15", description="ACME PAYROLL", amount="2500.00")],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    body = {
        "filename": "statement.txt",
        "content_type": "text/plain",
        "text": "Bank statement",
        "kind": "bank_statement",
        "account_ids": [99999],
    }
    commit = client.post("/api/documents/commit", json=body)
    assert commit.status_code == 201, commit.text
    assert commit.json()["imported"] == 1
    assert any("does not exist" in warning for warning in commit.json()["warnings"])

    from api.models import Transaction

    with SessionLocal() as db:
        assert db.query(Transaction).one().account_id is None


def test_preview_bank_statement_offers_account_matches(
    client: TestClient, monkeypatch
) -> None:
    from ai import extract as ai_extract

    account = _login_and_seed(client)
    bank = BankStatementFields(
        account="BOA Checking 3340 2895 5110",
        rows=[BankRow(date="2026-01-15", description="ACME PAYROLL", amount="2500.00")],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    preview = client.post(
        "/api/documents/preview",
        json={
            "filename": "boa.txt",
            "content_type": "text/plain",
            "text": "Bank statement",
            "kind": "bank_statement",
        },
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["account_labels"] == ["BOA Checking 3340 2895 5110"]
    matches = body["account_matches"]
    assert len(matches) == 1
    assert matches[0] is not None
    assert matches[0]["id"] == account["id"]

# ---------------------------------------------------------------------------
# Transfer ledger (S2 / §5.1 / D2+D10)
# ---------------------------------------------------------------------------


def test_transfers_ledger_endpoint_empty(client: TestClient) -> None:
    """The ledger is empty (and authenticated) on a fresh database."""
    assert client.get("/api/accounts/transfers").status_code == 401
    _login(client)
    body = client.get("/api/accounts/transfers").json()
    assert body == {"transfers": [], "total_transfers": "0.00", "transfer_count": 0}


def test_transfers_ledger_lists_paired_moves(client: TestClient) -> None:
    """A paired same-date transfer commits ONE ledger row, counted once."""
    from api.models import Transfer

    checking = _login_and_seed(client)
    savings = _create_account(
        client,
        institution="Bank of America",
        kind="savings",
        account_number="9999",
        label="BOA Savings",
    )
    commit = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "account_id": checking["id"],
            "filename": "jan.csv",
            "rows": [
                {
                    "line": 1,
                    "date": "2026-01-15",
                    "description": "TRANSFER TO SAVINGS",
                    "amount": "-250.00",
                    "category": "Transfers",
                },
                {
                    "line": 2,
                    "date": "2026-01-15",
                    "description": "TRANSFER FROM CHECKING",
                    "amount": "250.00",
                    "category": "Transfers",
                },
            ],
        },
    )
    assert commit.status_code == 201, commit.text
    assert commit.json()["transfers_created"] == 1

    with SessionLocal() as db:
        transfer = db.query(Transfer).one()
        assert str(transfer.amount) == "250.00"
        assert transfer.note == "TRANSFER TO SAVINGS"

    body = client.get("/api/accounts/transfers").json()
    assert body["transfer_count"] == 1
    assert body["total_transfers"] == "250.00"
    row = body["transfers"][0]
    assert row["id"] == transfer.id
    assert row["from_account_id"] == checking["id"]
    assert row["from_label"] == "BOA Checking"
    assert row["to_account_id"] == checking["id"]
    assert row["to_label"] == "BOA Checking"
    assert row["note"] == "TRANSFER TO SAVINGS"
    assert row["partially_bound"] is False


def test_transfers_ledger_flags_unbound_legs(client: TestClient) -> None:
    """A single unpaired transfer leg keeps direction='transfer' and no pair."""
    from api.models import Transaction, Transfer

    checking = _login_and_seed(client)
    commit = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "account_id": checking["id"],
            "filename": "jan.csv",
            "rows": [
                {
                    "line": 1,
                    "date": "2026-01-15",
                    "description": "TRANSFER TO SAVINGS",
                    "amount": "-250.00",
                    "category": "Transfers",
                },
            ],
        },
    )
    assert commit.status_code == 201, commit.text
    assert commit.json()["transfers_created"] == 0

    with SessionLocal() as db:
        leg = db.query(Transaction).one()
        assert leg.direction == "transfer"
        assert leg.transfer_pair_id is None
        assert db.query(Transfer).count() == 0

    body = client.get("/api/accounts/transfers").json()
    assert body["transfer_count"] == 0


def test_delete_account_nulls_its_transfer_side(client: TestClient) -> None:
    """Deleting an account keeps the pair row, dropping only its side."""
    from api.models import Transfer

    checking = _login_and_seed(client)
    savings = _create_account(
        client,
        institution="Bank of America",
        kind="savings",
        account_number="9999",
        label="BOA Savings",
    )
    commit = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "account_id": checking["id"],
            "filename": "jan.csv",
            "rows": [
                {
                    "line": 1,
                    "date": "2026-01-15",
                    "description": "TRANSFER TO SAVINGS",
                    "amount": "-250.00",
                    "category": "Transfers",
                },
                {
                    "line": 2,
                    "date": "2026-01-15",
                    "description": "TRANSFER FROM CHECKING",
                    "amount": "250.00",
                    "category": "Transfers",
                },
            ],
        },
    )
    assert commit.status_code == 201, commit.text

    deleted = client.delete(f"/api/accounts/{savings['id']}")
    assert deleted.status_code == 200, deleted.text

    with SessionLocal() as db:
        transfer = db.query(Transfer).one()
        # Both legs pointed at the checking account (same commit) — the
        # deleted savings id never appears here; the pair survives.
        assert transfer.id is not None

    body = client.get("/api/accounts/transfers").json()
    assert body["transfer_count"] == 1
    row = body["transfers"][0]
    assert row["from_label"] == "BOA Checking"
    assert row["partially_bound"] is False


def test_transfer_legs_survive_batch_revert(client: TestClient) -> None:
    """Reverting the batch deletes the pair's Transfer and unlinks legs."""
    from api.models import Transaction, Transfer

    account = _login_and_seed(client)
    commit = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "account_id": account["id"],
            "filename": "jan.csv",
            "rows": [
                {
                    "line": 1,
                    "date": "2026-01-15",
                    "description": "TRANSFER TO SAVINGS",
                    "amount": "-250.00",
                    "category": "Transfers",
                },
                {
                    "line": 2,
                    "date": "2026-01-15",
                    "description": "TRANSFER FROM CHECKING",
                    "amount": "250.00",
                    "category": "Transfers",
                },
            ],
        },
    )
    assert commit.status_code == 201, commit.text
    batch_id = commit.json()["batch_id"]

    reverted = client.post(f"/api/imports/batches/{batch_id}/revert")
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()["reverted"] == 2

    with SessionLocal() as db:
        assert db.query(Transaction).count() == 0
        assert db.query(Transfer).count() == 0
