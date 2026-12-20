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
from datetime import date, datetime, timedelta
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

from api import models  # noqa: E402,F401  (register ORM models)
from api.database import Base, engine, init_db  # noqa: E402
from api.main import app  # noqa: E402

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
    payment = client.post(
        "/api/tracker/categories",
        json={"name": "Merchandise", "is_income": False},
    )
    assert payment.status_code == 201, payment.text
    assert payment.json()["is_income"] is False
    income = client.post(
        "/api/tracker/categories",
        json={"name": "Payment/Credit", "is_income": True},
    )
    assert income.status_code == 201, income.text
    assert income.json()["is_income"] is True