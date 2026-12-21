"""
Core allocation engine for the micro-allocator.

Routes cash into the shield/core buckets based on market regime, sweeps
realized tax escrow into the shield ticker, invests the income sleeve into
its dividend ticker, and places real (broker-backed) orders gated by the AI
risk gate. All money stays in Decimal.

Strategy toggles (all default to the conservative original behavior):

- ``bear_core_dip``: in BEAR regime, route half of core cash to the shield
  and half into the top-momentum core weights ("buy the dip") instead of
  sending everything to SGOV.
- ``radar_etf``: when set, the radar engine also buys this broad ETF
  alongside the concentrated watchlist picks (diversified radar sleeve).
- ``core_rotation``: rank the core weight universe by 6-month momentum and
  tilt core buys toward relative strength instead of fixed weights.
"""

from decimal import Decimal, ROUND_HALF_UP
from typing import List, Dict, Any, Callable, Optional
from datetime import date

from core.db import VaultDB
from core.ledger import get_buckets


VetoFn = Callable[[str, str], Any]

CENT = Decimal("0.01")
BEAR_CORE_SHARE = Decimal("0.50")


def _gate_approves(gate_fn: VetoFn, context_type: str, summary: str) -> bool:
    verdict = gate_fn(context_type, summary)
    return getattr(verdict, "decision", None) == "APPROVE"


def _dec(value: Any) -> Decimal:
    return Decimal(str(value))


def _rotated_core_weights(
    broker: Any,
    core_weights: Dict[str, Decimal],
    cfg: Dict[str, Any],
) -> Dict[str, Decimal]:
    """
    Tilt core weights toward 6-month momentum (relative strength).

    Each holding keeps at least ``rotation_floor`` of its configured weight;
    the remaining weight is redistributed proportional to normalized
    momentum. Tickers without enough price history keep their configured
    weight (fail-safe: never fabricate momentum).
    """
    enabled = bool(cfg.get("core_rotation", False))
    if not enabled or len(core_weights) <= 1:
        return core_weights
    floor = _dec(cfg.get("rotation_floor", "0.25"))
    if floor < Decimal("0") or floor > Decimal("1"):
        floor = Decimal("0.25")

    momentum: Dict[str, Decimal] = {}
    for ticker in core_weights:
        try:
            bars = broker.daily_bars(ticker, limit=140)
        except Exception:
            bars = []
        closes = [_dec(bar.close) for bar in bars]
        if len(closes) >= 64 and closes[-64] > Decimal("0.00"):
            momentum[ticker] = closes[-1] / closes[-64] - Decimal("1.00")

    if not momentum:
        return core_weights

    # Normalize momentum onto 0..1 across the universe (flat if identical).
    low = min(momentum.values())
    high = max(momentum.values())
    span = high - low
    if span <= Decimal("0.00"):
        normalized = {ticker: Decimal("0.50") for ticker in momentum}
    else:
        normalized = {
            ticker: (value - low) / span for ticker, value in momentum.items()
        }

    rotated: Dict[str, Decimal] = {}
    total = Decimal("0.00")
    for ticker, weight in core_weights.items():
        base = min(weight, floor)
        rotated[ticker] = base
        total += base
    remainder = Decimal("1.00") - total
    momentum_total = sum(normalized.values(), Decimal("0.00"))
    if momentum_total > Decimal("0.00") and remainder > Decimal("0.00"):
        for ticker in core_weights:
            share = normalized.get(ticker, Decimal("0.00"))
            rotated[ticker] = rotated[ticker] + remainder * share / momentum_total
    return rotated


def _buy_core_weights(
    db: VaultDB,
    broker: Any,
    weights: Dict[str, Decimal],
    investable: Decimal,
    engine: str,
    today: date,
    orders: List[str],
    min_order: Decimal,
    ref_prefix: str = "core",
    fill_timeout: Decimal = Decimal("5.0"),
) -> None:
    """Buy each weighted ticker with its share of ``investable``."""
    for ticker, weight in weights.items():
        amount = (investable * _dec(weight)).quantize(CENT, rounding=ROUND_HALF_UP)
        if amount < min_order:
            continue
        try:
            result = broker.buy_notional(
                db,
                ticker,
                amount,
                engine,
                f"{ref_prefix}_{ticker}_{today.isoformat()}",
                today,
                fill_timeout=float(fill_timeout),
            )
            orders.append(result["order_id"])
        except ValueError as exc:
            print(f"Skipping {engine} buy {ticker}: {exc}")


def run_income_engine(
    db: VaultDB,
    broker: Any,
    gate_fn: VetoFn,
    today: date,
    cfg: Dict[str, Any],
) -> List[str]:
    """
    Run the income sleeve: invest income-engine cash into the configured
    dividend ticker (e.g. JEPQ/SCHD). Disabled when the ticker is empty or
    the engine holds no cash above the minimum order.
    """
    orders: List[str] = []
    income_ticker = str(cfg.get("income_ticker", "") or "").strip().upper()
    if not income_ticker:
        return orders
    min_order = _dec(cfg.get("min_order", "10.00"))
    cash = db.get_engine_cash("income")
    pending = broker.pending_notional(db) if hasattr(broker, "pending_notional") else Decimal("0.00")
    cash = max(Decimal("0.00"), cash - pending)
    if cash < min_order:
        return orders

    summary = (
        f"Income sleeve investing {cash} into {income_ticker} "
        f"(dividend/income holding)."
    )
    if not _gate_approves(gate_fn, "INCOME_SLEEVE", summary):
        return orders

    try:
        result = broker.buy_notional(
            db,
            income_ticker,
            cash,
            "income",
            f"income_{income_ticker}_{today.isoformat()}",
            today,
            fill_timeout=float(_dec(cfg.get("fill_timeout", "5.0"))),
        )
        orders.append(result["order_id"])
    except ValueError as exc:
        print(f"Skipping income buy {income_ticker}: {exc}")
    return orders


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

    min_order = _dec(cfg.get("min_order", "10.00"))
    shield_ticker = cfg.get("shield_ticker", "SGOV")
    tax_batch = _dec(cfg.get("tax_sgov_batch", "25.00"))
    core_weights: Dict[str, Decimal] = {
        str(ticker): _dec(weight)
        for ticker, weight in (
            cfg.get("core_weights", {"VOO": Decimal("0.75"), "QQQ": Decimal("0.25")})
        ).items()
    }
    bear_core_dip = bool(cfg.get("bear_core_dip", False))

    spy_price, spy_sma200 = broker.sma_200("SPY")
    is_bull = spy_price >= spy_sma200
    regime = "BULL" if is_bull else "BEAR"
    db.set_state("regime", regime)

    buckets = get_buckets(db, {})
    tax_escrow = buckets["tax_escrow"]
    tax_sgov_basis = _dec(db.get_state("tax_sgov_basis") or "0.00")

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
                fill_timeout=float(_dec(cfg.get("fill_timeout", "5.0"))),
            )
            db.set_state("tax_sgov_basis", str(tax_escrow))
            orders.append(result["order_id"])
        except ValueError as exc:
            print(f"Skipping tax-escrow sweep: {exc}")

    # Cash we may invest: engine cash, excluding the un-swept tax provision
    # and notional already committed to pending orders at the broker.
    core_cash = db.get_engine_cash("core")
    pending = broker.pending_notional(db) if hasattr(broker, "pending_notional") else Decimal("0.00")
    investable = max(Decimal("0.00"), core_cash - tax_escrow - pending)

    if investable < min_order:
        return orders

    if is_bull:
        weights = _rotated_core_weights(broker, core_weights, cfg)
        summary = (
            f"Market BULL regime: SPY {spy_price} >= SMA200 {spy_sma200}. "
            f"Investing {investable} into core weights {weights}."
        )
        if not _gate_approves(gate_fn, "MACRO_NEWS", summary):
            return orders

        _buy_core_weights(
            db,
            broker,
            weights,
            investable,
            "core",
            today,
            orders,
            min_order,
            fill_timeout=_dec(cfg.get("fill_timeout", "5.0")),
        )
    else:
        if bear_core_dip:
            dip_amount = (investable * BEAR_CORE_SHARE).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
            shield_amount = investable - dip_amount
            weights = _rotated_core_weights(broker, core_weights, cfg)
            summary = (
                f"Market BEAR regime: SPY {spy_price} < SMA200 {spy_sma200}. "
                f"Buy-the-dip: {dip_amount} into core weights {weights}, "
                f"{shield_amount} to shield {shield_ticker}."
            )
            if not _gate_approves(gate_fn, "MACRO_NEWS", summary):
                return orders
            if dip_amount >= min_order:
                _buy_core_weights(
                    db,
                    broker,
                    weights,
                    dip_amount,
                    "core",
                    today,
                    orders,
                    min_order,
                    fill_timeout=_dec(cfg.get("fill_timeout", "5.0")),
                )
            if shield_amount >= min_order:
                try:
                    result = broker.buy_notional(
                        db,
                        shield_ticker,
                        shield_amount,
                        "core",
                        f"shield_{shield_ticker}_{today.isoformat()}",
                        today,
                        fill_timeout=float(_dec(cfg.get("fill_timeout", "5.0"))),
                    )
                    orders.append(result["order_id"])
                except ValueError as exc:
                    print(f"Skipping shield buy: {exc}")
        else:
            summary = (
                f"Market BEAR regime: SPY {spy_price} < SMA200 {spy_sma200}. "
                f"Routing {investable} to shield {shield_ticker}."
            )
            if not _gate_approves(gate_fn, "MACRO_NEWS", summary):
                return orders

            try:
                result = broker.buy_notional(
                    db,
                    shield_ticker,
                    investable,
                    "core",
                    f"shield_{shield_ticker}_{today.isoformat()}",
                    today,
                    fill_timeout=float(_dec(cfg.get("fill_timeout", "5.0"))),
                )
                orders.append(result["order_id"])
            except ValueError as exc:
                print(f"Skipping shield buy: {exc}")

    return orders
