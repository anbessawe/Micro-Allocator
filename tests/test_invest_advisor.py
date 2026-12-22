"""API integration tests for the investable-cash advisor (slice B, §12.7n).

Covers ``GET /api/investments/invest-advice`` (the deterministic surplus +
the omlx-gated AI verdict) and ``POST /api/investments/invest`` (the
one-click transfer-to-Alpaca creating BOTH the bank→brokerage transfer pair
and the ledger deposit). Runs against the shared in-memory SQLite database.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from api import models  # noqa: F401  (register ORM models)
from api.database import SessionLocal
from tests.support import login as _login

ADVICE_URL = "/api/investments/invest-advice"
INVEST_URL = "/api/investments/invest"


def _next_month_label() -> str:
    """``YYYY-MM`` for the month after the current one."""
    today = date.today()
    year, month = today.year, today.month + 1
    if month > 12:
        year, month = year + 1, 1
    return f"{year:04d}-{month:02d}"


def _create_account(client: TestClient, **overrides: object) -> dict:
    body: dict = {
        "institution": "Navy Federal",
        "kind": "checking",
        "account_number": "7077096985",
        "label": "EveryDay Checking",
    }
    body.update(overrides)
    response = client.post("/api/accounts", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _set_reserve(client: TestClient, reserve: str) -> None:
    response = client.put(
        "/api/investments/settings",
        json={"emergency_reserve": reserve},
    )
    assert response.status_code == 200, response.text


def _add_schedule(
    client: TestClient,
    *,
    kind: str,
    description: str,
    category: str,
    amount: str,
    start_date: date,
    cadence: str = "monthly",
    duration_months: int = 0,
) -> None:
    response = client.post(
        "/api/tracker/recurring",
        json={
            "kind": kind,
            "description": description,
            "category": category,
            "amount": amount,
            "start_date": start_date.isoformat(),
            "duration_months": duration_months,
            "cadence": cadence,
        },
    )
    assert response.status_code == 201, response.text


def _record_balance(client: TestClient, account: dict, balance: str) -> None:
    response = client.put(
        f"/api/accounts/{account['id']}", json={"balance": balance}
    )
    assert response.status_code == 200, response.text


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


def test_invest_advice_requires_auth(client: TestClient) -> None:
    assert client.get(ADVICE_URL).status_code == 401
    assert (
        client.post(INVEST_URL, json={"amount": "100.00", "from_account_id": 1}).status_code
        == 401
    )


# ---------------------------------------------------------------------------
# The deterministic surplus
# ---------------------------------------------------------------------------


def test_invest_advice_empty_state(client: TestClient) -> None:
    """No accounts and no schedules: zero everything, no AI gate (VETO)."""
    _login(client)
    response = client.get(ADVICE_URL)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["projection_month"] == _next_month_label()
    assert data["current_cash"] == "0.00"
    assert data["balances"] == []
    assert data["scheduled_net"] == "0.00"
    assert data["projected_month_end_cash"] == "0.00"
    # The default emergency reserve is 5000.00 — untouched settings.
    assert data["emergency_reserve"] == "5000.00"
    assert data["surplus"] == "0.00"
    assert data["recommended_amount"] == "0.00"
    assert data["ai_approved"] is False
    assert data["ai_reason"] == ""


def test_invest_advice_surplus_from_balance_and_schedules(client: TestClient) -> None:
    """Cash + next month's scheduled net − the reserve floor = the surplus."""
    _login(client)
    checking = _create_account(client)
    _record_balance(client, checking, "8000.00")
    _set_reserve(client, "5000.00")

    # Income and payment schedules starting in the projection month both
    # count toward the net flow.
    today = date.today()
    first = date(today.year, today.month + (1 if today.month < 12 else -11), 15)
    _add_schedule(
        client,
        kind="income",
        description="Employer pay",
        category="Salary",
        amount="3000.00",
        start_date=first,
    )
    _add_schedule(
        client,
        kind="payment",
        description="Mortgage",
        category="Mortgage",
        amount="1500.00",
        start_date=first,
    )

    response = client.get(ADVICE_URL)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["current_cash"] == "8000.00"
    assert data["scheduled_net"] == "1500.00"
    assert data["projected_month_end_cash"] == "9500.00"
    assert data["surplus"] == "4500.00"
    assert data["recommended_amount"] == "4500.00"
    # No LLM host in tests → the gate fail-safes to VETO, leaving the
    # deterministic amount for display.
    assert data["ai_approved"] is False
    assert "Fail-safe" in data["ai_reason"]
    balances = {row["label"]: row for row in data["balances"]}
    assert balances["EveryDay Checking"]["balance"] == "8000.00"


def test_invest_advice_reserve_floor_never_negative(client: TestClient) -> None:
    """A projection below the floor yields zero surplus, not a debt."""
    _login(client)
    checking = _create_account(client)
    _record_balance(client, checking, "1000.00")
    _set_reserve(client, "5000.00")

    data = client.get(ADVICE_URL).json()
    assert data["projected_month_end_cash"] == "1000.00"
    assert data["surplus"] == "0.00"
    assert data["recommended_amount"] == "0.00"
    assert data["ai_approved"] is False


def test_invest_advice_quarterly_schedule_outside_month(client: TestClient) -> None:
    """A quarterly schedule only counts on its cadence month."""
    _login(client)
    checking = _create_account(client)
    _record_balance(client, checking, "9000.00")
    _set_reserve(client, "5000.00")

    # Start three months before the projection month so the projection
    # month is the schedule's THIRD payment month (offset 2, 2 % 3 != 0)
    # and must NOT fire — a quarterly schedule counts on its own months.
    today = date.today()
    start_month_index = today.year * 12 + today.month - 1 - 3
    year, month0 = divmod(start_month_index, 12)
    _add_schedule(
        client,
        kind="income",
        description="Quarterly bonus",
        category="Bonus",
        amount="600.00",
        start_date=date(year, month0 + 1, 15),
        cadence="quarterly",
    )

    data = client.get(ADVICE_URL).json()
    assert data["scheduled_net"] == "0.00"
    assert data["projected_month_end_cash"] == "9000.00"
    assert data["surplus"] == "4000.00"


# ---------------------------------------------------------------------------
# The one-click invest action
# ---------------------------------------------------------------------------


def test_invest_creates_transfer_pair_and_deposit(client: TestClient) -> None:
    """One POST records the transfer pair AND the ledger deposit."""
    _login(client)
    checking = _create_account(client)
    _record_balance(client, checking, "8000.00")

    response = client.post(
        INVEST_URL,
        json={"amount": "500.00", "from_account_id": checking["id"]},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["amount"] == "500.00"
    assert body["from_account_id"] == checking["id"]
    assert body["to_account_id"] != checking["id"]
    assert body["recorded"] is True
    assert body["message"] == "Investment recorded"
    # The simulated VOO price (540.00) — never the arbitrary 100.00.
    assert Decimal(body["voo_price"]) == Decimal("540.00")

    # The transfer row exists with the right sides and amount.
    transfers = client.get("/api/accounts/transfers").json()
    assert transfers["transfer_count"] == 1
    transfer = transfers["transfers"][0]
    assert transfer["from_account_id"] == checking["id"]
    assert transfer["to_account_id"] == body["to_account_id"]
    assert transfer["amount"] == "500.00"
    assert transfer["note"] == "Transfer to investment account"

    # The legs carry the pair link and direction stamps.
    from api.database import SessionLocal as _Session

    with _Session() as db:
        legs = db.query(models.Transaction).all()
        by_id = {leg.id: leg for leg in legs}
        assert len(legs) == 2
        outflow = next(leg for leg in legs if leg.direction == "outflow")
        inflow = next(leg for leg in legs if leg.direction == "inflow")
        assert outflow.transfer_pair_id == transfer["id"]
        assert inflow.transfer_pair_id == transfer["id"]
        assert Decimal(str(outflow.amount)) == Decimal("-500.00")
        assert Decimal(str(inflow.amount)) == Decimal("500.00")
        assert outflow.account_id == checking["id"]
        assert inflow.account_id == body["to_account_id"]

    # The ledger deposit landed (virtual cap grew by the amount).
    dashboard = client.get("/api/dashboard").json()
    assert Decimal(dashboard["buckets"]["principal"]) == Decimal("500.00")


def test_invest_reuses_brokerage_account_and_is_idempotent(
    client: TestClient,
) -> None:
    """A second click reuses the brokerage account; the ref makes it safe."""
    _login(client)
    checking = _create_account(client)
    first = client.post(
        INVEST_URL,
        json={"amount": "200.00", "from_account_id": checking["id"]},
    )
    assert first.status_code == 201, first.text
    second = client.post(
        INVEST_URL,
        json={"amount": "200.00", "from_account_id": checking["id"]},
    )
    assert second.status_code == 201, second.text

    accounts = client.get("/api/accounts").json()["accounts"]
    investment = [
        account
        for account in accounts
        if account["kind"] == "investment" and account["label"] == "Alpaca Investment"
    ]
    assert len(investment) == 1
    assert investment[0]["id"] == first.json()["to_account_id"]
    # Both transfers exist (distinct ref ids) but the deposit ref is unique
    # per transfer, so both deposits record.
    transfers = client.get("/api/accounts/transfers").json()
    assert transfers["transfer_count"] == 2


def test_invest_respects_voo_price_override(client: TestClient) -> None:
    """An explicit voo_price wins over the broker price."""
    _login(client)
    checking = _create_account(client)
    response = client.post(
        INVEST_URL,
        json={
            "amount": "100.00",
            "from_account_id": checking["id"],
            "voo_price": "450.25",
        },
    )
    assert response.status_code == 201, response.text
    assert Decimal(response.json()["voo_price"]) == Decimal("450.25")


def test_invest_validation_errors(client: TestClient) -> None:
    """Non-positive amount, unknown account and float amount are rejected."""
    _login(client)
    checking = _create_account(client)

    negative = client.post(
        INVEST_URL,
        json={"amount": "-5.00", "from_account_id": checking["id"]},
    )
    assert negative.status_code == 400, negative.text

    missing = client.post(
        INVEST_URL, json={"amount": "5.00", "from_account_id": 9999}
    )
    assert missing.status_code == 404, missing.text

    zero_price = client.post(
        INVEST_URL,
        json={
            "amount": "5.00",
            "from_account_id": checking["id"],
            "voo_price": "0.00",
        },
    )
    assert zero_price.status_code == 400, zero_price.text

    float_amount = client.post(
        INVEST_URL,
        json={"amount": 5.0, "from_account_id": checking["id"]},
    )
    assert float_amount.status_code == 422, float_amount.text


def test_invest_advice_settings_round_trip(client: TestClient) -> None:
    """The emergency reserve persists through the settings round-trip."""
    _login(client)
    current = client.get("/api/investments/settings")
    assert current.json()["emergency_reserve"] == "5000.00"

    _set_reserve(client, "12500.50")
    after = client.get("/api/investments/settings")
    assert after.json()["emergency_reserve"] == "12500.50"

    bad = client.put(
        "/api/investments/settings", json={"emergency_reserve": 5000.0}
    )
    assert bad.status_code == 422, bad.text

    negative = client.put(
        "/api/investments/settings", json={"emergency_reserve": "-1.00"}
    )
    assert negative.status_code == 422, negative.text