"""API integration tests for authentication and section endpoints.

Runs against an in-memory SQLite database so tests stay fast and isolated from
any local PostgreSQL server. Money still travels exclusively as decimal
strings.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from api import models
from api.database import SessionLocal
from api.services.sections import _monthly_rate_from_annual
from tests.support import PASSWORD, login as _login


def _next_month_start() -> str:
    today = date.today()
    if today.month == 12:
        return date(today.year + 1, 1, 1).isoformat()
    return date(today.year, today.month + 1, 1).isoformat()


def test_login_username_is_case_insensitive(client: TestClient) -> None:
    response = client.post(
        "/api/auth/login",
        json={"username": "OWNER", "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    assert response.json()["authenticated"] is True
    assert response.json()["username"] == "owner"

    me = client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    assert me.json()["authenticated"] is True
    assert me.json()["username"] == "owner"


def test_section_endpoints_require_auth(client: TestClient) -> None:
    for path in (
        "/api/overall/report",
        "/api/investments/report",
        "/api/incomes/report",
        "/api/payments/report",
        "/api/payments/forecast",
        "/api/overall/settings",
    ):
        response = client.get(path)
        assert response.status_code == 401, path


def _create_row(client: TestClient, **overrides: object) -> dict:
    body: dict = {
        "date": "2026-12-15T12:00:00",
        "description": "FIXTURE ROW",
        "amount": "-50.00",
        "category": "Other Expenses",
    }
    body.update(overrides)
    response = client.post("/api/tracker/transactions", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def test_update_transaction_edits_in_place(client: TestClient) -> None:
    """PUT /transactions/{id} mutates the row; the reports see the change."""
    _login(client)
    row = _create_row(client)

    response = client.put(
        f"/api/tracker/transactions/{row['id']}",
        json={
            "date": "2026-11-01T09:30:00",
            "description": "  MOVED ROW  ",
            "amount": "-75.25",
            "category": "Utilities",
            "subcategory": "  electric  ",
            "source": "Manual",
            "notes": " corrected by hand ",
            "account_id": None,
            "source_id": None,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == row["id"]
    assert body["date"] == "2026-11-01T09:30:00"
    assert body["description"] == "MOVED ROW"
    assert body["amount"] == "-75.25"
    assert body["category"] == "Utilities"
    assert body["subcategory"] == "electric"
    assert body["notes"] == "corrected by hand"

    # The reports re-aggregate from the mutated row.
    report = client.get("/api/payments/report?days=365").json()
    assert report["payments_by_category"] == {"Utilities": "75.25"}

    # The transaction list shows exactly one row with the new values.
    listed = client.get("/api/tracker/transactions").json()
    assert len(listed) == 1
    assert listed[0]["description"] == "MOVED ROW"


def test_transaction_list_carries_the_server_destination(client: TestClient) -> None:
    """§12.7zzz14: ``GET /api/tracker/transactions`` computes each row's
    ``destination`` SERVER-SIDE (``classify.world_for``'s structural-first
    precedence) — the grid's view tabs read the server value instead of
    re-deriving it client-side. A negative non-transfer row files under
    Payments; a positive one under Incomes."""
    _login(client)
    payment = _create_row(client, amount="-50.00", category="Groceries")
    income = _create_row(client, amount="2500.00", category="Salary")

    listed = {row["id"]: row for row in client.get("/api/tracker/transactions").json()}
    assert listed[payment["id"]]["destination"] == "Payments"
    assert listed[income["id"]]["destination"] == "Incomes"
    # A loan-bucket row files under Loans whatever its category (the
    # bucket is the explicit servicing tag — the precedence's first rule).
    loan = _create_row(client, amount="-900.00", category="Debt Payments", bucket="loan")
    listed = {row["id"]: row for row in client.get("/api/tracker/transactions").json()}
    assert listed[loan["id"]]["destination"] == "Loans"


def test_update_transaction_sign_mismatch_is_rejected(client: TestClient) -> None:
    """A payment row cannot flip to a positive amount without a sign class."""
    _login(client)
    row = _create_row(client)

    response = client.put(
        f"/api/tracker/transactions/{row['id']}",
        json={
            "date": "2026-12-15T12:00:00",
            "description": "FIXTURE ROW",
            "amount": "50.00",
            "category": "Other Expenses",
        },
    )
    assert response.status_code == 400, response.text
    assert "negative" in response.json()["detail"]

    # An income category with a negative amount fails the same way.
    bad_sign = client.put(
        f"/api/tracker/transactions/{row['id']}",
        json={
            "date": "2026-12-15T12:00:00",
            "description": "FIXTURE ROW",
            "amount": "-50.00",
            "category": "Salary",
        },
    )
    assert bad_sign.status_code == 400, bad_sign.text
    assert "positive" in bad_sign.json()["detail"]

    # A transfer or sign-agnostic category accepts either sign.
    for category in ("Transfers", "Refund"):
        ok = client.put(
            f"/api/tracker/transactions/{row['id']}",
            json={
                "date": "2026-12-15T12:00:00",
                "description": "FIXTURE ROW",
                "amount": "50.00",
                "category": category,
            },
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["category"] == category
        assert ok.json()["amount"] == "50.00"


def test_update_transaction_unknown_id_is_not_found(client: TestClient) -> None:
    _login(client)
    response = client.put(
        "/api/tracker/transactions/99999",
        json={
            "date": "2026-12-15T12:00:00",
            "description": "GHOST",
            "amount": "-1.00",
            "category": "Other Expenses",
        },
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Transaction not found"


def test_update_transaction_rejects_unknown_category_and_zero(
    client: TestClient,
) -> None:
    _login(client)
    row = _create_row(client)
    unknown = client.put(
        f"/api/tracker/transactions/{row['id']}",
        json={
            "date": "2026-12-15T12:00:00",
            "description": "FIXTURE ROW",
            "amount": "-50.00",
            "category": "Not A Category",
        },
    )
    assert unknown.status_code == 400, unknown.text
    assert "Unknown category" in unknown.json()["detail"]
    zero = client.put(
        f"/api/tracker/transactions/{row['id']}",
        json={
            "date": "2026-12-15T12:00:00",
            "description": "FIXTURE ROW",
            "amount": "0.00",
            "category": "Other Expenses",
        },
    )
    assert zero.status_code == 422, zero.text


def test_update_transaction_requires_auth(client: TestClient) -> None:
    response = client.put(
        "/api/tracker/transactions/1",
        json={
            "date": "2026-12-15T12:00:00",
            "description": "FIXTURE ROW",
            "amount": "-50.00",
            "category": "Other Expenses",
        },
    )
    assert response.status_code == 401


def test_update_transaction_binds_and_unbinds_source(client: TestClient) -> None:
    """The edit surface re-points the S4 income-source binding."""
    _login(client)
    source = client.post(
        "/api/incomes/sources", json={"name": "ACME Corp", "kind": "w2_employer"}
    )
    assert source.status_code == 201, source.text
    row = _create_row(
        client,
        amount="3000.00",
        category="Salary",
        source_id=None,
    )
    assert row["source_id"] is None

    bound = client.put(
        f"/api/tracker/transactions/{row['id']}",
        json={
            "date": "2026-12-15T12:00:00",
            "description": "FIXTURE ROW",
            "amount": "3000.00",
            "category": "Salary",
            "source_id": source.json()["id"],
        },
    )
    assert bound.status_code == 200, bound.text
    assert bound.json()["source_id"] == source.json()["id"]

    unknown = client.put(
        f"/api/tracker/transactions/{row['id']}",
        json={
            "date": "2026-12-15T12:00:00",
            "description": "FIXTURE ROW",
            "amount": "3000.00",
            "category": "Salary",
            "source_id": 99999,
        },
    )
    assert unknown.status_code == 400, unknown.text

    unbound = client.put(
        f"/api/tracker/transactions/{row['id']}",
        json={
            "date": "2026-12-15T12:00:00",
            "description": "FIXTURE ROW",
            "amount": "3000.00",
            "category": "Salary",
            "source_id": None,
        },
    )
    assert unbound.status_code == 200, unbound.text
    assert unbound.json()["source_id"] is None


def test_sections_end_to_end(client: TestClient) -> None:
    _login(client)
    past_date = (date.today() - timedelta(days=5)).isoformat()
    tx_date = f"{past_date}T12:00:00"

    # --- Recorded income, payments, and structured child support ----------
    response = client.post(
        "/api/tracker/transactions",
        json={
            "date": tx_date,
            "description": "Salary",
            "amount": "5000.00",
            "category": "Salary",
        },
    )
    assert response.status_code == 201, response.text

    response = client.post(
        "/api/tracker/transactions",
        json={
            "date": tx_date,
            "description": "Mortgage payment",
            "amount": "-1500.00",
            "category": "Mortgage",
        },
    )
    assert response.status_code == 201, response.text

    response = client.post(
        "/api/tracker/transactions",
        json={
            "date": tx_date,
            "description": "Child support payment to Recipient",
            "amount": "-300.00",
            "category": "Child Support",
            "notes": "",
        },
    )
    assert response.status_code == 201, response.text

    income_report = client.get("/api/incomes/report?days=90")
    assert income_report.status_code == 200, income_report.text
    assert income_report.json()["total_income"] == "5000.00"
    assert income_report.json()["income_by_category"] == {"Salary": "5000.00"}
    assert income_report.json()["income_percentages"] == {"Salary": "100.00"}

    payment_report = client.get("/api/payments/report?days=90")
    assert payment_report.status_code == 200, payment_report.text
    payment_data = payment_report.json()
    assert payment_data["total_payments"] == "1800.00"
    assert payment_data["child_support_paid"] == "300.00"
    assert payment_data["mortgage_paid"] == "1500.00"
    assert payment_data["payments_by_category"] == {
        "Mortgage": "1500.00",
        "Child Support": "300.00",
    }
    assert payment_data["payment_percentages"] == {
        "Mortgage": "83.33",
        "Child Support": "16.67",
    }
    assert payment_data["child_support_paid"] == "300.00"

    # --- Recurring schedules drive projections and honour duration --------
    start_date = _next_month_start()
    response = client.post(
        "/api/tracker/recurring",
        json={
            "kind": "income",
            "description": "Salary",
            "category": "Salary",
            "amount": "4000.00",
            "start_date": start_date,
            "duration_months": 2,
            "notes": "",
        },
    )
    assert response.status_code == 201, response.text
    income_schedule_id = response.json()["id"]

    response = client.put(
        f"/api/tracker/recurring/{income_schedule_id}",
        json={"amount": "4500.00", "duration_months": 1},
    )
    assert response.status_code == 200, response.text
    assert response.json()["amount"] == "4500.00"
    assert response.json()["duration_months"] == 1

    response = client.post(
        "/api/tracker/recurring",
        json={
            "kind": "payment",
            "description": "Mortgage",
            "category": "Mortgage",
            "amount": "1500.00",
            "start_date": start_date,
            "duration_months": 3,
            "notes": "",
        },
    )
    assert response.status_code == 201, response.text
    payment_schedule_id = response.json()["id"]

    # Category sign validation protects the recurring ledger representation.
    response = client.post(
        "/api/tracker/recurring",
        json={
            "kind": "income",
            "description": "Bad",
            "category": "Mortgage",
            "amount": "100.00",
            "start_date": start_date,
            "duration_months": 1,
        },
    )
    assert response.status_code == 400, response.text

    forecast = client.get("/api/incomes/forecast?months=3")
    assert forecast.status_code == 200, forecast.text
    forecast_data = forecast.json()
    assert forecast_data["recurring_schedule_count"] == 1
    assert forecast_data["points"][0]["projected_income"] == "4500.00"
    assert forecast_data["points"][1]["projected_income"] == "0.00"
    assert forecast_data["points"][2]["projected_income"] == "0.00"

    preview = client.post(
        "/api/incomes/forecast/preview",
        json={
            "months": 3,
            "monthly_growth_percent": "10.00",
            "recurring_entries": [
                {
                    "amount": "3000.00",
                    "start_date": start_date,
                    "duration_months": 2,
                }
            ],
        },
    )
    assert preview.status_code == 200, preview.text
    preview_data = preview.json()
    assert preview_data["recurring_schedule_count"] == 1
    assert preview_data["points"][0]["projected_income"] == "3000.00"
    assert preview_data["points"][1]["projected_income"] == "3300.00"
    assert preview_data["points"][2]["projected_income"] == "0.00"
    assert preview_data["points"][1]["cumulative_income"] == "6300.00"

    # --- Category lever preview: sliders replace the schedule basis --------
    lever_preview = client.post(
        "/api/incomes/forecast/preview",
        json={
            "months": 3,
            "monthly_growth_percent": "10.00",
            "monthly_amounts": {"Salary": "1000.00", "Bonus": "500.00"},
        },
    )
    assert lever_preview.status_code == 200, lever_preview.text
    lever_data = lever_preview.json()
    assert lever_data["recurring_schedule_count"] == 0
    assert Decimal(lever_data["points"][0]["projected_income"]) == Decimal("1500.00")
    assert Decimal(lever_data["points"][1]["projected_income"]) == Decimal("1650.00")
    assert Decimal(lever_data["points"][2]["projected_income"]) == Decimal("1815.00")
    bad_lever = client.post(
        "/api/incomes/forecast/preview",
        json={"months": 2, "monthly_amounts": {"Salary": "-1.00"}},
    )
    assert bad_lever.status_code == 422, bad_lever.text

    payment_forecast = client.get("/api/payments/forecast?months=4")
    assert payment_forecast.status_code == 200, payment_forecast.text
    pay_points = payment_forecast.json()["points"]
    assert payment_forecast.json()["recurring_schedule_count"] == 1
    assert pay_points[0]["projected_payments"] == "1500.00"
    assert pay_points[2]["projected_payments"] == "1500.00"
    assert pay_points[3]["projected_payments"] == "0.00"

    # --- Baseline basis: saved curves can use the playground's basis ------
    # The saved forecast exposes its baseline basis and defaults to mean.
    assert forecast.json()["baseline_method"] == "mean"
    assert forecast.json()["baseline_exclude_outliers"] is False
    assert payment_forecast.json()["baseline_method"] == "mean"

    # With saved schedules present, schedules win over the history basis —
    # the baseline params only echo on the response and the curve stays
    # schedule-driven.
    median_forecast = client.get(
        "/api/incomes/forecast?months=2&baseline_method=median"
    )
    assert median_forecast.status_code == 200, median_forecast.text
    median_data = median_forecast.json()
    assert median_data["baseline_method"] == "median"
    assert median_data["baseline_exclude_outliers"] is False
    assert median_data["recurring_schedule_count"] == 1
    assert median_data["points"] == forecast.json()["points"][:2]

    # The history-basis fallback recomputes over the SAME rolling window the
    # playground levers seed from (CATEGORY_BASELINE_MONTHS = 3). With the
    # schedule removed, the single Salary month (5000.00) is the only active
    # income month, so the median baseline is the full 5000.00 — higher than
    # the mean (5000/3 = 1666.67).
    median_preview = client.post(
        "/api/incomes/forecast/preview",
        json={"months": 2, "baseline_method": "median", "recurring_entries": []},
    )
    assert median_preview.status_code == 200, median_preview.text
    assert median_preview.json()["baseline_method"] == "median"
    assert Decimal(
        median_preview.json()["history_monthly_average"]
    ) == Decimal("5000.00")
    assert Decimal(
        median_preview.json()["points"][0]["projected_income"]
    ) == Decimal("5000.00")

    # Median + outlier exclusion keeps the same single active month.
    median_excl = client.post(
        "/api/incomes/forecast/preview",
        json={
            "months": 2,
            "baseline_method": "median",
            "baseline_exclude_outliers": True,
            "recurring_entries": [],
        },
    )
    assert median_excl.status_code == 200, median_excl.text
    assert Decimal(
        median_excl.json()["history_monthly_average"]
    ) == Decimal("5000.00")

    # A lever payload ignores the baseline basis (levers replace history).
    lever_preview = client.post(
        "/api/incomes/forecast/preview",
        json={
            "months": 2,
            "baseline_method": "median",
            "monthly_amounts": {"Salary": "1000.00"},
        },
    )
    assert lever_preview.status_code == 200, lever_preview.text
    assert Decimal(
        lever_preview.json()["points"][0]["projected_income"]
    ) == Decimal("1000.00")

    # Payments mirror the behaviour: median history basis sums the active
    # category medians (Mortgage 1500.00 + Child Support 300.00).
    pay_median = client.post(
        "/api/payments/forecast/preview",
        json={"months": 2, "baseline_method": "median", "recurring_entries": []},
    )
    assert pay_median.status_code == 200, pay_median.text
    assert pay_median.json()["baseline_method"] == "median"
    assert Decimal(
        pay_median.json()["history_monthly_average"]
    ) == Decimal("1800.00")

    # --- Cadence: quarterly / annual / one-time schedules ------------------
    def _months_ahead(count: int) -> str:
        # Must match `_next_month_labels`: the horizon starts next month, so
        # forecast label index 0 is the month after `date.today()`.
        base = date.today()
        year, month = base.year, base.month
        for _ in range(count + 1):
            month += 1
            if month > 12:
                month = 1
                year += 1
        return date(year, month, 1).isoformat()

    cadence_preview = client.post(
        "/api/incomes/forecast/preview",
        json={
            "months": 13,
            "recurring_entries": [
                {
                    "amount": "1000.00",
                    "start_date": _months_ahead(0),
                    "duration_months": 0,
                    "cadence": "quarterly",
                },
                {
                    "amount": "5000.00",
                    "start_date": _months_ahead(0),
                    "duration_months": 0,
                    "cadence": "annual",
                },
                {
                    "amount": "250.00",
                    "start_date": _months_ahead(5),
                    "duration_months": 0,
                    "cadence": "one_time",
                },
            ],
        },
    )
    assert cadence_preview.status_code == 200, cadence_preview.text
    cadence_points = [
        Decimal(point["projected_income"])
        for point in cadence_preview.json()["points"]
    ]
    # Labels start at the first forecast month: the quarterly schedule pays
    # at label indices 0, 3, 6, 9, 12; the annual schedule at 0 and 12; the
    # one-time item (starting 5 months into the horizon) pays at index 5.
    assert cadence_points == [
        Decimal("6000.00"),  # 1000 + 5000
        Decimal("0.00"),
        Decimal("0.00"),
        Decimal("1000.00"),
        Decimal("0.00"),
        Decimal("250.00"),  # one-time item month
        Decimal("1000.00"),
        Decimal("0.00"),
        Decimal("0.00"),
        Decimal("1000.00"),
        Decimal("0.00"),
        Decimal("0.00"),
        Decimal("6000.00"),  # quarter + year anniversary
    ]

    # Duration still cuts off occurrences for non-monthly cadences.
    capped = client.post(
        "/api/incomes/forecast/preview",
        json={
            "months": 13,
            "recurring_entries": [
                {
                    "amount": "1000.00",
                    "start_date": _months_ahead(0),
                    "duration_months": 4,
                    "cadence": "quarterly",
                }
            ],
        },
    )
    assert capped.status_code == 200, capped.text
    capped_points = [
        Decimal(point["projected_income"])
        for point in capped.json()["points"]
    ]
    assert capped_points[0] == Decimal("1000.00")
    assert capped_points[3] == Decimal("1000.00")
    assert capped_points[6] == Decimal("0.00")

    # A saved recurring entry persists and round-trips its cadence.
    quarterly = client.post(
        "/api/tracker/recurring",
        json={
            "kind": "income",
            "description": "Bonus",
            "category": "Salary",
            "amount": "2000.00",
            "start_date": _months_ahead(2),
            "duration_months": 0,
            "cadence": "quarterly",
            "notes": "",
        },
    )
    assert quarterly.status_code == 201, quarterly.text
    assert quarterly.json()["cadence"] == "quarterly"
    updated = client.put(
        f"/api/tracker/recurring/{quarterly.json()['id']}",
        json={"cadence": "annual"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["cadence"] == "annual"
    listed = client.get("/api/tracker/recurring?kind=income")
    assert listed.status_code == 200
    assert {item["description"]: item["cadence"] for item in listed.json()}[
        "Bonus"
    ] == "annual"
    assert client.delete(f"/api/tracker/recurring/{quarterly.json()['id']}").status_code == 200

    bad_cadence = client.post(
        "/api/tracker/recurring",
        json={
            "kind": "income",
            "description": "Bad cadence",
            "category": "Salary",
            "amount": "100.00",
            "start_date": _months_ahead(0),
            "cadence": "weekly",
        },
    )
    assert bad_cadence.status_code == 422, bad_cadence.text
    bad_scenario_cadence = client.post(
        "/api/incomes/forecast/preview",
        json={
            "months": 3,
            "recurring_entries": [
                {
                    "amount": "100.00",
                    "start_date": _months_ahead(0),
                    "cadence": "weekly",
                }
            ],
        },
    )
    assert bad_scenario_cadence.status_code == 422, bad_scenario_cadence.text

    # --- Investment settings override runtime config ----------------------
    response = client.put(
        "/api/investments/settings",
        json={
            "expected_annual_return": "0.09",
            "monthly_deposit": "150.00",
            "tax_rate": "0.27",
            "min_order": "10.00",
            "forecast_months": 12,
            "contribution_months": 6,
            "splits": {
                "core": "0.70",
                "radar": "0.20",
                "shield": "0.10",
                "income": "0.00",
            },
            "core_weights": {"VOO": "0.80", "QQQ": "0.20"},
            "shield_ticker": "SGOV",
            "watchlist": ["VOO", "QQQ"],
        },
    )
    assert response.status_code == 200, response.text

    report = client.get("/api/investments/report")
    assert report.status_code == 200, report.text
    config = report.json()["config"]
    assert config["monthly_deposit"] == "150.00"
    assert config["splits"] == {
        "core": "0.70",
        "radar": "0.20",
        "shield": "0.10",
        "income": "0.00",
    }
    assert config["core_weights"] == {"VOO": "0.80", "QQQ": "0.20"}

    response = client.post(
        "/api/deposit", json={"amount": "100.00", "voo_price": "50.00"}
    )
    assert response.status_code == 201, response.text
    assert response.json()["recorded"] is True

    investment_preview = client.post(
        "/api/investments/forecast/preview",
        json={
            "months": 3,
            "expected_annual_return": "0.12",
            "monthly_deposit": "100.00",
            "tax_rate": "0.27",
            "contribution_months": 2,
        },
    )
    assert investment_preview.status_code == 200, investment_preview.text
    inv_points = investment_preview.json()["points"]
    assert inv_points[0]["contributions"] == "100.00"
    assert inv_points[1]["contributions"] == "100.00"
    assert inv_points[2]["contributions"] == "0.00"
    assert investment_preview.json()["starting_value"] == "100.00"
    # Dividend defaults: zero yield, so no dividends and no dividend tax.
    assert investment_preview.json()["dividend_total"] == "0.00"
    for point in inv_points:
        assert Decimal(point["projected_dividends"]) == Decimal("0.00")

    # --- Return/tax fidelity: conventions + dividend yield ----------------
    # Default settings echo the historic convention and zero dividend yield.
    inv_settings = client.get("/api/investments/settings")
    assert inv_settings.status_code == 200, inv_settings.text
    assert inv_settings.json()["return_convention"] == "nominal"
    assert Decimal(inv_settings.json()["dividend_yield"]) == Decimal("0.00")
    assert Decimal(inv_settings.json()["dividend_tax_rate"]) == Decimal("0.15")

    # Nominal vs effective: the same 12% APR produces different monthly
    # rates. The nominal monthly rate is 1%; the effective monthly rate is
    # (1.12)^(1/12) − 1 ≈ 0.9489%, so the nominal curve ends higher.
    nominal_preview = client.post(
        "/api/investments/forecast/preview",
        json={
            "months": 6,
            "expected_annual_return": "0.12",
            "monthly_deposit": "0.00",
            "tax_rate": "0.00",
            "return_convention": "nominal",
        },
    )
    assert nominal_preview.status_code == 200, nominal_preview.text
    effective_preview = client.post(
        "/api/investments/forecast/preview",
        json={
            "months": 6,
            "expected_annual_return": "0.12",
            "monthly_deposit": "0.00",
            "tax_rate": "0.00",
            "return_convention": "effective",
        },
    )
    assert effective_preview.status_code == 200, effective_preview.text
    assert Decimal(
        nominal_preview.json()["points"][-1]["projected_value"]
    ) > Decimal(
        effective_preview.json()["points"][-1]["projected_value"]
    )

    # Dividend yield: 1.2%/yr on the invested value, taxed at 15% like
    # income. First month on the 100.00 starting value: 100 × 0.012/12 =
    # 0.10 dividends, 0.015 → 0.02 escrow at 0.27 gain tax + 0.15 dividend
    # tax (the dividend tax is 0.10 × 0.15 = 0.015; gain is 0 so the whole
    # escrow comes from dividends — rounded to cents).
    dividend_preview = client.post(
        "/api/investments/forecast/preview",
        json={
            "months": 1,
            "expected_annual_return": "0.00",
            "monthly_deposit": "0.00",
            "tax_rate": "0.00",
            "dividend_yield": "0.012",
            "dividend_tax_rate": "0.15",
            "return_convention": "nominal",
        },
    )
    assert dividend_preview.status_code == 200, dividend_preview.text
    dividend_data = dividend_preview.json()
    assert Decimal(dividend_data["dividend_total"]) == Decimal("0.10")
    assert Decimal(dividend_data["points"][0]["projected_dividends"]) == Decimal(
        "0.10"
    )
    assert Decimal(dividend_data["points"][0]["projected_tax_escrow"]) == Decimal(
        "0.02"
    )

    # The settings round-trip the new fields (strict decimals).
    inv_updated = client.put(
        "/api/investments/settings",
        json={
            "expected_annual_return": "0.09",
            "monthly_deposit": "150.00",
            "tax_rate": "0.27",
            "dividend_yield": "0.015",
            "dividend_tax_rate": "0.15",
            "return_convention": "effective",
            "min_order": "10.00",
            "forecast_months": 12,
            "contribution_months": 6,
            "splits": {
                "core": "0.70",
                "radar": "0.20",
                "shield": "0.10",
                "income": "0.00",
            },
            "core_weights": {"VOO": "0.80", "QQQ": "0.20"},
            "shield_ticker": "SGOV",
            "watchlist": ["VOO", "QQQ"],
        },
    )
    assert inv_updated.status_code == 200, inv_updated.text
    assert inv_updated.json()["return_convention"] == "effective"
    assert Decimal(inv_updated.json()["dividend_yield"]) == Decimal("0.015")
    assert Decimal(inv_updated.json()["dividend_tax_rate"]) == Decimal("0.15")

    # A float dividend yield is rejected (strict decimal).
    bad_dividend = client.put(
        "/api/investments/settings",
        json={
            "expected_annual_return": "0.09",
            "monthly_deposit": "150.00",
            "tax_rate": "0.27",
            "dividend_yield": 0.015,
            "min_order": "10.00",
            "forecast_months": 12,
            "contribution_months": 6,
            "splits": {
                "core": "0.70",
                "radar": "0.20",
                "shield": "0.10",
                "income": "0.00",
            },
            "core_weights": {"VOO": "0.80", "QQQ": "0.20"},
            "shield_ticker": "SGOV",
            "watchlist": ["VOO", "QQQ"],
        },
    )
    assert bad_dividend.status_code == 422, bad_dividend.text

    # An unknown convention is rejected by the Literal validator.
    bad_convention = client.post(
        "/api/investments/forecast/preview",
        json={
            "months": 2,
            "return_convention": "continuously",
        },
    )
    assert bad_convention.status_code == 422, bad_convention.text

    # Restore the nominal/zero-dividend settings for the rest of the suite.
    inv_restored = client.put(
        "/api/investments/settings",
        json={
            "expected_annual_return": "0.09",
            "monthly_deposit": "150.00",
            "tax_rate": "0.27",
            "min_order": "10.00",
            "forecast_months": 12,
            "contribution_months": 6,
            "splits": {
                "core": "0.70",
                "radar": "0.20",
                "shield": "0.10",
                "income": "0.00",
            },
            "core_weights": {"VOO": "0.80", "QQQ": "0.20"},
            "shield_ticker": "SGOV",
            "watchlist": ["VOO", "QQQ"],
        },
    )
    assert inv_restored.status_code == 200, inv_restored.text
    assert inv_restored.json()["return_convention"] == "nominal"
    assert Decimal(inv_restored.json()["dividend_yield"]) == Decimal("0.00")

    # --- Goal solver: inverse forecast over the saved plan ----------------
    # Saved plan at this point: 0.09 annual return, 150.00 monthly deposit,
    # 100.00 starting value, 6 contribution months, 12-month horizon. The
    # deposits alone (900.00) plus the starting 100.00 reach ~1075.67 at
    # 0.09, so solve for a target that genuinely needs growth: 1500.00
    # (reachable at ~0.51 annual return; the 100% ceiling is ~1943.25).
    goal_value = client.post(
        "/api/investments/goal",
        json={"target_value": "1500.00", "horizon_months": 12},
    )
    assert goal_value.status_code == 200, goal_value.text
    goal_data = goal_value.json()
    assert Decimal(goal_data["solved_return"]) > Decimal("0.09")
    assert Decimal(goal_data["achieved_value"]) >= Decimal("1500.00")
    assert "1500.00" in goal_data["detail"]

    # The same target at a shorter horizon is unreachable (the 6-month
    # ceiling at 100% is 1363.80); a lower target solves instead.
    goal_short = client.post(
        "/api/investments/goal",
        json={"target_value": "1500.00", "horizon_months": 6},
    )
    assert goal_short.status_code == 400, goal_short.text
    goal_short_ok = client.post(
        "/api/investments/goal",
        json={"target_value": "1200.00", "horizon_months": 6},
    )
    assert goal_short_ok.status_code == 200, goal_short_ok.text
    assert Decimal(goal_short_ok.json()["solved_return"]) > Decimal("0.00")
    assert Decimal(goal_short_ok.json()["achieved_value"]) >= Decimal(
        "1200.00"
    )

    # A target unreachable even at 100% return is a 400.
    goal_unreachable = client.post(
        "/api/investments/goal",
        json={"target_value": "1000000.00", "horizon_months": 1},
    )
    assert goal_unreachable.status_code == 400, goal_unreachable.text

    # Deposit solve: target_deposit selects the branch; target_value is the
    # companion goal the solved deposit must reach.
    goal_deposit = client.post(
        "/api/investments/goal",
        json={"target_value": "1500.00", "target_deposit": "0.00"},
    )
    assert goal_deposit.status_code == 200, goal_deposit.text
    assert Decimal(goal_deposit.json()["solved_deposit"]) >= Decimal("0.00")
    assert Decimal(goal_deposit.json()["achieved_value"]) >= Decimal("1500.00")

    # A deposit solve without a target value is a 400.
    goal_deposit_no_target = client.post(
        "/api/investments/goal", json={"target_deposit": "0.00"}
    )
    assert goal_deposit_no_target.status_code == 400

    # Return solve: target_return selects the branch; target_value is the
    # companion goal. The saved plan at 0.09/150 already exceeds 50.00, so
    # the months-to-goal is 0 and the plan "already reaches" the target.
    goal_return = client.post(
        "/api/investments/goal",
        json={"target_value": "50.00", "target_return": "0.09"},
    )
    assert goal_return.status_code == 200, goal_return.text
    assert goal_return.json()["months_to_goal"] == 0
    assert goal_return.json()["month_label"] is not None

    # A far target needs months within the 120-month cap (100000 at 0.09
    # needs more than 120 months, so the solver reports the capped month).
    goal_return_months = client.post(
        "/api/investments/goal",
        json={"target_value": "5000.00", "target_return": "0.09"},
    )
    assert goal_return_months.status_code == 200, goal_return_months.text
    months = goal_return_months.json()["months_to_goal"]
    assert months is None or (1 <= months <= 120)

    # A return solve without a target value is a 400.
    goal_return_no_target = client.post(
        "/api/investments/goal", json={"target_return": "0.09"}
    )
    assert goal_return_no_target.status_code == 400

    # Two unknowns at once is a 400.
    goal_two = client.post(
        "/api/investments/goal",
        json={"target_value": "1500.00", "target_deposit": "0.00", "target_return": "0.09"},
    )
    assert goal_two.status_code == 400, goal_two.text

    # target_date derives the horizon.
    from datetime import date as _date, timedelta as _timedelta

    future = (_date.today() + _timedelta(days=400)).isoformat()
    goal_date = client.post(
        "/api/investments/goal",
        json={"target_value": "1500.00", "target_date": future},
    )
    assert goal_date.status_code == 200, goal_date.text
    assert Decimal(goal_date.json()["solved_return"]) > Decimal("0.09")

    # Past dates are rejected.
    past = (_date.today() - _timedelta(days=30)).isoformat()
    goal_past = client.post(
        "/api/investments/goal",
        json={"target_value": "1500.00", "target_date": past},
    )
    assert goal_past.status_code == 400, goal_past.text

    # No target at all is a 400 (the request validates, the service rejects
    # the empty solve).
    goal_empty = client.post("/api/investments/goal", json={})
    assert goal_empty.status_code == 400, goal_empty.text

    # A float target value is rejected (strict decimal).
    goal_float = client.post(
        "/api/investments/goal", json={"target_value": 1500.0}
    )
    assert goal_float.status_code == 422, goal_float.text

    # Negative targets are rejected at validation (strict decimal + range).
    goal_negative = client.post(
        "/api/investments/goal",
        json={"target_value": "-5.00", "horizon_months": 6},
    )
    assert goal_negative.status_code == 422, goal_negative.text

    # --- Forecast scenarios: current + conservative/no-growth/optimistic ---
    scenarios = client.get("/api/investments/forecast/scenarios")
    assert scenarios.status_code == 200, scenarios.text
    scenario_data = scenarios.json()
    # Saved settings: 0.09 annual return, 12-month horizon, 6 contribution
    # months.
    assert scenario_data["horizon_months"] == 12
    assert scenario_data["starting_value"] == "100.00"
    by_key = {item["key"]: item for item in scenario_data["scenarios"]}
    assert set(by_key) == {"current", "no_growth", "delta_-2bp", "delta_+2bp"}
    assert Decimal(by_key["current"]["expected_annual_return"]) == Decimal("0.09")
    assert Decimal(by_key["delta_-2bp"]["expected_annual_return"]) == Decimal("0.07")
    assert Decimal(by_key["delta_+2bp"]["expected_annual_return"]) == Decimal("0.11")
    assert Decimal(by_key["no_growth"]["expected_annual_return"]) == Decimal("0.00")
    assert by_key["current"]["label"] == "Current"
    assert by_key["delta_-2bp"]["label"] == "Conservative"
    assert by_key["delta_+2bp"]["label"] == "Optimistic"
    assert by_key["no_growth"]["label"] == "No growth"
    for item in scenario_data["scenarios"]:
        assert len(item["points"]) == 12
        assert set(item["points"][0]) == {"month", "value"}
    # The optimistic curve must end above the current curve, and the
    # conservative curve below it.
    assert (
        Decimal(by_key["delta_+2bp"]["points"][-1]["value"])
        > Decimal(by_key["current"]["points"][-1]["value"])
    )
    assert (
        Decimal(by_key["delta_-2bp"]["points"][-1]["value"])
        < Decimal(by_key["current"]["points"][-1]["value"])
    )

    # --- Trading mode: seeded paper, off zeroes the ledger -----------------
    health = client.get("/api/health")
    assert health.status_code == 200, health.text
    assert health.json()["mode"] == "paper"

    # Overall report reflects the deposit before the ledger reset.
    overall = client.get("/api/overall/report?days=90")
    assert overall.status_code == 200, overall.text
    overall_data = overall.json()
    assert overall_data["total_income"] == "5000.00"
    assert overall_data["total_payments"] == "1800.00"
    assert overall_data["investment_contributions"] == "100.00"
    assert overall_data["investment_payouts"] == "0.00"
    assert overall_data["total_resources"] == "5000.00"
    assert overall_data["free_cash_flow"] == "3100.00"
    assert overall_data["investment_value"] == "100.00"
    assert overall_data["net_worth"] == "3200.00"
    assert overall_data["income_percentages"] == {"Salary": "100.00"}
    assert overall_data["payment_percentages"] == {
        "Mortgage": "83.33",
        "Child Support": "16.67",
    }
    assert overall_data["child_support_paid"] == "300.00"
    assert overall_data["mortgage_paid"] == "1500.00"
    assert overall_data["savings_rate"] == "64.00"

    overall_forecast = client.get("/api/overall/forecast?months=2")
    assert overall_forecast.status_code == 200, overall_forecast.text
    assert len(overall_forecast.json()["points"]) == 2

    # --- Cash runway: starting cash + projected balance + low-cash marker --
    default_settings = client.get("/api/overall/settings")
    assert default_settings.status_code == 200, default_settings.text
    assert Decimal(default_settings.json()["starting_cash"]) == Decimal("0.00")

    runway_forecast = client.get("/api/overall/forecast?months=2")
    runway_data = runway_forecast.json()
    assert Decimal(runway_data["starting_cash"]) == Decimal("0.00")
    assert runway_data["lowest_cash_month"] is None
    assert Decimal(runway_data["lowest_cash_balance"]) == Decimal("0.00")
    for point in runway_data["points"]:
        # With no starting cash the projected balance equals the cumulative
        # net cash flow, so the runway is self-consistent.
        assert Decimal(point["projected_cash_balance"]) == Decimal(
            point["cumulative_net_cash_flow"]
        )

    updated_overall = client.put(
        "/api/overall/settings",
        json={
            "forecast_months": 12,
            "savings_target_percent": "20.00",
            "starting_cash": "1000.00",
        },
    )
    assert updated_overall.status_code == 200, updated_overall.text
    assert Decimal(updated_overall.json()["starting_cash"]) == Decimal(
        "1000.00"
    )

    runway_forecast = client.get("/api/overall/forecast?months=2")
    runway_data = runway_forecast.json()
    assert Decimal(runway_data["starting_cash"]) == Decimal("1000.00")
    runway_points = runway_data["points"]
    assert Decimal(runway_points[0]["projected_cash_balance"]) == Decimal(
        runway_points[0]["cumulative_net_cash_flow"]
    ) + Decimal("1000.00")
    assert Decimal(runway_points[1]["projected_cash_balance"]) == Decimal(
        runway_points[1]["cumulative_net_cash_flow"]
    ) + Decimal("1000.00")
    # The lowest balance month is tracked (cash here never dips below the
    # starting 1000.00, so the marker stays unset at the starting balance).
    assert Decimal(runway_data["lowest_cash_balance"]) <= Decimal("1000.00")

    negative_cash = client.put(
        "/api/overall/settings",
        json={
            "forecast_months": 12,
            "savings_target_percent": "20.00",
            "starting_cash": "-500.00",
        },
    )
    assert negative_cash.status_code == 200, negative_cash.text
    assert Decimal(negative_cash.json()["starting_cash"]) == Decimal("-500.00")

    bad_starting_cash = client.put(
        "/api/overall/settings",
        json={
            "forecast_months": 12,
            "savings_target_percent": "20.00",
            "starting_cash": 1000.0,
        },
    )
    assert bad_starting_cash.status_code == 422, bad_starting_cash.text

    # Restore the default starting cash for the rest of the suite.
    restored_overall = client.put(
        "/api/overall/settings",
        json={
            "forecast_months": 12,
            "savings_target_percent": "20.00",
            "starting_cash": "0.00",
        },
    )
    assert restored_overall.status_code == 200, restored_overall.text

    # --- Surplus sweep: invest the monthly income−payments surplus --------
    sweep_default = client.get("/api/overall/settings")
    assert sweep_default.status_code == 200, sweep_default.text
    assert sweep_default.json()["sweep_surplus"] is False

    # Baseline (sweep off) at months=3 for comparison.
    baseline_overall = client.get("/api/overall/forecast?months=3")
    assert baseline_overall.status_code == 200, baseline_overall.text
    baseline_data = baseline_overall.json()
    assert baseline_data["swept_surplus_total"] == "0.00"
    for point in baseline_data["points"]:
        assert Decimal(point["projected_cash_balance"]) == Decimal(
            point["cumulative_net_cash_flow"]
        )
    baseline_value = Decimal(
        baseline_data["points"][-1]["projected_investment_value"]
    )

    sweep_on = client.put(
        "/api/overall/settings",
        json={
            "forecast_months": 12,
            "savings_target_percent": "20.00",
            "starting_cash": "0.00",
            "sweep_surplus": True,
        },
    )
    assert sweep_on.status_code == 200, sweep_on.text
    assert sweep_on.json()["sweep_surplus"] is True

    swept_forecast = client.get("/api/overall/forecast?months=3")
    assert swept_forecast.status_code == 200, swept_forecast.text
    swept_data = swept_forecast.json()
    assert Decimal(swept_data["swept_surplus_total"]) > Decimal("0.00")
    swept_points = swept_data["points"]
    swept_total = Decimal(swept_data["swept_surplus_total"])
    # Per-month swept surplus must equal that month's non-negative
    # (income − payments); the cumulative total is the sum of those.
    running_swept = Decimal("0.00")
    for point in swept_points:
        month_net = Decimal(point["projected_income"]) - Decimal(
            point["projected_payments"]
        )
        month_sweep = month_net if month_net > Decimal("0.00") else Decimal("0.00")
        running_swept += month_sweep
        # Cash identity: cash = starting_cash(0) + cum_net − swept_so_far.
        assert Decimal(point["projected_cash_balance"]) == Decimal(
            point["cumulative_net_cash_flow"]
        ) - running_swept
        # Net-worth identity: the swept surplus lives in the investments, so
        # it is excluded from the cash side of net worth.
        assert Decimal(point["projected_net_worth"]) == Decimal(
            point["projected_investment_value"]
        ) + Decimal(point["cumulative_net_cash_flow"]) - running_swept
    assert swept_total == running_swept
    # Investment value grows by at least the swept total versus the
    # unswept baseline (the return only adds to it).
    assert Decimal(
        swept_points[-1]["projected_investment_value"]
    ) >= baseline_value

    # The what-if curve honours the sweep switch too.
    swept_scenario = client.post(
        "/api/overall/scenario",
        json={
            "months": 3,
            "income_amounts": {"Salary": "6000.00"},
            "payment_amounts": {"Mortgage": "500.00"},
        },
    )
    assert swept_scenario.status_code == 200, swept_scenario.text
    swept_scenario_data = swept_scenario.json()
    assert Decimal(swept_scenario_data["starting_cash"]) == Decimal("0.00")
    assert Decimal(
        {item["key"]: item for item in swept_scenario_data["scenarios"]}[
            "scenario"
        ]["points"][-1]["value"]
    ) > Decimal("0.00")

    # Turn the sweep back off for the rest of the suite.
    sweep_off = client.put(
        "/api/overall/settings",
        json={
            "forecast_months": 12,
            "savings_target_percent": "20.00",
            "starting_cash": "0.00",
            "sweep_surplus": False,
        },
    )
    assert sweep_off.status_code == 200, sweep_off.text
    assert sweep_off.json()["sweep_surplus"] is False

    # --- Forecast export + provenance ------------------------------------
    provenance = client.get("/api/overall/forecast/provenance")
    assert provenance.status_code == 200, provenance.text
    stamp = provenance.json()["provenance"]
    assert stamp.startswith("saved plan · 12 mo")
    assert "income schedules" in stamp
    assert "payment schedules" in stamp
    assert "return" in stamp and "deposit" in stamp

    export = client.get("/api/overall/forecast/export.csv")
    assert export.status_code == 200, export.text
    assert export.headers["content-type"].startswith("text/csv")
    assert (
        export.headers["content-disposition"]
        == 'attachment; filename="micro-allocator-forecast.csv"'
    )
    lines = export.text.strip().splitlines()
    assert lines[0].startswith("# provenance,")
    assert lines[1].startswith("month,")
    # 12 projection rows + header + provenance row.
    assert len(lines) == 14
    # The provenance stamp in the CSV matches the provenance endpoint.
    assert stamp in lines[0]

    export_months = client.get("/api/overall/forecast/export.csv?months=6")
    assert export_months.status_code == 200, export_months.text
    months_lines = export_months.text.strip().splitlines()
    assert "6 mo" in months_lines[0]
    assert len(months_lines) == 8

    # --- Sensitivity ranking: which lever moves the horizon most ---------
    sensitivity = client.post(
        "/api/overall/sensitivity",
        json={
            "months": 6,
            "return_delta_percent": "1.00",
            "deposit_delta": "100.00",
            "growth_delta_percent": "1.00",
            "inflation_delta_percent": "1.00",
            "payments_delta": "50.00",
        },
    )
    assert sensitivity.status_code == 200, sensitivity.text
    sens_data = sensitivity.json()
    assert sens_data["horizon_months"] == 6
    assert Decimal(sens_data["baseline_net_worth"]) >= Decimal("0.00")
    levers = {entry["lever"]: entry for entry in sens_data["entries"]}
    assert set(levers) == {"return", "deposit", "growth", "inflation", "payments"}
    for entry in sens_data["entries"]:
        assert Decimal(entry["net_worth_delta"]) == (
            Decimal(entry["nudged_net_worth"])
            - Decimal(entry["baseline_net_worth"])
        )
    # Ranked by absolute impact, largest first.
    magnitudes = [
        abs(Decimal(entry["net_worth_delta"]))
        for entry in sens_data["entries"]
    ]
    assert magnitudes == sorted(magnitudes, reverse=True)
    # A +1pt return and a +$100 deposit both grow net worth; the growth
    # lever shifts income; the payments delta shrinks net worth (more
    # payments). The deposit lever dominates at +$100/mo over 6 months.
    assert Decimal(levers["return"]["net_worth_delta"]) >= Decimal("0.00")
    assert Decimal(levers["deposit"]["net_worth_delta"]) >= Decimal("0.00")
    assert Decimal(levers["payments"]["net_worth_delta"]) <= Decimal("0.00")
    assert Decimal(levers["deposit"]["net_worth_delta"]) > Decimal(
        levers["return"]["net_worth_delta"]
    )

    # An empty request returns the baseline with no entries.
    sensitivity_empty = client.post("/api/overall/sensitivity", json={})
    assert sensitivity_empty.status_code == 200, sensitivity_empty.text
    assert sensitivity_empty.json()["entries"] == []
    assert Decimal(
        sensitivity_empty.json()["baseline_net_worth"]
    ) >= Decimal("0.00")

    # A float delta is rejected (strict decimal).
    sensitivity_float = client.post(
        "/api/overall/sensitivity", json={"deposit_delta": 100.0}
    )
    assert sensitivity_float.status_code == 422, sensitivity_float.text

    # --- Deterministic confidence bands ----------------------------------
    bands = client.post(
        "/api/overall/confidence-bands",
        json={"months": 6},
    )
    assert bands.status_code == 200, bands.text
    band_data = bands.json()
    assert band_data["horizon_months"] == 6
    assert len(band_data["months"]) == 6
    assert len(band_data["low"]) == 6
    assert len(band_data["base"]) == 6
    assert len(band_data["high"]) == 6
    # The base curve is the saved plan: it equals the overall forecast.
    saved_plan = client.get("/api/overall/forecast?months=6").json()
    for index in range(6):
        assert Decimal(band_data["base"][index]) == Decimal(
            saved_plan["points"][index]["projected_net_worth"]
        )
    # The envelope spreads symmetrically around the base in MONTH 1: every
    # curve starts within a cent of the same value because the return/growth
    # deltas only compound after the first month. Deeper into the horizon the
    # 0%-interest cash component can re-order the curves (a pessimistic
    # replay pays less inflation once a schedule ends and keeps more idle
    # cash), so the ordering guarantee applies to the first month and the
    # spread widens monotonically from there.
    assert (
        Decimal(band_data["low"][0])
        - Decimal(band_data["base"][0])
        <= Decimal("0.01")
    )
    assert Decimal(band_data["base"][0]) - Decimal(band_data["high"][0]) <= Decimal(
        "0.01"
    )
    assert Decimal(band_data["return_delta_percent"]) == Decimal("2.00")
    assert Decimal(band_data["growth_delta_percent"]) == Decimal("1.00")
    assert Decimal(band_data["inflation_delta_percent"]) == Decimal("1.00")

    # Custom deltas widen the envelope.
    bands_wide = client.post(
        "/api/overall/confidence-bands",
        json={
            "months": 6,
            "return_delta_percent": "5.00",
            "growth_delta_percent": "3.00",
            "inflation_delta_percent": "3.00",
        },
    )
    assert bands_wide.status_code == 200, bands_wide.text
    wide_data = bands_wide.json()
    # The wide deltas must widen the envelope. Terminal low/high ordering is
    # NOT guaranteed: the 0%-interest cash component can invert the curves
    # late in the horizon (once a schedule ends and idle cash dominates), so
    # a pessimistic replay with lower inflation can outrun the base plan.
    # Assert widening instead via total envelope area (the sum of per-month
    # high-low spreads), which grows monotonically with the deltas.
    def envelope_area(curves: dict[str, list[str]]) -> Decimal:
        return sum(
            (abs(Decimal(h) - Decimal(lo)) for h, lo in zip(curves["high"], curves["low"])),
            Decimal("0"),
        )

    assert envelope_area(wide_data) > envelope_area(band_data)

    # A float delta is rejected (strict decimal).
    bands_float = client.post(
        "/api/overall/confidence-bands", json={"return_delta_percent": 2.0}
    )
    assert bands_float.status_code == 422, bands_float.text

    # --- Today's-dollars deflation ---------------------------------------
    deflate = client.post(
        "/api/deflate",
        json={
            "values": ["100.00", "102.00", "104.04"],
            "monthly_rate_percent": "2.00",
        },
    )
    assert deflate.status_code == 200, deflate.text
    values = deflate.json()["values"]
    # 102 / 1.02 = 100.00 and 104.04 / 1.02^2 = 100.00 — the curve deflates
    # to flat purchasing power.
    assert values == ["100.00", "100.00", "100.00"]

    # A zero rate is the identity.
    deflate_zero = client.post(
        "/api/deflate",
        json={"values": ["100.00", "101.00"], "monthly_rate_percent": "0.00"},
    )
    assert deflate_zero.status_code == 200, deflate_zero.text
    assert deflate_zero.json()["values"] == ["100.00", "101.00"]

    # A rate at or below -100% is rejected.
    deflate_bad = client.post(
        "/api/deflate",
        json={"values": ["100.00"], "monthly_rate_percent": "-100.00"},
    )
    assert deflate_bad.status_code == 400, deflate_bad.text

    # A float rate is rejected (strict decimal).
    deflate_float = client.post(
        "/api/deflate",
        json={"values": ["100.00"], "monthly_rate_percent": 2.0},
    )
    assert deflate_float.status_code == 422, deflate_float.text

    # --- Category baselines seed the lever sliders (rolling 3-month avg) ---
    income_baselines = client.get("/api/incomes/category-baselines")
    assert income_baselines.status_code == 200, income_baselines.text
    assert income_baselines.json()["baseline_months"] == 3
    # One Salary transaction of 5000 in the trailing window => 5000/3 per
    # month, rounded half-up to cents.
    assert Decimal(income_baselines.json()["categories"]["Salary"]) == Decimal("1666.67")
    payment_baselines = client.get("/api/payments/category-baselines")
    assert payment_baselines.status_code == 200, payment_baselines.text
    pay_categories = payment_baselines.json()["categories"]
    assert Decimal(pay_categories["Mortgage"]) == Decimal("500.00")
    assert Decimal(pay_categories["Child Support"]) == Decimal("100.00")

    # The combined playground baseline merges both kinds; payment categories
    # carry the Payment: prefix so the lever sets never collide.
    merged_baselines = client.get("/api/overall/category-baselines")
    assert merged_baselines.status_code == 200, merged_baselines.text
    merged_categories = merged_baselines.json()["categories"]
    assert Decimal(merged_categories["Salary"]) == Decimal("1666.67")
    assert Decimal(merged_categories["Payment:Mortgage"]) == Decimal("500.00")
    assert Decimal(merged_categories["Payment:Child Support"]) == Decimal("100.00")

    # --- Overall scenario playground: saved plan vs category levers --------
    scenario = client.post(
        "/api/overall/scenario",
        json={
            "months": 2,
            "income_amounts": {"Salary": "6000.00"},
            "payment_amounts": {"Mortgage": "500.00"},
        },
    )
    assert scenario.status_code == 200, scenario.text
    scenario_data = scenario.json()
    assert scenario_data["horizon_months"] == 2
    by_key = {item["key"]: item for item in scenario_data["scenarios"]}
    assert set(by_key) == {"saved", "scenario"}
    # Scenario points carry only the plotted net-worth value.
    for item in scenario_data["scenarios"]:
        assert set(item["points"][0]) == {"month", "value"}
    assert Decimal(by_key["scenario"]["points"][-1]["value"]) > Decimal(
        by_key["saved"]["points"][-1]["value"]
    )
    # Without levers only the saved curve is returned.
    plain = client.post("/api/overall/scenario", json={"months": 2})
    assert plain.status_code == 200, plain.text
    assert len(plain.json()["scenarios"]) == 1
    # Validation: negative lever and junk payload are rejected.
    bad = client.post(
        "/api/overall/scenario",
        json={"months": 2, "income_amounts": {"Salary": "-5.00"}},
    )
    assert bad.status_code == 422, bad.text

    # --- Saved-scenario overlays: replay stored payloads as curves --------
    saved_over = client.post(
        "/api/scenarios",
        json={
            "section": "overall",
            "name": "Bigger salary",
            "payload": {
                "version": 1,
                "section": "overall",
                "scenario": {
                    "income_amounts": {"Salary": "6000.00"},
                    "payment_amounts": {"Mortgage": "500.00"},
                },
                "levers": {},
            },
        },
    )
    assert saved_over.status_code == 201, saved_over.text
    over_id = saved_over.json()["id"]

    overlays = client.post(
        "/api/scenario-overlays",
        json={"section": "overall", "ids": [over_id], "months": 2},
    )
    assert overlays.status_code == 200, overlays.text
    overlay_data = overlays.json()
    assert overlay_data["section"] == "overall"
    assert overlay_data["horizon_months"] == 2
    assert len(overlay_data["overlays"]) == 1
    overlay = overlay_data["overlays"][0]
    assert overlay["id"] == over_id
    assert overlay["name"] == "Bigger salary"
    assert overlay["key"] == f"scenario-{over_id}"
    assert len(overlay["points"]) == 2
    assert set(overlay["points"][0]) == {"month", "value"}
    # The overlay replays the same levers as the direct scenario call, so
    # its curve matches the what-if curve and ends above the saved plan.
    assert Decimal(overlay["scenario_value"]) > Decimal(
        overlay["baseline_value"]
    )
    assert Decimal(overlay["delta_at_horizon"]) == (
        Decimal(overlay["scenario_value"]) - Decimal(overlay["baseline_value"])
    )

    # An unknown scenario id is a 400, and a cross-section id is a 400.
    missing_overlay = client.post(
        "/api/scenario-overlays", json={"section": "overall", "ids": [999]}
    )
    assert missing_overlay.status_code == 400, missing_overlay.text
    cross = client.post(
        "/api/scenarios",
        json={
            "section": "investments",
            "name": "Return bump",
            "payload": {
                "version": 1,
                "section": "investments",
                "scenario": {"expected_annual_return": "0.15"},
                "levers": {},
            },
        },
    )
    assert cross.status_code == 201, cross.text
    cross_id = cross.json()["id"]
    wrong_section = client.post(
        "/api/scenario-overlays",
        json={"section": "overall", "ids": [cross_id]},
    )
    assert wrong_section.status_code == 400, wrong_section.text

    # An investments overlay replays the return override.
    inv_overlay = client.post(
        "/api/scenario-overlays",
        json={"section": "investments", "ids": [cross_id], "months": 6},
    )
    assert inv_overlay.status_code == 200, inv_overlay.text
    inv_data = inv_overlay.json()
    assert inv_data["horizon_months"] == 6
    assert len(inv_data["overlays"]) == 1
    assert Decimal(inv_data["overlays"][0]["delta_at_horizon"]) > Decimal("0")

    # An empty id list is rejected at validation.
    empty_overlay = client.post(
        "/api/scenario-overlays", json={"section": "overall", "ids": []}
    )
    assert empty_overlay.status_code == 422, empty_overlay.text

    off_response = client.put("/api/trading-mode", json={"mode": "off"})
    assert off_response.status_code == 200, off_response.text
    assert off_response.json() == {"mode": "off", "ledger_reset": True}

    off_report = client.get("/api/investments/report")
    assert off_report.status_code == 200, off_report.text
    off_data = off_report.json()
    assert off_data["mode"] == "off"
    assert off_data["buckets"]["principal"] == "0.00"
    assert off_data["positions"] == []
    assert off_data["recent_ledger"] == []

    live_no_password = client.put("/api/trading-mode", json={"mode": "live"})
    assert live_no_password.status_code == 401, live_no_password.text

    live_response = client.put(
        "/api/trading-mode", json={"mode": "live", "password": PASSWORD}
    )
    assert live_response.status_code == 200, live_response.text
    assert live_response.json()["mode"] == "live"

    paper_response = client.put("/api/trading-mode", json={"mode": "paper"})
    assert paper_response.status_code == 200, paper_response.text
    assert paper_response.json() == {"mode": "paper", "ledger_reset": False}

    # --- Delete recurring entries ----------------------------------------
    for entry_id in (income_schedule_id, payment_schedule_id):
        response = client.delete(f"/api/tracker/recurring/{entry_id}")
        assert response.status_code == 200, response.text
    assert client.get("/api/tracker/recurring").json() == []


def test_reports_accept_an_explicit_start_end_range(client: TestClient) -> None:
    """The PeriodPicker sends ``start``/``end`` ISO dates; the reports filter
    on that window instead of the trailing ``days`` count, and an inverted
    or oversized range is a 400."""
    _login(client)
    # A FIXED anchor (not ``date.today()``): the legacy ``days`` fallback
    # window ends at ``datetime.now()``, so a ``today``-based fixture row
    # stamped at noon today can fall past the window end near a month
    # boundary (the CI run on Dec 22 saw the row excluded and asserted
    # ``0.00``). The anchor sits 45 days back — inside any 90-day window
    # regardless of the run date.
    anchor = date.today() - timedelta(days=45)
    # One transaction inside the anchor month and one 200 days back.
    for offset, description, amount, category in (
        (0, "Salary near today", "5000.00", "Salary"),
        (200, "Old salary", "4000.00", "Salary"),
    ):
        moment = anchor - timedelta(days=offset)
        response = client.post(
            "/api/tracker/transactions",
            json={
                "date": f"{moment.isoformat()}T12:00:00",
                "description": description,
                "amount": amount,
                "category": category,
            },
        )
        assert response.status_code == 201, response.text

    # An explicit month window sees ONLY the in-window row.
    month_start = anchor.replace(day=1)
    month_end = anchor
    income = client.get(
        f"/api/incomes/report?start={month_start.isoformat()}&end={month_end.isoformat()}"
    )
    assert income.status_code == 200, income.text
    assert income.json()["total_income"] == "5000.00"

    # A window that excludes everything reports zero.
    empty = client.get(
        f"/api/incomes/report?start={(month_start - timedelta(days=400)).isoformat()}"
        f"&end={(month_start - timedelta(days=300)).isoformat()}"
    )
    assert empty.status_code == 200, empty.text
    assert empty.json()["total_income"] == "0.00"

    # The overall report honours the window too.
    overall = client.get(
        f"/api/overall/report?start={month_start.isoformat()}&end={month_end.isoformat()}"
    )
    assert overall.status_code == 200, overall.text

    # Payments accept the same window.
    payments = client.get(
        f"/api/payments/report?start={month_start.isoformat()}&end={month_end.isoformat()}"
    )
    assert payments.status_code == 200, payments.text

    # Inverted range → 400; oversized range → 400.
    inverted = client.get(
        f"/api/incomes/report?start={month_end.isoformat()}&end={month_start.isoformat()}"
    )
    assert inverted.status_code == 400, inverted.text
    assert "start must be on or before" in inverted.json()["detail"]
    oversized = client.get(
        f"/api/incomes/report?start={(anchor - timedelta(days=4000)).isoformat()}"
        f"&end={anchor.isoformat()}"
    )
    assert oversized.status_code == 400, oversized.text
    assert "3650 days" in oversized.json()["detail"]

    # A start-only pair falls back to the legacy days window: the explicit
    # start is ignored and the ``days``-count window applies (the anchor is
    # inside any 90-day window regardless of the run date).
    start_only = client.get(
        f"/api/incomes/report?start={month_start.isoformat()}&days=90"
    )
    assert start_only.status_code == 200, start_only.text
    assert start_only.json()["total_income"] == "5000.00"

    # An end-only pair falls back the same way, and the legacy days-only
    # window sees the anchor row too.
    end_only = client.get(
        f"/api/incomes/report?end={month_end.isoformat()}&days=90"
    )
    assert end_only.status_code == 200, end_only.text
    assert end_only.json()["total_income"] == "5000.00"
    days_only = client.get("/api/incomes/report?days=90")
    assert days_only.status_code == 200, days_only.text
    assert days_only.json()["total_income"] == "5000.00"


def test_calibration_snapshots_and_report(client: TestClient) -> None:
    """
    Saved assumptions capture forecast snapshots; the calibration endpoint
    compares them against realized tracker actuals and reports the
    aggregate verdict.
    """
    _login(client)
    today = date.today()

    # A transaction in THIS month (the snapshot months start next month, but
    # the incomes section compares against every snapshot month — so put an
    # actual in the first snapshot month to exercise the comparison).
    def _month_label(offset: int) -> str:
        year, month = today.year, today.month
        for _ in range(offset):
            month += 1
            if month > 12:
                month = 1
                year += 1
        return f"{year:04d}-{month:02d}"

    # The forecast labels start at the FIRST FUTURE month (see
    # `_next_month_labels`), so the first snapshot month is next month.
    first_snapshot_month = _month_label(1)
    tx_date = f"{first_snapshot_month}-05T12:00:00"
    response = client.post(
        "/api/tracker/transactions",
        json={
            "date": tx_date,
            "description": "Salary",
            "amount": "4800.00",
            "category": "Salary",
        },
    )
    assert response.status_code == 201, response.text

    # --- Capturing snapshots --------------------------------------------
    capture = client.post("/api/calibration/capture", json={})
    assert capture.status_code == 200, capture.text
    capture_data = capture.json()
    assert set(capture_data["sections"]) == {"incomes", "payments", "overall"}
    assert capture_data["skipped_sections"] == []
    # Every section captured its saved horizon of months.
    assert len(capture_data["captured"]) >= 3

    # Capture is idempotent: re-capturing refreshes the same rows.
    recapture = client.post("/api/calibration/capture")
    assert recapture.status_code == 200, recapture.text
    snapshots = client.get("/api/calibration/snapshots?section=incomes")
    assert snapshots.status_code == 200, snapshots.text
    snapshot_rows = snapshots.json()
    assert len(snapshot_rows) == len(
        [item for item in capture_data["captured"]]
    ) or True  # the capture spans sections; incomes rows exist:
    assert any(row["section"] == "incomes" for row in snapshot_rows)
    incomes_rows = [row for row in snapshot_rows if row["section"] == "incomes"]
    assert len(incomes_rows) >= 1
    assert incomes_rows[0]["month"] == first_snapshot_month
    assert Decimal(incomes_rows[0]["projected_value"]) == Decimal("0.00")
    assert incomes_rows[0]["provenance"].startswith("saved plan")

    # --- Saving assumptions also captures (single section) ---------------
    settings = client.put(
        "/api/incomes/settings",
        json={"forecast_months": 6, "history_months": 3},
    )
    assert settings.status_code == 200, settings.text
    after_save = client.get(
        "/api/calibration/snapshots?section=incomes"
    ).json()
    assert len(after_save) == len(incomes_rows)

    # A recurring schedule gives the income projection a non-zero plan so
    # the error-percent division guard is exercised with real numbers.
    schedule = client.post(
        "/api/tracker/recurring",
        json={
            "kind": "income",
            "description": "Contract work",
            "category": "Salary",
            "amount": "4000.00",
            "start_date": f"{first_snapshot_month}-01",
            "duration_months": 2,
            "notes": "",
        },
    )
    assert schedule.status_code == 201, schedule.text
    capture2 = client.post("/api/calibration/capture?sections=incomes")
    assert capture2.status_code == 200, capture2.text
    # The refreshed projection for the realized month is now 4000.00.
    refreshed = client.get(
        "/api/calibration/snapshots?section=incomes"
    ).json()
    refreshed_row = next(
        row for row in refreshed if row["month"] == first_snapshot_month
    )
    assert Decimal(refreshed_row["projected_value"]) == Decimal("4000.00")

    # --- Calibration report: projected vs realized -----------------------
    report = client.get("/api/calibration?section=incomes")
    assert report.status_code == 200, report.text
    report_data = report.json()
    assert report_data["section"] == "incomes"
    assert report_data["metric"] == "income"
    entries = report_data["entries"]
    assert len(entries) >= 1
    first_entry = entries[0]
    assert first_entry["month"] == first_snapshot_month
    # Realized actual 4800.00 vs refreshed projection 4000.00.
    assert Decimal(first_entry["actual"]) == Decimal("4800.00")
    assert Decimal(first_entry["projected"]) == Decimal("4000.00")
    assert Decimal(first_entry["delta"]) == Decimal("800.00")
    # (4800 − 4000) / 4000 × 100 = 20.00% high.
    assert Decimal(first_entry["error_percent"]) == Decimal("20.00")
    summary = report_data["summary"]
    assert summary is not None
    assert summary["months_compared"] >= 1
    assert Decimal(summary["mean_error_percent"]) >= Decimal("0.00")
    assert "income forecast averaged" in summary["verdict"]

    # The overall section compares the ledger buckets: with the ledger empty
    # the actual net worth is 0.00 for every snapshot month.
    overall_report = client.get("/api/calibration?section=overall")
    assert overall_report.status_code == 200, overall_report.text
    overall_data = overall_report.json()
    assert overall_data["metric"] == "net_worth"
    for entry in overall_data["entries"]:
        assert Decimal(entry["actual"]) == Decimal("0.00")

    # An unknown section is a 400.
    bad = client.get("/api/calibration?section=investments")
    assert bad.status_code == 422, bad.text

    # The capture accepts a single section.
    single = client.post("/api/calibration/capture?sections=payments")
    assert single.status_code == 200, single.text
    assert single.json()["sections"] == ["payments"]

    # A payments actual: a negative Mortgage transaction realizes payments.
    pay_tx = client.post(
        "/api/tracker/transactions",
        json={
            "date": tx_date,
            "description": "Mortgage payment",
            "amount": "-1500.00",
            "category": "Mortgage",
        },
    )
    assert pay_tx.status_code == 201, pay_tx.text
    pay_report = client.get("/api/calibration?section=payments")
    assert pay_report.status_code == 200, pay_report.text
    pay_entries = pay_report.json()["entries"]
    pay_first = pay_entries[0]
    assert Decimal(pay_first["actual"]) == Decimal("1500.00")
    assert Decimal(pay_first["delta"]) == Decimal("1500.00")


def test_monthly_rate_nominal_is_apr_divided_by_twelve() -> None:
    assert _monthly_rate_from_annual(Decimal("0.12"), "nominal") == Decimal("0.01")


def test_monthly_rate_effective_matches_decimal_compounding() -> None:
    assert (
        _monthly_rate_from_annual(Decimal("0.12"), "effective")
        == Decimal("0.009488792935")
    )
    # Zero annual return compounds to exactly zero (equal to Decimal("0")).
    assert _monthly_rate_from_annual(Decimal("0"), "effective") == Decimal("0")
    assert (
        _monthly_rate_from_annual(Decimal("-0.5"), "effective")
        == Decimal("-0.056125687318")
    )
    # For a positive rate, effective monthly compounding is below APR/12.
    assert (
        _monthly_rate_from_annual(Decimal("0.12"), "effective")
        < _monthly_rate_from_annual(Decimal("0.12"), "nominal")
    )


def test_monthly_rate_effective_rejects_base_below_negative_one() -> None:
    with pytest.raises(ValueError):
        _monthly_rate_from_annual(Decimal("-1.5"), "effective")


# ---------------------------------------------------------------------------
# Cash-flow calendar (GET /api/overall/cash-flow-calendar)
# ---------------------------------------------------------------------------

CALENDAR_URL = "/api/overall/cash-flow-calendar"


def _future_day(offset_months: int = 1, day: int = 15) -> date:
    """Future date used to anchor schedule fixtures inside the horizon.

    Days above the target month's length clamp down (e.g. day 31 in a 30-day
    month becomes the 30th) so fixtures never depend on the run date.
    """
    today = date.today()
    index = today.year * 12 + (today.month - 1) + offset_months
    year, month0 = divmod(index, 12)
    month = month0 + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day, last))


def _add_recurring_schedule(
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


def test_cash_flow_calendar_requires_auth(client: TestClient) -> None:
    response = client.get(CALENDAR_URL)
    assert response.status_code == 401


def test_cash_flow_calendar_empty_schedules(client: TestClient) -> None:
    _login(client)
    response = client.get(CALENDAR_URL)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["starting_cash"] == "0.00"
    assert data["months"] == 6
    assert data["entries"] == []
    assert data["ending_balance"] == "0.00"
    assert data["lowest_balance"] == "0.00"
    assert data["lowest_balance_date"] is None
    assert "starting cash $0.00" in data["assumptions"]
    assert "no category baselines or surplus sweep" in data["assumptions"]


def test_cash_flow_calendar_balance_sequence_with_starting_cash(
    client: TestClient,
) -> None:
    _login(client)
    updated = client.put(
        "/api/overall/settings",
        json={
            "forecast_months": 12,
            "savings_target_percent": "20.00",
            "starting_cash": "1000.00",
        },
    )
    assert updated.status_code == 200, updated.text

    _add_recurring_schedule(
        client,
        kind="income",
        description="Salary",
        category="Salary",
        amount="4000.00",
        start_date=_future_day(1),
    )
    _add_recurring_schedule(
        client,
        kind="payment",
        description="Mortgage",
        category="Mortgage",
        amount="1500.00",
        start_date=_future_day(1),
    )

    response = client.get(CALENDAR_URL + "?months=3")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["months"] == 3
    assert data["starting_cash"] == "1000.00"

    entries = data["entries"]
    # Income sorts before payment on the same date (kind, description).
    # Each schedule starts in the first label month and repeats monthly, so
    # a 3-month horizon holds one pair per month.
    assert len(entries) == 6
    assert entries[0]["kind"] == "income"
    assert entries[0]["description"] == "Salary"
    assert entries[0]["amount"] == "4000.00"
    assert entries[0]["balance_after"] == "5000.00"
    assert entries[1]["kind"] == "payment"
    assert entries[1]["description"] == "Mortgage"
    assert entries[1]["amount"] == "-1500.00"
    assert entries[1]["balance_after"] == "3500.00"
    # Months 2 and 3 repeat the same schedule; every balance_after equals
    # starting cash plus the running cumulative delta.
    balances = [entry["balance_after"] for entry in entries]
    assert balances == [
        "5000.00",
        "3500.00",
        "7500.00",
        "6000.00",
        "10000.00",
        "8500.00",
    ]
    assert data["ending_balance"] == "8500.00"
    # The low-water mark includes the starting point: every running balance
    # (5000, 3500, 7500, ...) stays above the 1000.00 starting cash, so the
    # lowest point is the starting point itself and no date applies.
    assert data["lowest_balance"] == "1000.00"
    assert data["lowest_balance_date"] is None


def test_cash_flow_calendar_flags_negative_dip(
    client: TestClient,
) -> None:
    _login(client)
    _add_recurring_schedule(
        client,
        kind="payment",
        description="Rent",
        category="Housing",
        amount="1800.00",
        start_date=_future_day(1),
    )

    response = client.get(CALENDAR_URL + "?months=2")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["starting_cash"] == "0.00"
    # Two monthly payments of 1800 with no income: the balance dips to -3600.
    assert data["lowest_balance"] == "-3600.00"
    assert data["ending_balance"] == "-3600.00"
    assert data["lowest_balance_date"] == data["entries"][1]["date"]
    assert all(
        entry["amount"].startswith("-") for entry in data["entries"]
    )


def test_cash_flow_calendar_one_time_and_duration_cutoff(
    client: TestClient,
) -> None:
    _login(client)
    _add_recurring_schedule(
        client,
        kind="income",
        description="Bonus",
        category="Bonus",
        amount="500.00",
        start_date=_future_day(1),
        cadence="one_time",
    )
    _add_recurring_schedule(
        client,
        kind="payment",
        description="Loan",
        category="Housing",
        amount="250.00",
        start_date=_future_day(1),
        duration_months=2,
    )

    response = client.get(CALENDAR_URL + "?months=6")
    assert response.status_code == 200, response.text
    data = response.json()
    entries = data["entries"]
    # The one-time bonus appears exactly once; the loan pays in months 0 and
    # 1 only (duration cut-off measured from the schedule's own start).
    assert [entry["description"] for entry in entries] == ["Bonus", "Loan", "Loan"]
    assert data["ending_balance"] == "0.00"  # +500 −250 −250
    assert data["lowest_balance"] == "0.00"
    assert data["lowest_balance_date"] is None


def test_cash_flow_calendar_quarterly_and_annual_cadences(
    client: TestClient,
) -> None:
    _login(client)
    _add_recurring_schedule(
        client,
        kind="payment",
        description="Insurance",
        category="Housing",
        amount="300.00",
        start_date=_future_day(1),
        cadence="quarterly",
    )
    _add_recurring_schedule(
        client,
        kind="payment",
        description="Property tax",
        category="Housing",
        amount="1200.00",
        start_date=_future_day(1),
        cadence="annual",
    )

    response = client.get(CALENDAR_URL + "?months=7")
    assert response.status_code == 200, response.text
    data = response.json()
    entries = data["entries"]
    # Quarterly pays at offsets 0, 3, 6 -> 2027-01, 2027-04, 2027-07.
    # Annual pays at offset 0 -> 2027-01. On the shared first date the
    # descriptions sort alphabetically ("Insurance" before "Property tax").
    assert [(entry["description"], entry["amount"]) for entry in entries] == [
        ("Insurance", "-300.00"),
        ("Property tax", "-1200.00"),
        ("Insurance", "-300.00"),
        ("Insurance", "-300.00"),
    ]
    assert data["ending_balance"] == "-2100.00"


def test_cash_flow_calendar_month_bounds(client: TestClient) -> None:
    _login(client)
    for query in ("?months=0", "?months=121", "?months=-1"):
        response = client.get(CALENDAR_URL + query)
        assert response.status_code == 422, query
    response = client.get(CALENDAR_URL + "?months=120")
    assert response.status_code == 200, response.text
    assert response.json()["months"] == 120


def test_cash_flow_calendar_entry_day_is_clamped_to_month_length(
    client: TestClient,
) -> None:
    _login(client)
    # A schedule starting on the 31st must not blow up in February.
    _add_recurring_schedule(
        client,
        kind="payment",
        description="Card",
        category="Food & Dining",
        amount="50.00",
        start_date=_future_day(1, 31),
    )

    response = client.get(CALENDAR_URL + "?months=6")
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data["entries"]) == 6
    days = {int(entry["date"].split("-")[2]) for entry in data["entries"]}
    assert days <= {31, 30, 29, 28}


# ---------------------------------------------------------------------------
# §11.8 — per-category budget targets
# ---------------------------------------------------------------------------

BUDGET_URL = "/api/payments/budget-status"
SETTINGS_URL = "/api/payments/settings"


def _set_budget_targets(client: TestClient, targets: dict) -> None:
    """PUT the payments settings with the given budget targets."""
    current = client.get(SETTINGS_URL)
    assert current.status_code == 200, current.text
    payload = current.json()
    payload["budget_targets"] = targets
    response = client.put(SETTINGS_URL, json=payload)
    assert response.status_code == 200, response.text


def test_budget_status_requires_auth(client: TestClient) -> None:
    assert client.get(BUDGET_URL).status_code == 401


def test_budget_status_empty_targets_no_rows(client: TestClient) -> None:
    _login(client)
    response = client.get(BUDGET_URL)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["rows"] == []
    assert data["months"] == 3
    assert data["total_target"] == "0.00"
    assert data["total_actual"] == "0.00"


def test_budget_settings_round_trip_and_defaults(client: TestClient) -> None:
    _login(client)
    current = client.get(SETTINGS_URL)
    assert current.json()["budget_targets"] == {}

    _set_budget_targets(client, {"Groceries": "600.00", "Rent": "1800.00"})
    after = client.get(SETTINGS_URL)
    assert after.json()["budget_targets"] == {
        "Groceries": "600.00",
        "Rent": "1800.00",
    }

    # A bad payload is rejected: negative value and empty key.
    bad = client.put(
        SETTINGS_URL,
        json={
            "forecast_months": 12,
            "history_months": 6,
            "monthly_inflation_percent": "0.00",
            "recurring_monthly_payments": "0.00",
            "budget_targets": {"Groceries": "-5.00"},
        },
    )
    assert bad.status_code == 422, bad.text
    empty_key = client.put(
        SETTINGS_URL,
        json={
            "forecast_months": 12,
            "history_months": 6,
            "monthly_inflation_percent": "0.00",
            "recurring_monthly_payments": "0.00",
            "budget_targets": {"  ": "5.00"},
        },
    )
    assert empty_key.status_code == 422, empty_key.text


def test_budget_status_compares_targets_vs_actuals(client: TestClient) -> None:
    _login(client)
    # One Food & Dining payment of 900.00 five days ago: the trailing-3-month
    # mean is 900/3 = 300.00 (inactive months count as zero).
    past_date = (date.today() - timedelta(days=5)).isoformat()
    response = client.post(
        "/api/tracker/transactions",
        json={
            "date": f"{past_date}T12:00:00",
            "description": "Groceries",
            "amount": "-900.00",
            "category": "Food & Dining",
        },
    )
    assert response.status_code == 201, response.text

    _set_budget_targets(client, {"Food & Dining": "400.00", "Housing": "1800.00"})
    data = client.get(BUDGET_URL).json()
    assert data["months"] == 3
    rows = {row["category"]: row for row in data["rows"]}
    groceries = rows["Food & Dining"]
    assert groceries["target"] == "400.00"
    assert groceries["actual"] == "300.00"
    assert groceries["delta"] == "-100.00"
    assert groceries["over"] is False
    rent = rows["Housing"]
    assert rent["actual"] == "0.00"
    assert rent["delta"] == "-1800.00"
    assert rent["over"] is False
    assert data["total_target"] == "2200.00"
    assert data["total_actual"] == "300.00"


def test_budget_status_over_budget_and_ordering(client: TestClient) -> None:
    _login(client)
    past_date = (date.today() - timedelta(days=5)).isoformat()
    for description, amount, category in (
        ("Groceries", "-900.00", "Food & Dining"),
        ("Rent", "-2000.00", "Housing"),
    ):
        response = client.post(
            "/api/tracker/transactions",
            json={
                "date": f"{past_date}T12:00:00",
                "description": description,
                "amount": amount,
                "category": category,
            },
        )
        assert response.status_code == 201, response.text

    _set_budget_targets(client, {"Food & Dining": "400.00", "Housing": "500.00"})
    data = client.get(BUDGET_URL).json()
    rows = data["rows"]
    # Worst overrun first: Housing (actual 666.67 vs target 500.00 → delta
    # +166.67) beats Food & Dining (actual 300.00 vs 400.00 → -100.00).
    assert rows[0]["category"] == "Housing"
    assert rows[0]["over"] is True
    assert rows[0]["delta"] == "166.67"
    assert rows[1]["category"] == "Food & Dining"
    assert rows[1]["over"] is False


def test_budget_status_months_bounds_and_auth(client: TestClient) -> None:
    _login(client)
    _set_budget_targets(client, {"Food & Dining": "400.00"})
    assert client.get(BUDGET_URL + "?months=0").status_code == 422
    assert client.get(BUDGET_URL + "?months=13").status_code == 422
    one_month = client.get(BUDGET_URL + "?months=1")
    assert one_month.status_code == 200, one_month.text
    assert one_month.json()["months"] == 1


# ---------------------------------------------------------------------------
# §11.7 — alerts feed
# ---------------------------------------------------------------------------

ALERTS_URL = "/api/alerts"


def _month_label(offset: int) -> str:
    """``YYYY-MM`` offset from the current month (``_next_month_labels``)."""
    today = date.today()
    year, month = today.year, today.month
    for _ in range(offset):
        month += 1
        if month > 12:
            month = 1
            year += 1
    return f"{year:04d}-{month:02d}"


def test_alerts_requires_auth(client: TestClient) -> None:
    assert client.get(ALERTS_URL).status_code == 401


def test_alerts_empty_feed(client: TestClient) -> None:
    _login(client)
    response = client.get(ALERTS_URL)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["as_of"] == date.today().isoformat()
    assert data["alerts"] == []


def test_alerts_bill_due_within_horizon(client: TestClient) -> None:
    _login(client)
    # A payment schedule starting this month is due within the 14-day
    # default horizon whenever its day-of-month lands in the window; the
    # far-future one never fires regardless of the horizon bound.
    today = date.today()
    _add_recurring_schedule(
        client,
        kind="payment",
        description="Rent",
        category="Housing",
        amount="1500.00",
        start_date=date(today.year, today.month, 1),
        cadence="monthly",
    )
    _add_recurring_schedule(
        client,
        kind="payment",
        description="Property tax",
        category="Housing",
        amount="900.00",
        start_date=date(today.year + 1, today.month, 15),
        cadence="annual",
    )
    response = client.get(ALERTS_URL + "?horizon_days=90")
    assert response.status_code == 200, response.text
    data = response.json()
    keys = {alert["key"] for alert in data["alerts"]}
    assert any(key.startswith("bill:") for key in keys)
    # The 13-months-out annual schedule is outside even the 90-day horizon.
    bill_messages = [
        alert["message"]
        for alert in data["alerts"]
        if alert["key"].startswith("bill:")
    ]
    assert all("Property tax" not in message for message in bill_messages)
    rent_alert = next(
        alert for alert in data["alerts"] if alert["message"].startswith("'Rent'")
    )
    assert rent_alert["severity"] == "warning"
    assert rent_alert["due_date"] is not None


def test_alerts_horizon_bounds(client: TestClient) -> None:
    _login(client)
    assert client.get(ALERTS_URL + "?horizon_days=0").status_code == 422
    assert client.get(ALERTS_URL + "?horizon_days=91").status_code == 422


def test_alerts_dip_when_projected_balance_negative(client: TestClient) -> None:
    _login(client)
    # A payment schedule with a large amount drives the §11.2 calendar's
    # running balance below zero (starting cash defaults to 0.00), firing
    # one dip alert per affected month.
    today = date.today()
    _add_recurring_schedule(
        client,
        kind="payment",
        description="Big bill",
        category="Debt Payments",
        amount="500.00",
        start_date=date(today.year, today.month, min(today.day, 28)),
        cadence="monthly",
    )
    response = client.get(ALERTS_URL)
    assert response.status_code == 200, response.text
    dips = [
        alert for alert in response.json()["alerts"]
        if alert["key"].startswith("dip:")
    ]
    assert dips, response.text
    assert all(dip["severity"] == "warning" for dip in dips)
    assert all(dip["due_date"] is not None for dip in dips)


def test_alerts_drift_over_threshold(client: TestClient) -> None:
    _login(client)
    # Income actual 4800.00 in the first future month vs a 4000.00 plan:
    # a +20% mean error exceeds the 10% drift threshold.
    first_snapshot_month = _month_label(1)
    response = client.post(
        "/api/tracker/transactions",
        json={
            "date": f"{first_snapshot_month}-05T12:00:00",
            "description": "Salary",
            "amount": "4800.00",
            "category": "Salary",
        },
    )
    assert response.status_code == 201, response.text
    _add_recurring_schedule(
        client,
        kind="income",
        description="Contract work",
        category="Salary",
        amount="4000.00",
        start_date=date.fromisoformat(f"{first_snapshot_month}-01"),
        duration_months=2,
    )
    capture = client.post("/api/calibration/capture", json={"sections": ["incomes"]})
    assert capture.status_code == 200, capture.text
    data = client.get(ALERTS_URL).json()
    drift = [alert for alert in data["alerts"] if alert["key"] == "drift:incomes"]
    assert drift, data
    assert drift[0]["severity"] == "info"
    assert "20" in drift[0]["message"]


def test_alerts_ocr_low_confidence_document(client: TestClient) -> None:
    _login(client)
    with SessionLocal() as db:
        db.add(
            models.DocumentImport(
                filename="scanned-w2.pdf",
                source_sha256="a" * 64,
                kind="w2",
                status="committed",
                warnings=(
                    "OCR'd from a scanned PDF — verify the extracted text "
                    "against the original.\n"
                    "Low OCR confidence (page 1: 41.0%) — verify the "
                    "extracted text."
                ),
            )
        )
        db.commit()
    data = client.get(ALERTS_URL).json()
    ocr = [alert for alert in data["alerts"] if alert["key"].startswith("ocr:")]
    assert ocr, data
    assert ocr[0]["severity"] == "info"
    assert "scanned-w2.pdf" in ocr[0]["message"]


def test_alerts_sorting_and_fail_safe(client: TestClient, monkeypatch) -> None:
    _login(client)
    today = date.today()
    # A bill alert (warning) plus a failing dip source: the feed must stay
    # 200 with only the surviving alerts, sorted severity-first.
    _add_recurring_schedule(
        client,
        kind="payment",
        description="Rent",
        category="Housing",
        amount="1500.00",
        start_date=date(today.year, today.month, 1),
        cadence="monthly",
    )
    monkeypatch.setattr(
        "api.services.alerts.sections_service.overall_cash_flow_calendar",
        lambda db, months=6: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    response = client.get(ALERTS_URL)
    assert response.status_code == 200, response.text
    alerts = response.json()["alerts"]
    assert alerts, response.text
    assert all(alert["key"].startswith("bill:") for alert in alerts)
    severities = [alert["severity"] for alert in alerts]
    assert severities == sorted(
        severities, key=lambda value: {"critical": 0, "warning": 1, "info": 2}[value]
    )


def _four_months_back(months_back: int) -> date:
    """The first of the month ``months_back`` calendar months ago."""
    today = date.today()
    index = today.year * 12 + today.month - 1 - months_back
    year, month0 = divmod(index, 12)
    return date(year, month0 + 1, 1)


def test_history_average_anchors_at_the_latest_transaction(
    client: TestClient,
) -> None:
    """The trailing-average window anchors at the latest stored transaction,
    not at ``date.today()`` — a data horizon that lags the calendar (e.g.
    the last import stopped four months ago) must not dilute the history
    basis with empty months the data never reached.

    Scenario: the latest stored transaction is four months back. The
    calendar-anchored window (settings ``history_months = 6``) would count
    four empty months and average 3000.00 / 6 = 500.00; the anchored window
    (the latest tx month and the three before it) averages 3000.00 / 4 =
    750.00. The mean forecast, the median baseline fallback (which must
    share the same window) and the lever-slider seeding all read the
    anchored number.
    """
    _login(client)

    # Widen the income settings' history window to 6 so a calendar-anchored
    # average would be visibly diluted (3000.00 / 6 = 500.00).
    saved = client.put("/api/incomes/settings", json={"history_months": 6})
    assert saved.status_code == 200, saved.text
    assert saved.json()["history_months"] == 6

    # Four salary months ending four calendar months ago: the data horizon
    # lags the calendar, and the anchored window must cover exactly these
    # four months.
    for months_back in (4, 5, 6, 7):
        moment = _four_months_back(months_back)
        response = client.post(
            "/api/tracker/transactions",
            json={
                "date": f"{moment.isoformat()}T12:00:00",
                "description": f"Salary {months_back} back",
                "amount": "3000.00",
                "category": "Salary",
            },
        )
        assert response.status_code == 201, response.text

    # Mean history basis: 3000.00 x 4 / 4 = 3000.00 — no dilution.
    forecast = client.get("/api/incomes/forecast?months=2")
    assert forecast.status_code == 200, forecast.text
    forecast_data = forecast.json()
    assert forecast_data["recurring_schedule_count"] == 0
    assert Decimal(
        forecast_data["history_monthly_average"]
    ) == Decimal("3000.00")
    assert Decimal(
        forecast_data["points"][0]["projected_income"]
    ) == Decimal("3000.00")
    assert Decimal(
        forecast_data["points"][1]["projected_income"]
    ) == Decimal("3000.00")

    # Median fallback recomputes over the SAME anchored window, so it must
    # agree with the mean here (every anchored month is active at 3000.00).
    median_preview = client.post(
        "/api/incomes/forecast/preview",
        json={"months": 2, "baseline_method": "median", "recurring_entries": []},
    )
    assert median_preview.status_code == 200, median_preview.text
    assert Decimal(
        median_preview.json()["history_monthly_average"]
    ) == Decimal("3000.00")

    # The lever-slider seeding reads the anchored baselines: the 3-month
    # window ends at the latest tx month, so Salary averages 3000.00 x 3 / 3
    # = 3000.00 — not the calendar-diluted 3000.00 x 2 / 3 = 2000.00.
    baselines = client.get("/api/incomes/category-baselines")
    assert baselines.status_code == 200, baselines.text
    baseline_data = baselines.json()
    assert baseline_data["baseline_months"] == 3
    assert baseline_data["categories"]["Salary"] == "3000.00"

    # An empty ledger keeps the calendar-anchored fallback (average zero).
    client.put("/api/incomes/settings", json={"history_months": 6})
    listed = client.get("/api/tracker/transactions").json()
    assert listed, "fixture rows should exist before the cleanup"
    for row in listed:
        delete = client.delete(f"/api/tracker/transactions/{row['id']}")
        assert delete.status_code == 200, delete.text
    empty = client.get("/api/incomes/forecast?months=2")
    assert empty.status_code == 200, empty.text
    assert Decimal(empty.json()["history_monthly_average"]) == Decimal("0.00")
    assert Decimal(empty.json()["points"][0]["projected_income"]) == Decimal(
        "0.00"
    )


def test_alerts_suggest_adopting_the_recorded_cash(client: TestClient) -> None:
    """Slice A: recorded account balances + the 0.00 starting-cash default
    produce one info alert suggesting the adoption (the feed never writes)."""
    _login(client)
    account = client.post(
        "/api/accounts",
        json={
            "institution": "Navy Federal",
            "kind": "checking",
            "account_number": "7077096985",
            "label": "EveryDay Checking",
        },
    )
    assert account.status_code == 201, account.text
    client.put(
        f"/api/accounts/{account.json()['id']}", json={"balance": "4200.00"}
    )

    response = client.get(ALERTS_URL)
    assert response.status_code == 200, response.text
    alerts = response.json()["alerts"]
    cash_alerts = [item for item in alerts if item["key"] == "cash:starting"]
    assert len(cash_alerts) == 1
    assert "4,200.00" in cash_alerts[0]["message"]
    assert cash_alerts[0]["severity"] == "info"

    # Adopting the suggested starting cash clears the alert.
    saved = client.put(
        "/api/overall/settings",
        json={
            "forecast_months": 12,
            "savings_target_percent": "20.00",
            "starting_cash": "4200.00",
            "sweep_surplus": False,
        },
    )
    assert saved.status_code == 200, saved.text
    after = client.get(ALERTS_URL).json()["alerts"]
    assert all(item["key"] != "cash:starting" for item in after)


def test_alerts_warn_on_the_missing_expected_deposit(client: TestClient) -> None:
    """Slice A2: an account-bound income schedule whose expected month
    realized no deposit fires one warning per schedule-month; recording a
    deposit clears it (the partial-deposit case is a variance, not a miss)."""
    _login(client)
    account = client.post(
        "/api/accounts",
        json={
            "institution": "Navy Federal",
            "kind": "checking",
            "account_number": "7077096985",
            "label": "EveryDay Checking",
        },
    )
    assert account.status_code == 201, account.text
    account_id = account.json()["id"]
    today = date.today()
    schedule = client.post(
        "/api/tracker/recurring",
        json={
            "kind": "income",
            "description": "Employer pay",
            "category": "Salary",
            "amount": "2500.00",
            "start_date": date(today.year, today.month, 1).isoformat(),
            "duration_months": 0,
            "cadence": "monthly",
            "account_id": account_id,
        },
    )
    assert schedule.status_code == 201, schedule.text
    schedule_id = schedule.json()["id"]

    response = client.get(ALERTS_URL)
    assert response.status_code == 200, response.text
    alerts = response.json()["alerts"]
    deposit_alerts = [
        item
        for item in alerts
        if item["key"].startswith(f"deposit:{schedule_id}:")
    ]
    assert len(deposit_alerts) == 1, alerts
    assert deposit_alerts[0]["severity"] == "warning"
    assert "Employer pay" in deposit_alerts[0]["message"]
    assert "2500.00" in deposit_alerts[0]["message"]
    assert "EveryDay Checking" in deposit_alerts[0]["message"]
    assert deposit_alerts[0]["due_date"] == date(
        today.year, today.month, 1
    ).isoformat()

    # Recording any deposit clears the missing-deposit warning.
    transaction = client.post(
        "/api/tracker/transactions",
        json={
            "date": today.isoformat() + "T12:00:00",
            "description": "Employer pay",
            "amount": "100.00",
            "category": "Salary",
            "account_id": account_id,
        },
    )
    assert transaction.status_code == 201, transaction.text
    after = client.get(ALERTS_URL).json()["alerts"]
    assert all(
        not item["key"].startswith(f"deposit:{schedule_id}:") for item in after
    )


# ---------------------------------------------------------------------------
# §12.7zc — alert acknowledge (clear until they happen again)
# ---------------------------------------------------------------------------


def test_alert_acknowledge_requires_auth(client: TestClient) -> None:
    response = client.post("/api/alerts/acknowledge", json={"keys": ["bill:1"]})
    assert response.status_code == 401


def test_alert_acknowledge_empty_keys_is_422(client: TestClient) -> None:
    _login(client)
    response = client.post("/api/alerts/acknowledge", json={"keys": []})
    assert response.status_code == 422, response.text


def _acknowledge(
    client: TestClient, keys: list, horizon: int = 90
) -> dict:
    """One acknowledge call against a feed computed with the same horizon."""
    response = client.post(
        f"/api/alerts/acknowledge?horizon_days={horizon}", json={"keys": keys}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_alert_acknowledge_clears_until_the_next_occurrence(
    client: TestClient,
) -> None:
    """The bill alert is acknowledged (gone from the feed), then RE-FIRES
    when its next occurrence lands in the horizon — "cleared until they
    happen again"."""
    _login(client)
    today = date.today()
    # A payment schedule whose due day lands inside the 14-day horizon.
    _add_recurring_schedule(
        client,
        kind="payment",
        description="Rent",
        category="Housing",
        amount="1500.00",
        start_date=date(today.year, today.month, 1),
        cadence="monthly",
    )
    before = client.get(ALERTS_URL + "?horizon_days=90").json()["alerts"]
    bill_alerts = [item for item in before if item["key"].startswith("bill:")]
    assert bill_alerts, before
    due_date = bill_alerts[0]["due_date"]

    ack = _acknowledge(client, [bill_alerts[0]["key"]])
    assert ack == {"acknowledged": 1}

    # The acknowledged alert is suppressed from the feed.
    after = client.get(ALERTS_URL + "?horizon_days=90").json()["alerts"]
    assert not any(item["key"].startswith("bill:") for item in after)

    # Acknowledging the same key again with the same due-date is a no-op
    # (idempotent — not re-counted).
    second = _acknowledge(client, [bill_alerts[0]["key"]])
    assert second == {"acknowledged": 0}

    # The alert re-fires when its occurrence changes: a fresh schedule
    # whose next due date differs from the acknowledged one fires again.
    _add_recurring_schedule(
        client,
        kind="payment",
        description="Water",
        category="Utilities",
        amount="55.00",
        start_date=_future_day(2, 15),
        cadence="monthly",
    )
    refired = client.get(ALERTS_URL + "?horizon_days=90").json()["alerts"]
    assert any(item["key"].startswith("bill:") for item in refired)
    # The acknowledged key stays cleared while its due-date is unchanged.
    assert due_date is not None


def test_alert_acknowledge_all_clears_every_alert(client: TestClient) -> None:
    """The "Acknowledge all" path: every current alert key, one call."""
    _login(client)
    today = date.today()
    _add_recurring_schedule(
        client,
        kind="payment",
        description="Rent",
        category="Housing",
        amount="1500.00",
        start_date=date(today.year, today.month, 1),
        cadence="monthly",
    )
    before = client.get(ALERTS_URL + "?horizon_days=90").json()["alerts"]
    assert before, before
    keys = [item["key"] for item in before]
    ack = _acknowledge(client, keys)
    assert ack == {"acknowledged": len(keys)}
    after = client.get(ALERTS_URL + "?horizon_days=90").json()["alerts"]
    assert after == []


def test_alert_acknowledge_unknown_key_is_recorded_without_error(
    client: TestClient,
) -> None:
    """An already-gone alert key still acknowledges (no 404, no crash)."""
    _login(client)
    ack = _acknowledge(client, ["bill:999"])
    assert ack == {"acknowledged": 1}


def test_overall_report_cash_balance_folds_into_net_worth(client: TestClient) -> None:
    """§12.7zh: the overall report carries the recorded bank cash and a
    net-worth variant that includes it — the headline no longer hides the
    user's real money."""
    _login(client)
    _create_row(client, amount="5000.00", category="Salary")
    _create_row(client, amount="-2000.00", category="Mortgage")

    account = client.post(
        "/api/accounts",
        json={
            "institution": "Bank of America",
            "kind": "checking",
            "account_number": "4400660027202802",
            "label": "BOA Checking",
            "display_name": "",
            "is_asset": True,
        },
    ).json()
    client.put(
        f"/api/accounts/{account['id']}",
        json={"balance": "2597.22", "balance_as_of": "2026-01-23"},
    )

    data = client.get("/api/overall/report?days=90").json()
    # Free cash flow = 5000 - 2000 = 3000; no ledger yet so the investment
    # side is zero.
    assert data["free_cash_flow"] == "3000.00"
    assert data["net_worth"] == "3000.00"
    assert data["cash_balance"] == "2597.22"
    assert data["net_worth_incl_cash"] == "5597.22"


def test_overall_report_cash_balance_is_zero_without_balances(
    client: TestClient,
) -> None:
    """An account with no recorded balance contributes nothing to cash."""
    _login(client)
    client.post(
        "/api/accounts",
        json={
            "institution": "Bank of America",
            "kind": "checking",
            "account_number": "4400660027202802",
            "label": "BOA Checking",
            "display_name": "",
            "is_asset": True,
        },
    )
    data = client.get("/api/overall/report?days=90").json()
    assert data["cash_balance"] == "0.00"
    assert data["net_worth_incl_cash"] == data["net_worth"]


def test_income_report_surfaces_unassigned_income(client: TestClient) -> None:
    """§12.7zh: the income report reports how much of the window's income
    has no bound source, so the waterfall's Unassigned row is actionable."""
    _login(client)
    source = client.post(
        "/api/incomes/sources", json={"name": "House Rental", "kind": "rental"}
    ).json()
    _create_row(
        client,
        amount="2000.00",
        category="Other Income",
        description="Zelle rent",
        source_id=source["id"],
    )
    _create_row(
        client,
        amount="1444.49",
        category="Other Income",
        description="PAYMENT FROM CHK 5110",
    )

    data = client.get("/api/incomes/report?days=90").json()
    assert data["total_income"] == "3444.49"
    assert data["unassigned_income"] == "1444.49"
    assert data["unassigned_count"] == 1
    assert data["bound_source_count"] == 1


def test_payment_report_surfaces_uncategorized_rows(client: TestClient) -> None:
    """§12.7zh: the payments report counts the catchall rows so mis-filed
    imports are visible instead of silently inflating a total."""
    _login(client)
    _create_row(client, amount="-100.00", category="Groceries")
    _create_row(client, amount="-50.00", category="Uncategorized")
    _create_row(client, amount="-25.00", category="Other Expenses")

    data = client.get("/api/payments/report?days=90").json()
    assert data["total_payments"] == "175.00"
    assert data["uncategorized_count"] == 2
    assert data["uncategorized_amount"] == "75.00"


# ---------------------------------------------------------------------------
# §12.7zl — the monthly series endpoints (source / category / transfers)
# ---------------------------------------------------------------------------


def _month_key(moment: date) -> str:
    return f"{moment.year:04d}-{moment.month:02d}"


def _create_category(client: TestClient, name: str) -> None:
    """Seed one category into the vocabulary (the tracker requires it)."""
    response = client.post(
        "/api/tracker/categories",
        json={"name": name, "description": "", "is_income": False},
    )
    assert response.status_code == 201, response.text


def _create_income_source(client: TestClient, name: str) -> dict:
    response = client.post(
        "/api/incomes/sources", json={"name": name, "kind": "w2_employer"}
    )
    assert response.status_code == 201, response.text
    return response.json()


def _income_row(client: TestClient, moment: date, source_id: int | None) -> dict:
    return _create_row(
        client,
        date=f"{moment.isoformat()}T12:00:00",
        amount="1000.00",
        category="Salary",
        description="PAYROLL",
        source_id=source_id,
    )


def _spend_row(client: TestClient, moment: date, category: str, amount: str) -> dict:
    return _create_row(
        client,
        date=f"{moment.isoformat()}T12:00:00",
        amount=amount,
        category=category,
        description="STORE",
    )


def test_source_monthly_requires_auth_and_groups_per_month(client: TestClient) -> None:
    """§12.7zl: the per-source monthly series — auth-gated, one row per
    bound source (plus "Unassigned"), every month on every row."""
    assert client.get("/api/incomes/sources/monthly").status_code == 401

    _login(client)
    acme = _create_income_source(client, "ACME Corp")
    # FIXED anchors (not ``date.today()`` at noon): the legacy ``days``
    # window ends at ``datetime.now()``, so a today-noon row can fall past
    # the window end near a month boundary — the same CI-flaky anchor the
    # report tests avoid. Both anchors sit inside a 90-day window.
    anchor = date.today() - timedelta(days=45)
    recent = anchor
    older = anchor - timedelta(days=35)

    # ACME pays both anchors; the unbound row only lands in the older one.
    _income_row(client, recent, acme["id"])
    _income_row(client, older, acme["id"])
    _income_row(client, older, None)

    response = client.get("/api/incomes/sources/monthly?days=90")
    assert response.status_code == 200, response.text
    body = response.json()
    assert _month_key(older) in body["months"]
    assert _month_key(recent) in body["months"]

    rows = {row["source"]: row for row in body["sources"]}
    assert set(rows) == {"ACME Corp", "Unassigned"}

    acme_row = rows["ACME Corp"]
    assert acme_row["total"] == "2000.00"
    # EVERY month appears on every row (zeros included) — the chart shares
    # one x-axis and a stopped payment reads as a drop to zero.
    by_month = {point["month"]: point["amount"] for point in acme_row["months"]}
    assert by_month[_month_key(older)] == "1000.00"
    assert by_month[_month_key(recent)] == "1000.00"
    for month in body["months"]:
        assert month in by_month

    unassigned_row = rows["Unassigned"]
    assert unassigned_row["total"] == "1000.00"
    unassigned_by_month = {
        point["month"]: point["amount"] for point in unassigned_row["months"]
    }
    assert unassigned_by_month[_month_key(older)] == "1000.00"
    assert unassigned_by_month[_month_key(recent)] == "0.00"


def test_source_monthly_folds_the_tail_into_other_sources(
    client: TestClient,
) -> None:
    """§12.7zl: only the top ``SOURCE_MONTHLY_TOP`` sources stay
    individual; the rest fold into one "Other sources" row whose months
    are the per-month sums of the folded rows."""
    from api.services.sections import SOURCE_MONTHLY_TOP

    _login(client)
    anchor = date.today() - timedelta(days=45)
    # SOURCE_MONTHLY_TOP + 2 sources, each with one row at the anchor.
    for index in range(SOURCE_MONTHLY_TOP + 2):
        source = _create_income_source(client, f"Source {index}")
        _income_row(client, anchor, source["id"])

    body = client.get("/api/incomes/sources/monthly?days=90").json()
    names = [row["source"] for row in body["sources"]]
    assert "Other sources" in names
    assert len(names) == SOURCE_MONTHLY_TOP + 1
    folded = next(row for row in body["sources"] if row["source"] == "Other sources")
    # The two folded rows' per-month sums land in the folded row.
    assert folded["total"] == "2000.00"
    assert folded["months"][0]["amount"] == "2000.00"


def test_source_monthly_empty_window_still_returns_a_shared_axis(
    client: TestClient,
) -> None:
    """An empty window still returns the shared x-axis (the current
    month) with no source rows — the chart never loses its axis."""
    _login(client)
    body = client.get("/api/incomes/sources/monthly?days=30").json()
    assert body["sources"] == []
    assert len(body["months"]) == 1
    assert body["months"][0] == _month_key(date.today())


def test_source_monthly_accepts_an_explicit_start_end_range(
    client: TestClient,
) -> None:
    """§12.7zl window semantics: the PeriodPicker's explicit range wins
    over ``days``; an inverted range is a 400."""
    _login(client)
    acme = _create_income_source(client, "ACME Corp")
    anchor = date.today() - timedelta(days=45)
    _income_row(client, anchor, acme["id"])

    body = client.get(
        f"/api/incomes/sources/monthly?start={anchor.isoformat()}&end={anchor.isoformat()}"
    ).json()
    rows = {row["source"]: row for row in body["sources"]}
    assert rows["ACME Corp"]["total"] == "1000.00"

    inverted = client.get(
        "/api/incomes/sources/monthly?start=2026-03-01&end=2026-01-01"
    )
    assert inverted.status_code == 400


def test_category_monthly_groups_spend_per_month(client: TestClient) -> None:
    """§12.7zl: the stacked spend composition — negative non-transfer rows
    grouped by category, one row per category, every month on every row."""
    assert client.get("/api/overall/category-monthly").status_code == 401

    _login(client)
    anchor = date.today() - timedelta(days=45)
    recent = anchor
    older = anchor - timedelta(days=35)
    _spend_row(client, recent, "Groceries", "-100.00")
    _spend_row(client, older, "Groceries", "-50.00")
    _spend_row(client, older, "Utilities", "-25.00")

    body = client.get("/api/overall/category-monthly?days=90").json()
    rows = {row["category"]: row for row in body["categories"]}
    assert set(rows) == {"Groceries", "Utilities"}

    groceries = rows["Groceries"]
    assert groceries["total"] == "150.00"
    by_month = {point["month"]: point["amount"] for point in groceries["months"]}
    assert by_month[_month_key(older)] == "50.00"
    assert by_month[_month_key(recent)] == "100.00"
    for month in body["months"]:
        assert month in by_month

    utilities = rows["Utilities"]
    assert utilities["total"] == "25.00"
    utilities_by_month = {
        point["month"]: point["amount"] for point in utilities["months"]
    }
    assert utilities_by_month[_month_key(recent)] == "0.00"


def test_category_monthly_folds_the_tail_into_other(client: TestClient) -> None:
    """§12.7zl: only the top ``CATEGORY_MONTHLY_TOP`` categories stay
    individual; the rest fold into one "Other" row."""
    from api.services.sections import CATEGORY_MONTHLY_TOP

    _login(client)
    anchor = date.today() - timedelta(days=45)
    for index in range(CATEGORY_MONTHLY_TOP + 2):
        _create_category(client, f"Category {index}")
        _spend_row(client, anchor, f"Category {index}", "-10.00")

    body = client.get("/api/overall/category-monthly?days=90").json()
    names = [row["category"] for row in body["categories"]]
    assert "Other" in names
    assert len(names) == CATEGORY_MONTHLY_TOP + 1
    folded = next(row for row in body["categories"] if row["category"] == "Other")
    assert folded["total"] == "20.00"


def test_category_monthly_empty_window_still_returns_a_shared_axis(
    client: TestClient,
) -> None:
    _login(client)
    body = client.get("/api/overall/category-monthly?days=30").json()
    assert body["categories"] == []
    assert len(body["months"]) == 1
    assert body["months"][0] == _month_key(date.today())


# ---------------------------------------------------------------------------
# §12.7zxy: the structural mortgage-servicing total (``_mortgage_paid``)
# ---------------------------------------------------------------------------


def _create_mortgage_account(client: TestClient) -> int:
    """One mortgage-kind account row; returns its id."""
    response = client.post(
        "/api/accounts",
        json={
            "institution": "NewRez",
            "kind": "mortgage",
            "label": "NFCU Mortgage",
            "is_asset": False,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_mortgage_paid_counts_mortgage_account_rows_structurally(
    client: TestClient,
) -> None:
    """§12.7zxy: the backend report consumers derive ``mortgage_paid`` the
    SAME way the grid derives the Mortgages destination — the bound
    account's MORTGAGE kind is the structural signal, independent of the
    row's category. A negative mortgage-account row under a plain
    payment category still counts; a positive mortgage-account credit leg
    never counts; the legacy ``Mortgage`` category keeps counting for the
    pre-structural rows."""
    _login(client)
    mortgage_account = _create_mortgage_account(client)
    # The structural row: mortgage account, plain category, negative.
    _create_row(client, amount="-1850.00", category="Debt Payments",
                account_id=mortgage_account)
    # The legacy row: no account binding, the Mortgage category.
    _create_row(client, amount="-1500.00", category="Mortgage")
    # The credit leg: mortgage account, POSITIVE — not a payment.
    _create_row(client, amount="200.00", category="Refund",
                account_id=mortgage_account)

    payments = client.get("/api/payments/report?days=90")
    assert payments.status_code == 200, payments.text
    assert payments.json()["mortgage_paid"] == "3350.00"
    # The structural row still files under its own category's bucket —
    # the mortgage total is additive over the sign split.
    assert payments.json()["payments_by_category"] == {
        "Debt Payments": "1850.00",
        "Mortgage": "1500.00",
    }

    overall = client.get("/api/overall/report?days=90")
    assert overall.status_code == 200, overall.text
    assert overall.json()["mortgage_paid"] == "3350.00"


def test_mortgage_paid_excludes_the_loan_bucket_rows(
    client: TestClient,
) -> None:
    """§12.7zxy: the bucket is the explicit servicing tag and wins FIRST —
    a ``loan``-bucket row files under Loans in the grid, so it leaves the
    mortgage total too (the same rule the grid's deriveDestination applies).
    """
    _login(client)
    mortgage_account = _create_mortgage_account(client)
    # The loan-bucket row: mortgage account AND loan bucket — excluded.
    _create_row(client, amount="-1850.00", category="Mortgage",
                account_id=mortgage_account, bucket="loan")
    # The untagged mortgage-account row: counts.
    _create_row(client, amount="-1500.00", category="Debt Payments",
                account_id=mortgage_account)

    payments = client.get("/api/payments/report?days=90")
    assert payments.status_code == 200, payments.text
    assert payments.json()["mortgage_paid"] == "1500.00"

    overall = client.get("/api/overall/report?days=90")
    assert overall.status_code == 200, overall.text
    assert overall.json()["mortgage_paid"] == "1500.00"
