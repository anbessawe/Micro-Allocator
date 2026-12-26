#!/usr/bin/env python3
"""
CLI runner for the micro-allocator.

Modes:
  * normal operation (default): sync activities, allocate, run radar, scorecard.
  * --simulate-deposit AMOUNT: record a simulated deposit.
  * --replay DATE: apply recorded events from fixtures/DATE.json.

Backends:
  * SQLite (default): the paper/live ledger files used by the engine tests.
  * --use-app-db: the API's database (PostgreSQL in production), honoring the
    persisted ``kv_state.trading_mode`` (paper/live/off) so the scheduled
    runner trades on — and writes to — the same ledger the web app displays.
"""

import argparse
import json
import os
import sys
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.broker import get_broker
from core.db import VaultDB
from core.ledger import (
    record_deposit,
    record_buy,
    record_sell,
    record_dividend,
    record_payout,
)
from engines.allocation import run_income_engine, run_shield_and_core
from engines.sec_radar import run_radar
from ops.config import load_config
from ops.notify import send_email
from ops.scorecard import build_scorecard
from ai.gate import ask_risk_gate


TRADING_MODES = ("paper", "live", "off")

# Deterministic fallback prices (must mirror api.services.ledger).
SIMULATED_PRICES = {
    "VOO": Decimal("540.00"),
    "QQQ": Decimal("480.00"),
    "SPY": Decimal("580.00"),
    "SGOV": Decimal("100.50"),
}


def _has_alpaca_keys(cfg: dict) -> bool:
    """True when Alpaca credentials are in the environment or app settings."""
    if os.getenv("ALPACA_API_KEY") and os.getenv("ALPACA_SECRET_KEY"):
        return True
    return bool(cfg.get("alpaca_api_key") and cfg.get("alpaca_secret_key"))


def _parse_decimal(raw: str, name: str) -> Decimal:
    try:
        value = Decimal(raw)
    except (InvalidOperation, TypeError) as err:
        raise argparse.ArgumentTypeError(
            f"{name} must be a decimal number"
        ) from err
    if not value.is_finite():
        raise argparse.ArgumentTypeError(f"{name} must be finite")
    return value


def _make_gate_fn(cfg: dict):
    """Build the AI risk-gate callback from config (fail-safe VETO)."""
    import os

    # Seed the LLM endpoint env vars from config so ai.gate (which reads the
    # environment) can reach the omlx server.
    if cfg.get("llm_host"):
        os.environ.setdefault("LLM_HOST", str(cfg["llm_host"]))
    if cfg.get("llm_api_key"):
        os.environ.setdefault("LLM_API_KEY", str(cfg["llm_api_key"]))
    if not os.getenv("LLM_HOST", "").strip():
        legacy_host = os.getenv("OLLAMA_HOST", "").strip()
        if legacy_host:
            os.environ["LLM_HOST"] = legacy_host
        else:
            print(
                "Warning: LLM_HOST is not configured; the AI risk gate will "
                "fail safe to VETO on every decision."
            )

    def gate_fn(context_type: str, summary: str):
        verdict = ask_risk_gate(
            context_type,
            summary,
            model=str(cfg.get("llm_model", "Qwen4-35B-A3B-Uncensored-oQ4e-mtp")),
            timeout=float(cfg.get("llm_timeout", 60.0)),
        )
        print(f"Risk gate [{context_type}]: {verdict.decision} - {verdict.reason}")
        return verdict

    return gate_fn


def _open_db(use_postgres: bool):
    """
    Open the ledger database the runner should operate on.

    Returns ``(db, commit, session)`` where ``commit`` finalizes a run and
    ``session`` is the underlying SQLAlchemy Session (``None`` for the
    SQLite backend). ``db`` is a ``SQLAlchemyVaultDB`` over the API's
    session when ``use_postgres`` is set, otherwise a SQLite ``VaultDB``
    (paper/live ledger files).
    """
    if use_postgres:
        from api.database import SessionLocal, init_db
        from api.models import KVState  # register ORM models
        from core.db import SQLAlchemyVaultDB

        init_db()  # create tables + seed defaults; safe to re-run
        session = SessionLocal()
        # Ensure the trading_mode key exists so the runner honors the mode
        # even on a database that predates the seeding.
        if session.get(KVState, "trading_mode") is None:
            session.add(KVState(key="trading_mode", value="paper"))
            session.commit()
        return SQLAlchemyVaultDB(session), session.commit, session

    db = VaultDB(None)
    return db, db.close, None


def _merge_saved_settings(session, cfg: dict) -> dict:
    """
    Merge the persisted investment settings (Settings form) over the YAML
    runtime config, mirroring the API's ``effective_investment_config``.

    Without this the engine would trade on config.yaml defaults and ignore
    the user's saved splits, weights, strategy toggles and income sleeve.
    """
    if session is None:
        return cfg
    try:
        from api.services import sections as sections_service

        return sections_service.effective_investment_config(session, cfg)
    except Exception as exc:
        print(f"Warning: saved settings merge failed ({exc}); using config.yaml")
        return cfg


def _resolve_mode(db, cfg: dict) -> str:
    """
    Resolve the persisted trading mode and stamp it into the broker config.

    ``off`` skips trading entirely; ``live`` without Alpaca credentials is a
    hard error. The mode always overrides ``ALPACA_PAPER`` so the UI toggle
    is the single source of truth for the scheduled runner.
    """
    mode = str(db.get_state("trading_mode") or "paper").strip().lower()
    if mode not in TRADING_MODES:
        mode = "paper"
    cfg["trading_mode"] = mode
    return mode


def _apply_simulated_prices(cfg: dict, mode: str) -> None:
    """
    Seed deterministic fallback prices for paper/off mode without Alpaca
    credentials, mirroring the API's simulated price map so the engine and
    dashboard never value positions at an arbitrary flat 100.00.
    """
    if mode == "live" or _has_alpaca_keys(cfg):
        return
    broker_prices = dict(cfg.get("prices") or {})
    for ticker, price in SIMULATED_PRICES.items():
        broker_prices.setdefault(ticker, price)
    cfg["prices"] = broker_prices


def _resolve_prices(db: VaultDB, broker, tickers) -> dict:
    """Fetch prices for requested tickers, skipping any that fail (never fake)."""
    prices = {}
    for ticker in set(tickers):
        try:
            prices[ticker] = broker.price(ticker)
        except Exception as exc:
            print(f"Warning: no price for {ticker}: {exc}")
    return prices


def _held_tickers(db) -> list:
    """Distinct tickers with an open tracked position (engine-agnostic)."""
    return db.get_held_tickers()


def _run_replay(db: VaultDB, cfg: dict, replay_date: str) -> int:
    fixture = Path("fixtures") / f"{replay_date}.json"
    if not fixture.exists():
        print(f"Replay fixture not found: {fixture}")
        return 2
    with fixture.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    events = payload.get("events", [])
    applied = 0
    for event in events:
        kind = event.get("kind")
        ts = event.get("ts", replay_date)
        ref_id = event.get("ref_id")
        if not ref_id:
            print(f"Skipping event without ref_id: {event}")
            continue
        if kind == "DEPOSIT":
            record_deposit(
                db,
                Decimal(str(event["usd"])),
                Decimal(str(event["voo_price"])),
                ts,
                ref_id,
            )
        elif kind == "BUY":
            record_buy(
                db,
                event["ticker"],
                event.get("engine", "core"),
                Decimal(str(event["usd"])),
                Decimal(str(event["shares"])),
                Decimal(str(event["price"])),
                ts,
                ref_id,
            )
        elif kind == "SELL":
            record_sell(
                db,
                event["ticker"],
                event.get("engine", "core"),
                Decimal(str(event["usd"])),
                Decimal(str(event["shares"])),
                Decimal(str(event["price"])),
                ts,
                ref_id,
            )
        elif kind == "DIVIDEND":
            record_dividend(
                db,
                event["ticker"],
                event.get("engine", "core"),
                Decimal(str(event["usd"])),
                ts,
                ref_id,
            )
        elif kind == "PAYOUT":
            record_payout(db, Decimal(str(event["usd"])), ts, ref_id)
        else:
            print(f"Unknown replay event kind: {kind}")
            continue
        applied += 1

    print(f"Replayed {applied} event(s) from {fixture}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Micro-allocator CLI runner")
    parser.add_argument("--simulate-deposit", type=str, help="Simulate a deposit of specified amount")
    parser.add_argument("--voo-price", type=str, help="VOO price to use for a simulated deposit")
    parser.add_argument("--replay", type=str, help="Replay fixtures for a date (YYYY-MM-DD)")
    parser.add_argument("--config", type=str, default="config.yaml", help="Path to config YAML")
    parser.add_argument(
        "--use-app-db",
        action="store_true",
        help=(
            "Operate on the API's database (PostgreSQL via DATABASE_URL) instead "
            "of the SQLite paper/live ledger files, and honor the persisted "
            "kv_state.trading_mode (paper/live/off)."
        ),
    )
    args = parser.parse_args()

    cfg = load_config(args.config)
    # Let the runner see the API's Alpaca credentials (normally exported as
    # env vars, but config-file keys keep --use-app-db runs consistent).
    if args.use_app_db:
        from api.config import get_settings

        app_settings = get_settings()
        cfg.setdefault("alpaca_api_key", app_settings.alpaca_api_key)
        cfg.setdefault("alpaca_secret_key", app_settings.alpaca_secret_key)
        os.environ.setdefault("ALPACA_PAPER", str(app_settings.alpaca_paper).lower())
    db, commit, session = _open_db(args.use_app_db)
    cfg = _merge_saved_settings(session, cfg)

    try:
        return _run(args, cfg, db, commit)
    finally:
        commit()


def _run(args: argparse.Namespace, cfg: dict, db, commit) -> int:
    # Resolve the trading mode first so the broker config (and any simulated
    # fallback prices) is available to every code path below.
    mode = _resolve_mode(db, cfg)
    _apply_simulated_prices(cfg, mode)

    if args.simulate_deposit is not None:
        amount = _parse_decimal(args.simulate_deposit, "deposit amount")
        if amount <= Decimal("0.00"):
            print("Deposit amount must be positive")
            return 2

        broker = get_broker(cfg)
        if args.voo_price is not None:
            voo_price = _parse_decimal(args.voo_price, "VOO price")
        else:
            try:
                voo_price = broker.price("VOO")
            except Exception as exc:
                print(f"Cannot determine VOO price ({exc}); pass --voo-price")
                return 2

        ts = datetime.now().isoformat()
        ref_id = f"deposit_{ts}"
        recorded = record_deposit(
            db, amount, voo_price, ts, ref_id, splits=cfg.get("splits")
        )
        print("Deposit recorded" if recorded else "Deposit already recorded")
        return 0

    if args.replay:
        return _run_replay(db, cfg, args.replay)

    print(f"Running micro-allocator in normal mode (trading mode: {mode})...")

    if mode == "off":
        print("Trading mode is off; the engine is idle.")
        return 0

    if db.get_state("paused").lower() == "true":
        print("System is paused; no orders will be placed.")
        return 0

    try:
        broker = get_broker(cfg)
    except RuntimeError as exc:
        print(f"Cannot initialize broker: {exc}")
        return 1

    gate_fn = _make_gate_fn(cfg)

    try:
        synced = broker.sync_activities(db, date.today().isoformat())
        print(f"Synced {synced} broker activity record(s)")
    except Exception as exc:
        print(f"Warning: activity sync failed: {exc}")

    # Record fills for orders left pending by earlier runs (e.g. submitted
    # while the market was closed).
    try:
        if hasattr(broker, "reconcile_pending"):
            pending_recorded = broker.reconcile_pending(db, date.today())
            if pending_recorded:
                print(f"Recorded {pending_recorded} pending order fill(s)")
    except Exception as exc:
        print(f"Warning: pending-order reconciliation failed: {exc}")

    alloc_orders = run_shield_and_core(db, broker, gate_fn, date.today(), cfg)
    print(f"Allocation engine submitted {len(alloc_orders)} order(s)")

    radar_orders = run_radar(db, broker, gate_fn, date.today(), cfg)
    print(f"Security radar submitted {len(radar_orders)} order(s)")

    income_orders = run_income_engine(db, broker, gate_fn, date.today(), cfg)
    print(f"Income engine submitted {len(income_orders)} order(s)")

    # Engine-built watchlist suggestion (auto-apply with user override in the
    # UI). Fail-safe: a scanner error never breaks the trading cycle.
    try:
        from scanners.watchlist import run_watchlist_scan

        run_watchlist_scan(db, broker, gate_fn, cfg)
    except Exception as exc:
        print(f"Warning: watchlist scan failed: {exc}")

    # Forecast-vs-actual calibration: refresh the saved-plan snapshots so
    # the calibration card always compares the latest plan against
    # realized actuals. Fail-safe: never breaks the trading cycle.
    # ``db.session`` is the underlying SQLAlchemy Session for the app-db
    # backend (None on the SQLite file backend).
    # ``db.session`` is the underlying SQLAlchemy Session for the app-db
    # backend (None on the SQLite file backend).
    session = getattr(db, "session", None)
    if session is not None:
        try:
            from api.services import sections as sections_service

            result = sections_service.capture_forecast_snapshots(session, cfg)
            print(
                "Calibration snapshots refreshed: "
                f"{len(result['captured'])} month(s) across "
                f"{len(result['sections'])} section(s)"
            )
        except Exception as exc:
            print(f"Warning: calibration snapshot capture failed: {exc}")

    tickers = set(_held_tickers(db)) | {"VOO"}
    prices = _resolve_prices(db, broker, tickers)
    scorecard = build_scorecard(db, prices, cfg.get("expected_annual_return", Decimal("0.10")))

    print(f"Scorecard verdict: {scorecard['verdict']}")
    if scorecard.get("exit_signal"):
        print(f"Exit signal: {scorecard['exit_signal']}")

    subject = f"Micro-Allocator Daily Summary - {date.today().isoformat()}"
    body = (
        "Daily Summary:\n"
        f"- Verdict: {scorecard['verdict']}\n"
        f"- Actual Net: ${scorecard['actual_net']:,.2f}\n"
        f"- Blind VOO: ${scorecard['blind_voo']:,.2f}\n"
        f"- Exit Signal: {scorecard.get('exit_signal', 'None')}\n"
    )
    if send_email(subject, body):
        print("Summary email sent")
    else:
        print("Summary email not sent (not configured or failed)")

    print("CLI runner completed successfully")
    return 0


if __name__ == "__main__":
    sys.exit(main())
