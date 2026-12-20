"""API integration tests for the Investments tax center and category baselines.

Covers ``GET /api/investments/tax``, ``GET /api/investments/tax/export.csv``
and the rolling per-category baselines endpoints (mean / median / outlier
exclusion). Runs against an in-memory SQLite database so tests stay fast and
isolated; money still travels exclusively as decimal strings.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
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
from api.database import Base, SessionLocal, engine, init_db  # noqa: E402
from api.main import app  # noqa: E402
from api.models import WashLock  # noqa: E402
from api.services import ledger as ledger_service  # noqa: E402

CENT = Decimal("0.01")
TAX_RATE = Decimal("0.27")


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


def _money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _today_ts() -> str:
    """ISO timestamp dated today so entries land in the current tax year."""
    return f"{date.today().isoformat()}T12:00:00"


def _month_start(months_back: int) -> date:
    """First-of-month for ``months_back`` calendar months before today."""
    today = date.today()
    first_index = today.year * 12 + (today.month - 1) - months_back
    year, month0 = divmod(first_index, 12)
    return date(year, month0 + 1, 1)


def _seed_gain_and_dividend() -> Decimal:
    """Seed one realized gain plus a dividend; return the realized pnl."""
    ts = _today_ts()
    db = SessionLocal()
    try:
        assert ledger_service.record_buy(
            db,
            ticker="VOO",
            engine="core",
            usd=Decimal("1000.00"),
            shares=Decimal("2"),
            price=Decimal("500.00"),
            ts=ts,
            ref_id="test-buy-1",
        )
        # Sell both shares above cost: pnl = 1500.00 - 1000.00 = 500.00.
        assert ledger_service.record_sell(
            db,
            ticker="VOO",
            engine="core",
            usd=Decimal("1500.00"),
            shares=Decimal("2"),
            price=Decimal("750.00"),
            ts=ts,
            ref_id="test-sell-1",
        )
        assert ledger_service.record_dividend(
            db,
            ticker="VOO",
            engine="core",
            usd=Decimal("25.00"),
            ts=ts,
            ref_id="test-div-1",
        )
    finally:
        db.close()
    return Decimal("500.00")


def test_tax_endpoint_aggregates_realized_and_dividends(client: TestClient) -> None:
    # Unauthenticated access is rejected before any DB work.
    unauth = client.get("/api/investments/tax")
    assert unauth.status_code == 401

    _login(client)
    realized = _seed_gain_and_dividend()

    response = client.get("/api/investments/tax")
    assert response.status_code == 200, response.text
    data = response.json()

    # Every monetary value must serialize as a string, never a JSON number.
    for key in (
        "tax_rate",
        "realized_pnl_total",
        "dividend_total",
        "net_taxable_total",
        "estimated_tax_total",
        "escrow_accrued",
        "escrow_swept",
        "escrow_unswept",
    ):
        assert isinstance(data[key], str), f"{key} must be a decimal string"
    for year_row in data["years"]:
        for key in ("realized_pnl", "dividends", "net_taxable", "estimated_tax", "payouts"):
            assert isinstance(year_row[key], str), f"years.{key} must be a string"
    for quarter_row in data["quarters"]:
        for key in ("net_taxable", "estimated_tax"):
            assert isinstance(quarter_row[key], str), f"quarters.{key} must be a string"

    this_year = date.today().year
    assert data["tax_rate"] == "0.27"
    assert data["realized_pnl_total"] == str(realized)
    assert data["dividend_total"] == "25.00"
    assert data["net_taxable_total"] == str(realized + Decimal("25.00"))

    estimated_tax_total = _money(Decimal(data["net_taxable_total"]) * TAX_RATE)
    assert data["estimated_tax_total"] == str(estimated_tax_total)
    assert data["escrow_accrued"] == data["estimated_tax_total"]
    assert data["escrow_swept"] == "0.00"
    assert data["escrow_unswept"] == str(
        max(Decimal("0.00"), estimated_tax_total - Decimal(data["escrow_swept"]))
    )

    # Current year summary is always present and matches the seeded entries.
    assert data["years"][0]["year"] == this_year
    current_year = data["years"][0]
    assert current_year["realized_pnl"] == str(realized)
    assert current_year["dividends"] == "25.00"
    assert current_year["net_taxable"] == str(realized + Decimal("25.00"))
    assert current_year["estimated_tax"] == str(estimated_tax_total)

    # Four IRS estimated-tax quarters for the current year.
    quarters = data["quarters"]
    assert len(quarters) == 4
    expected_due_dates = (
        date(this_year, 4, 15).isoformat(),
        date(this_year, 6, 15).isoformat(),
        date(this_year, 9, 15).isoformat(),
        date(this_year + 1, 1, 15).isoformat(),
    )
    for index, quarter in enumerate(quarters):
        assert quarter["year"] == this_year
        assert quarter["quarter"] == index + 1
        assert quarter["due_date"] == expected_due_dates[index]

    quarterly_total = sum(
        (Decimal(quarter["net_taxable"]) for quarter in quarters), Decimal("0.00")
    )
    assert quarterly_total == Decimal(current_year["net_taxable"])


def test_tax_endpoint_unknown_or_invalid_ledger_ts_is_skipped(client: TestClient) -> None:
    _login(client)
    _seed_gain_and_dividend()

    # A losing sell would create a 31-day wash lock; instead insert locks
    # directly to cover the active and expired branches deterministically.
    today = date.today()
    active_unlock = today + timedelta(days=10)
    expired_unlock = today - timedelta(days=5)
    db = SessionLocal()
    try:
        db.add(WashLock(ticker="XYZ", unlock_date=active_unlock.isoformat()))
        db.add(WashLock(ticker="ABC", unlock_date=expired_unlock.isoformat()))
        db.commit()
    finally:
        db.close()

    # A ledger entry with an unparseable timestamp must be skipped entirely.
    ts = _today_ts()
    db = SessionLocal()
    try:
        assert ledger_service.record_buy(
            db,
            ticker="XYZ",
            engine="core",
            usd=Decimal("100.00"),
            shares=Decimal("1"),
            price=Decimal("100.00"),
            ts=ts,
            ref_id="test-buy-bad-ts",
        )
        db.add(
            models.LedgerEntry(
                ts="not-a-timestamp",
                kind="SELL",
                ticker="XYZ",
                engine="core",
                usd=Decimal("120.00"),
                shares=Decimal("1"),
                pnl=Decimal("20.00"),
                ref_id="test-sell-bad-ts",
            )
        )
        db.commit()
    finally:
        db.close()

    response = client.get("/api/investments/tax")
    assert response.status_code == 200, response.text
    data = response.json()

    locks = {lock["ticker"]: lock for lock in data["wash_locks"]}
    assert locks["XYZ"]["active"] is True
    assert locks["XYZ"]["days_remaining"] == 10
    assert locks["XYZ"]["unlock_date"] == active_unlock.isoformat()
    assert locks["ABC"]["active"] is False
    assert locks["ABC"]["days_remaining"] == 0

    # The invalid-timestamp SELL (pnl 20.00) never landed in any year bucket,
    # so totals still reflect only the seed gain and dividend.
    assert data["realized_pnl_total"] == "500.00"
    assert data["dividend_total"] == "25.00"


def test_tax_export_csv(client: TestClient) -> None:
    # Unauthenticated access is rejected before any DB work.
    unauth = client.get("/api/investments/tax/export.csv")
    assert unauth.status_code == 401

    _login(client)
    _seed_gain_and_dividend()

    response = client.get("/api/investments/tax/export.csv")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    disposition = response.headers["content-disposition"]
    assert "attachment" in disposition
    assert "micro-allocator-tax-summary.csv" in disposition

    lines = response.text.strip().splitlines()
    assert lines[0] == "year,realized_pnl,dividends,net_taxable,estimated_tax,payouts"
    assert lines[1].startswith(str(date.today().year))
    # The seeded year row carries the same aggregates as the JSON endpoint.
    assert lines[1] == ",".join(
        [
            str(date.today().year),
            "500.00",
            "25.00",
            "525.00",
            str(_money(Decimal("525.00") * TAX_RATE)),
            "0.00",
        ]
    )


def test_category_baselines_support_median_and_outlier_exclusion(
    client: TestClient,
) -> None:
    _login(client)

    # Salary: 3000.00 in two trailing months and a 9000.00 outlier (>= 2x the
    # median) in the most recent active month. Dates are pinned to the first
    # of each calendar month so month boundaries never matter.
    salaries = [
        (0, "3000.00"),
        (1, "3000.00"),
        (2, "9000.00"),
    ]
    for months_back, amount in salaries:
        response = client.post(
            "/api/tracker/transactions",
            json={
                "date": f"{_month_start(months_back).isoformat()}T12:00:00",
                "description": f"Salary {amount}",
                "amount": amount,
                "category": "Salary",
            },
        )
        assert response.status_code == 201, response.text

    # Mean baseline: window total (15000.00) over the 3-month window.
    mean_response = client.get("/api/incomes/category-baselines")
    assert mean_response.status_code == 200, mean_response.text
    mean_data = mean_response.json()
    assert mean_data["method"] == "mean"
    assert mean_data["exclude_outliers"] is False
    assert mean_data["baseline_months"] == 3
    assert mean_data["categories"]["Salary"] == "5000.00"

    # Median baseline: robust to the 9000.00 outlier.
    median_response = client.get("/api/incomes/category-baselines?method=median")
    assert median_response.status_code == 200, median_response.text
    median_data = median_response.json()
    assert median_data["method"] == "median"
    assert median_data["exclude_outliers"] is False
    assert median_data["categories"]["Salary"] == "3000.00"

    # Median with outlier exclusion: 9000.00 (>= 2x median) is dropped, the
    # median of the remaining months is unchanged.
    outlier_response = client.get(
        "/api/incomes/category-baselines?method=median&exclude_outliers=true"
    )
    assert outlier_response.status_code == 200, outlier_response.text
    outlier_data = outlier_response.json()
    assert outlier_data["method"] == "median"
    assert outlier_data["exclude_outliers"] is True
    assert outlier_data["categories"]["Salary"] == "3000.00"

    # An unknown method is a validation error.
    bogus_response = client.get("/api/incomes/category-baselines?method=bogus")
    assert bogus_response.status_code == 422

    # The overall endpoint merges income categories unchanged under median.
    overall_response = client.get("/api/overall/category-baselines?method=median")
    assert overall_response.status_code == 200, overall_response.text
    overall_data = overall_response.json()
    assert overall_data["method"] == "median"
    assert overall_data["categories"]["Salary"] == "3000.00"

    # The payments endpoint exposes the same contract for negative amounts.
    payment_response = client.get("/api/payments/category-baselines")
    assert payment_response.status_code == 200, payment_response.text
    assert payment_response.json()["method"] == "mean"


def test_tax_endpoint_uses_persisted_investments_tax_rate(client: TestClient) -> None:
    """The Tax tab and CSV follow the saved Investments tax rate setting."""
    _login(client)
    _seed_gain_and_dividend()

    settings_response = client.get("/api/investments/settings")
    assert settings_response.status_code == 200, settings_response.text
    payload = settings_response.json()
    payload["tax_rate"] = "0.30"
    updated = client.put("/api/investments/settings", json=payload)
    assert updated.status_code == 200, updated.text

    response = client.get("/api/investments/tax")
    assert response.status_code == 200, response.text
    data = response.json()
    expected_tax = str(_money(Decimal("525.00") * Decimal("0.30")))
    assert data["tax_rate"] == "0.30"
    assert data["estimated_tax_total"] == expected_tax
    assert data["escrow_accrued"] == expected_tax

    csv_response = client.get("/api/investments/tax/export.csv")
    assert csv_response.status_code == 200, csv_response.text
    year_row = csv_response.text.strip().splitlines()[1]
    assert year_row == ",".join(
        [str(date.today().year), "500.00", "25.00", "525.00", expected_tax, "0.00"]
    )


# ---------------------------------------------------------------------------
# §11.6 — tax hub upgrades (safe harbor, wash calendar, tax package)
# ---------------------------------------------------------------------------

SAFE_HARBOR_URL = "/api/tax/safe-harbor"
WASH_CALENDAR_URL = "/api/tax/wash-calendar"
PACKAGE_CSV_URL = "/api/tax/package.csv"


def _seed_tax_documents(*, withheld_w2: str, withheld_1099: str) -> None:
    """Seed one W-2 and one 1099-DIV for the current tax year."""
    this_year = date.today().year
    db = SessionLocal()
    try:
        db.add(
            models.TaxDocument(
                tax_year=this_year,
                issuer="ACME CORP",
                form_type="W-2",
                box1_wages=Decimal("90000.00"),
                box2_federal_withheld=Decimal(withheld_w2),
                source_sha256="b" * 64,
            )
        )
        db.add(
            models.TaxDocument(
                tax_year=this_year,
                issuer="BROKERAGE",
                form_type="1099-DIV",
                box1_wages=Decimal("100.00"),
                box2_federal_withheld=Decimal(withheld_1099),
                source_sha256="c" * 64,
            )
        )
        db.commit()
    finally:
        db.close()


def test_safe_harbor_requires_auth(client: TestClient) -> None:
    assert client.get(SAFE_HARBOR_URL).status_code == 401


def test_safe_harbor_on_track_with_withholding(client: TestClient) -> None:
    _login(client)
    _seed_gain_and_dividend()
    _seed_tax_documents(withheld_w2="200.00", withheld_1099="50.00")

    response = client.get(SAFE_HARBOR_URL)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["year"] == date.today().year
    # Withholding sums across W-2 box 2 + 1099-DIV box 2.
    assert data["withheld_total"] == "250.00"
    # The 27% of 525.00 = 141.75 estimate; the 90% target = 127.58 (rounded).
    assert data["estimated_tax_total"] == "141.75"
    assert data["safe_harbor_target"] == "127.58"
    # Withholding alone (250.00) already covers the target.
    assert data["paid_to_date"] == "250.00"
    assert data["status"] == "on_track"
    assert data["shortfall"] == "0.00"
    for key in (
        "estimated_tax_total",
        "withheld_total",
        "paid_to_date",
        "safe_harbor_target",
        "shortfall",
    ):
        assert isinstance(data[key], str), f"{key} must be a decimal string"


def test_safe_harbor_short_and_passed_quarters_count(client: TestClient) -> None:
    _login(client)
    # No withholding, no ledger: quarters with a passed due date count their
    # (zero) estimated tax; the 90% target of 0.00 is met → on_track.
    response = client.get(SAFE_HARBOR_URL)
    assert response.status_code == 200, response.text
    empty = response.json()
    assert empty["withheld_total"] == "0.00"
    assert empty["paid_to_date"] == "0.00"
    assert empty["safe_harbor_target"] == "0.00"
    assert empty["status"] == "on_track"

    # A large gain with no withholding: the passed quarters' estimates push
    # paid-to-date up, but the target (90% of the full-year estimate) can
    # still exceed it mid-year → status short with a positive shortfall.
    db = SessionLocal()
    try:
        assert ledger_service.record_buy(
            db,
            ticker="VOO",
            engine="core",
            usd=Decimal("100000.00"),
            shares=Decimal("100"),
            price=Decimal("1000.00"),
            ts=_today_ts(),
            ref_id="test-buy-big",
        )
        assert ledger_service.record_sell(
            db,
            ticker="VOO",
            engine="core",
            usd=Decimal("150000.00"),
            shares=Decimal("100"),
            price=Decimal("1500.00"),
            ts=_today_ts(),
            ref_id="test-sell-big",
        )
        db.commit()
    finally:
        db.close()
    data = client.get(SAFE_HARBOR_URL).json()
    # Full-year estimate = 0.27 × 50000.00 = 13500.00; target = 12150.00.
    assert data["estimated_tax_total"] == "13500.00"
    assert data["safe_harbor_target"] == "12150.00"
    # Only quarters whose due date passed count (the rest are still ahead).
    passed_quarters = [
        quarter
        for quarter in client.get("/api/investments/tax").json()["quarters"]
        if date.fromisoformat(quarter["due_date"]) <= date.today()
    ]
    expected_paid = sum(
        (Decimal(quarter["estimated_tax"]) for quarter in passed_quarters),
        Decimal("0.00"),
    )
    assert Decimal(data["paid_to_date"]) == expected_paid
    if expected_paid < Decimal(data["safe_harbor_target"]):
        assert data["status"] == "short"
        assert Decimal(data["shortfall"]) == Decimal(
            data["safe_harbor_target"]
        ) - expected_paid
    else:
        assert data["status"] == "on_track"
        assert data["shortfall"] == "0.00"


def test_wash_calendar_requires_auth(client: TestClient) -> None:
    assert client.get(WASH_CALENDAR_URL).status_code == 401


def test_wash_calendar_groups_by_week(client: TestClient) -> None:
    _login(client)
    today = date.today()
    db = SessionLocal()
    try:
        db.add(WashLock(ticker="XYZ", unlock_date=(today + timedelta(days=10)).isoformat()))
        db.add(WashLock(ticker="ABC", unlock_date=(today - timedelta(days=5)).isoformat()))
        db.commit()
    finally:
        db.close()

    response = client.get(WASH_CALENDAR_URL)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["as_of"] == today.isoformat()
    assert data["total_locks"] == 2
    # Weeks sorted ascending by week_start; Monday-anchored.
    week_starts = [week["week_start"] for week in data["weeks"]]
    assert week_starts == sorted(week_starts)
    for week_start in week_starts:
        start = date.fromisoformat(week_start)
        assert start.weekday() == 0  # Monday-anchored
    all_locks = [
        lock for week in data["weeks"] for lock in week["locks"]
    ]
    assert len(all_locks) == 2
    expired = next(lock for lock in all_locks if lock["ticker"] == "ABC")
    assert expired["active"] is False
    assert expired["days_remaining"] == 0
    active = next(lock for lock in all_locks if lock["ticker"] == "XYZ")
    assert active["active"] is True
    # next_unlock is the earliest ACTIVE lock.
    assert data["next_unlock"]["ticker"] == "XYZ"


def test_wash_calendar_empty(client: TestClient) -> None:
    _login(client)
    data = client.get(WASH_CALENDAR_URL).json()
    assert data["weeks"] == []
    assert data["total_locks"] == 0
    assert data["next_unlock"] is None


def test_tax_package_csv(client: TestClient) -> None:
    unauth = client.get(PACKAGE_CSV_URL)
    assert unauth.status_code == 401

    _login(client)
    _seed_gain_and_dividend()
    _seed_tax_documents(withheld_w2="200.00", withheld_1099="50.00")

    response = client.get(PACKAGE_CSV_URL)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    lines = response.text.strip().splitlines()
    header = lines[0].split(",")
    assert header == [
        "source",
        "tax_year",
        "issuer",
        "form_type",
        "box1_wages",
        "box2_federal_withheld",
        "box3_ss_wages",
        "realized_pnl",
        "dividends",
        "estimated_tax",
    ]
    # Two tax-document rows (newest issuer order: BROKERAGE before ACME CORP
    # is NOT guaranteed — rows sort by year desc, then issuer asc) then one
    # ledger-totals row for the current year.
    sources = [line.split(",")[0] for line in lines[1:]]
    assert sources.count("tax_document") == 2
    assert sources.count("ledger_totals") == 1
    doc_rows = [line for line in lines[1:] if line.startswith("tax_document")]
    withheld_cells = {
        line.split(",")[2]: line.split(",")[5] for line in doc_rows
    }
    assert withheld_cells["ACME CORP"] == "200.00"
    assert withheld_cells["BROKERAGE"] == "50.00"
    ledger_row = next(line for line in lines[1:] if line.startswith("ledger_totals"))
    cells = ledger_row.split(",")
    assert cells[1] == str(date.today().year)
    assert cells[7] == "500.00"  # realized_pnl
    assert cells[8] == "25.00"  # dividends
    assert cells[9] == "141.75"  # estimated_tax