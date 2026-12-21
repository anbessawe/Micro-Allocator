"""
Tests for the engine-built watchlist scanner.

Covers deterministic scoring (momentum/volatility ranking), the frequency
gate (interval, wash locks, radar cash, paused/off modes), persistence of
the suggestion through kv_state, and the API service's merge/apply/dismiss
semantics.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")

from scanners.watchlist import (  # noqa: E402
    SCAN_STATE_KEY,
    SUGGESTION_KEY,
    compute_metrics,
    run_watchlist_scan,
    scan_gate,
    score_candidates,
)


class FakeBar:
    def __init__(self, close: str):
        self.close = close


class FakeBroker:
    """Serves deterministic price series for scanner tests."""

    def __init__(self, series: dict[str, list[str]]):
        self.series = series

    def daily_bars(self, ticker: str, limit: int = 140):
        closes = self.series.get(ticker, [])
        return [FakeBar(close) for close in closes[-limit:]]


def _series(start: Decimal, step_pct: Decimal, count: int = 140) -> list[str]:
    """A strictly monotonic series with a fixed daily percentage step."""
    closes = []
    value = start
    for _ in range(count):
        closes.append(str(value))
        value = value * (Decimal("1") + step_pct)
    return closes


def _approve_gate(context_type: str, summary: str):
    return SimpleNamespace(decision="APPROVE", reason="Momentum leaders look solid.")


@pytest.fixture()
def vault():
    """A SQLAlchemyVaultDB over a freshly reset in-memory app database.

    Reuses the shared in-memory SQLite engine from ``api.database`` (the
    same one the ``client`` fixture resets) instead of switching the
    module-level engine to a per-test file: rebinding globals leaked into
    later test modules and coupled the suite to collection order.
    """
    from api.database import Base, SessionLocal, engine, init_db
    from core.db import SQLAlchemyVaultDB

    Base.metadata.drop_all(bind=engine)
    init_db()
    session = SessionLocal()
    db = SQLAlchemyVaultDB(session)
    try:
        yield db
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def test_compute_metrics_rejects_short_series():
    closes = [Decimal(str(100 + i)) for i in range(10)]
    assert compute_metrics(closes) is None


def test_compute_metrics_ranks_momentum_correctly():
    winner = compute_metrics([Decimal(c) for c in _series(Decimal("100"), Decimal("0.004"))])
    loser = compute_metrics([Decimal(c) for c in _series(Decimal("100"), Decimal("-0.002"))])
    assert winner is not None and loser is not None
    assert winner["mom_6m"] > Decimal("20.00")
    assert loser["mom_6m"] < Decimal("-20.00")
    assert winner["vol_3m"] >= Decimal("0.00")


def test_score_candidates_orders_by_score():
    metrics = {
        "GOOD": {
            "mom_1d": Decimal("1.00"),
            "mom_3m": Decimal("30.00"),
            "mom_6m": Decimal("60.00"),
            "vol_3m": Decimal("10.00"),
        },
        "BAD": {
            "mom_1d": Decimal("-1.00"),
            "mom_3m": Decimal("-20.00"),
            "mom_6m": Decimal("-40.00"),
            "vol_3m": Decimal("30.00"),
        },
        "MEH": {
            "mom_1d": Decimal("0.00"),
            "mom_3m": Decimal("5.00"),
            "mom_6m": Decimal("10.00"),
            "vol_3m": Decimal("15.00"),
        },
    }
    ranked = score_candidates(metrics, top_n=3)
    assert [item["ticker"] for item in ranked] == ["GOOD", "MEH", "BAD"]
    assert ranked[0]["score"] > ranked[-1]["score"]
    assert all(Decimal("0.00") <= item["score"] <= Decimal("100.00") for item in ranked)


# ---------------------------------------------------------------------------
# Frequency gate
# ---------------------------------------------------------------------------


def test_scan_gate_requires_radar_cash_and_respects_interval(vault):
    from core.ledger import record_deposit

    record_deposit(vault, Decimal("100.00"), Decimal("50.00"), "2026-12-17T00:00:00", "ref1")
    today = date(2026, 12, 17)

    # Radar has 20.00 >= 10.00 min order -> due.
    allowed, reason = scan_gate(vault, today, 14, Decimal("10.00"))
    assert allowed is True and reason == "due"

    # A scan today blocks the next 14 days.
    vault.set_state(
        SCAN_STATE_KEY,
        json.dumps({"last_scan": datetime(2026, 12, 17, 9, 35).isoformat()}),
    )
    allowed, reason = scan_gate(vault, today, 14, Decimal("10.00"))
    assert allowed is False and "last scan" in reason

    # 15 days later it is due again.
    allowed, reason = scan_gate(vault, date(2027, 1, 1), 14, Decimal("10.00"))
    assert allowed is True


def test_scan_gate_suppressed_by_locks_pause_and_cash(vault):
    today = date(2026, 12, 17)
    # No deposit -> radar cash 0 < min order.
    allowed, reason = scan_gate(vault, today, 14, Decimal("10.00"))
    assert allowed is False and "radar cash" in reason

    from core.ledger import record_deposit

    record_deposit(vault, Decimal("100.00"), Decimal("50.00"), "2026-12-17T00:00:00", "ref1")

    # Active wash lock suppresses.
    vault.register_ref(None, "washref", "2026-12-01")
    from api.models import WashLock

    vault.session.add(WashLock(ticker="VOO", unlock_date="2027-01-01"))
    vault.session.commit()
    allowed, reason = scan_gate(vault, today, 14, Decimal("10.00"))
    assert allowed is False and "wash-sale" in reason

    # Paused suppresses (even with locks cleared).
    vault.session.query(WashLock).delete()
    vault.session.commit()
    vault.set_state("paused", "true")
    allowed, reason = scan_gate(vault, today, 14, Decimal("10.00"))
    assert allowed is False and "paused" in reason


# ---------------------------------------------------------------------------
# Orchestration + persistence
# ---------------------------------------------------------------------------


def test_run_watchlist_scan_stores_suggestion(vault):
    broker = FakeBroker(
        {
            "AAA": _series(Decimal("100"), Decimal("0.005")),
            "BBB": _series(Decimal("100"), Decimal("-0.003")),
            "CCC": _series(Decimal("100"), Decimal("0.002")),
        }
    )
    cfg = {
        "universe": ["AAA", "BBB", "CCC"],
        "min_order": Decimal("10.00"),
        "scan_interval_days": 14,
        "suggest_top_n": 3,
    }
    from core.ledger import record_deposit

    record_deposit(vault, Decimal("100.00"), Decimal("50.00"), "2026-12-17T00:00:00", "ref1")

    suggestion = run_watchlist_scan(
        vault, broker, _approve_gate, cfg, today=date(2026, 12, 17)
    )
    assert suggestion is not None
    assert suggestion["tickers"][0] == "AAA"  # strongest momentum wins
    assert len(suggestion["tickers"]) == 3
    assert "Momentum leaders" in suggestion["notes"]

    stored = json.loads(vault.get_state(SUGGESTION_KEY))
    assert stored["tickers"] == suggestion["tickers"]
    state = json.loads(vault.get_state(SCAN_STATE_KEY))
    assert state["last_scan"]

    # Second run the same day is suppressed by the interval gate.
    again = run_watchlist_scan(
        vault, broker, _approve_gate, cfg, today=date(2026, 12, 17)
    )
    assert again is None
    state = json.loads(vault.get_state(SCAN_STATE_KEY))
    assert "last scan" in state.get("suppressed_reason", "")


def test_run_watchlist_scan_gate_failure_keeps_ranking(vault):
    broker = FakeBroker({"AAA": _series(Decimal("100"), Decimal("0.005"))})
    cfg = {"universe": ["AAA"], "min_order": Decimal("10.00"), "suggest_top_n": 1}
    from core.ledger import record_deposit

    record_deposit(vault, Decimal("100.00"), Decimal("50.00"), "2026-12-17T00:00:00", "ref1")

    def veto_gate(context_type: str, summary: str):
        return SimpleNamespace(decision="VETO", reason="Too rich.")

    suggestion = run_watchlist_scan(
        vault, broker, veto_gate, cfg, today=date(2026, 12, 17)
    )
    assert suggestion is not None
    assert suggestion["tickers"] == ["AAA"]
    assert "VETO" in suggestion["notes"]


# ---------------------------------------------------------------------------
# API service merge / apply / dismiss
# ---------------------------------------------------------------------------


def _session_for(vault):
    return vault.session


def test_sections_service_merge_apply_dismiss(vault):
    from api.schemas import InvestmentsSettings
    from api.services import sections as sections_service

    session = _session_for(vault)
    # Seed valid saved settings (the schema requires a 4-way split).
    sections_service.save_section_settings(
        session,
        "investments",
        InvestmentsSettings(
            splits={
                "core": Decimal("0.65"),
                "radar": Decimal("0.20"),
                "shield": Decimal("0.15"),
                "income": Decimal("0.00"),
            }
        ),
    )
    suggestion = {
        "generated_at": "2026-12-17T09:35:00+00:00",
        "tickers": ["AAA", "BBB"],
        "scores": [],
        "notes": "test",
        "universe_size": 3,
    }
    vault.set_state(SUGGESTION_KEY, json.dumps(suggestion))
    vault.set_state(
        SCAN_STATE_KEY, json.dumps({"last_scan": "2026-12-17T09:35:00+00:00"})
    )
    session.commit()

    # Effective config merges the suggestion under saved entries.
    cfg = sections_service.effective_investment_config(session, {})
    assert cfg["watchlist"] == ["AAA", "BBB"]

    # Apply copies into saved settings (idempotent).
    result = sections_service.apply_watchlist_suggestion(session)
    assert result["watchlist"] == ["AAA", "BBB"]
    again = sections_service.apply_watchlist_suggestion(session)
    assert again["watchlist"] == ["AAA", "BBB"]

    payload = sections_service.get_watchlist_suggestion(session)
    assert payload["suggestion"]["tickers"] == ["AAA", "BBB"]
    assert payload["applied"] is True

    # Dismiss stops auto-merge.
    sections_service.dismiss_watchlist_suggestion(session)
    cfg = sections_service.effective_investment_config(session, {})
    assert cfg["watchlist"] == ["AAA", "BBB"]  # saved settings remain
    # A fresh suggestion does not auto-merge while dismissed.
    vault.set_state(
        SUGGESTION_KEY,
        json.dumps({**suggestion, "tickers": ["CCC"]}),
    )
    session.commit()
    cfg = sections_service.effective_investment_config(session, {})
    assert "CCC" not in cfg["watchlist"]
