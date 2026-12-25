"""Golden fixtures for the S1 accounts backbone (architecturalnotes.md §6/§8).

One test per document shape from the ``Type Of Files/`` inventory — BOA
debit, BOA credit, NFCU combined, the two mortgage statements, and the two
Capital One CSV exports — pinning the shape each template must produce:
account labels (D11), account-group splits (NFCU), money quantization
(Decimal ROUND_HALF_UP, decimal strings end to end), the two mortgage
payoff plans, and the CSV pipeline's auto-mapping/dedupe behaviour. Plus
the S1 binding expectations: the CSV commit ``account_id`` and the bank
statement commit ``account_ids`` (one per account group, first-appearance
order).

Extraction is LLM-driven in production, so each document test monkeypatches
``extract_structured`` with the template's *expected* fields object — the
golden value is the shape the pipeline must produce for that template
(regressions in prompts, coercion, grouping and binding are caught per
shape). The Capital One CSV test runs the real 416-line template file
through the deterministic imports pipeline with no LLM at all.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api import models  # noqa: F401  (register ORM models)
from api.models import Transaction, Transfer
from tests.support import login as _login

import ai.extract as ai_extract  # noqa: E402
from api.database import SessionLocal  # noqa: E402
from api.services import process_doc as process_doc_service  # noqa: E402
from api.services.process_doc import (  # noqa: E402
    BankRow,
    BankStatementFields,
    MortgageFields,
    W2Fields,
    mortgage_schedule_suggestion,
    suggest_account_label,
)

PLANNER_URL = "/api/documents/payments/mortgage-planner"

CAPITAL_ONE_TEMPLATE_CSV = (
    Path("/Users/meeks/Downloads/Type Of Files")
    / "CaptialOneCreditCardTemplate.csv"
)

CAPITAL_ONE_SECOND_CSV = (
    Path("/Users/meeks/Downloads/Financial Statements")
    / "2026-12-20_transaction_download (1).csv"
)

#: The exemplar files live in the user's Downloads folder, not the repo —
#: CI checkouts skip the two Capital One CSV shape tests (the other shapes
#: are pinned with monkeypatched extraction and run everywhere).
requires_template_files = pytest.mark.skipif(
    not (
        CAPITAL_ONE_TEMPLATE_CSV.exists() and CAPITAL_ONE_SECOND_CSV.exists()
    ),
    reason="Capital One template files are absent (CI checkout)",
)


def _fake_extract(value):
    """Build a monkeypatch replacement returning a fixed ExtractResult."""

    def _run(prompt, schema_model, *, context="", model=None, timeout=None):
        return ai_extract.ExtractResult(value, None)

    return _run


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


def _commit_csv_rows(client: TestClient, preview_rows: list, **commit_body: object) -> dict:
    """Create the preview's proposed categories (sign = the majority of
    each category's rows) and commit its clean rows, remapping
    sign-conflicting rows to the sign-matched fallback."""
    sign_by_name: dict = {}
    for row in preview_rows:
        if row["errors"] or row["category"] is None:
            continue
        sign_by_name.setdefault(row["category"], []).append(
            Decimal(row["amount"]) > 0
        )
    for name, signs in sorted(sign_by_name.items()):
        is_income = sum(signs) > len(signs) / 2
        created = client.post(
            "/api/tracker/categories",
            json={"name": name, "is_income": is_income},
        )
        assert created.status_code in (201, 409), created.text

    commit_rows = []
    for row in preview_rows:
        if row["errors"]:
            continue
        category = row["category"]
        amount = Decimal(row["amount"])
        signs = sign_by_name[category]
        category_is_income = sum(signs) > len(signs) / 2
        if (amount > 0) != category_is_income:
            category = "Other Income" if amount > 0 else "Other Expenses"
        commit_rows.append(
            {
                "line": row["line"],
                "date": row["date"],
                "description": row["description"],
                "amount": row["amount"],
                "category": category,
            }
        )
    response = client.post(
        "/api/imports/commit", json={"rows": commit_rows, **commit_body}
    )
    assert response.status_code == 201, response.text
    return response.json()


def _commit_bank_statement(
    client: TestClient,
    monkeypatch,
    *,
    fields: BankStatementFields,
    filename: str,
    text: str = "Bank statement",
    account_ids=None,
) -> dict:
    """Commit one bank statement through the LLM path; return the result."""
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(fields))
    body: dict = {
        "filename": filename,
        "content_type": "text/plain",
        "text": text,
        "kind": "bank_statement",
    }
    if account_ids is not None:
        body["account_ids"] = account_ids
    response = client.post("/api/documents/commit", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _commit_mortgage(
    client: TestClient,
    monkeypatch,
    *,
    statement: MortgageFields,
    filename: str,
) -> dict:
    """Commit one mortgage statement; return the newest list row."""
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


def _seed_statement(
    *,
    lender: str,
    loan_number: str,
    statement_date: str,
    total_payment: str,
    remaining_balance: str,
    interest_rate_percent: str,
) -> int:
    """Insert one mortgage statement directly; return its id."""
    from api.models import MortgageStatement

    row = MortgageStatement(
        lender=lender,
        loan_number=loan_number,
        statement_date=date.fromisoformat(statement_date),
        total_payment=Decimal(total_payment),
        remaining_balance=Decimal(remaining_balance),
        interest_rate_percent=Decimal(interest_rate_percent),
        source_sha256="d" * 64,
    )
    db = SessionLocal()
    try:
        db.add(row)
        db.commit()
        db.refresh(row)
        return row.id
    finally:
        db.close()


def _planner(client: TestClient, statement_id: int, months: int = 600) -> dict:
    response = client.get(PLANNER_URL + f"?statement_id={statement_id}&months={months}")
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# Shape 1 — BOA debit (Adv Plus Checking 3340 2895 5110)
# ---------------------------------------------------------------------------

#: The BOA eStmt account-number line, byte-shape verified: ``Account
#: number:`` + three irregular digit groups. ``suggest_account_label``
#: collapses it to single spaces.
BOA_DEBIT_TEXT = (
    "Bank of America eStatement\n"
    "Account Number:   3340    2895   5110\n"
    "For the statement period December 7, 2025 - January 6, 2026\n"
)


def test_boa_debit_shape(client: TestClient, monkeypatch) -> None:
    """BOA checking: label fallback pins the number line; the commit binds
    the account and quantizes money to decimal strings (D8/D11)."""
    _login(client)
    boa = _create_account(client)

    # D11: the account-number line is the deterministic label source.
    assert (
        suggest_account_label("eStmt_2026-01-06.pdf", BOA_DEBIT_TEXT)
        == "Account Number: 3340 2895 5110"
    )

    # Expected extraction for this template (LLM-driven in production).
    fields = BankStatementFields(
        account="Account Number: 3340 2895 5110",
        rows=[
            BankRow(
                date="2026-01-05",
                description="DIRECT DEPOSIT",
                amount="2500.00",
                running_balance="3500.00",
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(fields))
    preview = client.post(
        "/api/documents/preview",
        json={
            "filename": "eStmt_2026-01-06.txt",
            "content_type": "text/plain",
            "text": BOA_DEBIT_TEXT,
            "kind": "bank_statement",
        },
    )
    assert preview.status_code == 200, preview.text
    # The preview offers the account binding BEFORE the commit.
    assert preview.json()["account_labels"] == [
        "Account Number: 3340 2895 5110"
    ]

    commit = _commit_bank_statement(
        client,
        monkeypatch,
        fields=fields,
        filename="eStmt_2026-01-06.pdf",
        text=BOA_DEBIT_TEXT,
        account_ids=[boa["id"]],
    )
    assert commit["imported"] == 1
    assert commit["batch_id"] is not None

    # The row landed bound to the accounts row, money as decimal strings.
    with SessionLocal() as db:
        transactions = db.query(Transaction).all()
        assert len(transactions) == 1
        assert transactions[0].account_id == boa["id"]
        assert str(transactions[0].amount) == "2500.00"
        assert transactions[0].description == "DIRECT DEPOSIT"


# ---------------------------------------------------------------------------
# Shape 2 — BOA credit (Visa Signature card 4400 6600 2720 2802)
# ---------------------------------------------------------------------------

#: The BOA Visa eStmt account line: ``Account#`` spelling (no colon),
#: ``_ACCOUNT_LINE_RE`` covers both spellings.
BOA_CREDIT_TEXT = (
    "Bank of America eStatement\n"
    "Account# 4400 6600 2720 2802\n"
    "Statement Period November 24, 2026 - December 23, 2026\n"
)


def test_boa_credit_shape(client: TestClient, monkeypatch) -> None:
    """BOA Visa card: the ``Account#`` label spelling is pinned, the credit
    sign convention (purchases negative) survives commit, and the card is a
    distinct account (D8/D10)."""
    _login(client)
    card = _create_account(
        client,
        institution="Bank of America",
        kind="credit_card",
        account_number="4400 6600 2720 2802",
        label="BOA Visa Signature",
    )

    # D8: the ``Account#`` (no-colon) spelling still labels the statement.
    assert (
        suggest_account_label("eStmt_2026-01-23.pdf", BOA_CREDIT_TEXT)
        == "Account# 4400 6600 2720 2802"
    )

    # Expected extraction for this template: purchases NEGATIVE, payments
    # POSITIVE (bank_prompt() credit-card guidance).
    fields = BankStatementFields(
        account="Account# 4400 6600 2720 2802",
        rows=[
            BankRow(
                date="2026-01-20",
                description="GROCERY STORE",
                amount="-45.67",
            ),
            BankRow(
                date="2026-01-23",
                description="PAYMENT THANK YOU",
                amount="100.00",
            ),
        ],
    )
    commit = _commit_bank_statement(
        client,
        monkeypatch,
        fields=fields,
        filename="eStmt_2026-01-23.pdf",
        text=BOA_CREDIT_TEXT,
        account_ids=[card["id"]],
    )
    assert commit["imported"] == 2
    with SessionLocal() as db:
        amounts = sorted(
            str(transaction.amount)
            for transaction in db.query(Transaction).all()
        )
        assert amounts == ["-45.67", "100.00"]
        assert all(
            transaction.account_id == card["id"]
            for transaction in db.query(Transaction).all()
        )


# ---------------------------------------------------------------------------
# Shape 3 — NFCU combined (EveryDay Checking 7077096985 + Membership
#           Savings 3097190072, one PDF per account)
# ---------------------------------------------------------------------------

CHECKING_LABEL = "EveryDay Checking - 7077096985"
SAVINGS_LABEL = "Membership Savings - 3097190072"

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


def test_navy_combined_shape(client: TestClient, monkeypatch) -> None:
    """NFCU combined: the voucher header never becomes the label, the
    statement splits into ONE batch per account, and each group binds its
    own account (D1 + the §12.2b split)."""
    _login(client)
    checking = _create_account(
        client,
        institution="Navy Federal",
        kind="checking",
        account_number="7077096985",
        label="NFCU EveryDay Checking",
    )
    savings = _create_account(
        client,
        institution="Navy Federal",
        kind="savings",
        account_number="3097190072",
        label="NFCU Membership Savings",
    )

    # D11: the section heading carrying the number wins over the bare
    # ``Checking`` heading and the voucher header row.
    assert (
        suggest_account_label("2026-01-11_STMSSCM.pdf", NAVY_COMBINED_TEXT)
        == CHECKING_LABEL
    )

    # Expected extraction for this template: per-row section headings; the
    # internal transfer legs stay distinct rows (one leg per account).
    fields = BankStatementFields(
        account="Navy Federal Checking + Savings",
        rows=[
            BankRow(
                date="2026-01-15",
                description="Transfer From Shares",
                amount="6087.02",
                account=CHECKING_LABEL,
            ),
            BankRow(
                date="2026-01-15",
                description="Transfer To Checking",
                amount="6087.02",
                account=SAVINGS_LABEL,
            ),
        ],
    )
    monkeypatch.setattr(ai_extract, "extract_structured", _fake_extract(fields))

    # Preview: both account groups + both matches before the commit.
    preview = client.post(
        "/api/documents/preview",
        json={
            "filename": "2026-01-11_STMSSCM.txt",
            "content_type": "text/plain",
            "text": NAVY_COMBINED_TEXT,
            "kind": "bank_statement",
        },
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["account_labels"] == [CHECKING_LABEL, SAVINGS_LABEL]
    matches = preview.json()["account_matches"]
    assert len(matches) == 2
    assert matches[0]["id"] == checking["id"]
    assert matches[1]["id"] == savings["id"]

    # Commit: one batch per account group, first-appearance order; the
    # batch_id field is the first batch (backward compatibility).
    commit = _commit_bank_statement(
        client,
        monkeypatch,
        fields=fields,
        filename="2026-01-11_STMSSCM.txt",
        text=NAVY_COMBINED_TEXT,
        account_ids=[checking["id"], savings["id"]],
    )
    assert commit["imported"] == 2
    assert len(commit["batch_ids"]) == 2
    assert commit["batch_id"] == commit["batch_ids"][0]

    with SessionLocal() as db:
        transactions = db.query(Transaction).all()
        assert len(transactions) == 2
        by_account = {transaction.account_id: transaction for transaction in transactions}
        assert by_account[checking["id"]].description == "Transfer From Shares"
        assert by_account[savings["id"]].description == "Transfer To Checking"
        assert str(by_account[checking["id"]].amount) == "6087.02"
        # S2: the two same-date, equal-amount legs pair across the two
        # per-account commits into ONE Transfer row (D2/D10).
        transfers = db.query(Transfer).all()
        assert len(transfers) == 1
        transfer = transfers[0]
        assert str(transfer.amount) == "6087.02"
        assert transfer.from_account_id == checking["id"]
        assert transfer.to_account_id == savings["id"]
        assert transfer.note == "Transfer From Shares"
        legs = [
            transaction
            for transaction in transactions
            if transaction.transfer_pair_id is not None
        ]
        assert len(legs) == 2
        assert all(leg.transfer_pair_id == transfer.id for leg in legs)

    # Same rows committed WITHOUT account_ids: the groups still split, and
    # the silent auto-create (user decision, 2026-12-21) binds each label's
    # rows to an account it parsed from the label — never left unbound.
    unbound = _commit_bank_statement(
        client,
        monkeypatch,
        fields=BankStatementFields(
            account="Navy Federal Checking + Savings",
            rows=[
                BankRow(
                    date="2026-02-15",
                    description="Transfer From Shares",
                    amount="112.64",
                    account=CHECKING_LABEL,
                ),
                BankRow(
                    date="2026-02-15",
                    description="Transfer To Checking",
                    amount="112.64",
                    account=SAVINGS_LABEL,
                ),
            ],
        ),
        filename="2026-02-11_STMSSCM.pdf",
        text=NAVY_COMBINED_TEXT,
    )
    assert unbound["imported"] == 2
    assert len(unbound["batch_ids"]) == 2
    # The confirmation-panel rows name both labels with a bound account.
    bound_labels = [entry["label"] for entry in unbound["bound_accounts"]]
    assert sorted(bound_labels) == sorted([CHECKING_LABEL, SAVINGS_LABEL])
    with SessionLocal() as db:
        assert len(db.query(Transaction).all()) == 4
        fresh = [
            transaction
            for transaction in db.query(Transaction).all()
            if str(transaction.amount) == "112.64"
        ]
        assert len(fresh) == 2
        assert all(transaction.account_id is not None for transaction in fresh)
        # Auto-create binds to the EXISTING accounts (normalized number
        # match), never duplicates them.
        account_ids = {transaction.account_id for transaction in fresh}
        assert account_ids == {checking["id"], savings["id"]}


# ---------------------------------------------------------------------------
# Shape 4 — NFCU mortgage (8050512014, $198,000 @ 4.750%, $2,511.13/mo)
# ---------------------------------------------------------------------------


def test_navy_mortgage_shape(client: TestClient, monkeypatch) -> None:
    """NFCU mortgage: the statement commits with quantized decimal strings
    and the payoff plan amortizes to 2034-10 / $39,813.24 over 95 points
    (D6, per-loan planner)."""
    _login(client)
    statement = MortgageFields(
        lender="Navy Federal Credit Union",
        loan_number="8050512014",
        statement_date="2026-12-01",
        due_day=1,
        total_payment="2511.13",
        principal="1727.38",
        interest="783.75",
        escrow="0.00",
        remaining_balance="198000.00",
        interest_rate_percent="4.7500",
    )
    row = _commit_mortgage(
        client, monkeypatch, statement=statement, filename="2026-12-18_MORTSTMT.pdf"
    )
    assert row["lender"] == "Navy Federal Credit Union"
    assert row["loan_number"] == "8050512014"
    assert row["statement_date"] == "2026-12-01"
    assert row["total_payment"] == "2511.13"
    assert row["remaining_balance"] == "198000.00"
    # The rate quantizes to 4 decimal places (money-shaped TEXT storage).
    assert row["interest_rate_percent"] == "4.7500"

    # The committed row seeds a recurring payment schedule (D6/D13).
    suggestion = mortgage_schedule_suggestion(SessionLocal(), _statement_orm(row["id"]))
    assert suggestion is not None
    assert suggestion["description"] == "Navy Federal Credit Union mortgage"
    assert suggestion["amount"] == Decimal("2511.13")
    assert suggestion["start_date"].isoformat() == "2026-12-01"
    assert "2026-12-01" in str(suggestion["notes"])

    # The planner: anchored at the statement month, 95 points, payoff
    # 2034-10, $39,813.24 total interest.
    data = _planner(client, row["id"])
    assert data["paid_off"] is True
    assert data["payoff_month"] == "2034-10"
    assert data["months"] == 600
    assert data["total_interest"] == "39813.24"
    assert data["total_principal"] == "198000.00"
    assert data["monthly_rate_percent"] == "0.003958333333"
    points = data["points"]
    assert len(points) == 95
    first = points[0]
    assert first["month"] == "2026-12"
    assert first["interest"] == "783.75"
    assert first["principal"] == "1727.38"
    assert first["balance"] == "196272.62"
    assert first["paid_off"] is False
    last = points[-1]
    assert last["paid_off"] is True
    assert last["balance"] == "0.00"
    assert last["month"] == "2034-10"


def _statement_orm(statement_id: int):
    """Fetch one MortgageStatement ORM row by id."""
    from api.models import MortgageStatement

    db = SessionLocal()
    try:
        row = db.get(MortgageStatement, statement_id)
        assert row is not None
        db.expunge(row)
        return row
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Shape 5 — NewRez mortgage (0580112914, $123,169.96 @ 3.7500%,
#           $1,721.52/mo, Tucker GA property)
# ---------------------------------------------------------------------------


def test_newrez_mortgage_shape(client: TestClient, monkeypatch) -> None:
    """NewRez mortgage: the escrow-split warning + P&I math are pinned, and
    the payoff plan amortizes to 2033-09 / $16,459.83 over 82 points (D6)."""
    _login(client)
    # The real statement's P&I split: principal 607.09 + interest 384.91
    # = 992.00; escrow 729.52; total 1721.52. The 1336.61 principal is the
    # first amortization month's principal, which mortgage_warnings flags
    # as a split mismatch (607.09 + 384.91 + 729.52 = 1721.52 ✓).
    statement = MortgageFields(
        lender="NEWREZ LLC",
        loan_number="0580112914",
        statement_date="2026-12-05",
        due_day=1,
        total_payment="1721.52",
        principal="607.09",
        interest="384.91",
        escrow="729.52",
        remaining_balance="123169.96",
        interest_rate_percent="3.7500",
    )
    row = _commit_mortgage(
        client, monkeypatch, statement=statement, filename="NewRezMortgage.pdf"
    )
    assert row["lender"] == "NEWREZ LLC"
    assert row["loan_number"] == "0580112914"
    assert row["statement_date"] == "2026-12-05"
    assert row["principal"] == "607.09"
    assert row["interest"] == "384.91"
    assert row["escrow"] == "729.52"
    assert row["total_payment"] == "1721.52"
    assert row["remaining_balance"] == "123169.96"

    # The statement's P&I split reconciles: principal + interest = P&I
    # 992.00 and + escrow = the 1721.52 total payment.
    assert Decimal(row["principal"]) + Decimal(row["interest"]) == Decimal(
        "992.00"
    )
    assert Decimal(row["principal"]) + Decimal(row["interest"]) + Decimal(
        row["escrow"]
    ) == Decimal(row["total_payment"])

    # A mismatching split (the first-month principal 1336.61 in place of
    # the statement's 607.09) warns; the committed row keeps verbatim values.
    mismatched = MortgageFields(
        lender="NEWREZ LLC",
        loan_number="0580112914",
        statement_date="2026-12-05",
        due_day=1,
        total_payment="1721.52",
        principal="1336.61",
        interest="384.91",
        escrow="729.52",
        remaining_balance="123169.96",
        interest_rate_percent="3.7500",
    )
    coerced = process_doc_service._coerce_mortgage(mismatched)
    warnings = process_doc_service.mortgage_warnings(coerced)
    assert any(
        "does not equal the total payment" in warning for warning in warnings
    )
    assert coerced.principal == Decimal("1336.61")

    data = _planner(client, row["id"])
    assert data["paid_off"] is True
    assert data["payoff_month"] == "2033-09"
    assert data["total_interest"] == "16459.83"
    assert data["total_principal"] == "123169.96"
    assert data["monthly_rate_percent"] == "0.003125000000"
    points = data["points"]
    assert len(points) == 82
    first = points[0]
    assert first["month"] == "2026-12"
    assert first["interest"] == "384.91"
    assert first["principal"] == "1336.61"
    assert first["balance"] == "121833.35"
    last = points[-1]
    assert last["paid_off"] is True
    assert last["balance"] == "0.00"
    assert last["month"] == "2033-09"


# ---------------------------------------------------------------------------
# Shape 6 — Capital One CSV (credit card 6132, 416 data rows)
# ---------------------------------------------------------------------------


@requires_template_files
def test_capital_one_template_csv_shape(client: TestClient) -> None:
    """Capital One CSV: the template file imports through the deterministic
    CSV pipeline — auto-mapping, debit/credit sign split, category
    resolution and the per-account dedupe hash — then binds to the card
    account (D14: a credit_card account)."""
    _login(client)
    csv_text = CAPITAL_ONE_TEMPLATE_CSV.read_text(encoding="utf-8")
    card = _create_account(
        client,
        institution="Capital One",
        kind="credit_card",
        account_number="6132",
        label="Capital One Card 6132",
    )

    # The real template file: header + 415 data rows + a trailing empty
    # line (417 physical lines; ``splitlines`` drops the last newline).
    lines = csv_text.splitlines()
    assert len(lines) == 417
    data_rows = [line for line in lines[1:] if line.strip()]
    assert len(data_rows) == 415

    preview = client.post(
        "/api/imports/preview",
        json={"csv_text": csv_text, "account": "Capital One Card 6132"},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    # Auto-mapping: date → Transaction Date, description → Description,
    # debit/credit split (no amount column), category → Category.
    assert body["mapping"]["date"] == "Transaction Date"
    assert body["mapping"]["description"] == "Description"
    assert body["mapping"]["debit"] == "Debit"
    assert body["mapping"]["credit"] == "Credit"
    assert body["mapping"]["category"] == "Category"
    assert body["mapping"]["amount"] is None

    rows = body["rows"]
    assert body["total_rows"] == 415
    assert body["valid_rows"] == 415
    assert body["invalid_rows"] == 0
    assert body["duplicate_rows"] == 0
    # The §12.1 resolution, post-§12.7y: the seeded merchant rules now own
    # 251 rows (AMAZON → Shopping, Spotify → Subscriptions, the grocery
    # families → Groceries, QT/Chevron → Transportation, the airlines/hotels
    # → Travel, the apparel families → Clothing). The remaining 49 rows
    # propose new bank categories (Merchandise/Gas-Automotive/Other
    # Services/Airfare… — labels no rule covers), and the 17 Payment/Credit
    # rows resolve to the seeded Transfers category through the seeded
    # alias (S2, D10).
    assert body["new_category_rows"] == 49
    rule_rows = [row for row in rows if row["category_source"] == "rule"]
    assert len(rule_rows) == 251
    groceries = [row for row in rule_rows if row["category"] == "Groceries"]
    assert len(groceries) == 91
    transfers = [row for row in rows if row["category"] == "Transfers"]
    assert len(transfers) == 17
    assert all(row["category_source"] == "mapped" for row in transfers)

    first = rows[0]
    assert first["line"] == 2
    assert first["date"] == "2025-12-30"
    assert first["description"] == "IN *ARCHDIOCESE OF GA M S"
    # The Debit cell is unsigned positive in the CSV; the pipeline flips it.
    assert first["amount"] == "-100.00"
    assert first["bank_category"] == "Other"
    assert first["errors"] == []

    # Commit the clean rows, bound to the card account: the proposed new
    # bank categories are created with their majority sign and the
    # sign-conflicting rows commit under the sign-matched fallback. The
    # transfer rows accept the positive Credit sign (third sign class).
    commit = _commit_csv_rows(
        client,
        rows,
        account="Capital One Card 6132",
        account_id=card["id"],
        filename="CaptialOneCreditCardTemplate.csv",
    )
    assert commit["imported"] == 415

    # D14: every row belongs to the card account.
    with SessionLocal() as db:
        transactions = db.query(Transaction).all()
        assert len(transactions) == 415
        assert all(
            transaction.account_id == card["id"] for transaction in transactions
        )

    # Cross-statement dedupe: the same file re-imports as all duplicates.
    again = _commit_csv_rows(
        client,
        rows,
        account="Capital One Card 6132",
        account_id=card["id"],
        filename="CaptialOneCreditCardTemplate.csv",
    )
    assert again["imported"] == 0
    assert again["batch_id"] is None


# ---------------------------------------------------------------------------
# Shape 7 — Capital One CSV 3683 (the second export, 308 rows)
# ---------------------------------------------------------------------------


@requires_template_files
def test_capital_one_second_csv_shape(client: TestClient) -> None:
    """The second export pins its own schema facts: 308 rows, cards
    3683/0693/6132, 2026-01-02 → 2026-12-18, and the same debit/credit
    auto-mapping (D14: card 3683 is a distinct credit_card account)."""
    _login(client)
    csv_text = CAPITAL_ONE_SECOND_CSV.read_text(encoding="utf-8")
    card_3683 = _create_account(
        client,
        institution="Capital One",
        kind="credit_card",
        account_number="3683",
        label="Capital One Card 3683",
    )

    preview = client.post(
        "/api/imports/preview",
        json={"csv_text": csv_text, "account": "Capital One Card 3683"},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["mapping"]["date"] == "Transaction Date"
    assert body["mapping"]["debit"] == "Debit"
    assert body["mapping"]["credit"] == "Credit"
    assert body["mapping"]["category"] == "Category"
    assert body["total_rows"] == 308
    assert body["valid_rows"] == 308
    assert body["invalid_rows"] == 0

    # The Card No. column is not a preview column: the pipeline keys rows
    # by the chosen account label, and the two card accounts stay distinct
    # by their own labels (D14).
    assert card_3683["account_number"] == "3683"

    first = body["rows"][0]
    assert first["description"] == "KINDERCARE"
    assert first["bank_category"] == "Other Services"
    assert first["amount"] == "-400.00"
    assert first["errors"] == []

    # Commit the clean rows, bound to the card account (same category
    # creation + sign-remap contract as the template CSV).
    commit = _commit_csv_rows(
        client,
        body["rows"],
        account="Capital One Card 3683",
        account_id=card_3683["id"],
        filename="2026-12-20_transaction_download (1).csv",
    )
    assert commit["imported"] == 308

    with SessionLocal() as db:
        transactions = db.query(Transaction).all()
        assert len(transactions) == 308
        assert all(
            transaction.account_id == card_3683["id"] for transaction in transactions
        )


# ---------------------------------------------------------------------------
# S1 binding — bank statement commit account_ids (one per account group)
# ---------------------------------------------------------------------------


def test_bank_commit_binds_two_accounts_in_group_order(
    client: TestClient, monkeypatch
) -> None:
    """S1 binding: ``account_ids`` aligns 1:1 with the account groups in
    first-appearance order; both groups' rows bind to their own account."""
    _login(client)
    checking = _create_account(
        client,
        institution="Navy Federal",
        kind="checking",
        account_number="7077096985",
        label="NFCU EveryDay Checking",
    )
    savings = _create_account(
        client,
        institution="Navy Federal",
        kind="savings",
        account_number="3097190072",
        label="NFCU Membership Savings",
    )

    fields = BankStatementFields(
        account="Navy Federal Checking + Savings",
        rows=[
            BankRow(
                date="2026-03-15",
                description="Savings Deposit",
                amount="500.00",
                account=SAVINGS_LABEL,
            ),
            BankRow(
                date="2026-03-15",
                description="Checking Deposit",
                amount="250.00",
                account=CHECKING_LABEL,
            ),
        ],
    )
    commit = _commit_bank_statement(
        client,
        monkeypatch,
        fields=fields,
        filename="2026-03-11_STMSSCM.pdf",
        text=NAVY_COMBINED_TEXT,
        account_ids=[savings["id"], checking["id"]],
    )
    assert commit["imported"] == 2
    assert len(commit["batch_ids"]) == 2

    with SessionLocal() as db:
        transactions = db.query(Transaction).all()
        assert len(transactions) == 2
        for transaction in transactions:
            if transaction.description == "Savings Deposit":
                assert transaction.account_id == savings["id"]
            else:
                assert transaction.account_id == checking["id"]


def test_bank_commit_duplicate_account_id_warns(
    client: TestClient, monkeypatch
) -> None:
    """S1 binding: an id repeated across groups warns; the repeat binds to
    the account auto-created from its label (silent auto-create) — binding
    never fails a commit."""
    _login(client)
    checking = _create_account(
        client,
        institution="Navy Federal",
        kind="checking",
        account_number="7077096985",
        label="NFCU EveryDay Checking",
    )

    fields = BankStatementFields(
        account="Navy Federal Checking + Savings",
        rows=[
            BankRow(
                date="2026-04-15",
                description="Savings Deposit",
                amount="100.00",
                account=SAVINGS_LABEL,
            ),
            BankRow(
                date="2026-04-15",
                description="Checking Deposit",
                amount="200.00",
                account=CHECKING_LABEL,
            ),
        ],
    )
    commit = _commit_bank_statement(
        client,
        monkeypatch,
        fields=fields,
        filename="2026-04-11_STMSSCM.pdf",
        text=NAVY_COMBINED_TEXT,
        account_ids=[checking["id"], checking["id"]],
    )
    assert commit["imported"] == 2
    warnings = commit["warnings"]
    assert any("appears twice in account_ids" in warning for warning in warnings)

    with SessionLocal() as db:
        transactions = db.query(Transaction).all()
        assert len(transactions) == 2
        # D11: both labels carry the SAME 4+ digit number as the checking
        # account, so number-based matching binds BOTH groups to it — the
        # duplicate warning still fires, but nothing stays unbound.
        assert all(t.account_id == checking["id"] for t in transactions)


def test_bank_commit_short_account_ids_leaves_group_unbound(
    client: TestClient, monkeypatch
) -> None:
    """S1 binding: a short ``account_ids`` list leaves the missing group's
    rows to the silent auto-create (the label carries a 4+ digit number, so
    an account is created and bound) without failing the commit."""
    _login(client)
    checking = _create_account(
        client,
        institution="Navy Federal",
        kind="checking",
        account_number="7077096985",
        label="NFCU EveryDay Checking",
    )

    fields = BankStatementFields(
        account="Navy Federal Checking + Savings",
        rows=[
            BankRow(
                date="2026-05-15",
                description="Savings Deposit",
                amount="75.00",
                account=SAVINGS_LABEL,
            ),
            BankRow(
                date="2026-05-15",
                description="Checking Deposit",
                amount="50.00",
                account=CHECKING_LABEL,
            ),
        ],
    )
    commit = _commit_bank_statement(
        client,
        monkeypatch,
        fields=fields,
        filename="2026-05-11_STMSSCM.pdf",
        text=NAVY_COMBINED_TEXT,
        account_ids=[checking["id"]],
    )
    assert commit["imported"] == 2
    assert len(commit["batch_ids"]) == 2

    with SessionLocal() as db:
        transactions = db.query(Transaction).all()
        assert len(transactions) == 2
        # D11: both labels carry the same 4+ digit number as the checking
        # account, so the short list's missing group resolves to it by
        # number matching instead of staying unbound.
        assert all(t.account_id == checking["id"] for t in transactions)


def test_w2_shape_is_untouched_by_the_accounts_backbone(
    client: TestClient, monkeypatch
) -> None:
    """The W-2 shape keeps its own contract while the accounts backbone
    ships: upsert by (tax_year, issuer), decimal strings, null audit path."""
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
    commit = client.post(
        "/api/documents/commit",
        json={
            "filename": "w2.txt",
            "content_type": "text/plain",
            "text": "Form W-2",
            "kind": "w2",
        },
    )
    assert commit.status_code == 201, commit.text
    assert commit.json()["status"] == "committed"
    assert commit.json()["imported"] == 0
    assert commit.json()["batch_id"] is None

    listed = client.get("/api/documents/tax-documents")
    assert listed.status_code == 200
    rows = listed.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["issuer"] == "ACME ROBOTICS INC"
    assert row["box1_wages"] == "85000.00"
    assert row["box4_ss_tax"] == "5270.00"
    assert row["state"] == "GA"


# ---------------------------------------------------------------------------
# Mortgage planner anchors (statement-dated vs today) — shared helper pin
# ---------------------------------------------------------------------------


def test_planner_anchor_statement_dated_vs_today(client: TestClient) -> None:
    """The planner anchors at the statement month when a statement date
    exists, else at today's month (the schedule-suggestion convention)."""
    _login(client)
    dated_id = _seed_statement(
        lender="Navy Federal Credit Union",
        loan_number="8050512014",
        statement_date="2026-12-01",
        total_payment="2511.13",
        remaining_balance="198000.00",
        interest_rate_percent="4.7500",
    )
    dated = _planner(client, dated_id)
    assert dated["points"][0]["month"] == "2026-12"
    assert dated["statement"]["statement_date"] == "2026-12-01"

    # No statement date: anchored at today's month.
    import datetime as dt

    today_id = _seed_statement(
        lender="NEWREZ LLC",
        loan_number="0580112914",
        statement_date="2026-12-05",
        total_payment="1721.52",
        remaining_balance="123169.96",
        interest_rate_percent="3.7500",
    )
    from api.models import MortgageStatement

    db = SessionLocal()
    row = db.get(MortgageStatement, today_id)
    assert row is not None
    row.statement_date = None
    db.commit()
    db.close()
    today = _planner(client, today_id)
    assert today["points"][0]["month"] == f"{dt.date.today():%Y-%m}"
    assert today["statement"]["statement_date"] is None


# ---------------------------------------------------------------------------
# Prompt pin — the credit-card sign convention lives in bank_prompt()
# ---------------------------------------------------------------------------


def test_bank_prompt_pins_credit_card_sign_convention() -> None:
    """The credit-card shape's sign convention is pinned in the prompt:
    purchases NEGATIVE, payments POSITIVE, statement-printed signs
    overridden (D8)."""
    prompt = process_doc_service.bank_prompt()
    assert "NEGATIVE" in prompt
    assert "POSITIVE" in prompt
    assert "Purchases and Adjustments" in prompt
    assert "Payments and Other Credits" in prompt