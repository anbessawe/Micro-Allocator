"""
Core allocation engine for the micro-allocator.

Routes cash into the shield/core buckets based on market regime, sweeps
realized tax escrow into the shield ticker, and places real (broker-backed)
orders gated by the AI risk gate. All money stays in Decimal.
"""

from decimal import Decimal
from typing import List, Dict, Any, Callable
from datetime import date

from core.db import VaultDB
from core.ledger import get_buckets


VetoFn = Callable[[str, str], Any]


def _gate_approves(gate_fn: VetoFn, context_type: str, summary: str) -> bool:
    verdict = gate_fn(context_type, summary)
    return getattr(verdict, "decision", None) == "APPROVE"


def run_shield_and_core(
    db: VaultDB,
    broker: Any,
    gate_fn: VetoFn,
    today: date,
    cfg: Dict[str, Any],
) -> List[str]:
    """
    Run the shield and core allocation engine.

    Returns the list of order IDs successfully submitted. Orders are only
    submitted when they clear the AI risk gate and satisfy the configured
    minimum order size.
    """
    orders: List[str] = []

    min_order = Decimal(str(cfg.get("min_order", "10.00")))
    shield_ticker = cfg.get("shield_ticker", "SGOV")
    tax_batch = Decimal(str(cfg.get("tax_sgov_batch", "25.00")))
    core_weights: Dict[str, Decimal] = cfg.get(
        "core_weights", {"VOO": Decimal("0.75"), "QQQ": Decimal("0.25")}
    )

    spy_price, spy_sma200 = broker.sma_200("SPY")
    is_bull = spy_price >= spy_sma200
    regime = "BULL" if is_bull else "BEAR"
    db.set_state("regime", regime)

    buckets = get_buckets(db, {})
    tax_escrow = buckets["tax_escrow"]
    tax_sgov_basis = Decimal(db.get_state("tax_sgov_basis") or "0.00")

    # Sweep un-swept tax escrow into the shield ticker (a cash-equivalent
    # holding) once it exceeds the configured batch threshold.
    escrow_unswept = tax_escrow - tax_sgov_basis
    if escrow_unswept >= tax_batch and escrow_unswept >= min_order:
        try:
            result = broker.buy_notional(
                db,
                shield_ticker,
                escrow_unswept,
                "shield",
                f"tax_{today.isoformat()}",
                today,
            )
            db.set_state("tax_sgov_basis", str(tax_escrow))
            orders.append(result["order_id"])
        except ValueError as exc:
            print(f"Skipping tax-escrow sweep: {exc}")

    # Cash we may invest: engine cash, excluding the un-swept tax provision.
    core_cash = db.get_engine_cash("core")
    investable = max(Decimal("0.00"), core_cash - tax_escrow)

    if investable < min_order:
        return orders

    if is_bull:
        summary = (
            f"Market BULL regime: SPY {spy_price} >= SMA200 {spy_sma200}. "
            f"Investing {investable} into core weights {core_weights}."
        )
        if not _gate_approves(gate_fn, "MACRO_NEWS", summary):
            return orders

        for ticker, weight in core_weights.items():
            amount = (investable * Decimal(str(weight))).quantize(Decimal("0.01"))
            if amount < min_order:
                continue
            try:
                result = broker.buy_notional(
                    db,
                    ticker,
                    amount,
                    "core",
                    f"core_{ticker}_{today.isoformat()}",
                    today,
                )
                orders.append(result["order_id"])
            except ValueError as exc:
                print(f"Skipping core buy {ticker}: {exc}")
    else:
        summary = (
            f"Market BEAR regime: SPY {spy_price} < SMA200 {spy_sma200}. "
            f"Routing {investable} to shield {shield_ticker}."
        )
        if not _gate_approves(gate_fn, "MACRO_NEWS", summary):
            return orders

        if investable >= min_order:
            try:
                result = broker.buy_notional(
                    db,
                    shield_ticker,
                    investable,
                    "core",
                    f"shield_{shield_ticker}_{today.isoformat()}",
                    today,
                )
                orders.append(result["order_id"])
            except ValueError as exc:
                print(f"Skipping shield buy: {exc}")

    return orders
