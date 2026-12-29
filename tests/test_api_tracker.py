"""API integration tests for tracker recurring-pattern suggestions.

Covers ``GET /api/tracker/recurring/suggestions``: auth gating, monthly
frequency detection from the transaction history, the amount tolerance
rule, child-support exclusion, the window/min-occurrence filters, the
income/payment ``kind`` filter, the "already scheduled" flag and the
deterministic ordering/cap of suggestions. Runs against an in-memory SQLite
database; every money value travels exclusively as a decimal string.
"""

from __future__ import annotations

import os
from collections import Counter
from datetime import date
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

from api import models
from api.database import Base, engine, init_db
from api.main import app

SUGGESTIONS_URL = "/api/tracker/recurring/suggestions"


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
    assert response.json()["authenticated"] is True


def _anchor(months_back: int = 0, day: int = 15) -> date:
    """Fixed anchor date so detection never depends on wall-clock time.

    Day 15 keeps month arithmetic stable: a 6-months-back window start
    always lands on the 15th of that month, which is also mid-month, so no
    fixture row can fall outside the window.
    """
    today = date.today()
    index = today.year * 12 + (today.month - 1) - months_back
    year, month0 = divmod(index, 12)
    return date(year, month0 + 1, day)


def _ts(value: date) -> str:
    return f"{value.isoformat()}T12:00:00"


def _add_transaction(
    client: TestClient,
    *,
    when: date,
    description: str,
    amount: str,
    category: str,
    is_child_support: bool = False,
) -> None:
    response = client.post(
        "/api/tracker/transactions",
        json={
            "date": _ts(when),
            "description": description,
            "amount": amount,
            "category": category,
            "is_child_support": is_child_support,
        },
    )
    assert response.status_code == 201, response.text


def _add_recurring(
    client: TestClient,
    *,
    kind: str,
    description: str,
    category: str,
    amount: str,
    start_date: date,
) -> None:
    response = client.post(
        "/api/tracker/recurring",
        json={
            "kind": kind,
            "description": description,
            "category": category,
            "amount": amount,
            "start_date": start_date.isoformat(),
            "duration_months": 0,
            "cadence": "monthly",
        },
    )
    assert response.status_code == 201, response.text


def test_recurring_suggestions_require_auth(client: TestClient) -> None:
    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 401


def test_recurring_suggestions_empty_history_returns_empty(client: TestClient) -> None:
    _login(client)
    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data == {
        "suggestions": [],
        "window_months": 6,
        "min_occurrences": 3,
    }


def test_recurring_suggestions_detects_monthly_payment_pattern(
    client: TestClient,
) -> None:
    _login(client)
    # Seven consecutive monthly Netflix rows inside the default 6-month-back
    # window ending on the anchor (months_back 6..0).
    for months_back in range(6, -1, -1):
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="NETFLIX",
            amount="-15.99",
            category="Entertainment",
        )

    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["window_months"] == 6
    assert data["min_occurrences"] == 3
    suggestions = data["suggestions"]
    assert len(suggestions) == 1
    suggestion = suggestions[0]
    assert suggestion == {
        "kind": "payment",
        "description": "NETFLIX",
        "category": "Entertainment",
        "amount": "15.99",
        "start_date": _anchor(0).isoformat(),
        "cadence": "monthly",
        "occurrence_count": 7,
        "months_covered": 7,
        "existing": False,
    }


def test_recurring_suggestions_drops_inconsistent_amounts(client: TestClient) -> None:
    _login(client)
    for months_back in (3, 2, 1, 0):
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="UTILITY CO",
            amount="-80.00",
            category="Utilities",
        )
    # 40.00 deviates 40.00 from the 80.00 median; tolerance is max(8.00, 1.00).
    _add_transaction(
        client,
        when=_anchor(4),
        description="UTILITY CO",
        amount="-40.00",
        category="Utilities",
    )

    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    assert response.json()["suggestions"] == []


def test_recurring_suggestions_drops_gaps_and_ambiguous_months(
    client: TestClient,
) -> None:
    _login(client)
    # Gap: months 4,3,2 and 0 (month 1 missing) -> not consecutive.
    for months_back in (4, 3, 2, 0):
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="GYM",
            amount="-25.00",
            category="Healthcare",
        )
    # Ambiguous: two rows in the same month -> the group is dropped.
    for months_back in (3, 2, 1):
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="STREAMING",
            amount="-10.00",
            category="Entertainment",
        )
    _add_transaction(
        client,
        when=_anchor(2),
        description="STREAMING",
        amount="-10.00",
        category="Entertainment",
    )

    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    assert response.json()["suggestions"] == []


def test_recurring_suggestions_detects_income_and_honours_kind_filter(
    client: TestClient,
) -> None:
    _login(client)
    for months_back in (5, 4, 3, 2):
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="ACME PAYROLL",
            amount="2400.00",
            category="Salary",
        )
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="RENT",
            amount="-1800.00",
            category="Housing",
        )

    all_response = client.get(SUGGESTIONS_URL)
    assert all_response.status_code == 200, all_response.text
    all_suggestions = all_response.json()["suggestions"]
    kinds = {(row["kind"], row["description"]) for row in all_suggestions}
    assert kinds == {("income", "ACME PAYROLL"), ("payment", "RENT")}

    income_response = client.get(SUGGESTIONS_URL, params={"kind": "income"})
    assert income_response.status_code == 200, income_response.text
    income_data = income_response.json()
    assert len(income_data["suggestions"]) == 1
    assert income_data["suggestions"][0]["kind"] == "income"
    assert income_data["suggestions"][0]["description"] == "ACME PAYROLL"

    payment_response = client.get(SUGGESTIONS_URL, params={"kind": "payment"})
    assert payment_response.status_code == 200, payment_response.text
    payment_data = payment_response.json()
    assert len(payment_data["suggestions"]) == 1
    assert payment_data["suggestions"][0]["kind"] == "payment"
    assert payment_data["suggestions"][0]["description"] == "RENT"

    bogus_response = client.get(SUGGESTIONS_URL, params={"kind": "bogus"})
    assert bogus_response.status_code == 422


def test_recurring_suggestions_flags_existing_schedule(client: TestClient) -> None:
    _login(client)
    for months_back in (5, 4, 3, 2):
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="   Internet   Co  ",
            amount="-60.00",
            category="Utilities",
        )

    # The existing schedule uses different casing/spacing: normalization
    # makes it match the detected group.
    _add_recurring(
        client,
        kind="payment",
        description="INTERNET CO",
        category="Utilities",
        amount="60.00",
        start_date=_anchor(2),
    )

    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    suggestions = response.json()["suggestions"]
    assert len(suggestions) == 1
    assert suggestions[0]["existing"] is True
    # The canonical display description comes from the transactions: all
    # four rows strip to the same text, so the most-common/alphabetical
    # tie-break is stable and keeps the original casing.
    assert suggestions[0]["description"] == "Internet   Co"


def test_recurring_suggestions_skips_child_support_rows(client: TestClient) -> None:
    _login(client)
    for months_back in (5, 4, 3):
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="SCHOOL FEES",
            amount="-250.00",
            category="Child Support",
        )

    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    assert response.json()["suggestions"] == []


def test_recurring_suggestions_respects_window_and_min_occurrences(
    client: TestClient,
) -> None:
    _login(client)
    # Only three of the seven in-window months have rows (5,4,3): the
    # default min_occurrences=3 is satisfied and 5->4->3 is consecutive.
    for months_back in (5, 4, 3):
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="PHONE BILL",
            amount="-45.00",
            category="Utilities",
        )

    default_response = client.get(SUGGESTIONS_URL)
    assert default_response.status_code == 200, default_response.text
    default_suggestions = default_response.json()["suggestions"]
    assert len(default_suggestions) == 1
    assert default_suggestions[0]["occurrence_count"] == 3
    assert default_suggestions[0]["months_covered"] == 3
    assert default_suggestions[0]["start_date"] == _anchor(3).isoformat()

    # Raising min_occurrences above the group size drops it.
    five_response = client.get(SUGGESTIONS_URL, params={"min_occurrences": 5})
    assert five_response.status_code == 200, five_response.text
    assert five_response.json()["suggestions"] == []

    # Shrinking the window to one month also drops it (fewer than the
    # 3 distinct months the pattern spans stay inside the window).
    window_response = client.get(SUGGESTIONS_URL, params={"months": 1})
    assert window_response.status_code == 200, window_response.text
    assert window_response.json()["suggestions"] == []


def test_recurring_suggestions_orders_by_frequency_then_name(client: TestClient) -> None:
    _login(client)
    # 7 occurrences for WATER and 4 for ELECTRIC: WATER must come first.
    for months_back in range(6, -1, -1):
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="WATER",
            amount="-30.00",
            category="Utilities",
        )
    for months_back in (4, 3, 2):
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="ELECTRIC",
            amount="-75.00",
            category="Utilities",
        )
    # Frequency tie (3 contiguous months each, 5,4,3): the alphabetical
    # tie-break puts GROCERIES before SPICE MARKET.
    for months_back in (5, 4, 3):
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="GROCERIES",
            amount="-90.00",
            category="Food & Dining",
        )
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="SPICE MARKET",
            amount="-40.00",
            category="Food & Dining",
        )

    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    suggestions = response.json()["suggestions"]
    assert [row["description"] for row in suggestions] == [
        "WATER",
        "ELECTRIC",
        "GROCERIES",
        "SPICE MARKET",
    ]


def test_recurring_suggestions_caps_at_twenty(client: TestClient) -> None:
    _login(client)
    # 22 distinct monthly patterns, each with 3 contiguous occurrences
    # (months_back 5,4,3 sit inside the default window).
    for index in range(22):
        for months_back in (5, 4, 3):
            _add_transaction(
                client,
                when=_anchor(months_back),
                description=f"MERCHANT {index:02d}",
                amount="-10.00",
                category="Other Expenses",
            )

    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    suggestions = response.json()["suggestions"]
    assert len(suggestions) == 20
    # Deterministic: all counts tie at 3, so the alphabetical cap keeps the
    # first twenty merchant names.
    assert [row["description"] for row in suggestions[:2]] == [
        "MERCHANT 00",
        "MERCHANT 01",
    ]


def test_recurring_suggestions_normalizes_descriptions_into_one_group(
    client: TestClient,
) -> None:
    _login(client)
    # Casing/spacing variants normalize to one key ("netflix.com"); the
    # double space inside "netflix  .com" is preserved by normalization
    # (only internal runs collapse to a single space) so it forms its own
    # single-row group that never reaches min_occurrences.
    variants = [
        (_anchor(4), "  NETFLIX.COM "),
        (_anchor(3), "NETFLIX.COM"),
        (_anchor(2), "netflix.com"),
        (_anchor(1), "NETFLIX.COM"),
    ]
    for when, description in variants:
        _add_transaction(
            client,
            when=when,
            description=description,
            amount="-15.99",
            category="Entertainment",
        )

    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    suggestions = response.json()["suggestions"]
    assert len(suggestions) == 1
    assert suggestions[0]["occurrence_count"] == 4
    assert suggestions[0]["months_covered"] == 4
    # Every raw description normalizes to the same key, so the group
    # qualifies. Display picks the most common raw description ("NETFLIX.COM"
    # occurs twice); among equal counts the alphabetical tie-break applies.
    assert suggestions[0]["description"] == "NETFLIX.COM"


def test_recurring_suggestions_start_date_is_latest_occurrence(
    client: TestClient,
) -> None:
    _login(client)
    for months_back in (5, 4, 3):
        _add_transaction(
            client,
            when=_anchor(months_back),
            description="BUS PASS",
            amount="-50.00",
            category="Transportation",
        )

    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    suggestions = response.json()["suggestions"]
    assert len(suggestions) == 1
    assert suggestions[0]["start_date"] == _anchor(3).isoformat()


def test_recurring_suggestions_tolerates_minor_amount_spread(
    client: TestClient,
) -> None:
    _login(client)
    # 5-row fixture: median 100.00 -> tolerance max(10.00, 1.00) = 10.00;
    # 90.00 and 110.00 sit exactly on the boundary and must be kept.
    amounts = (
        (_anchor(6), "100.00"),
        (_anchor(5), "90.00"),
        (_anchor(4), "105.00"),
        (_anchor(3), "110.00"),
        (_anchor(2), "100.00"),
    )
    for when, amount in amounts:
        _add_transaction(
            client,
            when=when,
            description="FLEX BILL",
            amount=f"-{amount}",
            category="Utilities",
        )

    response = client.get(SUGGESTIONS_URL)
    assert response.status_code == 200, response.text
    suggestions = response.json()["suggestions"]
    assert len(suggestions) == 1
    assert suggestions[0]["amount"] == "100.00"
    assert suggestions[0]["occurrence_count"] == 5


# ---------------------------------------------------------------------------
# Category creation (§12.1 — the import mapping panel's "create" action)
# ---------------------------------------------------------------------------


def test_create_category_requires_auth(client: TestClient) -> None:
    response = client.post(
        "/api/tracker/categories",
        json={
            "name": "Merchandise",
            "description": "Retail purchases",
            "is_income": False,
        },
    )
    assert response.status_code == 401


def test_create_category_inserts_the_new_category(client: TestClient) -> None:
    _login(client)
    created = client.post(
        "/api/tracker/categories",
        json={
            "name": "  Merchandise   Purchases ",
            "description": "  Retail purchases  ",
            "is_income": False,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    # The name is trimmed with internal whitespace collapsed.
    assert body["name"] == "Merchandise Purchases"
    assert body["description"] == "Retail purchases"
    assert body["is_income"] is False
    assert body["id"] is not None

    listed = client.get("/api/tracker/categories").json()
    assert any(row["name"] == "Merchandise Purchases" for row in listed)


def test_create_category_blank_name_is_a_bad_request(client: TestClient) -> None:
    _login(client)
    response = client.post("/api/tracker/categories", json={"name": "   "})
    assert response.status_code == 400, response.text
    assert "empty" in response.json()["detail"].lower()

    response = client.post("/api/tracker/categories", json={"name": "\t\n "})
    assert response.status_code == 400, response.text


def test_create_category_normalized_duplicate_conflicts(client: TestClient) -> None:
    _login(client)
    # The duplicate check trims, collapses whitespace and lowercases both
    # sides, so this collides with the seeded "Food & Dining".
    response = client.post(
        "/api/tracker/categories",
        json={"name": "  food    &  DINING ", "is_income": False},
    )
    assert response.status_code == 409, response.text
    assert "already exists" in response.json()["detail"]

    # Nothing was written by the rejected attempt.
    listed = client.get("/api/tracker/categories").json()
    assert sum(1 for row in listed if row["name"] == "Food & Dining") == 1


def test_create_category_accepts_a_payment_and_an_income(client: TestClient) -> None:
    _login(client)
    # §12.7zj: Merchandise is a seeded category now — the create test uses
    # an unseeded name (the duplicate 409 is covered by its own test below).
    payment = client.post(
        "/api/tracker/categories",
        json={"name": "Hobby Supplies", "is_income": False},
    )
    assert payment.status_code == 201, payment.text
    assert payment.json()["is_income"] is False
    income = client.post(
        "/api/tracker/categories",
        json={"name": "Payment/Credit", "is_income": True},
    )
    assert income.status_code == 201, income.text
    assert income.json()["is_income"] is True

# ---------------------------------------------------------------------------
# Category delete with a replacement (§12.2 rules tab — usage counts + delete)
# ---------------------------------------------------------------------------


CATEGORIES_URL = "/api/tracker/categories"


def _add_rule(client: TestClient, *, pattern: str, category: str) -> None:
    response = client.post(
        "/api/imports/rules", json={"pattern": pattern, "category": category}
    )
    assert response.status_code == 201, response.text


def _category_row(client: TestClient, name: str) -> dict | None:
    listed = client.get(CATEGORIES_URL).json()
    for row in listed:
        if row["name"] == name:
            return row
    return None


def _category_id(client: TestClient, name: str) -> int:
    row = _category_row(client, name)
    assert row is not None, f"{name} is not listed"
    return int(row["id"])


def test_categories_list_seeds_uncategorized_with_zero_usage(
    client: TestClient,
) -> None:
    _login(client)
    row = _category_row(client, "Uncategorized")
    assert row is not None
    assert row["is_income"] is False
    assert row["usage_count"] == 0
    # Every seeded category carries the usage_count field.
    listed = client.get(CATEGORIES_URL).json()
    assert all("usage_count" in item for item in listed)


def test_usage_count_sums_transactions_rules_and_recurring(
    client: TestClient,
) -> None:
    _login(client)
    _add_transaction(
        client,
        when=_anchor(0),
        description="Groceries",
        amount="-40.00",
        category="Food & Dining",
    )
    _add_transaction(
        client,
        when=_anchor(1),
        description="Restaurant",
        amount="-65.50",
        category="Food & Dining",
    )
    _add_rule(client, pattern="trader joe's", category="Food & Dining")
    _add_recurring(
        client,
        kind="payment",
        description="Meal kit",
        category="Food & Dining",
        amount="120.00",
        start_date=_anchor(0),
    )
    row = _category_row(client, "Food & Dining")
    assert row is not None
    # The 4 user-created rows + the 61 seeded Food & Dining rules (§12.7x
    # + the §12.7y restaurant/grocery families + the §12.7zj promoted
    # restaurant families).
    assert row["usage_count"] == 65
    # Untouched seeded categories report zero.
    housing = _category_row(client, "Housing")
    assert housing is not None
    assert housing["usage_count"] == 3  # the §12.7zj seeded housing rules


def test_delete_category_unknown_id_is_not_found(client: TestClient) -> None:
    _login(client)
    response = client.request("DELETE", f"{CATEGORIES_URL}/99999")
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Category not found"


def test_delete_category_with_explicit_replacement_moves_rows(
    client: TestClient,
) -> None:
    _login(client)
    _add_transaction(
        client,
        when=_anchor(0),
        description="Card payment",
        amount="-200.00",
        category="Debt Payments",
    )
    _add_transaction(
        client,
        when=_anchor(1),
        description="Loan payment",
        amount="-350.25",
        category="Debt Payments",
    )
    _add_rule(client, pattern="discover", category="Debt Payments")
    _add_recurring(
        client,
        kind="payment",
        description="Auto loan",
        category="Debt Payments",
        amount="410.00",
        start_date=_anchor(0),
    )
    # Move the rows to an explicitly named, DIFFERENT category.
    category_id = _category_id(client, "Debt Payments")
    response = client.request(
        "DELETE",
        f"{CATEGORIES_URL}/{category_id}",
        json={"replacement": "Housing"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # 2 transactions + the user's "discover" rule + the seeded Debt Payments
    # rule ("visaaft" → the debit statement's WU payments, §12.7y) + the
    # recurring schedule all move with the category.
    assert body == {"deleted": True, "moved": 5, "replacement": "Housing"}

    # The category is gone and its rows carry the replacement name.
    transactions = client.get("/api/tracker/transactions").json()
    assert len(transactions) == 2
    assert all(row["category"] == "Housing" for row in transactions)
    rules = client.get("/api/imports/rules").json()
    # The seeded defaults (transfers + §12.7x/§12.7y families) survive the
    # category delete; the user's "discover" rule AND the seeded Debt
    # Payments rule ("visaaft", §12.7y) move to the replacement.
    categories = Counter(row["category"] for row in rules)
    # §12.7zj: the seeded Housing rules (chestnut place / home depot /
    # manor at thorn) now exist, so Housing carries 3 + the 2 moved rules.
    assert categories["Housing"] == 5  # 3 seeded + the moved "discover" + "visaaft"
    # §12.7zd: the seeded Transfers rules dropped from 6 to 4 — "withdrwl"
    # and "atm" now belong to the Withdrawals category instead. §12.7zi
    # adds the two BOA card-payment rules ("payment from chk" / "recurring
    # from chk" → Transfers) and §12.7zj adds "ach" + "cash app", so the
    # count is 8.
    assert categories["Transfers"] == 8
    assert categories["Withdrawals"] == 2  # the "withdrwl" + "atm" rules
    assert categories["Groceries"] == 15
    assert categories["Transportation"] == 9
    assert categories["Clothing"] == 11
    assert categories["Food & Dining"] == 61
    assert categories["Utilities"] == 10
    assert categories["Debt Payments"] == 0  # the "visaaft" rule moved too
    recurring = client.get("/api/tracker/recurring").json()
    assert [row["category"] for row in recurring] == ["Housing"]

    # Deleting the same id again 404s; the replacement category remains.
    again = client.request("DELETE", f"{CATEGORIES_URL}/{category_id}")
    assert again.status_code == 404
    row = _category_row(client, "Housing")
    assert row is not None
    # 2 transactions + the 3 seeded Housing rules + the moved "discover"
    # rule + the moved "visaaft" seeded rule + the recurring schedule.
    assert row["usage_count"] == 8


def test_delete_category_without_replacement_moves_to_uncategorized(
    client: TestClient,
) -> None:
    _login(client)
    _add_transaction(
        client,
        when=_anchor(0),
        description="Groceries",
        amount="-40.00",
        category="Food & Dining",
    )
    _add_recurring(
        client,
        kind="payment",
        description="Meal kit",
        category="Food & Dining",
        amount="120.00",
        start_date=_anchor(0),
    )
    category_id = _category_id(client, "Food & Dining")
    response = client.request("DELETE", f"{CATEGORIES_URL}/{category_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] is True
    # The 2 user-created rows + the 61 seeded Food & Dining rules (§12.7zj).
    assert body["moved"] == 63
    assert body["replacement"] == "Uncategorized"

    assert _category_row(client, "Food & Dining") is None
    uncategorized = _category_row(client, "Uncategorized")
    assert uncategorized is not None
    assert uncategorized["usage_count"] == 63
    transactions = client.get("/api/tracker/transactions").json()
    assert [row["category"] for row in transactions] == ["Uncategorized"]
    recurring = client.get("/api/tracker/recurring").json()
    assert [row["category"] for row in recurring] == ["Uncategorized"]


def test_delete_category_with_zero_rows(client: TestClient) -> None:
    _login(client)
    category_id = _category_id(client, "Taxes")
    response = client.request("DELETE", f"{CATEGORIES_URL}/{category_id}")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "deleted": True,
        "moved": 0,
        "replacement": "Uncategorized",
    }
    assert _category_row(client, "Taxes") is None


def test_delete_category_recreates_uncategorized_when_deleted_first(
    client: TestClient,
) -> None:
    _login(client)
    # Delete the seeded "Uncategorized" first — no replacement means moving
    # a category's rows to itself, which the service rejects.
    uncategorized_id = _category_id(client, "Uncategorized")
    first = client.request(
        "DELETE", f"{CATEGORIES_URL}/{uncategorized_id}", json={"replacement": "Housing"}
    )
    assert first.status_code == 200, first.text
    assert _category_row(client, "Uncategorized") is None

    _add_transaction(
        client,
        when=_anchor(0),
        description="Groceries",
        amount="-40.00",
        category="Food & Dining",
    )
    category_id = _category_id(client, "Food & Dining")
    response = client.request("DELETE", f"{CATEGORIES_URL}/{category_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    # The 1 transaction + the 61 seeded Food & Dining rules (§12.7zj).
    assert body["moved"] == 62
    assert body["replacement"] == "Uncategorized"

    recreated = _category_row(client, "Uncategorized")
    assert recreated is not None
    assert recreated["is_income"] is False
    assert recreated["usage_count"] == 62


def test_delete_income_category_creates_sign_compatible_uncategorized(
    client: TestClient,
) -> None:
    _login(client)
    # "Salary" is seeded; remove the seeded catch-all first (no replacement
    # would move its rows to itself) so the new one must inherit the sign.
    uncategorized_id = _category_id(client, "Uncategorized")
    first = client.request(
        "DELETE", f"{CATEGORIES_URL}/{uncategorized_id}", json={"replacement": "Housing"}
    )
    assert first.status_code == 200, first.text

    _add_transaction(
        client,
        when=_anchor(0),
        description="Paycheck",
        amount="4500.00",
        category="Salary",
    )
    salary_id = _category_id(client, "Salary")
    response = client.request("DELETE", f"{CATEGORIES_URL}/{salary_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    # The 1 transaction + the 2 seeded Salary rules (assurecare / infosys,
    # §12.7zj).
    assert body["moved"] == 3
    assert body["replacement"] == "Uncategorized"

    recreated = _category_row(client, "Uncategorized")
    assert recreated is not None
    assert recreated["is_income"] is True
    assert recreated["usage_count"] == 3
    transactions = client.get("/api/tracker/transactions").json()
    assert [row["amount"] for row in transactions] == ["4500.00"]
    assert [row["category"] for row in transactions] == ["Uncategorized"]


def test_delete_category_replacement_is_itself(client: TestClient) -> None:
    _login(client)
    category_id = _category_id(client, "Housing")
    response = client.request(
        "DELETE", f"{CATEGORIES_URL}/{category_id}", json={"replacement": "Housing"}
    )
    assert response.status_code == 400, response.text
    assert "must not be the category being deleted" in response.json()["detail"]
    assert _category_row(client, "Housing") is not None


def test_delete_category_replacement_collides_with_another(
    client: TestClient,
) -> None:
    _login(client)
    category_id = _category_id(client, "Food & Dining")
    # The trimmed/collapsed/lowercased duplicate rule maps to 400.
    response = client.request(
        "DELETE",
        f"{CATEGORIES_URL}/{category_id}",
        json={"replacement": "  food    &  DINING "},
    )
    assert response.status_code == 400, response.text
    assert "already exists" in response.json()["detail"]
    # Nothing was deleted by the rejected attempt.
    assert _category_row(client, "Food & Dining") is not None


def test_delete_category_normalization_collision_creates_no_category(
    client: TestClient,
) -> None:
    """A replacement differing only by case/whitespace is rejected BEFORE
    any replacement category is created — the category list is untouched.
    """
    _login(client)
    before = client.get(CATEGORIES_URL).json()
    category_id = _category_row(client, "Food & Dining")["id"]
    response = client.request(
        "DELETE",
        f"{CATEGORIES_URL}/{category_id}",
        json={"replacement": "  FOOD   &   dining "},
    )
    assert response.status_code == 400, response.text
    assert "already exists" in response.json()["detail"]
    after = client.get(CATEGORIES_URL).json()
    assert [row["name"] for row in after] == [row["name"] for row in before]
    assert len(after) == len(before)


def test_delete_category_replacement_itself_creates_no_category(
    client: TestClient,
) -> None:
    """The self-replacement rejection also leaves the category list unchanged."""
    _login(client)
    before = client.get(CATEGORIES_URL).json()
    category_id = _category_row(client, "Housing")["id"]
    response = client.request(
        "DELETE",
        f"{CATEGORIES_URL}/{category_id}",
        json={"replacement": "housing"},
    )
    assert response.status_code == 400, response.text
    # "housing" only differs from "Housing" by case, so the normalized
    # duplicate check fires first — both rejections precede any creation.
    assert "already exists" in response.json()["detail"]
    after = client.get(CATEGORIES_URL).json()
    assert [row["name"] for row in after] == [row["name"] for row in before]
    assert len(after) == len(before)


def test_delete_category_requires_auth(client: TestClient) -> None:
    response = client.request("DELETE", f"{CATEGORIES_URL}/1")
    assert response.status_code == 401


def test_delete_category_blank_replacement_is_treated_as_absent(
    client: TestClient,
) -> None:
    _login(client)
    _add_transaction(
        client,
        when=_anchor(0),
        description="Groceries",
        amount="-40.00",
        category="Food & Dining",
    )
    category_id = _category_id(client, "Food & Dining")
    response = client.request(
        "DELETE", f"{CATEGORIES_URL}/{category_id}", json={"replacement": "   "}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # The 1 transaction + the 61 seeded Food & Dining rules (§12.7zj).
    assert body["moved"] == 62
    assert body["replacement"] == "Uncategorized"
# ---------------------------------------------------------------------------
# §12.7zo: category main-bucket seeding + creation derivation
# ---------------------------------------------------------------------------


def test_seed_defaults_assign_main_buckets(client: TestClient) -> None:
    """Every seeded category lands in its main bucket (deposit / payment /
    loan) — the relatedness grouping behind the Loans section."""
    _login(client)
    listed = client.get(CATEGORIES_URL).json()
    by_name = {row["name"]: row for row in listed}

    # Income side (9 income categories + the Refund sink) → deposit.
    for name in (
        "Salary",
        "Retirement",
        "Bonus",
        "Freelance / Contract",
        "Rental Income",
        "Dividends & Interest",
        "Side Business",
        "Gifts & Inheritance",
        "Other Income",
        "Refund",
    ):
        assert by_name[name]["bucket"] == "deposit", name
    # Debt servicing → loan.
    assert by_name["Mortgage"]["bucket"] == "loan"
    assert by_name["Debt Payments"]["bucket"] == "loan"
    # Everything else (spend + catchall + transfer/withdrawal sinks).
    for name in ("Food & Dining", "Housing", "Uncategorized", "Withdrawals"):
        assert by_name[name]["bucket"] == "payment", name


def test_create_category_derives_bucket_from_sign_class(client: TestClient) -> None:
    """A manual category with no explicit bucket derives one from its sign
    class: income → deposit, everything else → payment."""
    _login(client)
    income = client.post(
        CATEGORIES_URL, json={"name": "Consulting", "is_income": True}
    )
    assert income.status_code == 201, income.text
    assert income.json()["bucket"] == "deposit"

    spend = client.post(
        CATEGORIES_URL, json={"name": "Pet Care", "is_income": False}
    )
    assert spend.status_code == 201, spend.text
    assert spend.json()["bucket"] == "payment"


def test_seed_defaults_backfills_legacy_transaction_buckets(client: TestClient) -> None:
    """§12.7zo + §12.7zq: the backfill pass tags pre-existing rows — a
    transaction committed BEFORE the bucket column existed lands on its
    bound account's kind + the row's SIGN bucket (and an unbound row on
    its category's bucket) on the next ``seed_defaults`` run. Manual
    entries stay null."""
    from api.database import SessionLocal

    _login(client)
    savings = client.post(
        "/api/accounts",
        json={
            "institution": "Test Bank",
            "kind": "savings",
            "account_number": "5150",
            "label": "Test Savings",
        },
    )
    assert savings.status_code == 201, savings.text
    savings_id = savings.json()["id"]

    # A manual transaction (unbound) tagged through the API — the commit
    # path's bucket lands from the category fallback.
    manual = client.post(
        "/api/tracker/transactions",
        json={
            "date": "2026-03-10T00:00:00",
            "description": "Manual grocery run",
            "amount": "-42.10",
            "category": "Food & Dining",
            "source": "Manual",
        },
    )
    assert manual.status_code == 201, manual.text

    with SessionLocal() as db:
        tx = db.query(models.Transaction).filter_by(description="Manual grocery run").one()
        account = db.get(models.Account, savings_id)
        assert account is not None
        # Simulate the legacy state: the row predates the bucket column.
        tx.bucket = None
        tx.account_id = savings_id
        db.commit()

    # Re-run the seed pass — the backfill re-tags it.
    from api.backfills import run_backfills
    from api.seed import seed_defaults

    with SessionLocal() as db:
        seed_defaults(db)
        run_backfills(db)
        db.commit()
        tx = db.query(models.Transaction).filter_by(description="Manual grocery run").one()
        # §12.7zq: the savings account + the row's SIGN — a negative row
        # tags payment (the backfill shares the commit's sign_bucket).
        assert tx.bucket == "payment"
        # Idempotent: a second run never rewrites the tag.
        seed_defaults(db)
        run_backfills(db)
        db.commit()
        assert tx.bucket == "payment"


def test_create_category_honors_an_explicit_bucket(client: TestClient) -> None:
    """An explicit ``bucket`` wins over the sign-class derivation."""
    _login(client)
    response = client.post(
        CATEGORIES_URL,
        json={"name": "Car Loan", "is_income": False, "bucket": "loan"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["bucket"] == "loan"


# ---------------------------------------------------------------------------
# §12.7zxk: the transaction bucket edit path (create/update payloads)
# ---------------------------------------------------------------------------


def test_create_transaction_accepts_an_explicit_bucket(client: TestClient) -> None:
    """A manual entry may carry its direction bucket (the Banking all-
    transactions grid writes it); the response echoes it."""
    _login(client)
    response = client.post(
        "/api/tracker/transactions",
        json={
            "date": "2026-12-15T00:00:00",
            "description": "Car loan payment",
            "amount": "-450.00",
            "category": "Debt Payments",
            "bucket": "loan",
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["bucket"] == "loan"


def test_create_transaction_without_a_bucket_stays_untagged(client: TestClient) -> None:
    """The legacy path (no bucket in the payload) keeps the row untagged —
    the seed backfill or a later edit assigns one."""
    _login(client)
    response = client.post(
        "/api/tracker/transactions",
        json={
            "date": "2026-12-15T00:00:00",
            "description": "Salary deposit",
            "amount": "5000.00",
            "category": "Salary",
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["bucket"] is None


def test_update_transaction_rewrites_the_bucket(client: TestClient) -> None:
    """The full-row PUT edits the bucket end-to-end: set, then clear."""
    _login(client)
    created = client.post(
        "/api/tracker/transactions",
        json={
            "date": "2026-12-15T00:00:00",
            "description": "Salary deposit",
            "amount": "5000.00",
            "category": "Salary",
        },
    )
    assert created.status_code == 201, created.text
    transaction_id = created.json()["id"]

    tagged = client.put(
        f"/api/tracker/transactions/{transaction_id}",
        json={
            "date": "2026-12-15T00:00:00",
            "description": "Salary deposit",
            "amount": "5000.00",
            "category": "Salary",
            "bucket": "deposit",
        },
    )
    assert tagged.status_code == 200, tagged.text
    assert tagged.json()["bucket"] == "deposit"

    cleared = client.put(
        f"/api/tracker/transactions/{transaction_id}",
        json={
            "date": "2026-12-15T00:00:00",
            "description": "Salary deposit",
            "amount": "5000.00",
            "category": "Salary",
            "bucket": None,
        },
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["bucket"] is None


def test_update_transaction_rejects_an_unknown_bucket(client: TestClient) -> None:
    """Only the three known buckets are accepted; anything else is a 400
    (the Literal narrows the write path at the schema boundary)."""
    _login(client)
    created = client.post(
        "/api/tracker/transactions",
        json={
            "date": "2026-12-15T00:00:00",
            "description": "Salary deposit",
            "amount": "5000.00",
            "category": "Salary",
        },
    )
    assert created.status_code == 201, created.text
    response = client.put(
        f"/api/tracker/transactions/{created.json()['id']}",
        json={
            "date": "2026-12-15T00:00:00",
            "description": "Salary deposit",
            "amount": "5000.00",
            "category": "Salary",
            "bucket": "savings",
        },
    )
    assert response.status_code == 422, response.text
