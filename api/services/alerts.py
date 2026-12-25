"""
§11.7 alerts — a deterministic, web-only alerts feed computed on demand.

Every source is fail-safe: a query failure degrades to "no alerts" (the
same pattern as the 1099 cross-check and OCR confidence), so an unanswerable
source never breaks the feed. Sources:

- ``bill:{schedule_id}`` — a payment recurring schedule whose next
  occurrence falls within the next ``horizon_days`` days.
- ``dip:{month}`` — the overall cash-flow calendar (§11.2) projecting the
  balance below zero in a future month.
- ``drift:{section}`` — a section's calibration summary averaging more
  than 10% off (absolute) over its compared months.
- ``ocr:{document_id}`` — a committed document whose audit warnings carry
  a low-confidence OCR line.
- ``deposit:{schedule_id}:{month}`` — an account-bound income schedule
  whose expected month realized no deposit (slice A2).

No persistence, no scheduler writes, no new tables.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import DocumentImport
from api.services import process_doc as process_doc_service
from api.services import sections as sections_service
from api.services import tracker as tracker_service

logger = logging.getLogger(__name__)

ALERT_SEVERITIES = ("info", "warning", "critical")

#: Bill alerts cover the next ``horizon_days`` days (route-bounded 1..90).
BILL_HORIZON_DAYS_DEFAULT = 14
#: Calibration drift threshold: |mean error %| above this fires a drift alert.
DRIFT_THRESHOLD_PERCENT = Decimal("10")
#: The low-confidence OCR warning line persisted in ``document_imports.warnings``
#: (emitted per page below the 60% Tesseract threshold; a plain "OCR'd from a
#: scanned PDF" note is not a low-confidence signal and stays out of the feed).
_OCR_WARNING_MARKERS = ("Low OCR confidence",)

#: §12.7zc: the ``kv_state`` key holding the acknowledged alerts — a JSON
#: object mapping alert key → the ISO due-date it was acknowledged for
#: ("" for the no-due-date alerts: drift/OCR/cash). A key is suppressed
#: while its stored due-date still equals the feed's computed one, so an
#: acknowledged bill alert stays cleared and the SAME alert re-fires when
#: its next occurrence arrives ("cleared until they happen again").
ACKS_KEY = "alerts_acknowledged"


def _next_occurrence_date(entry: Any, today: date) -> Optional[date]:
    """
    The schedule's next occurrence on/after ``today`` (inclusive), or None
    when the schedule has no future occurrence (e.g. a finished one-time).

    Mirrors the cash-flow calendar's whole-month offset semantics: monthly
    schedules repeat every month from the start month, quarterly/annual
    every N months, one-time only in its start month; the due day is the
    schedule's day clamped into the month; ``duration_months`` cuts off the
    schedule after that many months from the start.
    """
    raw_start = entry.start_date
    start = raw_start.date() if isinstance(raw_start, datetime) else raw_start
    cadence = str(getattr(entry, "cadence", None) or "monthly")
    duration = int(getattr(entry, "duration_months", 0) or 0)
    start_index = start.year * 12 + start.month - 1
    today_index = today.year * 12 + today.month - 1
    # A one-time schedule in a past month has no future occurrence.
    if cadence == "one_time":
        if today_index > start_index:
            return None
        return sections_service._month_day(start, start.day)
    step = sections_service._CADENCE_MONTHS.get(cadence)
    if step is None or step < 1:
        return None
    months_from_start = today_index - start_index
    if months_from_start < 0:
        months_from_start = 0
    if duration > 0 and months_from_start >= duration:
        return None
    # Round up to the next multiple of ``step`` from the start month.
    remainder = months_from_start % step
    if remainder != 0:
        months_from_start += step - remainder
    if duration > 0 and months_from_start >= duration:
        return None
    month_index = start_index + months_from_start
    month_year, month_month0 = divmod(month_index, 12)
    month = date(month_year, month_month0 + 1, 1)
    return sections_service._month_day(month, start.day)


def _bill_alerts(
    db: Session, today: date, horizon_days: int
) -> List[Dict[str, Any]]:
    horizon_end = today + timedelta(days=horizon_days)
    alerts: List[Dict[str, Any]] = []
    for entry in tracker_service.list_recurring_entries(db, "payment"):
        due = _next_occurrence_date(entry, today)
        if due is None or due > horizon_end:
            continue
        amount = money(parse_decimal(entry.amount, field="recurring.amount"))
        alerts.append(
            {
                "key": f"bill:{entry.id}",
                "severity": "warning",
                "message": (
                    f"'{entry.description}' ({entry.category}) of "
                    f"${amount:,.2f} is due {due.isoformat()}."
                ),
                "due_date": due.isoformat(),
            }
        )
    return alerts


def _dip_alerts(db: Session) -> List[Dict[str, Any]]:
    """Balance dips below zero in the overall cash-flow calendar (§11.2)."""
    calendar = sections_service.overall_cash_flow_calendar(db, months=6)
    alerts: List[Dict[str, Any]] = []
    seen_months: set = set()
    for entry in calendar["entries"]:
        balance = entry["balance_after"]
        if balance >= Decimal("0"):
            continue
        due = entry["date"]
        month = due.isoformat()[:7]
        if month in seen_months:
            continue
        seen_months.add(month)
        alerts.append(
            {
                "key": f"dip:{month}",
                "severity": "warning",
                "message": (
                    f"Projected cash balance dips to ${balance:,.2f} in "
                    f"{month} (after '{entry['description']}' on "
                    f"{due.isoformat()})."
                ),
                "due_date": due.isoformat(),
            }
        )
    return alerts


def _drift_alerts(db: Session, cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Calibration drift: a section's mean forecast error over the threshold."""
    alerts: List[Dict[str, Any]] = []
    for section in sections_service.CALIBRATION_SECTIONS:
        try:
            report = sections_service.calibration_report(db, cfg, section)
        except Exception as exc:
            logger.warning(
                "Calibration report for '%s' failed: %s",
                section,
                exc,
                exc_info=True,
            )
            continue
        summary = report.get("summary")
        if summary is None:
            continue
        # ``summary`` is a CalibrationSummary pydantic model (attribute access).
        mean_error = summary.mean_error_percent
        if abs(mean_error) <= DRIFT_THRESHOLD_PERCENT:
            continue
        direction = "high" if mean_error > 0 else "low"
        alerts.append(
            {
                "key": f"drift:{section}",
                "severity": "info",
                "message": (
                    f"The {section} forecast averaged "
                    f"{abs(mean_error):,.2f}% {direction} "
                    f"over {summary.months_compared} compared month(s)."
                ),
                "due_date": None,
            }
        )
    return alerts


def _ocr_alerts(db: Session) -> List[Dict[str, Any]]:
    """Committed documents whose audit warnings flag low OCR confidence."""
    alerts: List[Dict[str, Any]] = []
    for row in process_doc_service.list_documents(db):
        if row.status != "committed":
            continue
        warnings = (row.warnings or "").split("\n")
        low = [
            warning
            for warning in warnings
            if any(marker in warning for marker in _OCR_WARNING_MARKERS)
        ]
        if not low:
            continue
        alerts.append(
            {
                "key": f"ocr:{row.id}",
                "severity": "info",
                "message": (
                    f"'{row.filename}' was OCR'd with low confidence — "
                    f"verify the extracted text ({low[0]})."
                ),
                "due_date": None,
            }
        )
    return alerts


def _deposit_alerts(db: Session) -> List[Dict[str, Any]]:
    """Slice A2: the expected-vs-realized income warning.

    An accepted recurring income schedule is the EXPECTED income; the
    account's actual deposits are the REALIZED income. When a schedule's
    expected month realized no deposit at all (within the most recent 3
    trailing months) one warning fires per schedule-month — the user
    investigates the missing paycheck. A partial deposit is a variance
    (the reconciliation grid), not a miss, and an unbound schedule never
    fires (the backfill surface).
    """
    from api.services import accounts as accounts_service
    from api.services import reconciliation as reconciliation_service

    accounts_rows = accounts_service.list_accounts(db)
    transactions = reconciliation_service._bound_transactions(db)
    missing = reconciliation_service.missing_deposit_months(
        db, accounts_rows, transactions
    )
    alerts: List[Dict[str, Any]] = []
    for item in missing:
        account_part = (
            f" into {item['account_label']}" if item["account_label"] else ""
        )
        alerts.append(
            {
                "key": f"deposit:{item['schedule_id']}:{item['month']}",
                "severity": "warning",
                "message": (
                    f"Expected {item['expected']} from '{item['description']}'"
                    f" in {item['month']}{account_part} but no deposit "
                    "landed — check the schedule or record the deposit."
                ),
                "due_date": item["due_date"],
            }
        )
    return alerts


def _cash_alerts(db: Session) -> List[Dict[str, Any]]:
    """Slice A: the true-cash warning — the recorded balances are low.

    The Overall settings' ``starting_cash`` defaults to 0.00, so the dip
    alerts project phantom negative months. When the Banking accounts carry
    recorded balances (statement imports or manual entries) but the
    settings still hold the default, ONE informational alert suggests
    adopting the cash total as the starting cash — the user decides, the
    feed never writes settings itself.
    """
    from api.services import accounts as accounts_service

    cash = accounts_service.cash_position(db)
    if cash.total <= Decimal("0"):
        return []
    overall_settings = sections_service.get_section_settings(db, "overall")
    if parse_decimal(overall_settings.starting_cash, field="starting_cash") > Decimal("0"):
        return []
    return [
        {
            "key": "cash:starting",
            "severity": "info",
            "message": (
                f"Your accounts hold ${cash.total:,.2f} but the Overall "
                "starting cash is still 0.00 — set it to the cash total so "
                "the cash-flow calendar and dip alerts start from real money."
            ),
            "due_date": None,
        }
    ]


_SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def _collect_alert_items(
    db: Session,
    *,
    cfg: Optional[Dict[str, Any]] = None,
    today: Optional[date] = None,
    horizon_days: int = BILL_HORIZON_DAYS_DEFAULT,
) -> List[Dict[str, Any]]:
    """Run every alert source and return the sorted, UNFILTERED items.

    Shared by :func:`alerts` (which suppresses acknowledged alerts) and
    :func:`acknowledge_alerts` (which needs the due-date of an alert that
    may already be acknowledged — the filtered feed would not carry it).
    """
    current = today or date.today()
    runtime_cfg = cfg if cfg is not None else {}
    collected: List[List[Dict[str, Any]]] = []
    for source in (
        lambda: _bill_alerts(db, current, horizon_days),
        lambda: _dip_alerts(db),
        lambda: _drift_alerts(db, runtime_cfg),
        lambda: _ocr_alerts(db),
        lambda: _deposit_alerts(db),
        lambda: _cash_alerts(db),
    ):
        try:
            collected.append(source())
        except Exception as exc:
            logger.warning("Alert source failed: %s", exc, exc_info=True)
            collected.append([])
    items: List[Dict[str, Any]] = []
    for group in collected:
        items.extend(group)
    # Stable ordering: severity, then key.
    items.sort(key=lambda item: (_SEVERITY_ORDER[item["severity"]], item["key"]))
    return items


def _acknowledged_map(db: Session) -> Dict[str, str]:
    """The persisted alert acknowledgments (key → due-date ISO or "")."""
    from api.services import sections as sections_service

    return sections_service._read_kv_json(db, ACKS_KEY)


def acknowledge_alerts(
    db: Session, keys: List[str], *, horizon_days: int = BILL_HORIZON_DAYS_DEFAULT
) -> int:
    """Persist acknowledgments for the given alert keys; returns the count.

    The key is stored together with the due-date the feed computes for it
    ("" when the alert has no due date), so the feed suppresses the alert
    until its next occurrence changes the due-date. Unknown keys
    (already gone from the feed) still land in the blob — they cost nothing
    and a re-appearing alert with a new due-date fires again. The horizon
    mirrors the feed's ``horizon_days`` so the stored due-date matches the
    feed the UI will compute later.

    The due-dates resolve against the UNFILTERED collection: an
    acknowledged alert is absent from the live feed, but its key must
    still record its true due-date so a re-acknowledge stays idempotent.
    """
    from api.services import sections as sections_service

    acks = _acknowledged_map(db)
    # Compute the feed once to resolve each key's current due-date.
    feed_items = _collect_alert_items(db, horizon_days=horizon_days)
    due_by_key = {str(item["key"]): str(item.get("due_date") or "") for item in feed_items}
    changed = 0
    for key in keys:
        stripped = str(key).strip()
        if not stripped:
            continue
        due = due_by_key.get(stripped, "")
        if acks.get(stripped) == due:
            continue
        acks[stripped] = due
        changed += 1
    if changed:
        sections_service._write_kv_json(db, ACKS_KEY, acks)
    return changed


def alerts(
    db: Session,
    *,
    cfg: Optional[Dict[str, Any]] = None,
    today: Optional[date] = None,
    horizon_days: int = BILL_HORIZON_DAYS_DEFAULT,
) -> Dict[str, Any]:
    """
    Deterministic alerts feed; every source is fail-safe (a raising source
    contributes no alerts and never breaks the response).

    §12.7zc: acknowledged alerts are suppressed while their due-date still
    matches the acknowledged one — the alert stays cleared until its next
    occurrence (a new due-date) makes it fire again.
    """
    current = today or date.today()
    items = _collect_alert_items(db, cfg=cfg, today=current, horizon_days=horizon_days)
    acks = _acknowledged_map(db)
    if acks:
        items = [
            item
            for item in items
            if acks.get(str(item["key"])) != str(item.get("due_date") or "")
        ]
    return {
        "as_of": current.isoformat(),
        "alerts": items,
    }