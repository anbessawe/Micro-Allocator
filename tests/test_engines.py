"""
Tests for the strategy toggles added to the allocation and radar engines:

- BEAR buy-the-dip routing (half shield / half core) behind ``bear_core_dip``.
- Momentum-based core rotation behind ``core_rotation`` (with a floor).
- Diversified radar ETF sleeve behind ``radar_etf``.
- Income engine investing into ``income_ticker``.
"""

from __future__ import annotations

import os
import sys
from decimal import Decimal
from types import SimpleNamespace

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")

from core.db import VaultDB  # noqa: E402
from core.ledger import record_deposit  # noqa: E402
from engines.allocation import (  # noqa: E402
    _rotated_core_weights,
    run_income_engine,
    run_shield_and_core,
)
from engines.sec_radar import run_radar  # noqa: E402


class FakeBar:
    def __init__(self, close: str):
        self.close = close


class FakeBroker:
    """Deterministic broker: configurable prices, regimes and fills."""

    def __init__(
        self,
        prices: dict[str, Decimal],
        spy_price: Decimal = Decimal("500.00"),
        spy_sma: Decimal = Decimal("450.00"),
        series: dict[str, list[str]] | None = None,
        pending: Decimal = Decimal("0.00"),
    ):
        self.prices = prices
        self.spy_price = spy_price
        self.spy_sma = spy_sma
        self.series = series or {}
        self.pending = pending
        self.orders: list[tuple[str, str, Decimal]] = []

    def sma_200(self, ticker: str = "SPY"):
        return self.spy_price, self.spy_sma

    def price(self, ticker: str) -> Decimal:
        return self.prices[ticker]

    def daily_bars(self, ticker: str, limit: int = 140):
        closes = self.series.get(ticker, [])
        return [FakeBar(c) for c in closes[-limit:]]

    def pending_notional(self, db) -> Decimal:
        return self.pending

    def settled_cash(self, db) -> Decimal:
        return db.get_engine_cash("core") + db.get_engine_cash("radar") + db.get_engine_cash("shield") + db.get_engine_cash("income")

    def buy_notional(self, db, ticker, usd, engine, client_order_id, today, stop_price=None, fill_timeout=None):
        from core.ledger import record_buy

        self.orders.append((ticker, engine, usd))
        price = self.prices.get(ticker, Decimal("100.00"))
        shares = (usd / price).quantize(Decimal("0.000000001"))
        record_buy(db, ticker, engine, usd, shares, price, today.isoformat(), client_order_id)
        return {
            "success": True,
            "filled_price": price,
            "filled_shares": shares,
            "order_id": client_order_id,
        }


def approve_gate(context_type: str, summary: str):
    return SimpleNamespace(decision="APPROVE", reason="ok")


def veto_gate(context_type: str, summary: str):
    return SimpleNamespace(decision="VETO", reason="no")


@pytest.fixture()
def db():
    vault = VaultDB(":memory:")
    record_deposit(vault, Decimal("100.00"), Decimal("50.00"), "2026-12-17T00:00:00", "ref1")
    return vault


BASE_CFG = {
    "min_order": Decimal("10.00"),
    "shield_ticker": "SGOV",
    "tax_sgov_batch": Decimal("25.00"),
    "core_weights": {"VOO": Decimal("0.75"), "QQQ": Decimal("0.25")},
}


def _prices():
    return {
        "VOO": Decimal("500.00"),
        "QQQ": Decimal("400.00"),
        "SPY": Decimal("500.00"),
        "SGOV": Decimal("100.00"),
        "JEPQ": Decimal("55.00"),
        "QQQ2": Decimal("400.00"),
    }


# ---------------------------------------------------------------------------
# BEAR regime routing
# ---------------------------------------------------------------------------


def test_bear_routes_all_to_shield_by_default(db):
    broker = FakeBroker(_prices(), spy_price=Decimal("400.00"), spy_sma=Decimal("450.00"))
    orders = run_shield_and_core(db, broker, approve_gate, __import__("datetime").date(2026, 12, 17), dict(BASE_CFG))
    assert len(orders) == 1
    ticker, engine, usd = broker.orders[0]
    assert ticker == "SGOV" and engine == "core"
    assert usd == Decimal("65.00")


def test_bear_core_dip_splits_half_shield_half_core(db):
    broker = FakeBroker(_prices(), spy_price=Decimal("400.00"), spy_sma=Decimal("450.00"))
    cfg = {**BASE_CFG, "bear_core_dip": True}
    orders = run_shield_and_core(db, broker, approve_gate, __import__("datetime").date(2026, 12, 17), cfg)
    # Dip = 32.50: VOO gets 24.38 (placed), QQQ gets 8.13 (< 10 min order,
    # skipped), shield gets 32.50.
    assert len(orders) == 2
    by_ticker = {o[0]: o for o in broker.orders}
    assert by_ticker["SGOV"][2] == Decimal("32.50")
    assert by_ticker["VOO"][2] == Decimal("24.38")
    assert "QQQ" not in by_ticker


def test_bear_dip_respects_gate_veto(db):
    broker = FakeBroker(_prices(), spy_price=Decimal("400.00"), spy_sma=Decimal("450.00"))
    cfg = {**BASE_CFG, "bear_core_dip": True}
    orders = run_shield_and_core(db, broker, veto_gate, __import__("datetime").date(2026, 12, 17), cfg)
    assert orders == []


# ---------------------------------------------------------------------------
# Core rotation
# ---------------------------------------------------------------------------


def test_rotation_tilts_toward_momentum_with_floor():
    up = [str(Decimal("100") * Decimal("1.005") ** i) for i in range(140)]
    flat = [str(Decimal("100")) for _ in range(140)]
    broker = FakeBroker(_prices(), series={"VOO": up, "QQQ": flat})
    weights = {"VOO": Decimal("0.75"), "QQQ": Decimal("0.25")}
    # floor 0.10: bases are 0.10 each (total 0.20), the 0.80 remainder goes
    # entirely to the momentum leader (VOO normalized 1.0) -> VOO 0.90.
    rotated = _rotated_core_weights(broker, weights, {"core_rotation": True, "rotation_floor": Decimal("0.10")})
    assert rotated["VOO"] == Decimal("0.90")
    assert rotated["QQQ"] == Decimal("0.10")
    total = sum(rotated.values(), Decimal("0.00"))
    assert abs(total - Decimal("1.00")) < Decimal("0.0001")


def test_rotation_spreads_remainder_across_momentum():
    """Three tickers: the remainder splits proportional to normalized momentum."""
    strong = [str(Decimal("100") * Decimal("1.01") ** i) for i in range(140)]
    mild = [str(Decimal("100") * Decimal("1.002") ** i) for i in range(140)]
    flat = [str(Decimal("100")) for _ in range(140)]
    broker = FakeBroker(
        {**_prices(), "SPY2": Decimal("100.00")},
        series={"VOO": strong, "QQQ": mild, "SPY2": flat},
    )
    weights = {"VOO": Decimal("0.50"), "QQQ": Decimal("0.30"), "SPY2": Decimal("0.20")}
    rotated = _rotated_core_weights(broker, weights, {"core_rotation": True, "rotation_floor": Decimal("0.05")})
    # Bases: 0.05 each (total 0.15); remainder 0.85 splits by normalized
    # momentum. Strong > mild > flat, so VOO ends up highest.
    assert rotated["VOO"] > rotated["QQQ"] > rotated["SPY2"]
    assert rotated["VOO"] > Decimal("0.50")
    total = sum(rotated.values(), Decimal("0.00"))
    assert abs(total - Decimal("1.00")) < Decimal("0.0001")


def test_rotation_disabled_keeps_weights():
    broker = FakeBroker(_prices(), series={"VOO": ["100"] * 140, "QQQ": ["100"] * 140})
    weights = {"VOO": Decimal("0.75"), "QQQ": Decimal("0.25")}
    rotated = _rotated_core_weights(broker, weights, {"core_rotation": False})
    assert rotated == weights


def test_rotation_fail_safe_without_history():
    broker = FakeBroker(_prices(), series={})  # no bars at all
    weights = {"VOO": Decimal("0.75"), "QQQ": Decimal("0.25")}
    rotated = _rotated_core_weights(broker, weights, {"core_rotation": True})
    assert rotated == weights


def test_rotation_applied_in_bull_regime(db):
    up = [str(Decimal("100") * Decimal("1.01") ** i) for i in range(140)]
    flat = [str(Decimal("100")) for _ in range(140)]
    broker = FakeBroker(_prices(), series={"VOO": up, "QQQ": flat})
    cfg = {
        **BASE_CFG,
        "core_rotation": True,
        "rotation_floor": Decimal("0.10"),
    }
    orders = run_shield_and_core(db, broker, approve_gate, __import__("datetime").date(2026, 12, 17), cfg)
    # Rotated VOO weight 0.90 -> 58.50 (placed); QQQ 0.10 -> 6.50 (< min
    # order, skipped).
    assert orders == ["core_VOO_2026-12-17"]
    voo_order = next(o for o in broker.orders if o[0] == "VOO")
    assert voo_order[2] == Decimal("58.50")


# ---------------------------------------------------------------------------
# Radar ETF sleeve
# ---------------------------------------------------------------------------


def test_radar_etf_takes_half_and_picks_split_rest(db):
    broker = FakeBroker(_prices())
    cfg = {
        **BASE_CFG,
        "watchlist": ["GOOD"],
        "fundamentals": {"GOOD": {"ocf": "100", "capex": "10", "rev_yoy": "0.50"}},
        "radar_etf": "QQQ",
    }
    orders = run_radar(db, broker, approve_gate, __import__("datetime").date(2026, 12, 17), cfg)
    assert len(orders) == 2
    etf_order = next(o for o in broker.orders if o[0] == "QQQ")
    pick_order = next(o for o in broker.orders if o[0] == "GOOD")
    assert etf_order[1] == "radar"
    assert etf_order[2] == Decimal("10.00")  # half of radar cash 20
    assert pick_order[2] == Decimal("10.00")


def test_radar_etf_veto_skips_only_etf(db):
    broker = FakeBroker(_prices())
    cfg = {
        **BASE_CFG,
        "watchlist": ["GOOD"],
        "fundamentals": {"GOOD": {"ocf": "100", "capex": "10", "rev_yoy": "0.50"}},
        "radar_etf": "QQQ",
    }

    def selective_gate(context_type: str, summary: str):
        if context_type == "RADAR_ETF":
            return veto_gate(context_type, summary)
        return approve_gate(context_type, summary)

    orders = run_radar(db, broker, selective_gate, __import__("datetime").date(2026, 12, 17), cfg)
    assert len(orders) == 1
    assert broker.orders[0][0] == "GOOD"


def test_radar_without_etf_unchanged(db):
    broker = FakeBroker(_prices())
    cfg = {
        **BASE_CFG,
        "watchlist": ["GOOD"],
        "fundamentals": {"GOOD": {"ocf": "100", "capex": "10", "rev_yoy": "0.50"}},
    }
    orders = run_radar(db, broker, approve_gate, __import__("datetime").date(2026, 12, 17), cfg)
    assert len(orders) == 1
    assert broker.orders[0][2] == Decimal("20.00")


# ---------------------------------------------------------------------------
# Income engine
# ---------------------------------------------------------------------------


def test_income_engine_invests_when_configured(db):
    broker = FakeBroker(_prices())
    cfg = {**BASE_CFG, "income_ticker": "JEPQ"}
    # Give the income engine cash via a 4-way-split deposit.
    record_deposit(
        db,
        Decimal("100.00"),
        Decimal("50.00"),
        "2026-12-18T00:00:00",
        "ref2",
        splits={
            "core": Decimal("0.60"),
            "radar": Decimal("0.15"),
            "shield": Decimal("0.10"),
            "income": Decimal("0.15"),
        },
    )
    orders = run_income_engine(db, broker, approve_gate, __import__("datetime").date(2026, 12, 18), cfg)
    assert len(orders) == 1
    assert broker.orders[0][0] == "JEPQ"
    assert broker.orders[0][1] == "income"


def test_income_engine_disabled_without_ticker(db):
    broker = FakeBroker(_prices())
    orders = run_income_engine(db, broker, approve_gate, __import__("datetime").date(2026, 12, 17), dict(BASE_CFG))
    assert orders == []


def test_income_engine_respects_gate(db):
    broker = FakeBroker(_prices())
    cfg = {**BASE_CFG, "income_ticker": "JEPQ"}
    record_deposit(
        db,
        Decimal("100.00"),
        Decimal("50.00"),
        "2026-12-18T00:00:00",
        "ref3",
        splits={
            "core": Decimal("0.60"),
            "radar": Decimal("0.15"),
            "shield": Decimal("0.10"),
            "income": Decimal("0.15"),
        },
    )
    orders = run_income_engine(db, broker, veto_gate, __import__("datetime").date(2026, 12, 18), cfg)
    assert orders == []


# ---------------------------------------------------------------------------
# Pending-order cash commitment
# ---------------------------------------------------------------------------


def test_pending_notional_is_subtracted_from_core_cash(db):
    """Core cash committed to a pending order is not re-invested."""
    # Core cash is 65.00; 50.00 is already committed to a pending VOO order,
    # leaving 15.00 investable. VOO takes 11.25 (placed), QQQ 3.75 (< min
    # order, skipped).
    broker = FakeBroker(_prices(), pending=Decimal("50.00"))
    orders = run_shield_and_core(
        db, broker, approve_gate, __import__("datetime").date(2026, 12, 17), dict(BASE_CFG)
    )
    assert orders == ["core_VOO_2026-12-17"]
    assert broker.orders[0] == ("VOO", "core", Decimal("11.25"))


def test_pending_notional_blocks_small_cash(db):
    """When pending notional exceeds engine cash, no new orders are placed."""
    broker = FakeBroker(_prices(), pending=Decimal("70.00"))
    orders = run_shield_and_core(
        db, broker, approve_gate, __import__("datetime").date(2026, 12, 17), dict(BASE_CFG)
    )
    assert orders == []


def test_income_engine_respects_pending_notional(db):
    broker = FakeBroker(_prices(), pending=Decimal("20.00"))
    cfg = {**BASE_CFG, "income_ticker": "JEPQ"}
    record_deposit(
        db,
        Decimal("100.00"),
        Decimal("50.00"),
        "2026-12-18T00:00:00",
        "ref4",
        splits={
            "core": Decimal("0.60"),
            "radar": Decimal("0.15"),
            "shield": Decimal("0.10"),
            "income": Decimal("0.15"),
        },
    )
    # Income cash is 15.00; 20.00 pending leaves nothing investable.
    orders = run_income_engine(
        db, broker, approve_gate, __import__("datetime").date(2026, 12, 18), cfg
    )
    assert orders == []


def test_bear_core_dip_rounds_half_up(db):
    """BEAR_CORE_SHARE quantizes the dip with ROUND_HALF_UP.

    The ``db`` fixture's $100.00 deposit leaves core cash 65.00, so the
    dip is ``65.00 × 0.50 = 32.50`` — one cent SHORT of the tie. Adding
    one more cent of core cash makes investable 65.01 and the dip
    ``65.01 × 0.50 = 32.505``: an exact half-cent tie that must round UP
    to 32.51 (ROUND_HALF_EVEN would produce 32.50). The shield leg is the
    investable amount minus the dip (32.50); of the core-weight shares
    only VOO's 24.38 clears the 10.00 minimum (QQQ's 8.13 is skipped), so
    exactly two orders are placed and the SGOV amount proves the tie
    rounded up.
    """
    record_deposit(
        db,
        Decimal("0.01"),
        Decimal("50.00"),
        "2026-12-18T00:00:00",
        "ref_half_up_cent",
        splits={"core": Decimal("1.0")},
    )
    broker = FakeBroker(_prices(), spy_price=Decimal("400.00"), spy_sma=Decimal("450.00"))
    cfg = {**BASE_CFG, "bear_core_dip": True}
    orders = run_shield_and_core(db, broker, approve_gate, __import__("datetime").date(2026, 12, 18), cfg)
    assert len(orders) == 2
    by_ticker = {o[0]: o for o in broker.orders}
    assert by_ticker["VOO"][2] == Decimal("24.38")
    assert by_ticker["SGOV"][2] == Decimal("32.50")
    assert "QQQ" not in by_ticker
