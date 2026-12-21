"""
Financial scorecard for the micro-allocator.

Builds a monthly performance history from the ledger and evaluates exit
signals from that real data (no fabricated series).
"""

from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Any, List

from core.db import VaultDB
from core.ledger import get_buckets


CENT = Decimal("0.01")
AFTER_TAX_FACTOR = Decimal("0.73")


def _dec(value: Any) -> Decimal:
    return Decimal(str(value)) if value is not None else Decimal("0.00")


def _monthly_series(
    db: VaultDB, voo_price: Decimal, expected_annual: Decimal
) -> List[Dict[str, Decimal | str]]:
    """Aggregate ledger activity into a cumulative monthly time series."""
    conn = db._get_connection()
    cursor = conn.execute(
        """
        SELECT substr(ts, 1, 7) AS month, kind, usd, pnl, shares
        FROM ledger
        WHERE ts IS NOT NULL AND length(ts) >= 7
        ORDER BY month
        """
    )

    by_month: Dict[str, Dict[str, Decimal]] = {}
    for month, kind, usd, pnl, shares in cursor.fetchall():
        bucket = by_month.setdefault(
            month,
            {
                "deposit": Decimal("0.00"),
                "pnl": Decimal("0.00"),
                "dividend": Decimal("0.00"),
                "payout": Decimal("0.00"),
                "shadow_shares": Decimal("0.00"),
            },
        )
        if kind == "DEPOSIT":
            bucket["deposit"] += _dec(usd)
        elif kind == "SELL":
            bucket["pnl"] += _dec(pnl)
        elif kind == "DIVIDEND":
            bucket["dividend"] += _dec(usd)
        elif kind == "PAYOUT":
            bucket["payout"] += _dec(usd)
        elif kind == "SHADOW_VOO":
            bucket["shadow_shares"] += _dec(shares)

    series: List[Dict[str, Decimal | str]] = []
    cumulative_principal = Decimal("0.00")
    cumulative_pnl = Decimal("0.00")
    cumulative_dividend = Decimal("0.00")
    cumulative_payout = Decimal("0.00")
    cumulative_shadow_shares = Decimal("0.00")
    monthly_rate = expected_annual / Decimal("12")

    for index, month in enumerate(sorted(by_month.keys()), start=1):
        bucket = by_month[month]
        cumulative_principal += bucket["deposit"]
        cumulative_pnl += bucket["pnl"]
        cumulative_dividend += bucket["dividend"]
        cumulative_payout += bucket["payout"]
        cumulative_shadow_shares += bucket["shadow_shares"]

        expected_target = (
            cumulative_principal * (Decimal("1") + monthly_rate * Decimal(index))
        ).quantize(CENT, rounding=ROUND_HALF_UP)

        actual_after_tax_net = (
            cumulative_principal
            + (cumulative_pnl + cumulative_dividend) * AFTER_TAX_FACTOR
            - cumulative_payout
        ).quantize(CENT, rounding=ROUND_HALF_UP)

        blind_voo = (cumulative_shadow_shares * voo_price).quantize(
            CENT, rounding=ROUND_HALF_UP
        )

        series.append(
            {
                "month": month,
                "Principal_Floor": cumulative_principal.quantize(
                    CENT, rounding=ROUND_HALF_UP
                ),
                "Expected_10pct_Target": expected_target,
                "Blind_VOO_Control": blind_voo,
                "Actual_After_Tax_Net": actual_after_tax_net,
            }
        )

    return series


def build_scorecard(
    db: VaultDB,
    prices: Dict[str, Decimal],
    expected_annual: Decimal = Decimal("0.10"),
) -> Dict[str, Any]:
    """
    Build a financial scorecard from real ledger data.

    Returns verdict, exit signal, current metrics and the monthly series.
    """
    buckets = get_buckets(db, prices)
    voo_price = _dec(prices.get("VOO", Decimal("0.00")))

    actual_net = (
        buckets["principal"] + buckets["unrealized"] + buckets["safe_to_pocket"]
    ).quantize(CENT, rounding=ROUND_HALF_UP)

    monthly_data = _monthly_series(db, voo_price, expected_annual)

    exit_signal = None
    verdict = "GREEN LIGHT"

    # SCALE_UP: actual >= expected for the last 3 months.
    if len(monthly_data) >= 3:
        recent = monthly_data[-3:]
        if all(
            item["Actual_After_Tax_Net"] >= item["Expected_10pct_Target"]
            for item in recent
        ):
            exit_signal = "SCALE_UP"
            verdict = "RED LIGHT"

    # SIMPLIFY_TO_VOO: trailing the blind VOO control by more than 2%.
    if len(monthly_data) >= 6 and exit_signal is None:
        blind_voo_control = monthly_data[-1]["Blind_VOO_Control"]
        if blind_voo_control > Decimal("0.00") and actual_net < (
            blind_voo_control * Decimal("0.98")
        ):
            exit_signal = "SIMPLIFY_TO_VOO"
            verdict = "RED LIGHT"

    # EXIT_PAUSE: net drops more than 8% below principal floor in a BULL regime.
    if monthly_data and exit_signal is None:
        regime = db.get_state("regime")
        principal_floor = monthly_data[-1]["Principal_Floor"]
        if regime == "BULL" and principal_floor > Decimal("0.00"):
            drop = ((principal_floor - actual_net) / principal_floor) * Decimal("100")
            if drop > Decimal("8.0"):
                exit_signal = "EXIT_PAUSE"
                verdict = "RED LIGHT"

    return {
        "verdict": verdict,
        "exit_signal": exit_signal,
        "actual_net": actual_net,
        "blind_voo": (monthly_data[-1]["Blind_VOO_Control"] if monthly_data else Decimal("0.00")),
        "df": monthly_data,
    }
