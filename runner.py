#!/usr/bin/env python3
"""
CLI runner for the micro-allocator.

Modes:
  * normal operation (default): sync activities, allocate, run radar, scorecard.
  * --simulate-deposit AMOUNT: record a simulated deposit.
  * --replay DATE: apply recorded events from fixtures/DATE.json.
"""

import argparse
import json
import os
import sys
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.db import VaultDB
from core.broker import get_broker
from core.ledger import (
    record_deposit,
    record_buy,
    record_sell,
    record_dividend,
    record_payout,
)
from engines.allocation import run_shield_and_core
from engines.sec_radar import run_radar
from ops.config import load_config
from ops.scorecard import build_scorecard
from ops.notify import send_email
from ai.gate import ask_risk_gate


def _parse_decimal(raw: str, name: str) -> Decimal:
    try:
        value = Decimal(raw)
    except (InvalidOperation, TypeError):
        raise argparse.ArgumentTypeError(f"{name} must be a decimal number")
    if not value.is_finite():
        raise argparse.ArgumentTypeError(f"{name} must be finite")
    return value


def _resolve_prices(db: VaultDB, broker, tickers) -> dict:
    """Fetch prices for requested tickers, skipping any that fail (never fake)."""
    prices = {}
    for ticker in set(tickers):
        try:
            prices[ticker] = broker.price(ticker)
        except Exception as exc:
            print(f"Warning: no price for {ticker}: {exc}")
    return prices


def _held_tickers(db: VaultDB):
    conn = db._get_connection()
    rows = conn.execute("SELECT DISTINCT ticker FROM positions").fetchall()
    return [row[0] for row in rows if row[0]]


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
    args = parser.parse_args()

    cfg = load_config(args.config)
    db = VaultDB(None)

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
        recorded = record_deposit(db, amount, voo_price, ts, ref_id)
        print("Deposit recorded" if recorded else "Deposit already recorded")
        return 0

    if args.replay:
        return _run_replay(db, cfg, args.replay)

    print("Running micro-allocator in normal mode...")

    if db.get_state("paused").lower() == "true":
        print("System is paused; no orders will be placed.")
        return 0

    try:
        broker = get_broker(cfg)
    except RuntimeError as exc:
        print(f"Cannot initialize broker: {exc}")
        return 1

    def gate_fn(context_type: str, summary: str):
        return ask_risk_gate(
            context_type,
            summary,
            model=cfg.get("ollama_model", "qwen3-coder:30b"),
            timeout=float(cfg.get("ollama_timeout", 10.0)),
        )

    try:
        synced = broker.sync_activities(db, date.today().isoformat())
        print(f"Synced {synced} broker activity record(s)")
    except Exception as exc:
        print(f"Warning: activity sync failed: {exc}")

    alloc_orders = run_shield_and_core(db, broker, gate_fn, date.today(), cfg)
    print(f"Allocation engine submitted {len(alloc_orders)} order(s)")

    radar_orders = run_radar(db, broker, gate_fn, date.today(), cfg)
    print(f"Security radar submitted {len(radar_orders)} order(s)")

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
