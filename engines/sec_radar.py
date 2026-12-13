"""
Security radar engine for the micro-allocator.

Screens watchlist securities against deterministic fundamentals criteria and
executes fractional buys only when real fundamentals are supplied (via config
or a fixtures file). Missing fundamentals cause a ticker to be skipped rather
than fabricated, keeping the engine fail-safe.
"""

from decimal import Decimal, ROUND_HALF_UP
from typing import List, Dict, Any, Callable
from datetime import date

from core.db import VaultDB


VetoFn = Callable[[str, str], Any]
CENT = Decimal("0.01")


def _dec(value: Any) -> Decimal:
    return Decimal(str(value))


def _fundamentals_for(cfg: Dict[str, Any], ticker: str) -> Dict[str, Decimal] | None:
    fundamentals = cfg.get("fundamentals", {}) or {}
    raw = fundamentals.get(ticker)
    if not raw:
        return None
    try:
        return {
            "ocf": _dec(raw["ocf"]),
            "capex": _dec(raw["capex"]),
            "rev_yoy": _dec(raw["rev_yoy"]),
        }
    except (KeyError, TypeError, ValueError):
        return None


def run_radar(
    db: VaultDB,
    broker: Any,
    gate_fn: VetoFn,
    today: date,
    cfg: Dict[str, Any],
) -> List[str]:
    """
    Run the security radar engine.

    Returns the list of order IDs successfully submitted.
    """
    orders: List[str] = []
    min_order = _dec(cfg.get("min_order", "10.00"))
    watchlist = cfg.get("watchlist", [])

    approved: List[tuple[str, str]] = []
    for ticker in watchlist:
        metrics = _fundamentals_for(cfg, ticker)
        if metrics is None:
            # No real data available: fail-safe skip, never fabricate metrics.
            continue

        ocf = metrics["ocf"]
        capex = metrics["capex"]
        rev_yoy = metrics["rev_yoy"]
        fcf = ocf - capex

        if not (fcf > Decimal("0.00") or rev_yoy >= Decimal("0.35")):
            continue

        summary = f"""
        Security: {ticker}
        Financial Metrics:
        - Operating Cash Flow (OCF): ${ocf:,.2f}
        - Capital Expenditures (CapEx): ${capex:,.2f}
        - Free Cash Flow (FCF): ${fcf:,.2f}
        - Revenue YoY Growth: {rev_yoy:.2%}
        """
        verdict = gate_fn("SEC_10Q", summary)
        if getattr(verdict, "decision", None) == "APPROVE":
            approved.append((ticker, summary))

    radar_cash = db.get_engine_cash("radar")
    if not approved or radar_cash < min_order:
        return orders

    per_ticker = (radar_cash / Decimal(len(approved))).quantize(
        CENT, rounding=ROUND_HALF_UP
    )
    if per_ticker < min_order:
        return orders

    for ticker, _summary in approved:
        amount = min(per_ticker, db.get_engine_cash("radar"))
        if amount < min_order:
            continue
        try:
            result = broker.buy_notional(
                db,
                ticker,
                amount,
                "radar",
                f"e2_{today.isoformat()}_{ticker}",
                today,
            )
            orders.append(result["order_id"])
        except ValueError as exc:
            print(f"Skipping radar buy {ticker}: {exc}")

    return orders
