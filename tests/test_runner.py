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

from core.db import SQLAlchemyVaultDB
from core.ledger import record_buy, record_deposit

import runner


@pytest.fixture()
def vault(tmp_path):
    """A SQLAlchemyVaultDB over a fresh SQLite file-based app database.

    ``api.database`` builds its engine at import time, so the fixture
    rebinds the module-level ``engine``/``SessionLocal`` to its own file —
    and RESTORES both in ``finally``. Without the restore, later test
    modules saw an engine pointing at this test's (disposed) temp file and
    the suite's outcome depended on collection order.
    """
    database_url = f"sqlite+pysqlite:///{tmp_path / 'app.db'}"
    original_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = database_url
    import api.database as api_database
    from api.models import KVState  # noqa: F401  (register ORM models)

    original_engine = api_database.engine
    fresh_engine = api_database.build_engine(database_url)
    api_database.engine = fresh_engine
    api_database.SessionLocal.configure(bind=fresh_engine)
    api_database.init_db(fresh_engine)
    session = api_database.SessionLocal()
    db = SQLAlchemyVaultDB(session)
    try:
        yield db
    finally:
        session.close()
        api_database.engine = original_engine
        api_database.SessionLocal.configure(bind=original_engine)
        fresh_engine.dispose()
        if original_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = original_url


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


def test_merge_saved_settings_overrides_yaml(vault):
    """The runner merges persisted Settings over the YAML config."""
    from api.schemas import InvestmentsSettings
    from api.services import sections as sections_service

    sections_service.save_section_settings(
        vault.session,
        "investments",
        InvestmentsSettings(
            splits={
                "core": Decimal("0.50"),
                "radar": Decimal("0.20"),
                "shield": Decimal("0.20"),
                "income": Decimal("0.10"),
            },
            income_ticker="JEPQ",
            radar_etf="QQQ",
        ),
    )
    cfg: dict = {
        "splits": {"core": Decimal("0.65"), "radar": Decimal("0.20"), "shield": Decimal("0.15")},
        "income_ticker": "",
        "radar_etf": "",
    }
    merged = runner._merge_saved_settings(vault.session, cfg)
    assert merged["splits"]["core"] == Decimal("0.50")
    assert merged["splits"]["income"] == Decimal("0.10")
    assert merged["income_ticker"] == "JEPQ"
    assert merged["radar_etf"] == "QQQ"


def test_merge_saved_settings_without_session_is_noop():
    """The SQLite backend (no session) leaves the YAML config untouched."""
    cfg: dict = {"splits": {"core": Decimal("0.65")}}
    assert runner._merge_saved_settings(None, cfg) is cfg


def test_paper_settled_cash_capped_by_virtual_cap(monkeypatch):
    """Paper mode never lets broker cash exceed the ledger's virtual_cap."""
    from core.broker import AlpacaBroker

    broker = object.__new__(AlpacaBroker)
    broker.is_paper = True
    broker.trading_client = SimpleNamespace(
        get_account=lambda: SimpleNamespace(cash=Decimal("100000.00"), cash_withdrawable=None)
    )

    class _FakeVault:
        def __init__(self, cap: str):
            self._cap = cap

        def get_state(self, key: str) -> str:
            return self._cap if key == "virtual_cap" else ""

    # Ledger only received $100: the broker's $100k is a ceiling, not capital.
    assert broker.settled_cash(_FakeVault("100.00")) == Decimal("100.00")
    # A larger ledger cap lifts the ceiling up to the broker balance.
    assert broker.settled_cash(_FakeVault("250000.00")) == Decimal("100000.00")

    # Live mode ignores virtual_cap entirely.
    broker.is_paper = False
    assert broker.settled_cash(_FakeVault("100.00")) == Decimal("100000.00")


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


def test_runner_paper_cycle_refreshes_calibration_snapshots(vault, capsys, monkeypatch):
    """The daily cycle idempotently refreshes forecast snapshots."""
    record_deposit(vault, Decimal("100.00"), Decimal("50.00"), "2026-12-17T00:00:00", "seed")
    cfg: dict = {
        "min_order": Decimal("10.00"),
        "shield_ticker": "SGOV",
        "tax_sgov_batch": Decimal("25.00"),
        "core_weights": {"VOO": Decimal("1.00")},
        "watchlist": [],
        "tax_rate": Decimal("0.27"),
    }
    monkeypatch.setattr(
        runner,
        "_make_gate_fn",
        lambda _cfg: (lambda context_type, summary: SimpleNamespace(decision="APPROVE", reason="ok")),
    )
    exit_code = runner._run(_args(), cfg, vault, lambda: None)
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Calibration snapshots refreshed" in out

    from api.models import ForecastSnapshot
    from api.services import sections as sections_service

    result = sections_service.capture_forecast_snapshots(
        vault.session, cfg, sections=["overall"]
    )
    assert result["skipped_sections"] == []
    vault.session.commit()
    rows = vault.session.query(ForecastSnapshot).filter(
        ForecastSnapshot.section == "overall"
    ).all()
    assert len(rows) >= 1
    # Idempotent: a second capture refreshes the same rows, no duplicates.
    sections_service.capture_forecast_snapshots(vault.session, cfg, sections=["overall"])
    vault.session.commit()
    assert (
        vault.session.query(ForecastSnapshot)
        .filter(ForecastSnapshot.section == "overall")
        .count()
        == len(rows)
    )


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


def test_alpaca_activity_records_csd_csw_div(vault):
    """The CSD/CSW/DIV activity paths record through the ledger functions.

    The cleanup slice's regression pin: ``_record_activity`` calls
    ``record_deposit`` / ``record_payout`` / ``record_dividend``, but the
    module imported only ``can_buy`` / ``record_buy`` / ``record_sell`` —
    a latent NameError on every Alpaca activity sync (the simulation
    broker's ``sync_activities`` returns 0, so no test exercised the path
    until this pin). A CSD activity must land as a deposit split across
    the engines; a DIV as a dividend; a CSW as a payout; a re-sync of the
    same ref records nothing (the ledger's ref idempotency).
    """
    broker = _fake_alpaca_broker()
    # The CSD path prices the deposit at the VOO quote.
    broker.price = lambda _ticker: Decimal("50.00")

    deposit = SimpleNamespace(
        activity_type="CSD", id="csd-1", symbol="", net_amount="100.00",
        date="2026-12-17T00:00:00",
    )
    dividend = SimpleNamespace(
        activity_type="DIV", id="div-1", symbol="AAPL", net_amount="5.00",
        date="2026-12-17T00:00:00",
    )
    payout = SimpleNamespace(
        activity_type="CSW", id="csw-1", symbol="", net_amount="2.00",
        date="2026-12-17T00:00:00",
    )
    assert broker._record_activity(vault, deposit) == 1
    assert broker._record_activity(vault, dividend) == 1
    assert broker._record_activity(vault, payout) == 1

    # The deposit split: 65% core / 20% radar / 15% shield of $100.
    assert vault.get_engine_cash("core") >= Decimal("65.00")
    assert vault.get_engine_cash("radar") >= Decimal("20.00")
    assert vault.get_engine_cash("shield") >= Decimal("15.00")

    # The ref-id idempotency: a second sync of the same activities
    # records nothing (and the no-ref guard returns 0).
    assert broker._record_activity(vault, deposit) == 0
    assert broker._record_activity(
        vault, SimpleNamespace(activity_type="CSD", id="", symbol="",
                               net_amount="1.00", date="2026-12-17T00:00:00")
    ) == 0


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

def test_make_gate_fn_warns_and_logs_verdict(monkeypatch, capsys):
    """Unconfigured LLM_HOST is called out and each verdict is logged."""
    from ai.gate import GateVerdict

    monkeypatch.delenv("LLM_HOST", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.setattr(
        runner,
        "ask_risk_gate",
        lambda *args, **kwargs: GateVerdict(decision="VETO", reason="test veto"),
    )
    gate_fn = runner._make_gate_fn({})
    verdict = gate_fn("MACRO_NEWS", "summary")
    assert verdict.decision == "VETO"
    out = capsys.readouterr().out
    assert "Warning: LLM_HOST is not configured" in out
    assert "Risk gate [MACRO_NEWS]: VETO - test veto" in out


def test_make_gate_fn_accepts_legacy_ollama_host(monkeypatch, capsys):
    """A legacy OLLAMA_HOST env var is mapped onto LLM_HOST."""
    from ai.gate import GateVerdict

    monkeypatch.delenv("LLM_HOST", raising=False)
    monkeypatch.setenv("OLLAMA_HOST", "http://legacy:11434")
    monkeypatch.setattr(
        runner,
        "ask_risk_gate",
        lambda *args, **kwargs: GateVerdict(decision="APPROVE", reason="ok"),
    )
    gate_fn = runner._make_gate_fn({})
    assert os.environ["LLM_HOST"] == "http://legacy:11434"
    verdict = gate_fn("SEC_10Q", "summary")
    assert verdict.decision == "APPROVE"
    out = capsys.readouterr().out
    assert "Warning: LLM_HOST is not configured" not in out
