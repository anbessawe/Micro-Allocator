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
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.database import parse_decimal
from api.models import LedgerEntry, TaxDocument, WashLock
from api.services.ledger import get_state

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
TAX_RATE = Decimal("0.27")

#: §11.6a: the IRS general safe-harbor fraction of the current year's tax.
SAFE_HARBOR_FRACTION = Decimal("0.90")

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


# ---------------------------------------------------------------------------
# §11.6a — safe-harbor / estimated-tax tracker
# ---------------------------------------------------------------------------


def safe_harbor(
    db: Session,
    tax_rate: Decimal = TAX_RATE,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """
    The current tax year's safe-harbor tracker.

    ``withheld_total`` sums ``box2_federal_withheld`` across the year's
    tax documents — W-2 Box 2 and the 1099-INT Box 4 / 1099-DIV Box 7 both
    persist into that column (see ``_TAX1099_BOX_MAP``), so one sum covers
    every form. ``paid_to_date`` adds the withholding to the estimated tax
    of every quarter whose due date has passed (a due-but-unpaid quarter is
    still counted — the tracker is warning-only pacing, not a ledger).
    The target is ``0.90 × estimated_tax_total`` (the 90%-of-current-year
    proxy); ``status`` is ``short`` when paid-to-date falls behind.
    """
    rate = parse_decimal(tax_rate, field="tax_rate")
    if rate < Decimal("0") or rate > Decimal("1"):
        raise ValueError("tax_rate must be between 0 and 1")
    current_day = today or date.today()
    year = current_day.year

    summary = investments_tax(db, tax_rate=rate, today=current_day)
    estimated_tax_total = summary["estimated_tax_total"]

    withheld_rows = db.scalars(
        select(TaxDocument).where(TaxDocument.tax_year == year)
    ).all()
    withheld_total = ZERO
    for document in withheld_rows:
        if document.box2_federal_withheld is None:
            continue
        withheld_total += parse_decimal(
            document.box2_federal_withheld, field="tax_documents.box2_federal_withheld"
        )
    withheld_total = _money(withheld_total)

    paid_to_date = withheld_total
    for quarter in summary["quarters"]:
        due = date.fromisoformat(quarter["due_date"])
        if due <= current_day:
            paid_to_date += quarter["estimated_tax"]
    paid_to_date = _money(paid_to_date)

    safe_harbor_target = _money(estimated_tax_total * SAFE_HARBOR_FRACTION)
    shortfall = max(ZERO, _money(safe_harbor_target - paid_to_date))
    status = "on_track" if shortfall == ZERO else "short"
    return {
        "year": year,
        "estimated_tax_total": estimated_tax_total,
        "withheld_total": withheld_total,
        "paid_to_date": paid_to_date,
        "safe_harbor_target": safe_harbor_target,
        "status": status,
        "shortfall": shortfall,
    }


# ---------------------------------------------------------------------------
# §11.6b — wash-sale calendar
# ---------------------------------------------------------------------------


def wash_sale_calendar(
    db: Session,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """
    Wash-sale locks grouped by unlock week (Monday-anchored ISO weeks),
    ascending. Expired locks keep ``days_remaining: 0`` / ``active: false``
    (the same convention as ``investments_tax``'s wash-locks list) and stay
    in their week so the history remains visible.
    """
    current_day = today or date.today()
    locks: List[Dict[str, Any]] = []
    for lock in db.scalars(
        select(WashLock).order_by(WashLock.unlock_date, WashLock.ticker)
    ).all():
        try:
            unlock = date.fromisoformat(lock.unlock_date)
        except ValueError:
            continue
        days_remaining = (unlock - current_day).days
        locks.append(
            {
                "ticker": lock.ticker,
                "unlock_date": unlock.isoformat(),
                "days_remaining": max(0, days_remaining),
                "active": days_remaining >= 0,
            }
        )

    weeks: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for lock in locks:
        unlock = date.fromisoformat(lock["unlock_date"])
        week_start = unlock - timedelta(days=unlock.weekday())
        weeks[week_start.isoformat()].append(lock)

    sorted_weeks = [
        {"week_start": week_start, "locks": weeks[week_start]}
        for week_start in sorted(weeks)
    ]
    next_unlock: Optional[Dict[str, Any]] = None
    active = [lock for lock in locks if lock["active"]]
    if active:
        first = min(active, key=lambda lock: lock["unlock_date"])
        next_unlock = dict(first)
    return {
        "as_of": current_day.isoformat(),
        "total_locks": len(locks),
        "weeks": sorted_weeks,
        "next_unlock": next_unlock,
    }


# ---------------------------------------------------------------------------
# §11.6c — tax-time package export
# ---------------------------------------------------------------------------


def tax_package_csv(
    db: Session,
    tax_rate: Decimal = TAX_RATE,
    today: Optional[date] = None,
) -> str:
    """
    One CSV reconciling the stored tax documents (W-2/1099 rows with their
    box money fields) against the ledger's per-year totals, so filing
    season has a single deterministic download. Tax-document rows first
    (``source=tax_document``), then one ledger-totals row per year
    (``source=ledger_totals``).
    """
    summary = investments_tax(db, tax_rate=tax_rate, today=today)
    documents = db.scalars(
        select(TaxDocument).order_by(
            TaxDocument.tax_year.desc(), TaxDocument.issuer, TaxDocument.form_type
        )
    ).all()
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "source",
            "tax_year",
            "issuer",
            "form_type",
            "box1_wages",
            "box2_federal_withheld",
            "box3_ss_wages",
            "realized_pnl",
            "dividends",
            "estimated_tax",
        ]
    )
    for document in documents:
        writer.writerow(
            [
                "tax_document",
                document.tax_year,
                document.issuer,
                document.form_type,
                _box_text(document.box1_wages),
                _box_text(document.box2_federal_withheld),
                _box_text(document.box3_ss_wages),
                "",
                "",
                "",
            ]
        )
    for item in summary["years"]:
        writer.writerow(
            [
                "ledger_totals",
                item["year"],
                "",
                "",
                "",
                "",
                "",
                item["realized_pnl"],
                item["dividends"],
                item["estimated_tax"],
            ]
        )
    return buffer.getvalue()


def _box_text(value: Optional[object]) -> str:
    """Render a nullable tax-document box as a decimal string, else empty."""
    if value is None:
        return ""
    return str(_money(parse_decimal(value, field="tax_documents.box")))
