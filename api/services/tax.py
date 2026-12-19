"""Deterministic tax aggregation for the Investments tax view.

Every figure is derived from recorded ledger entries (``SELL`` pnl,
``DIVIDEND`` and ``PAYOUT`` usd) and the persisted wash-sale locks using
``Decimal`` math. The estimated-tax rate defaults to the same 27% federal +
Georgia assumption used by the ledger's tax-escrow bucket.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.database import parse_decimal
from api.models import LedgerEntry, WashLock
from api.services.ledger import get_state

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
TAX_RATE = Decimal("0.27")

#: Calendar quarter end months/days (Q4 ends Dec 31).
_QUARTER_END: Tuple[Tuple[int, int], ...] = ((3, 31), (6, 30), (9, 30), (12, 31))


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _entry_date(ts: str) -> Optional[date]:
    """Parse a ledger timestamp into a calendar date, or None when invalid."""
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts).date()
    except ValueError:
        try:
            return date.fromisoformat(ts[:10])
        except ValueError:
            return None


def _quarter_for(day: date) -> int:
    return (day.month - 1) // 3 + 1


def _due_date(year: int, quarter: int) -> date:
    """IRS-style due date: Q4 of ``year`` is due Jan 15 of ``year + 1``."""
    if quarter == 1:
        return date(year, 4, 15)
    if quarter == 2:
        return date(year, 6, 15)
    if quarter == 3:
        return date(year, 9, 15)
    return date(year + 1, 1, 15)


def _estimated_tax(net_taxable: Decimal, rate: Decimal) -> Decimal:
    """Same rule as the ledger escrow: tax only a positive net gain."""
    return max(ZERO, _money(net_taxable * rate))


def investments_tax(
    db: Session,
    tax_rate: Decimal = TAX_RATE,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """Aggregate realized gains, dividends, estimated tax and wash locks."""
    rate = parse_decimal(tax_rate, field="tax_rate")
    if rate < Decimal("0") or rate > Decimal("1"):
        raise ValueError("tax_rate must be between 0 and 1")
    current_day = today or date.today()

    yearly: Dict[int, Dict[str, Decimal]] = defaultdict(
        lambda: {"realized_pnl": ZERO, "dividends": ZERO, "payouts": ZERO}
    )
    quarterly: Dict[int, Decimal] = defaultdict(lambda: ZERO)

    for entry in db.scalars(select(LedgerEntry)).all():
        if entry.kind not in ("SELL", "DIVIDEND", "PAYOUT"):
            continue
        day = _entry_date(entry.ts)
        if day is None:
            continue
        bucket = yearly[day.year]
        if entry.kind == "SELL":
            pnl = parse_decimal(entry.pnl, field="ledger.pnl")
            bucket["realized_pnl"] += pnl
            if day.year == current_day.year:
                quarterly[_quarter_for(day)] += pnl
        elif entry.kind == "DIVIDEND":
            amount = parse_decimal(entry.usd, field="ledger.usd")
            bucket["dividends"] += amount
            if day.year == current_day.year:
                quarterly[_quarter_for(day)] += amount
        else:
            bucket["payouts"] += parse_decimal(entry.usd, field="ledger.usd")

    # Ensure the current tax year is always present for the UI.
    yearly.setdefault(current_day.year, {"realized_pnl": ZERO, "dividends": ZERO, "payouts": ZERO})

    years: List[Dict[str, Any]] = []
    for year in sorted(yearly, reverse=True):
        bucket = yearly[year]
        realized = _money(bucket["realized_pnl"])
        dividends = _money(bucket["dividends"])
        net_taxable = _money(realized + dividends)
        years.append(
            {
                "year": year,
                "realized_pnl": realized,
                "dividends": dividends,
                "net_taxable": net_taxable,
                "estimated_tax": _estimated_tax(net_taxable, rate),
                "payouts": _money(bucket["payouts"]),
            }
        )

    quarters: List[Dict[str, Any]] = []
    for quarter in (1, 2, 3, 4):
        net_taxable = _money(quarterly.get(quarter, ZERO))
        quarters.append(
            {
                "year": current_day.year,
                "quarter": quarter,
                "due_date": _due_date(current_day.year, quarter).isoformat(),
                "net_taxable": net_taxable,
                "estimated_tax": _estimated_tax(net_taxable, rate),
            }
        )

    realized_total = _money(sum((item["realized_pnl"] for item in years), ZERO))
    dividend_total = _money(sum((item["dividends"] for item in years), ZERO))
    net_taxable_total = _money(realized_total + dividend_total)
    estimated_tax_total = _estimated_tax(net_taxable_total, rate)
    escrow_swept = _money(parse_decimal(get_state(db, "tax_sgov_basis") or "0", field="tax_sgov_basis"))
    escrow_unswept = max(ZERO, _money(estimated_tax_total - escrow_swept))

    wash_locks: List[Dict[str, Any]] = []
    for lock in db.scalars(select(WashLock).order_by(WashLock.unlock_date, WashLock.ticker)).all():
        try:
            unlock = date.fromisoformat(lock.unlock_date)
        except ValueError:
            continue
        days_remaining = (unlock - current_day).days
        wash_locks.append(
            {
                "ticker": lock.ticker,
                "unlock_date": unlock.isoformat(),
                "days_remaining": max(0, days_remaining),
                "active": days_remaining >= 0,
            }
        )

    return {
        "as_of": current_day.isoformat(),
        "tax_rate": rate,
        "realized_pnl_total": realized_total,
        "dividend_total": dividend_total,
        "net_taxable_total": net_taxable_total,
        "estimated_tax_total": estimated_tax_total,
        "escrow_accrued": estimated_tax_total,
        "escrow_swept": escrow_swept,
        "escrow_unswept": escrow_unswept,
        "years": years,
        "quarters": quarters,
        "wash_locks": wash_locks,
    }


def tax_summary_csv(
    db: Session,
    tax_rate: Decimal = TAX_RATE,
    today: Optional[date] = None,
) -> str:
    """Render the per-year tax summary as CSV for filing records."""
    summary = investments_tax(db, tax_rate=tax_rate, today=today)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "year",
            "realized_pnl",
            "dividends",
            "net_taxable",
            "estimated_tax",
            "payouts",
        ]
    )
    for item in summary["years"]:
        writer.writerow(
            [
                item["year"],
                item["realized_pnl"],
                item["dividends"],
                item["net_taxable"],
                item["estimated_tax"],
                item["payouts"],
            ]
        )
    return buffer.getvalue()
