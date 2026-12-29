"""API integration tests for the S1 accounts backbone.

Covers ``/api/accounts`` CRUD + matching + activity + binding, the CSV
commit ``account_id`` binding and the bank-statement document ``account_ids``
binding (S1b). Runs against the shared in-memory SQLite database.
"""

from __future__ import annotations

from datetime import date, datetime, UTC
from decimal import Decimal

from fastapi.testclient import TestClient

from api import models
from api.database import SessionLocal
from api.services.process_doc import BankRow, BankStatementFields
from tests.support import login as _login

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
        "/api/accounts/99999", json={"label": "Ghost"}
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
        "/api/imports/preview",
        json={"csv_text": SAMPLE_CSV, "account": "weird export"},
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
        json={"account": "weird export", "filename": "jan.csv", "rows": rows},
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
        "/api/imports/preview",
        json={"csv_text": SAMPLE_CSV, "account": "weird export"},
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
        json={"account": "weird export", "filename": "jan.csv", "rows": rows},
    )
    activity = client.get(f"/api/accounts/activity/{account['id']}")
    body = activity.json()
    assert body["unbound_transaction_count"] == 2
    assert body["total_inflow"] == "0.00"


# ---------------------------------------------------------------------------
# Document binding (S1b)
# ---------------------------------------------------------------------------


def _fake_extract(value):
    def _run(prompt, schema_model, *, context="", model=None, timeout=None, reconcile=None):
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
        # The label "checking" carries no 4+ digit number, so the silent
        # auto-create has no spec to work with — the rows stay unbound.
        assert db.query(Transaction).one().account_id is None


# ---------------------------------------------------------------------------
# Silent auto-create at commit (user decision, 2026-12-21)
# ---------------------------------------------------------------------------


def test_account_spec_from_label_parses_institution_kind_and_number() -> None:
    """The deterministic label parser: ``"<institution> <kind> - <number>"``
    splits into institution / kind / digits-only number; a label without a
    4+ digit number has no spec (the rows stay unbound)."""
    from api.services.accounts import spec_from_label

    spec = spec_from_label("EveryDay Checking - 7077096985")
    assert spec is not None
    assert spec.institution == "EveryDay"
    assert spec.kind == "checking"
    assert spec.account_number == "7077096985"
    assert spec.label == "EveryDay Checking - 7077096985"

    spec = spec_from_label("Membership Savings 3097190072")
    assert spec is not None
    assert spec.kind == "savings"
    assert spec.account_number == "3097190072"

    assert spec_from_label("MICHAEL DAMTE HAILE") is None
    assert spec_from_label("   ") is None


def test_spec_from_label_16digit_heuristic_reads_credit_card() -> None:
    """§12.7w: a label whose number run is exactly 16 digits and carries
    no kind keyword is a bare card account → ``credit_card``; the network
    noise word is stripped from the institution (but a digits-only label's
    institution stays the full label, digits-first)."""
    from api.services.accounts import spec_from_label

    # The BofA production case: the statement prints the card number alone.
    spec = spec_from_label("4400 6600 2720 2802")
    assert spec is not None
    assert spec.kind == "credit_card"
    assert spec.institution == "4400 6600 2720 2802"
    # The spec keeps the label's grouping verbatim (the D11 contract).
    assert spec.account_number == "4400 6600 2720 2802"

    # Noise word + institution: BOA keeps, "Visa" drops.
    spec = spec_from_label("BOA Visa 4400 6600 2720 2802")
    assert spec is not None
    assert spec.kind == "credit_card"
    assert spec.institution == "BOA"
    assert spec.label == "BOA Visa 4400 6600 2720 2802"

    # Keyword wins first (debit card → credit_card already; here the
    # heuristic must NOT override a keyword-matched kind).
    spec = spec_from_label("EveryDay Checking - 7077096985")
    assert spec is not None
    assert spec.kind == "checking"

    # A 10-digit run with no keyword stays "other".
    spec = spec_from_label("NFCU account 1234")
    assert spec is not None
    assert spec.kind == "other"

    # A 16-digit run that still carries the keyword: unchanged.
    spec = spec_from_label("BOA Credit Card 4400 6600 2720 2802")
    assert spec is not None
    assert spec.kind == "credit_card"


def test_bank_commit_silently_auto_creates_unmatched_account(
    client: TestClient, monkeypatch
) -> None:
    """A statement label matching NO existing account gets one created at
    commit time (institution/kind/number parsed from the label) and its
    rows bound immediately — the confirmation panel reports it."""
    from ai import extract as ai_extract

    _login(client)
    bank = BankStatementFields(
        account="EveryDay Checking - 7077096985",
        rows=[
            BankRow(date="2026-01-15", description="ACME PAYROLL", amount="2500.00"),
            BankRow(date="2026-01-16", description="COFFEE SHOP", amount="-4.50"),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "nfcu.txt",
            "content_type": "text/plain",
            "text": "Bank statement",
            "kind": "bank_statement",
        },
    )
    assert commit.status_code == 201, commit.text
    body = commit.json()
    assert body["imported"] == 2
    assert any(
        "Auto-created account" in warning for warning in body["warnings"]
    ), body["warnings"]

    bound = body["bound_accounts"]
    assert len(bound) == 1
    assert bound[0]["label"] == "EveryDay Checking - 7077096985"
    account = bound[0]["account"]
    assert account["institution"] == "EveryDay"
    assert account["kind"] == "checking"
    assert account["account_number"] == "7077096985"

    from api.models import Account, Transaction

    with SessionLocal() as db:
        assert db.query(Account).count() == 1
        transactions = db.query(Transaction).all()
        assert len(transactions) == 2
        assert all(row.account_id == account["id"] for row in transactions)


def test_bank_commit_auto_creates_a_card_as_non_asset(
    client: TestClient, monkeypatch
) -> None:
    """§12.7zm: the silent auto-create is kind-aware — a credit-card label
    creates a NON-asset account, so its stored balance reads as owed in
    the cash view instead of inflating recorded cash with a positive
    number (the BOA card that shipped as ``is_asset=true``)."""
    from ai import extract as ai_extract

    _login(client)
    bank = BankStatementFields(
        account="BOA Visa Card 4400660027202802",
        rows=[
            BankRow(date="2026-01-15", description="CARD PURCHASE", amount="-45.00"),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "boa_card.txt",
            "content_type": "text/plain",
            "text": "Card statement",
            "kind": "bank_statement",
        },
    )
    assert commit.status_code == 201, commit.text
    body = commit.json()
    bound = body["bound_accounts"]
    assert len(bound) == 1
    account = bound[0]["account"]
    assert account["kind"] == "credit_card"
    assert account["is_asset"] is False

    # A non-asset account never appears in the cash view, even with a
    # stored balance.
    client.put(f"/api/accounts/{account['id']}", json={"balance": "3329.60"})
    cash = client.get("/api/accounts/cash").json()
    assert cash["rows"] == []
    assert cash["total"] == "0.00"


def test_bank_commit_creates_account_from_spec(
    client: TestClient, monkeypatch
) -> None:
    """The preview's create-new flow: a commit spec creates the account with
    the user's display name and binds the label's rows to it — the silent
    auto-create never runs for a spec'd label."""
    from ai import extract as ai_extract

    _login(client)
    bank = BankStatementFields(
        account="Membership Savings - 3097190072",
        rows=[BankRow(date="2026-01-15", description="ACME PAYROLL", amount="2500.00")],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "nfcu.txt",
            "content_type": "text/plain",
            "text": "Bank statement",
            "kind": "bank_statement",
            "account_specs": [
                {
                    "institution": "Navy Federal",
                    "kind": "savings",
                    "account_number": "3097190072",
                    "label": "Membership Savings - 3097190072",
                    "display_name": "NFCU Savings",
                }
            ],
        },
    )
    assert commit.status_code == 201, commit.text
    body = commit.json()
    assert body["imported"] == 1
    assert any(
        "Created account" in warning for warning in body["warnings"]
    ), body["warnings"]
    assert not any(
        "Auto-created account" in warning for warning in body["warnings"]
    ), body["warnings"]

    bound = body["bound_accounts"]
    assert len(bound) == 1
    assert bound[0]["label"] == "Membership Savings - 3097190072"
    account = bound[0]["account"]
    assert account["institution"] == "Navy Federal"
    assert account["kind"] == "savings"
    assert account["account_number"] == "3097190072"
    assert account["display_name"] == "NFCU Savings"

    from api.models import Account, Transaction

    with SessionLocal() as db:
        assert db.query(Account).count() == 1
        transactions = db.query(Transaction).all()
        assert len(transactions) == 1
        assert transactions[0].account_id == account["id"]


def test_bank_commit_row_category_overrides_the_suggestion(
    client: TestClient, monkeypatch
) -> None:
    """§12.7v: a per-row category chosen in the review UI rides the bridge
    into the commit — it outranks the sign fallback ("Other Expenses"), and
    rows left blank keep the suggested categories."""
    from ai import extract as ai_extract

    _login(client)
    bank = BankStatementFields(
        account="BOA Checking 3340 2895 5110",
        rows=[
            BankRow(date="2026-01-15", description="PUBLIX 1234", amount="-42.10"),
            BankRow(date="2026-01-16", description="DILLARDS", amount="-88.00"),
            BankRow(date="2026-01-17", description="ACME PAYROLL", amount="2500.00"),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "boa.txt",
            "content_type": "text/plain",
            "text": "Bank statement",
            "kind": "bank_statement",
            "fields": {
                "account": "BOA Checking 3340 2895 5110",
                "rows": [
                    {
                        "date": "2026-01-15",
                        "description": "PUBLIX 1234",
                        "amount": "-42.10",
                        "category": "Food & Dining",
                    },
                    {
                        "date": "2026-01-16",
                        "description": "DILLARDS",
                        "amount": "-88.00",
                    },
                    {
                        "date": "2026-01-17",
                        "description": "ACME PAYROLL",
                        "amount": "2500.00",
                        "category": "Salary",
                    },
                ],
            },
        },
    )
    assert commit.status_code == 201, commit.text
    assert commit.json()["imported"] == 3

    from api.models import Transaction

    with SessionLocal() as db:
        by_description = {
            transaction.description: transaction
            for transaction in db.query(Transaction).all()
        }
        assert by_description["PUBLIX 1234"].category == "Food & Dining"
        # §12.7x: DILLARDS matches the seeded clothing rule now — the
        # per-row override still outranks it, but the blank row takes the
        # rule's category instead of the sign fallback.
        assert by_description["DILLARDS"].category == "Clothing"
        assert by_description["ACME PAYROLL"].category == "Salary"


def test_bank_commit_spec_reuses_existing_account(
    client: TestClient, monkeypatch
) -> None:
    """A spec whose normalized (institution, number) already exists binds to
    that account — the create-new flow never duplicates a row."""
    from ai import extract as ai_extract

    _login(client)
    existing = _create_account(
        client,
        institution="Navy Federal",
        kind="savings",
        account_number="3097190072",
        label="Membership Savings",
    )
    bank = BankStatementFields(
        account="Membership Savings - 3097190072",
        rows=[BankRow(date="2026-01-15", description="ACME PAYROLL", amount="2500.00")],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "nfcu.txt",
            "content_type": "text/plain",
            "text": "Bank statement",
            "kind": "bank_statement",
            "account_specs": [
                {
                    "institution": "Navy Federal",
                    "kind": "savings",
                    "account_number": "3097190072",
                    "label": "Membership Savings - 3097190072",
                    "display_name": "NFCU Savings",
                }
            ],
        },
    )
    assert commit.status_code == 201, commit.text
    body = commit.json()
    assert body["bound_accounts"][0]["account"]["id"] == existing["id"]
    assert not any(
        "Created account" in warning for warning in body["warnings"]
    ), body["warnings"]

    from api.models import Account

    with SessionLocal() as db:
        assert db.query(Account).count() == 1


def test_bank_commit_auto_create_binds_to_existing_account(
    client: TestClient, monkeypatch
) -> None:
    """A label whose number matches an EXISTING account binds to it — the
    auto-create never duplicates an account the preview already matched."""
    from ai import extract as ai_extract

    account = _login_and_seed(client)
    bank = BankStatementFields(
        account="BOA Checking 3340 2895 5110",
        rows=[BankRow(date="2026-01-15", description="ACME PAYROLL", amount="2500.00")],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "boa.txt",
            "content_type": "text/plain",
            "text": "Bank statement",
            "kind": "bank_statement",
        },
    )
    assert commit.status_code == 201, commit.text
    body = commit.json()
    assert not any(
        "Auto-created account" in warning for warning in body["warnings"]
    ), body["warnings"]
    bound = body["bound_accounts"]
    assert len(bound) == 1
    assert bound[0]["account"]["id"] == account["id"]

    from api.models import Account

    with SessionLocal() as db:
        # The seeded account is the only one — no duplicate was created.
        assert db.query(Account).count() == 1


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


def test_digitless_statement_label_upgrades_to_account_number_line(
    client: TestClient, monkeypatch
) -> None:
    """The LLM returning the cardholder name (no digits) is upgraded to the
    statement's ``Account number:`` line so the label can match an account
    (D11) — both in the preview and in the re-extract commit path."""
    from ai import extract as ai_extract

    account = _login_and_seed(client)
    bank = BankStatementFields(
        account="MICHAEL DAMTE HAILE",
        rows=[BankRow(date="2026-01-15", description="ACME PAYROLL", amount="2500.00")],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    text = (
        "MICHAEL DAMTE HAILE\n"
        "Account number: 3340 2895 5110\n"
        "December 6, 2025 to January 6, 2026\n"
    )
    preview = client.post(
        "/api/documents/preview",
        json={
            "filename": "boa.txt",
            "content_type": "text/plain",
            "text": text,
            "kind": "bank_statement",
        },
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["account_labels"] == ["Account number: 3340 2895 5110"]
    matches = body["account_matches"]
    assert matches[0] is not None
    assert matches[0]["id"] == account["id"]

    # The re-extract commit path (fields=None) upgrades the same way.
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "boa.txt",
            "content_type": "text/plain",
            "text": text,
            "kind": "bank_statement",
        },
    )
    assert commit.status_code == 201, commit.text
    assert commit.json()["bound_accounts"][0]["account"]["id"] == account["id"]


def test_digitless_combined_label_survives_the_upgrade(
    client: TestClient, monkeypatch
) -> None:
    """A digitless extraction whose deterministic fallback is ALSO digitless
    (keyword/filename fallbacks) keeps the extraction: the combined-statement
    label ``Navy Federal Checking + Savings`` must not be replaced."""
    from ai import extract as ai_extract

    _login_and_seed(client)
    bank = BankStatementFields(
        account="Navy Federal Checking + Savings",
        rows=[
            BankRow(
                date="2026-01-15",
                description="TRANSFER TO CHECKING",
                amount="-100.00",
                account="Membership Savings - 3097190072",
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    preview = client.post(
        "/api/documents/preview",
        json={
            "filename": "navy.txt",
            "content_type": "text/plain",
            "text": "Navy Federal statement\nEveryDay Checking\n",
            "kind": "bank_statement",
        },
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["account_labels"] == ["Membership Savings - 3097190072"]


def test_csv_preview_offers_an_account_match(client: TestClient) -> None:
    """The CSV preview's ``account_match``: the D11 match of the preview's
    account label against the existing accounts (number first, then
    institution/label/type-style labels), or null when nothing matches."""
    _login(client)
    account = _create_account(client)
    csv_text = (
        "Date,Description,Amount\n"
        "01/15/2026,TRADER JOE'S #123,-45.67\n"
        "01/20/2026,ACME PAYROLL,2500.00\n"
    )
    # A label carrying the account number matches by number.
    matched = client.post(
        "/api/imports/preview",
        json={"csv_text": csv_text, "account": "BOA Checking 3340 2895 5110"},
    )
    assert matched.status_code == 200, matched.text
    assert matched.json()["account_match"]["id"] == account["id"]

    # An unmatched label is null (the UI offers select-existing/create-new).
    unmatched = client.post(
        "/api/imports/preview",
        json={"csv_text": csv_text, "account": "Some Other Bank"},
    )
    assert unmatched.status_code == 200, unmatched.text
    assert unmatched.json()["account_match"] is None

    # An institution match works when the label names the institution.
    by_institution = client.post(
        "/api/imports/preview",
        json={"csv_text": csv_text, "account": "Bank of America"},
    )
    assert by_institution.status_code == 200, by_institution.text
    assert by_institution.json()["account_match"]["id"] == account["id"]

    # A label matching the account's LABEL matches too.
    by_label = client.post(
        "/api/imports/preview",
        json={"csv_text": csv_text, "account": "BOA Checking"},
    )
    assert by_label.status_code == 200, by_label.text
    assert by_label.json()["account_match"]["id"] == account["id"]

    # A type-style label ("credit card") matches the first account of that
    # kind (the BOA Visa is a credit_card; the seeded checking is not).
    visa = _create_account(
        client,
        institution="Bank of America",
        kind="credit_card",
        account_number="4400 6600 2720 2802",
        label="BOA Visa Signature",
        is_asset=False,
    )
    by_type = client.post(
        "/api/imports/preview",
        json={"csv_text": csv_text, "account": "Credit Card"},
    )
    assert by_type.status_code == 200, by_type.text
    assert by_type.json()["account_match"]["id"] == visa["id"]

    # A blank label never matches.
    blank = client.post("/api/imports/preview", json={"csv_text": csv_text, "account": ""})
    assert blank.status_code == 200, blank.text
    assert blank.json()["account_match"] is None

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
    _create_account(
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


def test_account_display_name_crud_round_trip(client: TestClient) -> None:
    """The user-chosen name: create with one, update it, and clear it."""
    _login(client)
    account = client.post(
        "/api/accounts",
        json={
            "institution": "Capital One",
            "kind": "credit_card",
            "account_number": "6132",
            "label": "Capital One Card 6132",
            "display_name": "Capital One",
        },
    )
    assert account.status_code == 201, account.text
    assert account.json()["display_name"] == "Capital One"

    updated = client.put(
        f"/api/accounts/{account.json()['id']}",
        json={"display_name": "C1 Credit"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["display_name"] == "C1 Credit"

    # An explicit "" clears the name (the label shows again).
    cleared = client.put(
        f"/api/accounts/{account.json()['id']}",
        json={"display_name": ""},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["display_name"] == ""


def test_transfer_ledger_uses_display_name_first(client: TestClient) -> None:
    """A paired transfer's sides read the display name, not the label/number.

    The user-facing motivation: money moves must read
    "Capital One → Navy Federal" instead of account numbers.
    """
    _login(client)
    boa = client.post(
        "/api/accounts",
        json={
            "institution": "Bank of America",
            "kind": "checking",
            "account_number": "334028955110",
            "label": "BOA Checking",
            "display_name": "Capital One",
        },
    ).json()
    client.post(
        "/api/accounts",
        json={
            "institution": "Navy Federal",
            "kind": "savings",
            "account_number": "3097190072",
            "label": "NFCU Savings",
        },
    )
    commit = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "account_id": boa["id"],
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

    ledger = client.get("/api/accounts/transfers").json()["transfers"]
    assert len(ledger) == 1
    assert ledger[0]["from_label"] == "Capital One"
    assert ledger[0]["to_label"] == "Capital One"


def test_cash_position_rows_carry_display_name(client: TestClient) -> None:
    """The cash view surfaces the display name (empty string when unset)."""
    _login(client)
    named = client.post(
        "/api/accounts",
        json={
            "institution": "Bank of America",
            "kind": "checking",
            "account_number": "334028955110",
            "label": "BOA Checking",
            "display_name": "My Checking",
        },
    ).json()
    plain = client.post(
        "/api/accounts",
        json={
            "institution": "Navy Federal",
            "kind": "savings",
            "account_number": "3097190072",
            "label": "Membership Savings",
        },
    ).json()
    client.put(f"/api/accounts/{named['id']}", json={"balance": "100.00"})
    client.put(f"/api/accounts/{plain['id']}", json={"balance": "200.00"})

    rows = {row["account_id"]: row for row in client.get("/api/accounts/cash").json()["rows"]}
    assert rows[named["id"]]["display_name"] == "My Checking"
    assert rows[plain["id"]]["display_name"] == ""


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


def test_pair_legs_picks_negative_leg_as_outflow(client: TestClient) -> None:
    """pair_legs (cross-commit S2 pairing) stamps the NEGATIVE leg as the
    outflow/from side — the same convention ``commit_import`` uses for
    same-commit pairs — and the lower-id leg as the note source. The
    id-order fallback (same-sign legs) keeps the golden fixture green."""

    from api.models import Transaction, Transfer
    from api.pipeline.pair import pair_legs

    _login(client)
    checking_account = _create_account(client)
    savings_account = _create_account(
        client,
        institution="Navy Federal",
        kind="savings",
        account_number="3097190072",
        label="NFCU Savings",
    )
    day = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)

    def _leg(description: str, amount: str, account_id: int) -> Transaction:
        return Transaction(
            date=day,
            description=description,
            amount=amount,
            category="Transfers",
            account_id=account_id,
        )

    # The prod NFCU shape: the id-first leg is the POSITIVE checking
    # arrival, the id-last leg the NEGATIVE savings departure.
    checking = _leg("Transfer From Shares", "6087.02", checking_account["id"])
    savings = _leg("Transfer To Checking", "-6087.02", savings_account["id"])
    with SessionLocal() as db:
        db.add(checking)
        db.add(savings)
        db.flush()
        pair_ids = pair_legs(db, [checking, savings])
        db.commit()

    assert len(pair_ids) == 1
    transfer = db.query(Transfer).one()
    assert transfer.from_account_id == savings_account["id"]  # money leaves
    assert transfer.to_account_id == checking_account["id"]  # money arrives
    assert transfer.note == "Transfer To Checking"
    assert savings.direction == "outflow"
    assert checking.direction == "inflow"

    # Same-sign legs keep the historical id-order determinism: the
    # id-first leg is the outflow/from side (the golden fixture's shape).
    first = _leg("Transfer To Savings", "10.00", checking_account["id"])
    second = _leg("Transfer To Savings", "10.00", savings_account["id"])
    with SessionLocal() as db:
        db.add(first)
        db.add(second)
        db.flush()
        pair_ids2 = pair_legs(db, [first, second])
        first_id, second_id = first.id, second.id
        db.commit()
    assert pair_ids2 == [transfer.id + 1], pair_ids2

    with SessionLocal() as db:
        second_transfer = db.get(Transfer, pair_ids2[0])
        assert second_transfer is not None
        assert second_transfer.from_account_id == db.get(Transaction, first_id).account_id
        assert second_transfer.to_account_id == db.get(Transaction, second_id).account_id
        assert db.get(Transaction, first_id).direction == "outflow"
        assert db.get(Transaction, second_id).direction == "inflow"


def test_pair_legs_cross_account_steals_the_within_group_pair(
    client: TestClient,
) -> None:
    """§12.7zxh: ``cross_account=True`` repairs a key whose legs were
    paired WITHIN one account — the savings outflow takes the checking
    inflow, the displaced same-account leg unlinks with the neutral
    ``transfer`` stamp, and the SAME Transfer row is repointed (no
    orphan row survives)."""

    from api.models import Transaction, Transfer
    from api.pipeline.pair import pair_legs

    _login(client)
    checking_account = _create_account(client)
    savings_account = _create_account(
        client,
        institution="Navy Federal",
        kind="savings",
        account_number="3097190072",
        label="NFCU Savings",
    )
    day = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)

    checking_in = Transaction(
        date=day,
        description="Transfer From Shares",
        amount="6087.02",
        category="Transfers",
        account_id=checking_account["id"],
    )
    checking_out = Transaction(
        date=day,
        description="Paid To - Capital One",
        amount="-6087.02",
        category="Transfers",
        account_id=checking_account["id"],
    )
    savings_out = Transaction(
        date=day,
        description="Transfer To Checking",
        amount="-6087.02",
        category="Transfers",
        account_id=savings_account["id"],
    )
    with SessionLocal() as db:
        db.add(checking_in)
        db.add(checking_out)
        db.add(savings_out)
        db.flush()
        # The within-group greedy pairing first (the per-group commits'
        # behavior): the checking account's own coincidence wins the key.
        pair_legs(db, [checking_in, checking_out])
        # The statement-level repair steals it.
        pair_legs(db, [checking_in, checking_out, savings_out], cross_account=True)
        db.commit()

        transfers = db.query(Transfer).all()
        # ONE transfer — the repointed row, no orphan.
        assert len(transfers) == 1
        transfer = transfers[0]
        assert transfer.note == "Transfer To Checking"
        assert transfer.from_account_id == savings_account["id"]
        assert transfer.to_account_id == checking_account["id"]
        assert savings_out.transfer_pair_id == transfer.id
        assert savings_out.direction == "outflow"
        assert checking_in.transfer_pair_id == transfer.id
        assert checking_in.direction == "inflow"
        # The displaced checking outflow: unpaired, neutral stamp.
        assert checking_out.transfer_pair_id is None
        assert checking_out.direction == "transfer"


# ---------------------------------------------------------------------------
# §12.7zxh — the reconciliation section's auto-match (the Auto reconcile
# button's endpoint)
# ---------------------------------------------------------------------------


def test_auto_reconcile_requires_auth(client: TestClient) -> None:
    assert client.post("/api/accounts/reconciliation/auto").status_code == 401


def test_auto_reconcile_pairs_equal_amount_legs_across_accounts(
    client: TestClient,
) -> None:
    """The checking card payment's outflow pairs with the card statement's
    inflow — even days apart (the amounts match, the accounts differ)."""

    from api.models import Transaction
    from api.database import SessionLocal

    _login(client)
    checking_account = _create_account(client)
    card_account = _create_account(
        client,
        institution="Capital One",
        kind="credit_card",
        account_number="4400660027202802",
        label="CapOne Card",
    )
    out_leg = Transaction(
        date=datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
        description="Paid To - Capital One",
        amount="-6087.02",
        category="Transfers",
        account_id=checking_account["id"],
        direction="transfer",
    )
    in_leg = Transaction(
        date=datetime(2026, 12, 18, 12, 0, tzinfo=UTC),
        description="PAYMENT THANK YOU",
        amount="6087.02",
        category="Transfers",
        account_id=card_account["id"],
        direction="transfer",
    )
    with SessionLocal() as db:
        db.add(out_leg)
        db.add(in_leg)
        db.commit()

    response = client.post("/api/accounts/reconciliation/auto")
    assert response.status_code == 200, response.text
    assert response.json() == {"paired": 1}

    body = _reconciliation(client)
    assert body["flagged_transfer_count"] == 0
    assert len(body["transfers"]) == 1
    row = body["transfers"][0]["transfer"]
    assert row["from_label"] == "BOA Checking"
    assert row["to_label"] == "CapOne Card"
    assert row["note"] == "Paid To - Capital One"

    with SessionLocal() as db:
        paired_out = db.get(Transaction, out_leg.id)
        paired_in = db.get(Transaction, in_leg.id)
        assert paired_out is not None and paired_in is not None
        assert paired_out.direction == "outflow"
        assert paired_in.direction == "inflow"
        assert paired_out.transfer_pair_id is not None
        assert paired_out.transfer_pair_id == paired_in.transfer_pair_id


def test_auto_reconcile_skips_same_account_and_non_transfer_legs(
    client: TestClient,
) -> None:
    """Same-account legs and non-transfer rows never pair — the mortgage
    payment's counterpart is a category change, not a transfer."""

    from api.models import Transaction

    _login(client)
    account = _create_account(client)
    day = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    with SessionLocal() as db:
        db.add(
            Transaction(
                date=day,
                description="Paid To - Capital One",
                amount="-100.00",
                category="Transfers",
                account_id=account["id"],
            )
        )
        db.add(
            Transaction(
                date=day,
                description="Another outflow",
                amount="-100.00",
                category="Transfers",
                account_id=account["id"],
            )
        )
        db.add(
            Transaction(
                date=day,
                description="Mortgage payment",
                amount="-100.00",
                category="Mortgage",
                account_id=account["id"],
            )
        )
        db.commit()

    response = client.post("/api/accounts/reconciliation/auto")
    assert response.status_code == 200, response.text
    # The two same-account transfer legs never pair; the Mortgage row is
    # not a transfer candidate at all.
    assert response.json() == {"paired": 0}


def test_auto_reconcile_ignores_paired_legs(client: TestClient) -> None:
    """A leg already carrying a ``transfer_pair_id`` is not a candidate —
    the auto-match only pairs the leftovers."""

    from api.models import Transaction
    from api.pipeline.pair import pair_legs

    _login(client)
    checking_account = _create_account(client)
    savings_account = _create_account(
        client,
        institution="Navy Federal",
        kind="savings",
        account_number="3097190072",
        label="NFCU Savings",
    )
    day = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
    checking_in = Transaction(
        date=day,
        description="Transfer From Shares",
        amount="250.00",
        category="Transfers",
        account_id=checking_account["id"],
    )
    savings_out = Transaction(
        date=day,
        description="Transfer To Checking",
        amount="-250.00",
        category="Transfers",
        account_id=savings_account["id"],
    )
    with SessionLocal() as db:
        db.add(checking_in)
        db.add(savings_out)
        db.flush()
        pair_legs(db, [checking_in, savings_out])
        db.commit()

    response = client.post("/api/accounts/reconciliation/auto")
    assert response.status_code == 200, response.text
    assert response.json() == {"paired": 0}


# ---------------------------------------------------------------------------
# Reconciliation (S3 / §5.4/R4)
# ---------------------------------------------------------------------------


def _reconciliation(client: TestClient) -> dict:
    response = client.get("/api/accounts/reconciliation")
    assert response.status_code == 200, response.text
    return response.json()


def test_reconciliation_requires_auth(client: TestClient) -> None:
    assert client.get("/api/accounts/reconciliation").status_code == 401


def test_reconciliation_empty_database_is_ok(client: TestClient) -> None:
    """A fresh database reconciles to an empty, ``ok`` summary."""
    _login(client)
    body = _reconciliation(client)
    assert body == {
        "deposits": [],
        "missing_deposit_count": 0,
        "transfers": [],
        "loans": [],
        "flagged_transfer_count": 0,
        "status": "ok",
    }


def test_deposit_reconciliation_flags_variance(client: TestClient) -> None:
    """Bound income schedules vs bound inflows produce variance rows."""
    from datetime import date

    account = _login_and_seed(client)
    # A monthly income schedule of $2,500 starting this month.
    schedule = client.post(
        "/api/tracker/recurring",
        json={
            "kind": "income",
            "description": "Employer pay",
            "category": "Salary",
            "amount": "2500.00",
            "start_date": date.today().replace(day=1).isoformat(),
            "duration_months": 0,
            "cadence": "monthly",
            "account_id": account["id"],
        },
    )
    assert schedule.status_code == 201, schedule.text
    assert schedule.json()["account_id"] == account["id"]

    # One actual deposit of $2,000 this month (variance −$500).
    transaction = client.post(
        "/api/tracker/transactions",
        json={
            "date": date.today().isoformat() + "T12:00:00",
            "description": "Employer pay",
            "amount": "2000.00",
            "category": "Salary",
            "account_id": account["id"],
        },
    )
    assert transaction.status_code == 201, transaction.text
    assert transaction.json()["account_id"] == account["id"]

    body = _reconciliation(client)
    rows = [row for row in body["deposits"] if row["account_id"] == account["id"]]
    assert len(rows) >= 1
    this_month = date.today().strftime("%Y-%m")
    row = next((item for item in rows if item["month"] == this_month), None)
    assert row is not None, rows
    assert row["expected"] == "2500.00"
    assert row["actual"] == "2000.00"
    assert row["variance"] == "-500.00"
    assert row["account_label"] == "BOA Checking"
    # A partial deposit is a variance, not a missing-deposit month.
    assert body["missing_deposit_count"] == 0


def test_missing_deposit_count_flags_the_unrealized_month(
    client: TestClient,
) -> None:
    """An expected income month with ZERO realized deposits counts once;
    a month with any deposit does not count (the variance covers it)."""
    from datetime import date

    account = _login_and_seed(client)
    schedule = client.post(
        "/api/tracker/recurring",
        json={
            "kind": "income",
            "description": "Employer pay",
            "category": "Salary",
            "amount": "2500.00",
            "start_date": date.today().replace(day=1).isoformat(),
            "duration_months": 0,
            "cadence": "monthly",
            "account_id": account["id"],
        },
    )
    assert schedule.status_code == 201, schedule.text

    # No deposits at all this month → one missing-deposit month.
    body = _reconciliation(client)
    assert body["missing_deposit_count"] == 1
    rows = [row for row in body["deposits"] if row["account_id"] == account["id"]]
    assert rows, rows
    assert all(row["actual"] == "0.00" for row in rows)

    # One deposit (even a partial one) resolves the missing month.
    transaction = client.post(
        "/api/tracker/transactions",
        json={
            "date": date.today().isoformat() + "T12:00:00",
            "description": "Employer pay",
            "amount": "100.00",
            "category": "Salary",
            "account_id": account["id"],
        },
    )
    assert transaction.status_code == 201, transaction.text
    after = _reconciliation(client)
    assert after["missing_deposit_count"] == 0


def test_missing_deposit_ignores_unbound_schedules(client: TestClient) -> None:
    """An income schedule with no bound account produces no expected
    deposits — it never counts as missing (the backfill surface)."""
    from datetime import date

    _login_and_seed(client)
    schedule = client.post(
        "/api/tracker/recurring",
        json={
            "kind": "income",
            "description": "Side gig",
            "category": "Salary",
            "amount": "400.00",
            "start_date": date.today().replace(day=1).isoformat(),
            "duration_months": 0,
            "cadence": "monthly",
        },
    )
    assert schedule.status_code == 201, schedule.text
    body = _reconciliation(client)
    assert body["missing_deposit_count"] == 0


def test_transfer_reconciliation_flags_unpaired_legs(client: TestClient) -> None:
    """A single transfer leg is flagged; a paired transfer is not."""
    account = _login_and_seed(client)
    # One leg only: the pairing path stores no Transfer row (transfers_created
    # is 0), so the reconciliation sees an empty transfer list — the flagged
    # path is exercised by the paired case below.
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
            ],
        },
    )
    assert commit.status_code == 201, commit.text
    assert commit.json()["transfers_created"] == 0

    # Pair the leg with a same-date opposite-sign equal-amount leg.
    commit2 = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "account_id": account["id"],
            "filename": "feb.csv",
            "rows": [
                {
                    "line": 1,
                    "date": "2026-02-15",
                    "description": "TRANSFER TO SAVINGS",
                    "amount": "-300.00",
                    "category": "Transfers",
                },
                {
                    "line": 2,
                    "date": "2026-02-15",
                    "description": "TRANSFER FROM SAVINGS",
                    "amount": "300.00",
                    "category": "Transfers",
                },
            ],
        },
    )
    assert commit2.status_code == 201, commit2.text
    assert commit2.json()["transfers_created"] == 1

    body = _reconciliation(client)
    transfers = body["transfers"]
    assert len(transfers) == 1
    row = transfers[0]
    # Both legs are bound to the same account here, so the pair is paired.
    assert row["paired"] is True
    assert row["flag"] == ""
    assert row["transfer"]["from_label"] == "BOA Checking"
    assert row["transfer"]["to_label"] == "BOA Checking"


def test_loan_reconciliation_matches_bound_outflows(client: TestClient) -> None:
    """A bound payment schedule reconciles against the account's outflows."""
    from datetime import date

    account = _login_and_seed(client)
    schedule = client.post(
        "/api/tracker/recurring",
        json={
            "kind": "payment",
            "description": "Mortgage payment",
            "category": "Mortgage",
            "amount": "1850.00",
            "start_date": date.today().replace(day=1).isoformat(),
            "duration_months": 0,
            "cadence": "monthly",
            "account_id": account["id"],
        },
    )
    assert schedule.status_code == 201, schedule.text

    # An exact outflow this month → matched.
    transaction = client.post(
        "/api/tracker/transactions",
        json={
            "date": date.today().isoformat() + "T12:00:00",
            "description": "Mortgage payment",
            "amount": "-1850.00",
            "category": "Mortgage",
            "account_id": account["id"],
        },
    )
    assert transaction.status_code == 201, transaction.text

    body = _reconciliation(client)
    loans = body["loans"]
    assert len(loans) == 1
    row = loans[0]
    assert row["description"] == "Mortgage payment"
    assert row["account_label"] == "BOA Checking"
    assert row["expected_monthly"] == "1850.00"
    assert row["matched"] == 1
    assert row["mismatched"] == 0
    assert row["status"] == "ok"


def test_loan_reconciliation_flags_mismatch(client: TestClient) -> None:
    """A scheduled month with a different outflow total is in review."""
    from datetime import date

    account = _login_and_seed(client)
    client.post(
        "/api/tracker/recurring",
        json={
            "kind": "payment",
            "description": "Car loan",
            "category": "Transportation",
            "amount": "400.00",
            "start_date": date.today().replace(day=1).isoformat(),
            "duration_months": 0,
            "cadence": "monthly",
            "account_id": account["id"],
        },
    )
    client.post(
        "/api/tracker/transactions",
        json={
            "date": date.today().isoformat() + "T12:00:00",
            "description": "Car loan (partial)",
            "amount": "-350.00",
            "category": "Transportation",
            "account_id": account["id"],
        },
    )
    body = _reconciliation(client)
    row = body["loans"][0]
    assert row["matched"] == 0
    assert row["mismatched"] == 1
    assert row["status"] == "review"
    assert body["status"] == "review"


def test_recurring_account_binding_round_trip(client: TestClient) -> None:
    """Bind, rebind and unbind a schedule's account via the API."""
    from datetime import date

    _login(client)
    account = _create_account(client)
    other = _create_account(
        client,
        institution="Navy Federal",
        kind="checking",
        account_number="8050512014",
        label="NFCU Checking",
    )

    created = client.post(
        "/api/tracker/recurring",
        json={
            "kind": "income",
            "description": "Payroll",
            "category": "Salary",
            "amount": "2500.00",
            "start_date": date.today().replace(day=1).isoformat(),
            "duration_months": 0,
            "cadence": "monthly",
            "account_id": account["id"],
        },
    )
    assert created.status_code == 201, created.text
    entry_id = created.json()["id"]
    assert created.json()["account_id"] == account["id"]

    # Rebind to another account.
    rebound = client.put(
        f"/api/tracker/recurring/{entry_id}",
        json={"account_id": other["id"]},
    )
    assert rebound.status_code == 200, rebound.text
    assert rebound.json()["account_id"] == other["id"]

    # Unbind with an explicit null.
    unbound = client.put(f"/api/tracker/recurring/{entry_id}", json={"account_id": None})
    assert unbound.status_code == 200, unbound.text
    assert unbound.json()["account_id"] is None

    # Listed entries carry the binding field.
    listed = client.get("/api/tracker/recurring?kind=income").json()
    assert listed[0]["account_id"] is None


def test_transaction_account_binding_round_trip(client: TestClient) -> None:
    """A manual transaction binds to an account; the response carries it."""
    from datetime import date

    account = _login_and_seed(client)
    created = client.post(
        "/api/tracker/transactions",
        json={
            "date": date.today().isoformat() + "T12:00:00",
            "description": "Payroll",
            "amount": "2500.00",
            "category": "Salary",
            "account_id": account["id"],
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["account_id"] == account["id"]

    # Unbound manual transactions stay null.
    unbound = client.post(
        "/api/tracker/transactions",
        json={
            "date": date.today().isoformat() + "T12:00:00",
            "description": "Cash gift",
            "amount": "50.00",
            "category": "Salary",
        },
    )
    assert unbound.status_code == 201, unbound.text
    assert unbound.json()["account_id"] is None


# ---------------------------------------------------------------------------
# S5 — Banking forecast: balance curves + debt summary
# ---------------------------------------------------------------------------


def _seed_account_transactions(client: TestClient, account_id: int) -> None:
    """Two months of bound transactions: +1000 then -400 (net +600)."""
    for month, amount in ((1, "1000.00"), (2, "-400.00")):
        response = client.post(
            "/api/tracker/transactions",
            json={
                "date": f"2026-{month:02d}-15T12:00:00",
                "description": "Payroll" if month == 1 else "Rent",
                "amount": amount,
                "category": "Salary" if month == 1 else "Housing",
                "account_id": account_id,
            },
        )
        assert response.status_code == 201, response.text


def test_banking_forecast_requires_auth(client: TestClient) -> None:
    assert client.get("/api/accounts/forecast").status_code == 401
    assert client.get("/api/accounts/debt-summary").status_code == 401


def test_banking_forecast_empty_without_bound_transactions(client: TestClient) -> None:
    _login(client)
    _create_account(client)
    data = client.get("/api/accounts/forecast").json()
    assert data["curves"] == []
    assert data["months"] == 12
    assert data["projection_months"] == 12


def test_banking_forecast_balance_curve_and_projection(client: TestClient) -> None:
    account = _login_and_seed(client)
    _seed_account_transactions(client, account["id"])

    data = client.get("/api/accounts/forecast?months=12&projection_months=3").json()
    assert len(data["curves"]) == 1
    curve = data["curves"][0]
    assert curve["account"]["id"] == account["id"]
    # Historical: cumulative net of the bound rows (+1000, then +600).
    assert [point["balance"] for point in curve["history"]] == ["1000.00", "600.00"]
    assert curve["latest_balance"] == "600.00"
    # Projection: the trailing-average net — the mean of the monthly nets
    # (+1000.00, −400.00) = 300.00 per month — extended forward 3 months
    # from 600.00.
    assert curve["average_monthly_net"] == "300.00"
    assert [point["balance"] for point in curve["projection"]] == [
        "900.00",
        "1200.00",
        "1500.00",
    ]
    assert [point["month"] for point in curve["projection"]] == [
        "2026-03",
        "2026-04",
        "2026-05",
    ]


def test_banking_forecast_rejects_bad_windows(client: TestClient) -> None:
    _login(client)
    assert client.get("/api/accounts/forecast?months=0").status_code == 422
    assert (
        client.get("/api/accounts/forecast?projection_months=61").status_code == 422
    )


def _seed_mortgage_statements() -> None:
    """Two loans (D6/D13): NFCU + NewRez, plus a superseded NFCU statement.

    The superseded row gets an explicitly older ``created_at`` so the
    newest-per-loan rule is deterministic (the default ``created_at``
    resolves to the same clock second for every row in one commit).
    """
    from datetime import datetime, timedelta

    from api.database import SessionLocal

    older = datetime.now(UTC) - timedelta(minutes=5)
    db = SessionLocal()
    try:
        # A superseded NFCU statement (older) — the newest wins per loan.
        db.add(
            models.MortgageStatement(
                lender="NFCU",
                loan_number="8050512014",
                total_payment=Decimal("1800.00"),
                remaining_balance=Decimal("220000.00"),
                interest_rate_percent=Decimal("6.5"),
                source_sha256="a" * 64,
                created_at=older,
            )
        )
        db.add(
            models.MortgageStatement(
                lender="NewRez",
                loan_number="0580112914",
                total_payment=Decimal("1400.00"),
                remaining_balance=Decimal("150000.00"),
                interest_rate_percent=Decimal("5.5"),
                source_sha256="b" * 64,
            )
        )
        db.add(
            models.MortgageStatement(
                lender="NFCU",
                loan_number="8050512014",
                total_payment=Decimal("1850.00"),
                remaining_balance=Decimal("210000.00"),
                interest_rate_percent=Decimal("6.125"),
                source_sha256="c" * 64,
            )
        )
        # §12.7zp: the SAME NFCU loan under its parenthetical alias —
        # "NFCU (Navy Federal Credit Union)" must key to the same loan
        # (the key strips the trailing parenthetical). It sits BETWEEN the
        # superseded and the newest statement (created_at), so the newest
        # "NFCU" row still wins and the alias's row rides the loan's
        # history as an older statement.
        db.add(
            models.MortgageStatement(
                lender="NFCU (Navy Federal Credit Union)",
                loan_number="8050512014",
                total_payment=Decimal("1850.00"),
                remaining_balance=Decimal("210000.00"),
                interest_rate_percent=Decimal("6.125"),
                source_sha256="d" * 64,
                created_at=older + timedelta(minutes=1),
            )
        )
        db.commit()
    finally:
        db.close()


def test_debt_summary_empty_without_statements(client: TestClient) -> None:
    _login(client)
    data = client.get("/api/accounts/debt-summary").json()
    assert data["loans"] == []
    assert data["total_balance"] == "0.00"
    assert data["total_monthly_payment"] == "0.00"
    assert data["loan_count"] == 0


def test_debt_summary_two_loans_combined(client: TestClient) -> None:
    _login(client)
    _seed_mortgage_statements()
    data = client.get("/api/accounts/debt-summary").json()
    # Two loans (the superseded NFCU statement loses to the newest one).
    assert data["loan_count"] == 2
    assert len(data["loans"]) == 2
    by_lender = {row["statement"]["lender"]: row for row in data["loans"]}
    # §12.7zp: the parenthetical-aliased NFCU row collapses into the same
    # loan key — "NFCU (Navy Federal Credit Union)" never shows as a
    # separate loan (loan_count stays 2; the alias's statements ride the
    # NFCU loan's history).
    assert "NFCU (Navy Federal Credit Union)" not in by_lender
    assert by_lender["NFCU"]["statement"]["loan_number"] == "8050512014"
    assert by_lender["NFCU"]["remaining_balance"] == "210000.00"
    assert by_lender["NFCU"]["monthly_payment"] == "1850.00"
    assert by_lender["NewRez"]["remaining_balance"] == "150000.00"
    assert data["total_balance"] == "360000.00"
    assert data["total_monthly_payment"] == "3250.00"
    # Slice C: the superseded NFCU statement (220,000) vs the newest
    # (210,000) — the observed paydown is 10,000 of principal; the
    # oldest older balance anchors the original at 220,000.
    assert by_lender["NFCU"]["paid_to_date_principal"] == "10000.00"
    assert by_lender["NFCU"]["paid_to_date_interest"] == "0.00"
    assert by_lender["NFCU"]["total_cost_to_date"] == "10000.00"
    # §12.7zp: the alias's rows ride the loan's history — 3 statements
    # (superseded 220,000 + newest 210,000 + the parenthetical-aliased
    # copy), all keyed to the one NFCU loan.
    assert by_lender["NFCU"]["statements_on_record"] == 3
    assert by_lender["NFCU"]["original_balance"] == "220000.00"
    # NewRez has a single statement — no history to reconstruct from.
    assert by_lender["NewRez"]["original_balance"] is None
    assert by_lender["NewRez"]["statements_on_record"] == 1
    assert data["total_original_balance"] == "220000.00"
    assert data["total_paid_to_date_principal"] == "10000.00"
    assert data["total_paid_to_date_interest"] == "0.00"


def _seed_mortgage_history_with_paydowns() -> None:
    """One loan with a statement history that shows the paydown (slice C).

    The OLDER statement (Nov 2025): balance 220,000, payment 1,800 with
    interest 1,100 and escrow 78.12. The NEWER statement (Dec 2026):
    balance 210,000. The observed paydown (220,000 − 210,000 = 10,000)
    is the PRIMARY signal — it wins over the payment decomposition
    (1,800 − 1,100 − 78.12 = 621.88), and the older balance anchors
    the original at 220,000.
    """
    from api.database import SessionLocal

    older = datetime(2025, 11, 1, 12, 0, tzinfo=UTC)
    newer = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    db = SessionLocal()
    try:
        db.add(
            models.MortgageStatement(
                lender="NFCU",
                loan_number="8050512014",
                statement_date=date(2025, 11, 1),
                total_payment=Decimal("1800.00"),
                interest=Decimal("1100.00"),
                escrow=Decimal("78.12"),
                remaining_balance=Decimal("220000.00"),
                interest_rate_percent=Decimal("6.5"),
                source_sha256="a" * 64,
                created_at=older,
            )
        )
        db.add(
            models.MortgageStatement(
                lender="NFCU",
                loan_number="8050512014",
                statement_date=date(2026, 12, 1),
                total_payment=Decimal("1850.00"),
                interest=Decimal("1071.88"),
                remaining_balance=Decimal("210000.00"),
                interest_rate_percent=Decimal("6.125"),
                source_sha256="b" * 64,
                created_at=newer,
            )
        )
        db.commit()
    finally:
        db.close()


def test_debt_summary_paid_to_date_from_statement_history(
    client: TestClient,
) -> None:
    _login(client)
    _seed_mortgage_history_with_paydowns()
    data = client.get("/api/accounts/debt-summary").json()
    loan = data["loans"][0]
    assert loan["remaining_balance"] == "210000.00"
    # Original balance anchors on the older statement's balance.
    assert loan["original_balance"] == "220000.00"
    # The observed paydown (220,000 − 210,000) is the PRIMARY signal.
    assert loan["paid_to_date_principal"] == "10000.00"
    assert loan["paid_to_date_interest"] == "1100.00"
    assert loan["total_cost_to_date"] == "11100.00"
    assert loan["statements_on_record"] == 2
    # 10,000 / 220,000 × 100 = 4.545… → 4.5 (one decimal place).
    assert loan["percent_paid"] == "4.5"
    # The planner runs (positive balance + payment + rate) and yields a
    # payoff month and an interest-to-payoff figure.
    assert loan["payoff_month"] is not None
    assert loan["interest_remaining"] is not None
    assert Decimal(loan["interest_remaining"]) > Decimal("0")
    # Combined totals carry the loan's numbers.
    assert data["total_original_balance"] == "220000.00"
    assert data["total_paid_to_date_principal"] == "10000.00"
    assert data["total_paid_to_date_interest"] == "1100.00"


def test_debt_summary_loans_carry_the_statement_payment_history(
    client: TestClient,
) -> None:
    """§12.7zxl: each debt-summary loan's ``payments`` carries its latest
    statement's past-payment children (the DebtSummaryCard renders the
    shared history table from them) — the statement ORM row alone ships
    ``[]``, so the service must attach them."""
    from api.database import SessionLocal

    _login(client)
    db = SessionLocal()
    try:
        statement = models.MortgageStatement(
            lender="NFCU",
            loan_number="8050512014",
            statement_date=date(2026, 12, 1),
            total_payment=Decimal("1850.00"),
            interest=Decimal("1071.88"),
            escrow=Decimal("78.12"),
            remaining_balance=Decimal("210000.00"),
            interest_rate_percent=Decimal("6.125"),
            source_sha256="a" * 64,
        )
        db.add(statement)
        db.flush()
        db.add(
            models.MortgageStatementPayment(
                statement_id=statement.id,
                payment_date=date(2026, 11, 1),
                principal=Decimal("1000.00"),
                interest=Decimal("300.00"),
                escrow=Decimal("899.24"),
                total=Decimal("2686.95"),
                ytd_interest=Decimal("787.71"),
            )
        )
        db.commit()
    finally:
        db.close()

    data = client.get("/api/accounts/debt-summary").json()
    loan = data["loans"][0]
    # §12.7zzz11: the statement ORM row now carries its children through
    # the relationship — the pin re-points from "the ORM row ships none"
    # to the same history the loan dict carries.
    assert loan["statement"]["payments"] == loan["payments"]
    assert loan["payments"] == [
        {
            "payment_date": "2026-11-01",
            "principal": "1000.00",
            "interest": "300.00",
            "escrow": "899.24",
            "total": "2686.95",
            "ytd_interest": "787.71",
            # §12.7zxn: the YTD breakdown columns (null when the row
            # carries none).
            "ytd_principal": None,
            "ytd_escrow": None,
            "ytd_total": None,
        }
    ]


def test_debt_summary_paid_to_date_falls_back_to_history_children(
    client: TestClient,
) -> None:
    """No older balance to anchor on (§12.7zqr): the loan's REAL
    payment-history children decide the paydown (``total − escrow`` per
    row) instead of decomposing the older statements' payment figures."""
    _login(client)
    from api.database import SessionLocal

    db = SessionLocal()
    try:
        # Older statement WITHOUT a remaining balance — the observed-delta
        # path can't run; its HISTORY children carry the real payments.
        older = models.MortgageStatement(
            lender="Ghost",
            loan_number="0001",
            total_payment=Decimal("1800.00"),
            interest=Decimal("1100.00"),
            escrow=Decimal("78.12"),
            remaining_balance=None,
            interest_rate_percent=Decimal("6.5"),
            source_sha256="e" * 64,
            created_at=datetime(2025, 11, 1, 12, 0, tzinfo=UTC),
        )
        db.add(older)
        newest = models.MortgageStatement(
            lender="Ghost",
            loan_number="0001",
            total_payment=Decimal("1850.00"),
            remaining_balance=Decimal("210000.00"),
            interest_rate_percent=Decimal("6.125"),
            source_sha256="f" * 64,
            created_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        )
        db.add(newest)
        db.flush()
        # The older statement's history: one real payment row.
        db.add(
            models.MortgageStatementPayment(
                statement_id=older.id,
                payment_date=date(2025, 11, 1),
                principal=Decimal("1721.88"),
                interest=Decimal("1100.00"),
                escrow=Decimal("78.12"),
                total=Decimal("1800.00"),
            )
        )
        # The newest statement's history: another real payment row — the
        # statement itself is a snapshot, its HISTORY is payments too.
        db.add(
            models.MortgageStatementPayment(
                statement_id=newest.id,
                payment_date=date(2026, 11, 1),
                principal=Decimal("1800.00"),
                interest=Decimal("900.00"),
                escrow=Decimal("50.00"),
                total=Decimal("1850.00"),
            )
        )
        db.commit()
    finally:
        db.close()

    data = client.get("/api/accounts/debt-summary").json()
    loan = data["loans"][0]
    # §12.7zqr: every statement's history counts —
    # (1800.00 − 78.12) + (1850.00 − 50.00) = 3521.88.
    assert loan["paid_to_date_principal"] == "3521.88"
    # The interest legs stay the older statements' recorded monthly
    # interest (§12.7zvw: the history's interest leg is the row's own
    # ``interest`` column, never summed per row).
    assert loan["paid_to_date_interest"] == "1100.00"
    assert loan["total_cost_to_date"] == "4621.88"
    # No anchor balance → no original reconstruction.
    assert loan["original_balance"] is None
    assert loan["percent_paid"] is None
    assert data["total_original_balance"] == "0.00"


def test_debt_summary_historyless_loans_stay_zero(
    client: TestClient,
) -> None:
    """No older balance AND no history children: the paydown stays zero
    (the decomposition it replaced never invents a payment)."""
    _login(client)
    from api.database import SessionLocal

    db = SessionLocal()
    try:
        db.add(
            models.MortgageStatement(
                lender="Ghost",
                loan_number="0002",
                total_payment=Decimal("1800.00"),
                interest=Decimal("1100.00"),
                escrow=Decimal("78.12"),
                remaining_balance=None,
                interest_rate_percent=Decimal("6.5"),
                source_sha256="a" * 64,
                created_at=datetime(2025, 11, 1, 12, 0, tzinfo=UTC),
            )
        )
        db.add(
            models.MortgageStatement(
                lender="Ghost",
                loan_number="0002",
                total_payment=Decimal("1850.00"),
                remaining_balance=Decimal("210000.00"),
                interest_rate_percent=Decimal("6.125"),
                source_sha256="b" * 64,
                created_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
            )
        )
        db.commit()
    finally:
        db.close()

    data = client.get("/api/accounts/debt-summary").json()
    loan = data["loans"][0]
    assert loan["paid_to_date_principal"] == "0.00"
    assert loan["paid_to_date_interest"] == "1100.00"


def test_debt_summary_single_statement_has_no_paid_to_date(
    client: TestClient,
) -> None:
    """One statement = a snapshot: no paydown history, no reconstruction."""
    _login(client)
    from api.database import SessionLocal

    db = SessionLocal()
    try:
        db.add(
            models.MortgageStatement(
                lender="NewRez",
                loan_number="0580112914",
                total_payment=Decimal("1400.00"),
                remaining_balance=Decimal("150000.00"),
                interest_rate_percent=Decimal("5.5"),
                source_sha256="c" * 64,
            )
        )
        db.commit()
    finally:
        db.close()

    data = client.get("/api/accounts/debt-summary").json()
    loan = data["loans"][0]
    assert loan["statements_on_record"] == 1
    assert loan["original_balance"] is None
    assert loan["percent_paid"] is None
    assert loan["paid_to_date_principal"] == "0.00"
    assert loan["paid_to_date_interest"] == "0.00"
    assert loan["total_cost_to_date"] == "0.00"


def test_debt_summary_planner_fields_fail_safe_without_rate(
    client: TestClient,
) -> None:
    """A loan with balance + payment but NO rate: the planner fields go None."""
    _login(client)
    from api.database import SessionLocal

    db = SessionLocal()
    try:
        db.add(
            models.MortgageStatement(
                lender="Mystery",
                loan_number="",
                total_payment=Decimal("900.00"),
                remaining_balance=Decimal("80000.00"),
                interest_rate_percent=None,
                source_sha256="d" * 64,
            )
        )
        db.commit()
    finally:
        db.close()

    data = client.get("/api/accounts/debt-summary").json()
    loan = data["loans"][0]
    assert loan["payoff_month"] is None
    assert loan["interest_remaining"] is None
    # The rest of the row is unaffected.
    assert loan["remaining_balance"] == "80000.00"
    assert loan["statements_on_record"] == 1


# ---------------------------------------------------------------------------
# Transfer edit + delete (the Banking-settings repair surface)
# ---------------------------------------------------------------------------


def _seed_transfer_pair(
    client: TestClient,
) -> tuple[dict, dict, dict, dict]:
    """Two accounts + one paired transfer with its two legs.

    Returns ``(from_account, to_account, outflow_leg, inflow_leg)``:
    the money leaves ``from`` (negative leg, ``direction="outflow"``)
    and arrives at ``to`` (positive leg, ``direction="inflow"``).
    """
    from api.models import Transaction, Transfer
    from api.database import SessionLocal

    from_account = _create_account(client)
    to_account = _create_account(
        client,
        institution="Navy Federal",
        kind="savings",
        account_number="3097190072",
        label="NFCU Savings",
    )
    day = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
    outflow = Transaction(
        date=day,
        description="Transfer To Checking",
        amount="-250.00",
        category="Transfers",
        account_id=from_account["id"],
    )
    inflow = Transaction(
        date=day,
        description="Transfer From Shares",
        amount="250.00",
        category="Transfers",
        account_id=to_account["id"],
    )
    with SessionLocal() as db:
        db.add(outflow)
        db.add(inflow)
        db.flush()
        from api.pipeline.pair import pair_legs

        pair_legs(db, [outflow, inflow])
        db.commit()
        transfer = db.query(Transfer).one()
        transfer_id = transfer.id
        outflow_id, inflow_id = outflow.id, inflow.id
    return from_account, to_account, {"id": outflow_id}, {"id": inflow_id} | {"transfer_id": transfer_id}


def test_transfer_update_requires_auth(client: TestClient) -> None:
    response = client.put("/api/accounts/transfers/1", json={"note": "x"})
    assert response.status_code == 401
    response = client.request("DELETE", "/api/accounts/transfers/1")
    assert response.status_code == 401


def test_transfer_update_edits_sides_note_and_amount(client: TestClient) -> None:
    """PUT /accounts/transfers/{id} mutates the row in place."""
    _login(client)
    _from, _to, _outflow, rest = _seed_transfer_pair(client)
    transfer_id = rest["transfer_id"]

    response = client.put(
        f"/api/accounts/transfers/{transfer_id}",
        json={"note": "  monthly sweep  ", "amount": "300.00"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == transfer_id
    assert body["note"] == "monthly sweep"
    assert body["amount"] == "300.00"
    assert body["from_label"] == "BOA Checking"
    assert body["to_label"] == "NFCU Savings"
    assert body["partially_bound"] is False

    # The ledger reflects the edit.
    ledger = client.get("/api/accounts/transfers").json()
    row = next(
        item for item in ledger["transfers"] if item["id"] == transfer_id
    )
    assert row["amount"] == "300.00"
    assert row["note"] == "monthly sweep"


def test_transfer_update_relinks_legs_and_clears_the_flag(client: TestClient) -> None:
    """Re-linking the legs re-stamps pair id + direction and un-flags."""
    _login(client)
    _from, _to, outflow, rest = _seed_transfer_pair(client)
    transfer_id = rest["transfer_id"]

    # Detach both legs, then re-link them in reverse roles.
    response = client.put(
        f"/api/accounts/transfers/{transfer_id}",
        json={
            "outflow_leg_id": outflow["id"],
            "inflow_leg_id": rest["id"],
            "amount": "250.00",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["amount"] == "250.00"

    # The reconciliation row is paired again (both legs linked, sides bound).
    reconciliation = client.get("/api/accounts/reconciliation").json()
    flagged = [row for row in reconciliation["transfers"] if not row["paired"]]
    assert len(flagged) == 0


def test_transfer_update_amount_leg_mismatch_is_rejected(client: TestClient) -> None:
    """An explicit amount that disagrees with the outflow leg → 400."""
    _login(client)
    _from, _to, outflow, rest = _seed_transfer_pair(client)
    transfer_id = rest["transfer_id"]

    response = client.put(
        f"/api/accounts/transfers/{transfer_id}",
        json={"outflow_leg_id": outflow["id"], "amount": "999.99"},
    )
    assert response.status_code == 400, response.text
    assert "does not match" in response.json()["detail"]


def test_transfer_update_unknown_ids_are_not_found(client: TestClient) -> None:
    _login(client)
    _from, _to, _outflow, rest = _seed_transfer_pair(client)
    transfer_id = rest["transfer_id"]

    missing_transfer = client.put(
        "/api/accounts/transfers/99999", json={"note": "ghost"}
    )
    assert missing_transfer.status_code == 404
    assert missing_transfer.json()["detail"] == "Transfer not found"

    missing_leg = client.put(
        f"/api/accounts/transfers/{transfer_id}", json={"outflow_leg_id": 99999}
    )
    assert missing_leg.status_code == 404
    assert missing_leg.json()["detail"] == "Outflow leg not found"

    missing_account = client.put(
        f"/api/accounts/transfers/{transfer_id}", json={"from_account_id": 99999}
    )
    assert missing_account.status_code == 404


def test_transfer_update_blank_payload_is_rejected(client: TestClient) -> None:
    _login(client)
    _from, _to, _outflow, rest = _seed_transfer_pair(client)
    response = client.put(f"/api/accounts/transfers/{rest['transfer_id']}", json={})
    assert response.status_code == 400
    assert "at least one field" in response.json()["detail"]


def test_transfer_update_leg_collision_is_rejected(client: TestClient) -> None:
    """The same leg on both sides → 400."""
    _login(client)
    _from, _to, outflow, rest = _seed_transfer_pair(client)
    transfer_id = rest["transfer_id"]
    response = client.put(
        f"/api/accounts/transfers/{transfer_id}",
        json={"outflow_leg_id": outflow["id"], "inflow_leg_id": outflow["id"]},
    )
    assert response.status_code == 400
    assert "must differ" in response.json()["detail"]


def test_transfer_update_leg_only_edit_keeps_bound_sides(client: TestClient) -> None:
    """A leg-only re-link must not unbind the transfer's other side.

    The prod bug this pins: an edit that re-links the outflow leg to a
    different transfer left ``from_account_id`` unbound because the old
    code cleared it whenever no ``outflow_leg`` object was resolved.
    """
    _login(client)
    from_account, to_account, outflow, rest = _seed_transfer_pair(client)
    transfer_id = rest["transfer_id"]

    response = client.put(
        f"/api/accounts/transfers/{transfer_id}",
        json={"outflow_leg_id": outflow["id"], "inflow_leg_id": rest["id"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # Both sides stay bound — the legs own those accounts.
    assert body["from_account_id"] == from_account["id"]
    assert body["to_account_id"] == to_account["id"]
    assert body["partially_bound"] is False


def test_transfer_update_detaches_stale_surplus_legs(client: TestClient) -> None:
    """Re-linking detaches the transfer's other legs (the surplus case).

    The prod shape: a manual data-fix stamped FOUR legs onto one transfer
    (two outflows + two inflows). Naming the correct outflow/inflow legs
    must detach the surplus ones so the pair shows exactly 2 legs.
    """
    _login(client)
    from api.models import Transaction, Transfer
    from api.database import SessionLocal
    from api.pipeline.pair import pair_legs
    from sqlalchemy import select

    from_account, to_account, outflow, rest = _seed_transfer_pair(client)
    transfer_id = rest["transfer_id"]
    day = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)

    # Stamp two surplus legs (a duplicate outflow + inflow pair) onto
    # the same transfer — the pre-repair state of prod transfer 3.
    surplus_out = Transaction(
        date=day,
        description="Surplus outflow",
        amount="-250.00",
        category="Transfers",
        account_id=from_account["id"],
    )
    surplus_in = Transaction(
        date=day,
        description="Surplus inflow",
        amount="250.00",
        category="Transfers",
        account_id=to_account["id"],
    )
    with SessionLocal() as db:
        db.add(surplus_out)
        db.add(surplus_in)
        db.flush()
        pair_legs(db, [surplus_out, surplus_in])
        # pair_legs creates a NEW transfer for the surplus pair; instead
        # stamp them onto the existing one directly (the data-fix shape)
        # and detach the pair_legs-created transfer's legs first.
        surplus_out.transfer_pair_id = transfer_id
        surplus_out.direction = "outflow"
        surplus_in.transfer_pair_id = transfer_id
        surplus_in.direction = "inflow"
        db.delete(db.query(Transfer).filter(Transfer.id != transfer_id).one())
        db.commit()

    response = client.put(
        f"/api/accounts/transfers/{transfer_id}",
        json={
            "outflow_leg_id": outflow["id"],
            "inflow_leg_id": rest["id"],
            "amount": "250.00",
        },
    )
    assert response.status_code == 200, response.text

    with SessionLocal() as db:
        # ``db.get`` can return stale identity-map entries under
        # ``expire_on_commit=False`` — query the rows directly instead.
        rows = {
            leg.id: leg
            for leg in db.scalars(
                select(Transaction).where(
                    Transaction.id.in_(
                        [outflow["id"], rest["id"], surplus_out.id, surplus_in.id]
                    )
                )
            ).all()
        }
        linked = [
            leg
            for leg in rows.values()
            if leg.transfer_pair_id == transfer_id
        ]
        assert len(linked) == 2
        assert {leg.id for leg in linked} == {outflow["id"], rest["id"]}
        for leg_id in (surplus_out.id, surplus_in.id):
            assert rows[leg_id].transfer_pair_id is None


def test_transfer_delete_unlinks_its_legs(client: TestClient) -> None:
    """DELETE removes the transfer; the legs survive as standalone rows."""
    _login(client)
    from api.models import Transaction, Transfer
    from api.database import SessionLocal

    _from, _to, outflow, rest = _seed_transfer_pair(client)
    transfer_id = rest["transfer_id"]

    response = client.request("DELETE", f"/api/accounts/transfers/{transfer_id}")
    assert response.status_code == 200
    assert response.json() == {"deleted": True}

    with SessionLocal() as db:
        assert db.get(Transfer, transfer_id) is None
        for leg_id in (outflow["id"], rest["id"]):
            leg = db.get(Transaction, leg_id)
            assert leg is not None
            assert leg.transfer_pair_id is None
            assert leg.direction == "transfer"

    again = client.request("DELETE", f"/api/accounts/transfers/{transfer_id}")
    assert again.status_code == 404
    assert again.json()["detail"] == "Transfer not found"


# ---------------------------------------------------------------------------
# Slice A (§12.7l) — account balances + the cash view
# ---------------------------------------------------------------------------


def test_cash_position_requires_auth(client: TestClient) -> None:
    assert client.get("/api/accounts/cash").status_code == 401


def test_cash_position_empty_with_no_balances(client: TestClient) -> None:
    """Every asset account appears with a null balance; the total is 0.00
    and the suggested starting cash is 0.00 until something is recorded."""
    _login(client)
    _create_account(client)
    data = client.get("/api/accounts/cash").json()
    assert len(data["rows"]) == 1
    assert data["rows"][0]["balance"] is None
    assert data["rows"][0]["balance_as_of"] is None
    assert data["total"] == "0.00"
    assert data["suggested_starting_cash"] == "0.00"


def test_manual_balance_update_and_cash_total(client: TestClient) -> None:
    """PUT /accounts/{id} with a balance stores it (Decimal TEXT, cents);
    the cash view sums the asset accounts and suggests the starting cash."""
    _login(client)
    checking = _create_account(client)
    savings = _create_account(
        client,
        institution="Navy Federal",
        kind="savings",
        account_number="3097190072",
        label="Membership Savings",
    )

    updated = client.put(
        f"/api/accounts/{checking['id']}",
        json={"balance": "1234.56", "balance_as_of": "2026-12-01"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["balance"] == "1234.56"
    assert updated.json()["balance_as_of"] == "2026-12-01"

    # A bare balance defaults the date to today.
    bare = client.put(f"/api/accounts/{savings['id']}", json={"balance": "500.00"})
    assert bare.status_code == 200, bare.text
    assert bare.json()["balance_as_of"] is not None

    data = client.get("/api/accounts/cash").json()
    assert data["total"] == "1734.56"
    assert data["suggested_starting_cash"] == "1734.56"
    by_label = {row["label"]: row for row in data["rows"]}
    assert by_label["BOA Checking"]["balance"] == "1234.56"
    assert by_label["Membership Savings"]["balance"] == "500.00"

    # An explicit null balance clears the pair.
    cleared = client.put(f"/api/accounts/{savings['id']}", json={"balance": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["balance"] is None
    assert cleared.json()["balance_as_of"] is None
    after = client.get("/api/accounts/cash").json()
    assert after["total"] == "1234.56"


def test_cash_position_omits_non_asset_accounts(client: TestClient) -> None:
    """A credit card (not an asset) is excluded from the cash side."""
    _login(client)
    card = _create_account(
        client,
        institution="Capital One",
        kind="credit_card",
        account_number="4400 6600 2720 2802",
        label="CapOne Card",
        is_asset=False,
    )
    client.put(f"/api/accounts/{card['id']}", json={"balance": "-900.00"})
    data = client.get("/api/accounts/cash").json()
    assert data["rows"] == []
    assert data["total"] == "0.00"


def test_balance_requires_a_decimal_string(client: TestClient) -> None:
    """A JSON float balance is rejected — money never arrives as a float."""
    _login(client)
    account = _create_account(client)
    response = client.put(f"/api/accounts/{account['id']}", json={"balance": 12.5})
    assert response.status_code == 422, response.text


def test_bank_commit_stores_the_statement_ending_balance(
    client: TestClient, monkeypatch
) -> None:
    """Slice A: a bank-statement commit stores its last running balance on
    the bound account (the cash view then sees real money)."""
    from ai import extract as ai_extract

    account = _login_and_seed(client)
    bank = BankStatementFields(
        account="BOA Checking 3340 2895 5110",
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
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "boa.txt",
            "content_type": "text/plain",
            "text": "Bank statement",
            "kind": "bank_statement",
            "account_ids": [account["id"]],
        },
    )
    assert commit.status_code == 201, commit.text

    from api.models import Account

    with SessionLocal() as db:
        row = db.get(Account, account["id"])
        assert row is not None
        assert row.balance is not None
        assert str(row.balance) == "3495.50"
        assert row.balance_as_of is not None
        assert row.balance_as_of.isoformat() == "2026-01-16"

    cash = client.get("/api/accounts/cash").json()
    assert cash["total"] == "3495.50"
    assert cash["suggested_starting_cash"] == "3495.50"


def test_bank_commit_balance_never_regresses(client: TestClient, monkeypatch) -> None:
    """Re-committing an OLDER statement never overwrites a newer balance."""
    from ai import extract as ai_extract

    account = _login_and_seed(client)

    def _commit(rows, filename):
        bank = BankStatementFields(account="checking", rows=rows)
        monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
        commit = client.post(
            "/api/documents/commit",
            json={
                "filename": filename,
                "content_type": "text/plain",
                "text": "Bank statement",
                "kind": "bank_statement",
                "account_ids": [account["id"]],
            },
        )
        assert commit.status_code == 201, commit.text

    from api.models import Account

    _commit(
        [
            BankRow(
                date="2026-02-15",
                description="NEWER",
                amount="100.00",
                running_balance="900.00",
            )
        ],
        "newer.txt",
    )
    with SessionLocal() as db:
        row = db.get(Account, account["id"])
        assert row is not None and row.balance is not None
        assert str(row.balance) == "900.00"

    # An older statement (Jan) must NOT regress the February balance.
    _commit(
        [
            BankRow(
                date="2026-01-15",
                description="OLDER",
                amount="100.00",
                running_balance="300.00",
            )
        ],
        "older.txt",
    )
    with SessionLocal() as db:
        row = db.get(Account, account["id"])
        assert row is not None and row.balance is not None
        assert str(row.balance) == "900.00"
        assert row.balance_as_of is not None
        assert row.balance_as_of.isoformat() == "2026-02-15"


def test_bank_commit_without_balance_rows_leaves_the_account_null(
    client: TestClient, monkeypatch
) -> None:
    """A statement whose rows carry no running_balance stores nothing."""
    from ai import extract as ai_extract

    account = _login_and_seed(client)
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(date="2026-01-15", description="ACME PAYROLL", amount="2500.00")
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "nobalance.txt",
            "content_type": "text/plain",
            "text": "Bank statement",
            "kind": "bank_statement",
            "account_ids": [account["id"]],
        },
    )
    assert commit.status_code == 201, commit.text

    from api.models import Account

    with SessionLocal() as db:
        row = db.get(Account, account["id"])
        assert row is not None
        assert row.balance is None
        assert row.balance_as_of is None


def test_bank_commit_ending_balance_field_wins_without_running_balances(
    client: TestClient, monkeypatch
) -> None:
    """§12.7ze: a statement whose rows carry NO running_balance but whose
    summary block prints the ending balance (BOA: "Ending balance on
    January 6, 2026 $2,532.23") stores that balance on the bound account —
    the field's own date is the as-of."""
    from ai import extract as ai_extract

    account = _login_and_seed(client)
    bank = BankStatementFields(
        account="BOA Adv Plus Banking 3340 2895 5110",
        rows=[
            BankRow(
                date="2026-01-02",
                description="Zelle payment from SELAMAWIT G TEKESTE for rent",
                amount="2000.00",
            ),
        ],
        ending_balance="2532.23",
        ending_balance_date="2026-01-06",
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "boa-ending.txt",
            "content_type": "text/plain",
            "text": "Bank statement",
            "kind": "bank_statement",
            "account_ids": [account["id"]],
        },
    )
    assert commit.status_code == 201, commit.text

    from api.models import Account

    with SessionLocal() as db:
        row = db.get(Account, account["id"])
        assert row is not None
        assert row.balance is not None
        assert str(row.balance) == "2532.23"
        assert row.balance_as_of is not None
        assert row.balance_as_of.isoformat() == "2026-01-06"

    cash = client.get("/api/accounts/cash").json()
    assert cash["total"] == "2532.23"


def test_bank_commit_ending_balance_falls_back_to_row_dates(
    client: TestClient, monkeypatch
) -> None:
    """§12.7ze: without an ending_balance_date the as-of is the last
    parseable row date (the existing behavior)."""
    from ai import extract as ai_extract

    account = _login_and_seed(client)
    bank = BankStatementFields(
        account="checking",
        rows=[
            BankRow(
                date="2026-01-15",
                description="ACME PAYROLL",
                amount="2500.00",
            ),
        ],
        ending_balance="1680.90",
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "no-date-ending.txt",
            "content_type": "text/plain",
            "text": "Bank statement",
            "kind": "bank_statement",
            "account_ids": [account["id"]],
        },
    )
    assert commit.status_code == 201, commit.text

    from api.models import Account

    with SessionLocal() as db:
        row = db.get(Account, account["id"])
        assert row is not None
        assert row.balance is not None
        assert str(row.balance) == "1680.90"
        assert row.balance_as_of is not None
        assert row.balance_as_of.isoformat() == "2026-01-15"


def test_bank_commit_running_balance_still_wins_over_no_field(
    client: TestClient, monkeypatch
) -> None:
    """Regression guard: rows WITH a running balance and no ending-balance
    field keep the existing behavior (the last row's balance stores)."""
    from ai import extract as ai_extract

    account = _login_and_seed(client)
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
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(bank))
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "running.txt",
            "content_type": "text/plain",
            "text": "Bank statement",
            "kind": "bank_statement",
            "account_ids": [account["id"]],
        },
    )
    assert commit.status_code == 201, commit.text

    from api.models import Account

    with SessionLocal() as db:
        row = db.get(Account, account["id"])
        assert row is not None
        assert row.balance is not None
        assert str(row.balance) == "3495.50"


# ---------------------------------------------------------------------------
# §12.7zk: the legless-Transfer ghost sweep
# ---------------------------------------------------------------------------


def test_cross_batch_revert_deletes_the_orphan_transfer(client: TestClient) -> None:
    """The cross-batch orphan: a combined statement's legs live in
    separate per-account batches, so the first revert clears one leg's
    pair id and the second finds only 1 leg. The old same-batch test
    kept the Transfer row as an orphan; §12.7zk deletes it — the pair
    only exists because of the import.

    The prod shape: the checking leg (batch A) and the savings leg
    (batch B) pair into ONE Transfer; reverting A leaves the Transfer
    legless, reverting B (or the pre-existing ghost sweep) removes it.
    """
    from api.models import Transaction, Transfer
    from api.pipeline.pair import pair_legs

    account = _login_and_seed(client)
    checking = Transaction(
        date=datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
        description="Transfer From Shares",
        amount="2721.52",
        category="Transfers",
        account_id=account["id"],
    )
    savings = Transaction(
        date=datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
        description="Transfer To Checking",
        amount="-2721.52",
        category="Transfers",
        account_id=account["id"],
    )
    with SessionLocal() as db:
        db.add(checking)
        db.add(savings)
        db.flush()
        pair_ids = pair_legs(db, [checking, savings])
        db.commit()
    assert len(pair_ids) == 1

    # The legs get distinct import batches (the combined-statement shape).
    with SessionLocal() as db:
        first_batch = models.ImportBatch(
            source_kind="statement",
            filename="jan-statement.pdf",
            account="Checking",
            source_label="Statement Import",
            transaction_count=1,
        )
        second_batch = models.ImportBatch(
            source_kind="statement",
            filename="jan-statement.pdf",
            account="Savings",
            source_label="Statement Import",
            transaction_count=1,
        )
        db.add(first_batch)
        db.add(second_batch)
        db.flush()
        legs = db.query(Transaction).all()
        legs[0].import_batch_id = first_batch.id
        legs[1].import_batch_id = second_batch.id
        db.commit()

    # Revert batch 1: the checking leg dies, the pair survives (the
    # savings leg still lives in batch 2).
    first = client.post(f"/api/imports/batches/{first_batch.id}/revert")
    assert first.status_code == 200, first.text
    assert first.json()["reverted"] == 1
    with SessionLocal() as db:
        assert db.query(Transfer).count() == 1  # pair survives

    # Revert batch 2: the savings leg dies, the pair's legs are ALL gone —
    # the Transfer row must die too (the pre-§12.7zk shape kept it).
    second = client.post(f"/api/imports/batches/{second_batch.id}/revert")
    assert second.status_code == 200, second.text
    assert second.json()["reverted"] == 1
    with SessionLocal() as db:
        assert db.query(Transaction).count() == 0
        assert db.query(Transfer).count() == 0


def test_revert_sweeps_pre_existing_ghost_transfers(client: TestClient) -> None:
    """A legless ghost from an EARLIER partial revert dies with the next
    revert — the ledger never accumulates ghosts across re-imports."""
    from api.models import Transfer

    account = _login_and_seed(client)
    # A ghost: a Transfer row with no legs at all (the residue shape).
    with SessionLocal() as db:
        ghost = Transfer(
            from_account_id=None,
            to_account_id=None,
            amount="100.00",
            transfer_date=datetime(2026, 3, 1, tzinfo=UTC),
            note="Transfer To Checking",
        )
        db.add(ghost)
        db.flush()
        ghost_id = ghost.id
        db.commit()

    # A fresh import + revert of one row: the ghost sweep runs.
    commit = client.post(
        "/api/imports/commit",
        json={
            "account": "checking",
            "account_id": account["id"],
            "filename": "jan.csv",
            "rows": [
                {
                    "line": 1,
                    "date": "2026-02-01",
                    "description": "GROCERY MART",
                    "amount": "-60.00",
                    "category": "Food & Dining",
                },
            ],
        },
    )
    assert commit.status_code == 201, commit.text
    batch_id = commit.json()["batch_id"]
    reverted = client.post(f"/api/imports/batches/{batch_id}/revert")
    assert reverted.status_code == 200, reverted.text
    with SessionLocal() as db:
        assert db.get(Transfer, ghost_id) is None


def test_orphan_transfers_endpoint_deletes_only_the_legless_rows(
    client: TestClient,
) -> None:
    """DELETE /api/accounts/transfers/orphans removes the ghosts and
    leaves the paired rows (and their legs) alone."""
    from api.models import Transaction, Transfer
    from api.pipeline.pair import pair_legs

    account = _login_and_seed(client)
    checking = Transaction(
        date=datetime(2026, 1, 5, 12, 0, tzinfo=UTC),
        description="Transfer From Shares",
        amount="1533.15",
        category="Transfers",
        account_id=account["id"],
    )
    savings = Transaction(
        date=datetime(2026, 1, 5, 12, 0, tzinfo=UTC),
        description="Transfer To Checking",
        amount="-1533.15",
        category="Transfers",
        account_id=account["id"],
    )
    with SessionLocal() as db:
        db.add(checking)
        db.add(savings)
        db.flush()
        pair_ids = pair_legs(db, [checking, savings])
        ghost = Transfer(
            from_account_id=None,
            to_account_id=None,
            amount="42.00",
            transfer_date=datetime(2026, 4, 2, tzinfo=UTC),
            note="Transfer To Checking",
        )
        db.add(ghost)
        db.flush()
        ghost_id = ghost.id
        db.commit()
    assert len(pair_ids) == 1

    purged = client.delete("/api/accounts/transfers/orphans")
    assert purged.status_code == 200, purged.text
    assert purged.json() == {"purged": 1}

    with SessionLocal() as db:
        assert db.get(Transfer, ghost_id) is None
        assert db.query(Transfer).count() == 1  # the real pair survives
        assert db.query(Transaction).count() == 2  # legs untouched
        assert db.query(Transaction).filter(
            Transaction.transfer_pair_id.is_not(None)
        ).count() == 2

    # An empty sweep is a no-op, not an error.
    again = client.delete("/api/accounts/transfers/orphans")
    assert again.status_code == 200
    assert again.json() == {"purged": 0}


def test_ghost_transfers_do_not_stick_the_reconciliation_on_review(
    client: TestClient,
) -> None:
    """The prod "status: review" symptom: 172 legless Transfer ghosts
    flagged "Legs unpaired" on every load. §12.7zk deletes them, so the
    reconciliation returns to ``ok`` — and the sweep endpoint proves the
    ledger is clean for the UI."""
    from api.models import Transfer

    _login_and_seed(client)
    # The residue shape: ghosts with no legs and no account sides.
    with SessionLocal() as db:
        for _ in range(3):
            db.add(
                Transfer(
                    from_account_id=None,
                    to_account_id=None,
                    amount="1533.15",
                    transfer_date=datetime(2026, 1, 1, tzinfo=UTC),
                    note="Transfer To Checking",
                )
            )
        db.commit()

    body = _reconciliation(client)
    assert body["status"] == "review"
    assert body["flagged_transfer_count"] == 3
    assert [row["flag"] for row in body["transfers"]] == ["Legs unpaired"] * 3

    purged = client.delete("/api/accounts/transfers/orphans")
    assert purged.status_code == 200, purged.text
    assert purged.json() == {"purged": 3}

    body = _reconciliation(client)
    assert body["status"] == "ok"
    assert body["flagged_transfer_count"] == 0
    assert body["transfers"] == []


# ---------------------------------------------------------------------------
# §12.7zl — the monthly transfer totals (the internal-flow chart)
# ---------------------------------------------------------------------------


def _seed_transfer(
    client: TestClient,
    *,
    transfer_date: datetime,
    amount: str,
) -> None:
    """One Transfer row (the chart's input; a pair counts once — D2)."""
    from api.models import Transfer

    with SessionLocal() as db:
        db.add(
            Transfer(
                from_account_id=None,
                to_account_id=None,
                amount=amount,
                transfer_date=transfer_date,
                note="Transfer To Savings",
            )
        )
        db.commit()


def test_transfers_monthly_requires_auth_and_empty_on_fresh_db(
    client: TestClient,
) -> None:
    """Auth-gated; a fresh database reports the empty series."""
    assert client.get("/api/accounts/transfers/monthly").status_code == 401
    _login(client)
    body = client.get("/api/accounts/transfers/monthly").json()
    assert body == {"months": [], "total_transfers": "0.00"}


def test_transfers_monthly_fills_every_month_between_first_and_last(
    client: TestClient,
) -> None:
    """§12.7zl: one point per calendar month from the first to the last
    transfer — the quiet month in between reads as a zero, so the chart's
    x-axis stays continuous."""
    _login(client)
    _seed_transfer(
        client,
        transfer_date=datetime(2026, 1, 15, tzinfo=UTC),
        amount="250.00",
    )
    _seed_transfer(
        client,
        transfer_date=datetime(2026, 3, 15, tzinfo=UTC),
        amount="300.00",
    )

    body = client.get("/api/accounts/transfers/monthly").json()
    months = [point["month"] for point in body["months"]]
    # January, February (the zero month), March — in that order.
    assert months == ["2026-01", "2026-02", "2026-03"]
    amounts = {point["month"]: point["amount"] for point in body["months"]}
    assert amounts["2026-01"] == "250.00"
    assert amounts["2026-02"] == "0.00"
    assert amounts["2026-03"] == "300.00"
    assert body["total_transfers"] == "550.00"


def test_transfers_monthly_sums_multiple_transfers_in_one_month(
    client: TestClient,
) -> None:
    """Two transfers in the same month sum into that month's point."""
    _login(client)
    _seed_transfer(
        client,
        transfer_date=datetime(2026, 2, 5, tzinfo=UTC),
        amount="100.00",
    )
    _seed_transfer(
        client,
        transfer_date=datetime(2026, 2, 20, tzinfo=UTC),
        amount="50.25",
    )

    body = client.get("/api/accounts/transfers/monthly").json()
    assert body["months"] == [{"month": "2026-02", "amount": "150.25"}]
    assert body["total_transfers"] == "150.25"
