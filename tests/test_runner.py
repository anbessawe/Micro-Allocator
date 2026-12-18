"""
Tests for the runner's app-database path (``--use-app-db``).

Covers the SQLAlchemyVaultDB adapter and the mode-aware runner: deposits
recorded through the adapter land in the same ledger the API reads, the
persisted trading mode gates the engine, and live mode without credentials
fails cleanly. Runs against a SQLite-backed app database so no PostgreSQL
server is required.
"""

from __future__ import annotations

import argparse
import os
import sys
from decimal import Decimal
from types import SimpleNamespace

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
os.environ.setdefault("ALPACA_PAPER", "true")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")

from core.broker import SimulationBroker  # noqa: E402
from core.db import SQLAlchemyVaultDB  # noqa: E402
from core.ledger import record_buy, record_deposit  # noqa: E402

import runner  # noqa: E402


@pytest.fixture()
def vault(tmp_path):
    """A SQLAlchemyVaultDB over a fresh SQLite file-based app database."""
    os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{tmp_path / 'app.db'}"
    from api.database import SessionLocal, engine, init_db
    from api.models import KVState  # noqa: F401  (register ORM models)

    init_db()
    session = SessionLocal()
    db = SQLAlchemyVaultDB(session)
    try:
        yield db
    finally:
        session.close()
        engine.dispose()


def _args(**overrides) -> argparse.Namespace:
    defaults = {
        "simulate_deposit": None,
        "voo_price": None,
        "replay": None,
        "config": "config.yaml",
        "use_app_db": True,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def test_sqlalchemy_vaultdb_deposit_roundtrip(vault):
    """Deposits split across engines and are visible through the adapter."""
    assert record_deposit(vault, Decimal("100.00"), Decimal("50.00"), "2026-12-17T00:00:00", "ref1") is True
    assert vault.get_engine_cash("core") == Decimal("65.00")
    assert vault.get_engine_cash("radar") == Decimal("20.00")
    assert vault.get_engine_cash("shield") == Decimal("15.00")
    assert Decimal(vault.get_state("virtual_cap")) == Decimal("100.00")
    # Idempotency: the same reference is not applied twice.
    assert record_deposit(vault, Decimal("100.00"), Decimal("50.00"), "2026-12-17T00:00:00", "ref1") is False

    recent = vault.get_recent_ledger(10)
    assert any(entry["kind"] == "SHADOW_VOO" for entry in recent)
    assert sum(entry["usd"] for entry in recent if entry["kind"] == "DEPOSIT") == Decimal("100.00")


def test_sqlalchemy_vaultdb_positions_and_cash(vault):
    """Buys create positions and reduce engine cash through the adapter."""
    record_deposit(vault, Decimal("100.00"), Decimal("50.00"), "2026-12-17T00:00:00", "ref1")
    record_buy(vault, "VOO", "core", Decimal("50.00"), Decimal("1.00"), Decimal("50.00"), "2026-12-17T00:00:00", "ref_buy")
    vault.session.commit()

    position = vault.get_position("VOO", "core")
    assert position is not None
    assert position["shares"] == Decimal("1.00")
    assert position["basis"] == Decimal("50.00")
    assert vault.get_held_tickers() == ["VOO"]
    assert vault.get_engine_cash("core") == Decimal("15.00")


def test_runner_resolve_mode_defaults_and_off(vault):
    """Seeded mode is paper; an explicit off state is honored verbatim."""
    cfg: dict = {}
    assert runner._resolve_mode(vault, cfg) == "paper"
    assert cfg["trading_mode"] == "paper"

    vault.set_state("trading_mode", "off")
    cfg2: dict = {}
    assert runner._resolve_mode(vault, cfg2) == "off"
    assert cfg2["trading_mode"] == "off"


def test_runner_off_mode_is_idle(vault, capsys):
    """Off mode skips the broker, sync and engines entirely."""
    vault.set_state("trading_mode", "off")
    cfg: dict = {"min_order": Decimal("10.00")}
    assert runner._run(_args(), cfg, vault, lambda: None) == 0
    out = capsys.readouterr().out
    assert "trading mode: off" in out
    assert "engine is idle" in out


def test_runner_simulated_prices_applied(vault):
    """Paper mode without Alpaca keys seeds the deterministic price map."""
    cfg: dict = {}
    runner._resolve_mode(vault, cfg)
    runner._apply_simulated_prices(cfg, cfg["trading_mode"])
    assert cfg["prices"]["VOO"] == Decimal("540.00")
    assert cfg["prices"]["SGOV"] == Decimal("100.50")
    # Existing configured prices win over the simulated defaults.
    cfg["prices"] = {"VOO": Decimal("600.00")}
    runner._apply_simulated_prices(cfg, "paper")
    assert cfg["prices"]["VOO"] == Decimal("600.00")
    assert cfg["prices"]["QQQ"] == Decimal("480.00")


def test_runner_paper_cycle_records_into_app_db(vault, capsys, monkeypatch):
    """A paper-mode cycle deposits + trades and writes to the app ledger."""
    record_deposit(vault, Decimal("100.00"), Decimal("50.00"), "2026-12-17T00:00:00", "seed")
    cfg: dict = {
        "min_order": Decimal("10.00"),
        "shield_ticker": "SGOV",
        "tax_sgov_batch": Decimal("25.00"),
        "core_weights": {"VOO": Decimal("1.00")},
        "watchlist": [],
        "tax_rate": Decimal("0.27"),
    }
    # Approve the AI risk gate so the allocation engine actually buys
    # (Ollama is not reachable in tests; the gate would fail safe to VETO).
    monkeypatch.setattr(
        runner,
        "_make_gate_fn",
        lambda _cfg: (lambda context_type, summary: SimpleNamespace(decision="APPROVE", reason="ok")),
    )
    exit_code = runner._run(_args(), cfg, vault, lambda: None)
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "trading mode: paper" in out
    assert "Allocation engine submitted" in out
    vault.session.commit()

    # The allocation engine invested the core cash into VOO.
    assert vault.get_held_tickers() == ["VOO"]
    position = vault.get_position("VOO", "core")
    assert position is not None and position["shares"] > Decimal("0.00")


def test_runner_live_without_credentials_fails(vault, monkeypatch):
    """Live mode with no Alpaca credentials exits non-zero with a message."""
    monkeypatch.delenv("ALPACA_API_KEY", raising=False)
    monkeypatch.delenv("ALPACA_SECRET_KEY", raising=False)
    vault.set_state("trading_mode", "live")
    cfg: dict = {"min_order": Decimal("10.00")}
    assert runner._run(_args(), cfg, vault, lambda: None) == 1


def test_runner_simulate_deposit_via_app_db(vault, capsys):
    """--simulate-deposit records into the app ledger using a broker price."""
    cfg: dict = {}
    runner._resolve_mode(vault, cfg)
    runner._apply_simulated_prices(cfg, cfg["trading_mode"])
    exit_code = runner._run(
        _args(simulate_deposit="100.00", voo_price="50.00"), cfg, vault, lambda: None
    )
    assert exit_code == 0
    assert "Deposit recorded" in capsys.readouterr().out
    vault.session.commit()
    assert vault.get_engine_cash("core") == Decimal("65.00")


def _fake_alpaca_broker():
    """An AlpacaBroker with a fake trading client (no SDK credentials)."""
    from core.broker import AlpacaBroker

    broker = object.__new__(AlpacaBroker)
    broker.is_paper = True
    broker.trading_client = SimpleNamespace(get_order_by_id=_get_order_by_id)
    return broker


class _FakeOrder:
    def __init__(self, order_id, status, filled_qty=None, filled_avg_price=None):
        self.id = order_id
        self.status = status
        self.filled_qty = filled_qty
        self.filled_avg_price = filled_avg_price


def _get_order_by_id(order_id):
    return _ORDER_REGISTRY[order_id]


_ORDER_REGISTRY: dict = {}


def test_pending_orders_are_reconciled_into_the_ledger(vault):
    """Orders left pending by a market-closed run are recorded when they fill."""
    from datetime import date

    from core.broker import AlpacaBroker

    broker = _fake_alpaca_broker()

    # Seed: a $100 deposit plus a pending order that will fill at 50.00.
    record_deposit(vault, Decimal("100.00"), Decimal("50.00"), "2026-12-17T00:00:00", "ref1")
    _ORDER_REGISTRY["alpaca-1"] = _FakeOrder(
        "alpaca-1", "ACCEPTED", filled_qty=None, filled_avg_price=None
    )
    broker._remember_pending(vault, "core_VOO_2026-12-17", _FakeOrder("alpaca-1", "ACCEPTED"), "VOO", "core")
    assert broker.reconcile_pending(vault, date(2026, 12, 17)) == 0
    assert vault.get_position("VOO", "core") is None

    # The order fills at the next open; reconcile records the fill once.
    _ORDER_REGISTRY["alpaca-1"] = _FakeOrder(
        "alpaca-1", "FILLED", filled_qty="0.4875", filled_avg_price="50.00"
    )
    assert broker.reconcile_pending(vault, date(2026, 12, 18)) == 1
    position = vault.get_position("VOO", "core")
    assert position is not None and position["shares"] == Decimal("0.4875")
    # The pending entry is dropped after recording.
    assert broker.get_state_json(vault, "pending_orders") == {"orders": {}}
    # A second reconcile double-counts nothing.
    assert broker.reconcile_pending(vault, date(2026, 12, 18)) == 0

    # Canceled/expired orders are dropped without recording.
    broker._remember_pending(vault, "core_QQQ_2026-12-19", _FakeOrder("alpaca-2", "CANCELED"), "QQQ", "core")
    _ORDER_REGISTRY["alpaca-2"] = _FakeOrder("alpaca-2", "CANCELED")
    assert broker.reconcile_pending(vault, date(2026, 12, 19)) == 0
    assert vault.get_position("QQQ", "core") is None
    assert broker.get_state_json(vault, "pending_orders") == {"orders": {}}