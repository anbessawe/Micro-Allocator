"""Section report, forecast and settings services (strict Decimal math).

The application is organized into four sections — Overall, Investments,
Incomes and Payments — each exposing a deterministic report, a projection
built from persisted assumptions (with optional what-if overrides), and
persisted settings.
"""

from __future__ import annotations

import calendar
import csv
import io
import json
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, UTC
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Type

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import (
    Account,
    FinancialCategory,
    ForecastSnapshot,
    KVState,
    LedgerEntry,
    Transaction,
)
from api.services.incomes import _allocations_by_transaction
from api.schemas import (
    CALIBRATION_SECTIONS,
    CalibrationEntry,
    CalibrationSummary,
    ConfidenceBandsRequest,
    DeflateRequest,
    ForecastScenarioPoint,
    ForecastScenarioSeries,
    GoalSolveRequest,
    IncomeForecastPoint,
    IncomesSettings,
    InvestmentsSettings,
    InvestmentForecastPoint,
    MonthlyCashFlowPoint,
    OverallForecastPoint,
    OverallSettings,
    PaymentForecastPoint,
    PaymentsSettings,
    ScenarioOverlayRequest,
    ScenarioOverlaySeries,
    SensitivityEntry,
    SensitivityRequest,
)
from api.schemas import deflate_values as _deflate_values
from api.services import ledger as ledger_service
from api.services import tracker as tracker_service

logger = logging.getLogger(__name__)

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
HUNDRED = Decimal("100")

#: §12.7zh: the rule engine's catchall categories — rows landing here are
#: "undecided", so the payments report surfaces their count/amount.
_CATCHALL_NAMES = frozenset({"Uncategorized", "Other Expenses"})

SECTION_MODELS: Dict[str, Type[BaseModel]] = {
    "overall": OverallSettings,
    "investments": InvestmentsSettings,
    "incomes": IncomesSettings,
    "payments": PaymentsSettings,
}

INVESTMENT_OVERRIDE_FIELDS = {
    "expected_annual_return",
    "monthly_deposit",
    "tax_rate",
    "contribution_months",
    "dividend_yield",
    "dividend_tax_rate",
    "return_convention",
}

INCOME_QUERY_OVERRIDE_FIELDS = {
    "history_months",
    "monthly_growth_percent",
    "recurring_monthly_income",
}
PAYMENT_QUERY_OVERRIDE_FIELDS = {
    "history_months",
    "monthly_inflation_percent",
    "recurring_monthly_payments",
}
# Combined-playground levers applied on top of the saved section settings by
# the sensitivity ranking (one lever at a time).
OVERALL_SENSITIVITY_INCOME_FIELDS = INCOME_QUERY_OVERRIDE_FIELDS | {
    "monthly_amounts"
}
OVERALL_SENSITIVITY_PAYMENT_FIELDS = PAYMENT_QUERY_OVERRIDE_FIELDS | {
    "monthly_amounts"
}
OVERALL_SENSITIVITY_INVESTMENT_FIELDS = INVESTMENT_OVERRIDE_FIELDS | {
    "monthly_deposit"
}

# Trailing calendar months used to seed the forecast playground's
# per-category lever sliders (rolling monthly average per category).
CATEGORY_BASELINE_MONTHS = 3


# ---------------------------------------------------------------------------
# Settings persistence
# ---------------------------------------------------------------------------


def _setting_key(section: str) -> str:
    if section not in SECTION_MODELS:
        raise ValueError(f"Unknown section: {section}")
    return f"section:{section}"


def get_section_settings(db: Session, section: str) -> Any:
    model_cls = SECTION_MODELS.get(section)
    if model_cls is None:
        raise ValueError(f"Unknown section: {section}")
    # §12.7zzz8: the section settings live in ``kv_state`` now (the
    # redundant ``app_settings`` table is retired — one KV table).
    row = db.get(KVState, _setting_key(section))
    if row is None or not row.value:
        return model_cls()
    try:
        raw = json.loads(row.value)
        if not isinstance(raw, dict):
            return model_cls()
        return model_cls.model_validate(raw)
    except (ValueError, ValidationError):
        return model_cls()


def save_section_settings(db: Session, section: str, payload: BaseModel) -> Any:
    model_cls = SECTION_MODELS.get(section)
    if model_cls is None:
        raise ValueError(f"Unknown section: {section}")
    if not isinstance(payload, model_cls):
        raise TypeError(f"Expected {model_cls.__name__} for section {section}")
    key = _setting_key(section)
    # §12.7zzz8: the section settings write to ``kv_state`` (the retired
    # ``app_settings`` table's rows were copied here by migration 0023).
    row = db.get(KVState, key)
    serialized = payload.model_dump_json()
    if row is None:
        db.add(KVState(key=key, value=serialized))
    else:
        row.value = serialized
        row.updated_at = datetime.now(UTC)
    db.commit()
    # Calibration: refresh this section's forecast snapshots so the
    # forecast-vs-actual comparison always reflects the latest saved plan.
    # Fail-safe — a snapshot error never breaks the settings save.
    if section in ("incomes", "payments", "overall"):
        try:
            capture_forecast_snapshots(db, {}, sections=[section])
        except Exception as exc:
            logger.warning(
                "Forecast snapshot capture failed: %s", exc, exc_info=True
            )
    return payload


def _pick(
    overrides: Optional[Mapping[str, object]], allowed: set[str]
) -> Optional[Dict[str, object]]:
    """Keep only the override keys the target function understands."""
    if not overrides:
        return None
    return {key: value for key, value in overrides.items() if key in allowed}


def _pick_dict(
    overrides: Optional[Mapping[str, object]], key: str
) -> Optional[Dict[str, Decimal]]:
    """Extract one mapping-valued override (e.g. monthly_amounts)."""
    if not overrides:
        return None
    value = overrides.get(key)
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"Override {key} must be a mapping")
    return {str(k): parse_decimal(v, field=f"{key}.{k}") for k, v in value.items()}


def _apply_overrides(
    db: Session,
    section: str,
    overrides: Optional[Mapping[str, object]],
    allowed: set[str],
) -> Any:
    settings = get_section_settings(db, section)
    if not overrides:
        return settings
    cleaned: Dict[str, object] = {}
    for key, value in overrides.items():
        if value is None:
            continue
        if key not in allowed:
            raise ValueError(f"Unsupported forecast override: {key}")
        cleaned[key] = value
    if not cleaned:
        return settings
    model_cls = SECTION_MODELS[section]
    return model_cls.model_validate({**settings.model_dump(), **cleaned})


def effective_investment_config(
    db: Session, cfg: Mapping[str, Any]
) -> Dict[str, Any]:
    """Merge persisted investment settings over the YAML runtime config."""
    settings: InvestmentsSettings = get_section_settings(db, "investments")
    merged: Dict[str, Any] = dict(cfg)
    merged.update(
        {
            "expected_annual_return": settings.expected_annual_return,
            "monthly_deposit": settings.monthly_deposit,
            "tax_rate": settings.tax_rate,
            "min_order": settings.min_order,
            "splits": dict(settings.splits),
            "core_weights": dict(settings.core_weights),
            "shield_ticker": settings.shield_ticker,
            "watchlist": list(settings.watchlist),
            "radar_etf": settings.radar_etf,
            "income_ticker": settings.income_ticker,
            "bear_core_dip": settings.bear_core_dip,
            "core_rotation": settings.core_rotation,
            "rotation_floor": settings.rotation_floor,
        }
    )
    # Auto-apply the engine's latest suggestion on top of the saved watchlist
    # (user entries win on duplicates) until it is dismissed.
    merged["watchlist"] = _watchlist_with_suggestion(db, merged["watchlist"])
    return merged


def _read_kv_json(db: Session, key: str) -> Dict[str, Any]:
    from api.models import KVState

    row = db.get(KVState, key)
    if row is None or not row.value:
        return {}
    try:
        parsed = json.loads(row.value)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _write_kv_json(db: Session, key: str, value: Dict[str, Any]) -> None:
    from api.models import KVState

    row = db.get(KVState, key)
    serialized = json.dumps(value)
    if row is None:
        db.add(KVState(key=key, value=serialized))
    else:
        row.value = serialized
    db.commit()


SUGGESTION_KEY = "watchlist_suggestion"
SCAN_STATE_KEY = "watchlist_scan_state"
MAX_SUGGESTED_WATCHLIST = 12


def get_watchlist_suggestion(db: Session) -> Dict[str, Any]:
    """Current scanner suggestion plus gate state, for the UI."""

    suggestion_raw = _read_kv_json(db, SUGGESTION_KEY)
    scan_state = _read_kv_json(db, SCAN_STATE_KEY)
    suggestion: Optional[Dict[str, Any]] = None
    if suggestion_raw.get("tickers"):
        suggestion = {
            "tickers": [str(t) for t in suggestion_raw["tickers"]],
            "scores": suggestion_raw.get("scores", []),
            "notes": str(suggestion_raw.get("notes", "")),
            "generated_at": str(suggestion_raw.get("generated_at", "")),
            "universe_size": int(suggestion_raw.get("universe_size", 0)),
        }
    return {
        "suggestion": suggestion,
        "last_scan": scan_state.get("last_scan"),
        "suppressed_reason": str(scan_state.get("suppressed_reason", "")),
        "applied": _suggestion_applied(db, suggestion_raw),
    }


def _suggestion_applied(
    db: Session, suggestion_raw: Dict[str, Any]
) -> bool:
    """True when every suggested ticker is already in the saved watchlist."""
    suggested = [str(t) for t in suggestion_raw.get("tickers", [])]
    if not suggested:
        return False
    settings: InvestmentsSettings = get_section_settings(db, "investments")
    current = {str(t).upper() for t in settings.watchlist}
    return all(ticker.upper() in current for ticker in suggested)


def _watchlist_with_suggestion(
    db: Session, watchlist: List[str]
) -> List[str]:
    """Merge an undismissed suggestion into the effective watchlist."""
    scan_state = _read_kv_json(db, SCAN_STATE_KEY)
    if str(scan_state.get("dismissed_at") or ""):
        return watchlist
    suggestion_raw = _read_kv_json(db, SUGGESTION_KEY)
    suggested = [str(t).upper() for t in suggestion_raw.get("tickers", [])]
    if not suggested:
        return watchlist
    merged = list(watchlist)
    seen = {str(t).upper() for t in merged}
    for ticker in suggested:
        if ticker not in seen:
            merged.append(ticker)
            seen.add(ticker)
    return merged[:MAX_SUGGESTED_WATCHLIST]


def apply_watchlist_suggestion(db: Session) -> Dict[str, Any]:
    """
    Copy the current suggestion's tickers into the saved watchlist settings
    (idempotent: existing entries are kept, duplicates skipped).
    """
    suggestion_raw = _read_kv_json(db, SUGGESTION_KEY)
    suggested = [str(t).upper() for t in suggestion_raw.get("tickers", [])]
    if not suggested:
        raise ValueError("No watchlist suggestion to apply")
    settings: InvestmentsSettings = get_section_settings(db, "investments")
    merged = list(settings.watchlist)
    seen = {str(t).upper() for t in merged}
    for ticker in suggested:
        if ticker not in seen:
            merged.append(ticker)
            seen.add(ticker)
    updated = settings.model_copy(update={"watchlist": merged})
    save_section_settings(db, "investments", updated)
    # Applying re-arms future proposals: clear the dismissal stamp.
    state = _read_kv_json(db, SCAN_STATE_KEY)
    state.pop("dismissed_at", None)
    _write_kv_json(db, SCAN_STATE_KEY, state)
    return {
        "suggestion": {
            "tickers": suggested,
            "scores": suggestion_raw.get("scores", []),
            "notes": str(suggestion_raw.get("notes", "")),
            "generated_at": str(suggestion_raw.get("generated_at", "")),
            "universe_size": int(suggestion_raw.get("universe_size", 0)),
        },
        "watchlist": merged,
    }


def dismiss_watchlist_suggestion(db: Session) -> Dict[str, Any]:
    """Record a dismissal so the suggestion stops auto-applying."""
    state = _read_kv_json(db, SCAN_STATE_KEY)
    state["dismissed_at"] = datetime.now().isoformat()
    _write_kv_json(db, SCAN_STATE_KEY, state)
    return get_watchlist_suggestion(db)


# ---------------------------------------------------------------------------
# Shared date / aggregation helpers
# ---------------------------------------------------------------------------


def _month_key(value: datetime) -> str:
    return f"{value.year:04d}-{value.month:02d}"


def _next_month_labels(count: int, start: Optional[date] = None) -> List[str]:
    if count < 1 or count > 120:
        raise ValueError("Forecast months must be between 1 and 120")
    base = start or date.today()
    year, month = base.year, base.month
    labels: List[str] = []
    for _ in range(count):
        month += 1
        if month > 12:
            month = 1
            year += 1
        labels.append(f"{year:04d}-{month:02d}")
    return labels


def _period(days: int) -> Tuple[datetime, datetime]:
    if days < 1 or days > 3650:
        raise ValueError("Days must be between 1 and 3650")
    end = datetime.now()
    return end - timedelta(days=days), end


def _transactions(db: Session, start: datetime, end: datetime) -> List[Transaction]:
    rows = tracker_service.list_transactions(db, start, end)
    return sorted(rows, key=lambda row: (row.date, row.id))


def _transfer_category_names(db: Session) -> frozenset:
    """The names of every ``is_transfer`` category (S2 third sign class).

    One query per report call: the report functions exclude these names
    from their income/payment splits (D2 — transfers are inter-account
    moves, never income or expenses).
    """
    rows = db.scalars(
        select(FinancialCategory.name).where(
            FinancialCategory.is_transfer.is_(True)
        )
    ).all()
    return frozenset(str(name) for name in rows)


def _mortgage_paid(db: Session, transactions: Iterable[Transaction]) -> Decimal:
    """The mortgage-servicing total — §12.7zxy's structural mirror of the
    grid's Mortgages derivation (the user's 2026-12-27 ask: the backend
    report consumers derive columns like the grid does).

    The rule, mirroring ``deriveDestination``: a NEGATIVE row counts when
    its bound account is MORTGAGE-kind (the structural signal) OR its
    category is the legacy ``Mortgage`` name (the pre-structural rows),
    MINUS the loan-bucket rows — a loan-bucketed row files under Loans in
    the grid (the bucket is the explicit servicing tag and wins FIRST),
    so it leaves the mortgage total too. Positive rows (a mortgage
    account's credit leg) are not payments and never count.

    Pure read over the caller's row list + one accounts query; the result
    is quantized like every other money total.
    """
    account_kinds = {
        account.id: account.kind for account in db.scalars(select(Account)).all()
    }
    total = ZERO
    for transaction in transactions:
        amount = parse_decimal(transaction.amount, field="transactions.amount")
        if amount >= ZERO:
            continue
        if transaction.bucket == "loan":
            continue
        if (
            transaction.category == "Mortgage"
            or account_kinds.get(transaction.account_id) == "mortgage"
        ):
            total += -amount
    return money(total)


def _percent(part: Decimal, total: Decimal) -> Decimal:
    if total <= ZERO:
        return ZERO
    return ((part / total) * HUNDRED).quantize(CENT, rounding=ROUND_HALF_UP)


def _split(
    db: Session,
    transactions: Sequence[Transaction],
    transfer_names: Optional[frozenset] = None,
) -> Tuple[
    Decimal,
    Dict[str, Decimal],
    Decimal,
    Dict[str, Decimal],
]:
    """Sign-split transactions into income/payment totals.

    ``transfer_names`` (S2) lists the ``is_transfer`` category names to
    exclude: a transfer row is an inter-account move (D2), never income or
    a payment, so it leaves neither bucket regardless of its sign.

    §12.7zxy: the STRUCTURAL transfer guard rides the same exclusion — a
    row carrying a ``transfer_pair_id`` (the pair link) is a transfer leg
    whatever its category says (a re-categorised paired leg is still a
    pair half), so it leaves neither bucket either.

    §12.7zzz9: the SQL-side aggregation — the caller's row set is the
    WINDOW and the exclusions become ONE ``SELECT amount, category`` over
    the same ids (the transfer names + the pair link ride the WHERE). A
    pre-filtered list still passes through the same path (its ids ARE
    the window). The money stays ``Decimal`` + ``money()`` end to end —
    the aggregation never runs a SQL ``SUM`` (the TEXT columns would
    lose the Decimal contract); the per-category sums happen in Python.
    """
    transfers = transfer_names if transfer_names is not None else frozenset()
    ids = [row.id for row in transactions]
    stmt = select(Transaction.amount, Transaction.category).where(
        Transaction.id.in_(ids),
        Transaction.transfer_pair_id.is_(None),
    )
    if transfers:
        stmt = stmt.where(Transaction.category.notin_(transfers))
    total_income = ZERO
    total_payments = ZERO
    income_by_category: Dict[str, Decimal] = defaultdict(lambda: ZERO)
    payments_by_category: Dict[str, Decimal] = defaultdict(lambda: ZERO)
    for amount_text, category in db.execute(stmt).all():
        amount = parse_decimal(amount_text, field="transactions.amount")
        if amount > ZERO:
            total_income += amount
            income_by_category[category] += amount
        elif amount < ZERO:
            payment = -amount
            total_payments += payment
            payments_by_category[category] += payment
    return (
        money(total_income),
        {key: money(value) for key, value in income_by_category.items()},
        money(total_payments),
        {key: money(value) for key, value in payments_by_category.items()},
    )


def _health_score(total_income: Decimal, total_payments: Decimal) -> int:
    if total_income <= ZERO:
        return 0
    ratio = (total_payments / total_income) * HUNDRED
    score = HUNDRED - ratio
    if score < ZERO:
        return 0
    if score > HUNDRED:
        return 100
    return int(score.to_integral_value(rounding=ROUND_HALF_UP))


CATEGORY_BASELINE_METHODS = ("mean", "median")

#: Monthly amounts above this multiple of a category's median are treated as
#: one-offs (annual premiums, bonuses) when ``exclude_outliers`` is enabled.
OUTLIER_MEDIAN_MULTIPLE = Decimal("2")


def _median(values: List[Decimal]) -> Decimal:
    """Return the median of a non-empty list of Decimals."""
    if not values:
        return ZERO
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / Decimal("2")


def _category_baselines(
    db: Session,
    kind: str,
    months: int = CATEGORY_BASELINE_MONTHS,
    method: str = "mean",
    exclude_outliers: bool = False,
) -> Dict[str, Decimal]:
    """
    Rolling per-category monthly baselines over the trailing ``months``
    calendar months (this month included).

    These seed the forecast playground's category levers: each slider starts
    at the category's baseline monthly amount so "what if Salary were $X" is
    one drag away. Categories with no history are omitted.

    ``method="mean"`` keeps the original behavior (window total divided by
    ``months``, so inactive months count as zero). ``method="median"`` takes
    the median of the months with activity, which is robust to a single
    bonus or annual premium. ``exclude_outliers=True`` drops monthly amounts
    above ``2 x median`` when a category has at least three active months.
    """
    if months < 1:
        raise ValueError("Baseline months must be positive")
    if method not in CATEGORY_BASELINE_METHODS:
        raise ValueError("Baseline method must be 'mean' or 'median'")
    # Same latest-tx anchor as ``_forecast_series``: the baselines seed the
    # playground's category levers, so they must share the forecast's data
    # horizon (an empty ledger falls back to the calendar month).
    latest = _latest_transaction_date(db)
    anchor = latest if latest is not None else date.today()
    first_index = anchor.year * 12 + (anchor.month - 1)
    start_index = first_index - (months - 1)
    start_year, start_month0 = divmod(start_index, 12)
    start = datetime(start_year, start_month0 + 1, 1)
    transactions = _transactions(db, start, datetime.now())
    transfers = _transfer_category_names(db)
    is_income = kind == "income"
    per_month: Dict[str, Dict[str, Decimal]] = defaultdict(
        lambda: defaultdict(lambda: ZERO)
    )
    for transaction in transactions:
        if transaction.category in transfers:
            continue
        amount = parse_decimal(transaction.amount, field="transactions.amount")
        if is_income and amount > ZERO:
            per_month[_month_key(transaction.date)][transaction.category] += amount
        elif not is_income and amount < ZERO:
            per_month[_month_key(transaction.date)][transaction.category] += -amount

    monthly_by_category: Dict[str, List[Decimal]] = defaultdict(list)
    for values in per_month.values():
        for category, amount in values.items():
            monthly_by_category[category].append(amount)

    baselines: Dict[str, Decimal] = {}
    for category, amounts in monthly_by_category.items():
        filtered = list(amounts)
        if exclude_outliers and len(filtered) >= 3:
            category_median = _median(filtered)
            if category_median > ZERO:
                filtered = [
                    amount
                    for amount in filtered
                    if amount <= category_median * OUTLIER_MEDIAN_MULTIPLE
                ]
        if not filtered:
            continue
        if method == "median":
            value = _median(filtered)
        else:
            value = sum(filtered, ZERO) / Decimal(months)
        baselines[category] = money(value)
    return baselines


def _ts_in_period(ts: str, start: datetime, end: datetime) -> bool:
    if not ts:
        return False
    try:
        parsed = datetime.fromisoformat(ts)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(ts[:10])
        except ValueError:
            return False
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return start <= parsed <= end


def _investment_period_flows(
    db: Session, start: datetime, end: datetime
) -> Tuple[Decimal, Decimal]:
    contributions = ZERO
    payouts = ZERO
    entries = db.scalars(select(LedgerEntry)).all()
    for entry in entries:
        if entry.kind not in ("DEPOSIT", "PAYOUT"):
            continue
        if not _ts_in_period(entry.ts, start, end):
            continue
        amount = parse_decimal(entry.usd, field="ledger.usd")
        if entry.kind == "DEPOSIT":
            contributions += amount
        elif entry.kind == "PAYOUT":
            payouts += amount
    return money(contributions), money(payouts)


# ---------------------------------------------------------------------------
# Overall section
# ---------------------------------------------------------------------------


def _recorded_cash(db: Session) -> Decimal:
    """The sum of every asset account's stored balance (§12.7zh).

    The cash side of the net-worth headline: banking rows the user
    recorded (balances from statement imports or the manual balance
    dialog). Accounts without a stored balance contribute zero — the same
    convention ``accounts_service.cash_position`` uses.
    """
    total = ZERO
    for account in db.scalars(
        select(Account).where(Account.is_asset.is_(True))
    ).all():
        if account.balance is not None:
            total += money(parse_decimal(account.balance, field="balance"))
    return money(total)


def overall_report(
    db: Session,
    cfg: Mapping[str, Any],
    days: int = 90,
    *,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> Dict[str, Any]:
    window = (start, end) if start is not None and end is not None else _period(days)
    start, end = window
    transactions = _transactions(db, start, end)
    total_income, income_by_category, total_payments, payments_by_category = _split(
        db, transactions, _transfer_category_names(db)
    )
    net_cash_flow = money(total_income - total_payments)
    savings_rate = _percent(net_cash_flow, total_income)
    settings: OverallSettings = get_section_settings(db, "overall")

    dashboard = ledger_service.get_dashboard_data(db, dict(cfg))
    buckets = dashboard["buckets"]
    principal = money(parse_decimal(buckets["principal"]))
    unrealized = money(parse_decimal(buckets["unrealized"]))
    tax_escrow = money(parse_decimal(buckets["tax_escrow"]))
    safe_to_pocket = money(parse_decimal(buckets["safe_to_pocket"]))
    investment_value = money(principal + unrealized + safe_to_pocket)

    contributions, payouts = _investment_period_flows(db, start, end)
    total_resources = money(total_income + payouts)
    free_cash_flow = money(total_resources - total_payments - contributions)
    net_worth = money(investment_value + free_cash_flow)
    cash_balance = _recorded_cash(db)
    net_worth_incl_cash = money(net_worth + cash_balance)

    monthly: Dict[str, Dict[str, Decimal]] = {}
    transfers = _transfer_category_names(db)
    for transaction in transactions:
        if transaction.category in transfers:
            continue
        key = _month_key(transaction.date)
        bucket = monthly.setdefault(key, {"income": ZERO, "payments": ZERO})
        amount = parse_decimal(transaction.amount, field="transactions.amount")
        if amount > ZERO:
            bucket["income"] += amount
        elif amount < ZERO:
            bucket["payments"] += -amount
    monthly_points = [
        MonthlyCashFlowPoint(
            month=key,
            income=money(values["income"]),
            payments=money(values["payments"]),
            net=money(values["income"] - values["payments"]),
        )
        for key, values in sorted(monthly.items())
    ]

    child_support = tracker_service._child_support_impact(transactions)
    income_percentages = {
        category: _percent(amount, total_income)
        for category, amount in income_by_category.items()
    }
    payment_percentages = {
        category: _percent(amount, total_payments)
        for category, amount in payments_by_category.items()
    }

    return {
        "period_start": start,
        "period_end": end,
        "total_income": total_income,
        "total_payments": total_payments,
        "net_cash_flow": net_cash_flow,
        "total_resources": total_resources,
        "free_cash_flow": free_cash_flow,
        "savings_rate": savings_rate,
        "health_score": _health_score(total_income, total_payments),
        "savings_target_percent": parse_decimal(
            settings.savings_target_percent, field="savings_target_percent"
        ),
        "investment_value": investment_value,
        "investment_principal": principal,
        "investment_unrealized": unrealized,
        "investment_tax_escrow": tax_escrow,
        "safe_to_pocket": safe_to_pocket,
        "investment_contributions": contributions,
        "investment_payouts": payouts,
        "net_worth": net_worth,
        "cash_balance": cash_balance,
        "net_worth_incl_cash": net_worth_incl_cash,
        "child_support_paid": money(
            child_support["total_child_support_paid"]
        ),
        # §12.7zxy: the structural mirror of the grid's Mortgages rule —
        # mortgage-account rows plus the legacy Mortgage category, minus
        # the loan-bucket rows (they file under Loans).
        "mortgage_paid": _mortgage_paid(db, transactions),
        "income_by_category": income_by_category,
        "income_percentages": income_percentages,
        "payments_by_category": payments_by_category,
        "payment_percentages": payment_percentages,
        "monthly_cash_flow": monthly_points,
        "recent_ledger": dashboard["recent_ledger"],
        "scorecard_verdict": dashboard["scorecard"]["verdict"],
        "scorecard_exit_signal": dashboard["scorecard"]["exit_signal"],
        "mode": dashboard["mode"],
        "paused": dashboard["paused"],
        "price_warnings": dashboard["price_warnings"],
    }


def _latest_transaction_date(db: Session) -> Optional[date]:
    """The latest stored transaction's date — the forecast's data anchor.

    ``suggest_recurring_entries`` anchors on the latest transaction so the
    result stays stable and testable without freezing wall-clock time; the
    section forecasts use the SAME anchor for their trailing-average
    window so the history basis never counts months the data hasn't
    reached (a calendar-anchored window would dilute the average with
    empty future months). ``None`` when no transaction exists.
    """
    latest = db.scalars(
        select(Transaction.date).order_by(Transaction.date.desc())
    ).first()
    return latest.date() if latest is not None else None


def _earliest_transaction_date(db: Session) -> Optional[date]:
    """The earliest stored transaction's date — the window's data floor.

    Together with :func:`_latest_transaction_date` this defines the
    trailing-average window's true month span: the window starts at the
    earliest month the data covers, never earlier, so an average over a
    sparse ledger divides by the months that exist. ``None`` when no
    transaction exists.
    """
    earliest = db.scalars(
        select(Transaction.date).order_by(Transaction.date.asc())
    ).first()
    return earliest.date() if earliest is not None else None


def _forecast_series(
    db: Session,
    section: str,
    months: Optional[int],
    overrides: Optional[Mapping[str, object]],
    allowed: set[str],
) -> Tuple[Any, int, List[str], Decimal]:
    """Compute the trailing monthly average and month labels for a section."""
    settings: Any = _apply_overrides(db, section, overrides, allowed)
    count = months if months is not None else int(settings.forecast_months)
    if count < 1 or count > 120:
        raise ValueError("Forecast months must be between 1 and 120")
    history_months = int(settings.history_months)
    # The trailing-average window is anchored at the LATEST stored
    # transaction (the data's own horizon) — not the calendar month — so
    # the history basis never dilutes with months the data hasn't reached.
    # The window spans from the EARLIEST stored transaction through the
    # anchor (capped at ``history_months`` for an extremely long ledger),
    # and the average divides by that actual month span, so a sparse
    # ledger's average stays undiluted; an empty ledger (no transactions)
    # falls back to the calendar anchor, which keeps the empty-state
    # behavior unchanged.
    latest = _latest_transaction_date(db)
    earliest = _earliest_transaction_date(db)
    if latest is not None and earliest is not None:
        first_month_index = latest.year * 12 + (latest.month - 1)
        earliest_index = earliest.year * 12 + (earliest.month - 1)
        span = first_month_index - earliest_index + 1
        if span > history_months:
            start_index = first_month_index - (history_months - 1)
            span = history_months
        else:
            start_index = earliest_index
        start_year, start_month0 = divmod(start_index, 12)
        start = datetime(start_year, start_month0 + 1, 1)
    else:
        anchor = latest if latest is not None else date.today()
        first_month_index = anchor.year * 12 + (anchor.month - 1)
        start_index = first_month_index - (history_months - 1)
        start_year, start_month0 = divmod(start_index, 12)
        start = datetime(start_year, start_month0 + 1, 1)
        span = history_months
    end = datetime.now()
    transactions = _transactions(db, start, end)
    total_income, _, total_payments, _ = _split(
        db, transactions, _transfer_category_names(db)
    )
    is_income = section == "incomes"
    total = total_income if is_income else total_payments
    average = money(total / Decimal(span))
    labels = _next_month_labels(count)
    return settings, count, labels, average


def _project_months(
    base: Decimal,
    monthly_rate: Decimal,
    labels: List[str],
) -> List[Tuple[str, Decimal]]:
    value = money(base)
    factor = Decimal("1") + monthly_rate
    points: List[Tuple[str, Decimal]] = []
    for label in labels:
        points.append((label, value))
        value = money(value * factor)
    return points


def _month_offset(start: date, label: str) -> int:
    year_str, month_str = label.split("-")
    return (int(year_str) - start.year) * 12 + (int(month_str) - start.month)


#: Cadence values expressed in whole months. A one-time item uses ``None``
#: (no recurring occurrences) rather than a 0-month cadence.
_CADENCE_MONTHS = {
    "monthly": 1,
    "quarterly": 3,
    "annual": 12,
}


def _occurrence_offsets(
    entry: Any, labels: List[str]
) -> List[Tuple[int, int]]:
    """``(label_index, months_from_start)`` pairs for each payment month.

    ``entry`` is a recurring schedule (ORM row or scenario row). Monthly/
    quarterly/annual schedules repeat every N months from ``start_date``; a
    one-time schedule pays exactly on its start month. ``label_index`` is
    the position of the paying month within ``labels`` (labels[0] is the
    first forecast month), while ``months_from_start`` is the offset in
    months from the schedule's own ``start_date`` — that offset is what
    ``duration_months`` must be compared against, since a schedule starting
    mid-horizon still pays on its first month.
    """
    raw_start = entry.start_date
    start = raw_start.date() if isinstance(raw_start, datetime) else raw_start
    if not isinstance(start, date):
        raise ValueError("Recurring entry start_date must be a date")
    raw_cadence = getattr(entry, "cadence", None)
    cadence = str(raw_cadence) if raw_cadence is not None else "monthly"
    if cadence == "one_time":
        step: Optional[int] = None
    else:
        step = _CADENCE_MONTHS.get(cadence)
        if step is None:
            raise ValueError(f"Unknown recurring cadence: {cadence}")
    occurrences: List[Tuple[int, int]] = []
    for label_index, label in enumerate(labels):
        offset = _month_offset(start, label)
        if offset < 0:
            continue
        if step is None:
            if offset == 0:
                occurrences.append((label_index, offset))
        elif offset % step == 0:
            occurrences.append((label_index, offset))
    return occurrences


def _schedule_values(entries: Iterable[Any], labels: List[str]) -> List[Decimal]:
    values = [ZERO for _ in labels]
    for entry in entries:
        duration = int(entry.duration_months or 0)
        amount = parse_decimal(entry.amount, field="recurring.amount")
        for label_index, months_from_start in _occurrence_offsets(entry, labels):
            if duration > 0 and months_from_start >= duration:
                continue
            values[label_index] += amount
    return values


def _apply_growth(
    values: List[Tuple[str, Decimal]],
    monthly_rate: Decimal,
) -> List[Tuple[str, Decimal]]:
    factor = Decimal("1")
    factor_step = Decimal("1") + monthly_rate
    projected: List[Tuple[str, Decimal]] = []
    for idx, (label, value) in enumerate(values):
        if idx > 0:
            factor = factor * factor_step
        projected.append((label, money(value * factor)))
    return projected


def income_forecast(
    db: Session,
    months: Optional[int] = None,
    overrides: Optional[Mapping[str, object]] = None,
    scenario_entries: Optional[List[Any]] = None,
    monthly_amounts: Optional[Mapping[str, Decimal]] = None,
    baseline_method: str = "mean",
    baseline_exclude_outliers: bool = False,
) -> Dict[str, Any]:
    settings, count, labels, average = _forecast_series(
        db, "incomes", months, overrides, INCOME_QUERY_OVERRIDE_FIELDS
    )
    assert isinstance(settings, IncomesSettings)
    growth = parse_decimal(
        settings.monthly_growth_percent, field="monthly_growth_percent"
    ) / HUNDRED
    if monthly_amounts is not None:
        # Per-category lever override: the projection starts from the sum of
        # the levered category amounts every month (before growth). The
        # horizon always comes from the (possibly overridden) months so the
        # timeline slider governs the chart length.
        labels = _next_month_labels(count)
        total = money(sum(monthly_amounts.values(), ZERO))
        projected = _project_months(total, growth, labels)
        schedule_count = 0
    else:
        entries = (
            list(scenario_entries)
            if scenario_entries is not None
            else tracker_service.list_recurring_entries(db, "income")
        )
        schedule_count = len(entries)
        if schedule_count > 0:
            schedule = _schedule_values(entries, labels)
            projected = _apply_growth(list(zip(labels, schedule)), growth)
        else:
            override = money(parse_decimal(settings.recurring_monthly_income))
            if override > ZERO:
                base = override
            else:
                # History-basis fallback: when a baseline method or outlier
                # exclusion is requested, recompute the total monthly income
                # from the per-category baselines over the SAME rolling
                # window the playground levers seed from, so the saved curve
                # and the what-if sliders share one basis.
                if baseline_method != "mean" or baseline_exclude_outliers:
                    category_totals = _category_baselines(
                        db,
                        "income",
                        months=CATEGORY_BASELINE_MONTHS,
                        method=baseline_method,
                        exclude_outliers=baseline_exclude_outliers,
                    )
                    average = money(
                        sum(category_totals.values(), ZERO)
                    )
                base = average
            projected = _project_months(base, growth, labels)
    cumulative = ZERO
    points: List[IncomeForecastPoint] = []
    for label, value in projected:
        cumulative = money(cumulative + value)
        points.append(
            IncomeForecastPoint(
                month=label,
                projected_income=value,
                cumulative_income=cumulative,
            )
        )
    assumptions = settings.model_copy(update={"forecast_months": count})
    return {
        "assumptions": assumptions,
        "history_monthly_average": average,
        "recurring_schedule_count": schedule_count,
        "baseline_method": baseline_method,
        "baseline_exclude_outliers": baseline_exclude_outliers,
        "points": points,
    }


def payment_forecast(
    db: Session,
    months: Optional[int] = None,
    overrides: Optional[Mapping[str, object]] = None,
    scenario_entries: Optional[List[Any]] = None,
    monthly_amounts: Optional[Mapping[str, Decimal]] = None,
    baseline_method: str = "mean",
    baseline_exclude_outliers: bool = False,
) -> Dict[str, Any]:
    settings, count, labels, average = _forecast_series(
        db, "payments", months, overrides, PAYMENT_QUERY_OVERRIDE_FIELDS
    )
    assert isinstance(settings, PaymentsSettings)
    inflation = parse_decimal(
        settings.monthly_inflation_percent, field="monthly_inflation_percent"
    ) / HUNDRED
    if monthly_amounts is not None:
        # Per-category lever override: the projection starts from the sum of
        # the levered category amounts every month (before inflation). The
        # horizon always comes from the (possibly overridden) months so the
        # timeline slider governs the chart length.
        labels = _next_month_labels(count)
        total = money(sum(monthly_amounts.values(), ZERO))
        projected = _project_months(total, inflation, labels)
        schedule_count = 0
    else:
        entries = (
            list(scenario_entries)
            if scenario_entries is not None
            else tracker_service.list_recurring_entries(db, "payment")
        )
        schedule_count = len(entries)
        if schedule_count > 0:
            schedule = _schedule_values(entries, labels)
            projected = _apply_growth(list(zip(labels, schedule)), inflation)
        else:
            override = money(parse_decimal(settings.recurring_monthly_payments))
            if override > ZERO:
                base = override
            else:
                # History-basis fallback: when a baseline method or outlier
                # exclusion is requested, recompute the total monthly
                # payments from the per-category baselines over the SAME
                # rolling window the playground levers seed from, so the
                # saved curve and the what-if sliders share one basis.
                if baseline_method != "mean" or baseline_exclude_outliers:
                    category_totals = _category_baselines(
                        db,
                        "payment",
                        months=CATEGORY_BASELINE_MONTHS,
                        method=baseline_method,
                        exclude_outliers=baseline_exclude_outliers,
                    )
                    average = money(
                        sum(category_totals.values(), ZERO)
                    )
                base = average
            projected = _project_months(base, inflation, labels)
    cumulative = ZERO
    points: List[PaymentForecastPoint] = []
    for label, value in projected:
        cumulative = money(cumulative + value)
        points.append(
            PaymentForecastPoint(
                month=label,
                projected_payments=value,
                cumulative_payments=cumulative,
            )
        )
    assumptions = settings.model_copy(update={"forecast_months": count})
    return {
        "assumptions": assumptions,
        "history_monthly_average": average,
        "recurring_schedule_count": schedule_count,
        "baseline_method": baseline_method,
        "baseline_exclude_outliers": baseline_exclude_outliers,
        "points": points,
    }


def _monthly_rate_from_annual(annual: Decimal, convention: str) -> Decimal:
    """
    Convert an annual return to its monthly compounding rate.

    ``nominal`` keeps the historic convention: APR / 12, matching the ledger
    scorecard. ``effective`` converts an effective annual rate to the
    equivalent monthly rate: ``(1 + r) ** (1/12) - 1``, computed with Decimal
    power at the active context precision (28 significant digits) and then
    quantized to 12 decimal places (``Decimal("1.000000000001")``) with
    ROUND_HALF_UP so compounding stays deterministic.

    ``annual`` must be at least -1 for the effective convention; a smaller
    value would make ``Decimal.__pow__`` raise ``InvalidOperation`` on a
    negative base, so it is rejected with a clear ``ValueError`` instead.
    """
    if convention == "effective":
        base = Decimal("1") + annual
        if base < ZERO:
            raise ValueError(
                "Annual return must be at least -1 for an effective monthly rate"
            )
        root = base ** (Decimal("1") / Decimal("12"))
        return (root - Decimal("1")).quantize(
            Decimal("1.000000000001"), rounding=ROUND_HALF_UP
        )
    return annual / Decimal("12")


def investment_forecast(
    db: Session,
    cfg: Mapping[str, Any],
    months: Optional[int] = None,
    overrides: Optional[Mapping[str, object]] = None,
    sweep_amounts: Optional[List[Decimal]] = None,
) -> Dict[str, Any]:
    settings: InvestmentsSettings = _apply_overrides(
        db, "investments", overrides, INVESTMENT_OVERRIDE_FIELDS
    )
    count = months if months is not None else int(settings.forecast_months)
    if count < 1 or count > 120:
        raise ValueError("Forecast months must be between 1 and 120")
    expected_annual = parse_decimal(
        settings.expected_annual_return, field="expected_annual_return"
    )
    if expected_annual < ZERO or expected_annual > Decimal("1"):
        raise ValueError("Expected annual return must be between 0 and 1")
    monthly_deposit = money(parse_decimal(settings.monthly_deposit))
    if monthly_deposit < ZERO:
        raise ValueError("Monthly deposit must be non-negative")
    tax_rate = parse_decimal(settings.tax_rate, field="tax_rate")
    if tax_rate < ZERO or tax_rate > Decimal("1"):
        raise ValueError("Tax rate must be between 0 and 1")
    dividend_yield = parse_decimal(
        settings.dividend_yield, field="dividend_yield"
    )
    if dividend_yield < ZERO or dividend_yield > Decimal("1"):
        raise ValueError("Dividend yield must be between 0 and 1")
    dividend_tax_rate = parse_decimal(
        settings.dividend_tax_rate, field="dividend_tax_rate"
    )
    if dividend_tax_rate < ZERO or dividend_tax_rate > Decimal("1"):
        raise ValueError("Dividend tax rate must be between 0 and 1")

    buckets = ledger_service.get_buckets(db, {})
    starting_principal = money(parse_decimal(buckets["principal"]))
    starting_unrealized = money(parse_decimal(buckets["unrealized"]))
    starting_safe = money(parse_decimal(buckets["safe_to_pocket"]))
    starting_value = money(starting_principal + starting_unrealized + starting_safe)
    monthly_rate = _monthly_rate_from_annual(
        expected_annual, settings.return_convention
    )
    contribution_months = int(settings.contribution_months)
    labels = _next_month_labels(count)

    value = starting_value
    cumulative_contributions = ZERO
    cumulative_swept = ZERO
    cumulative_dividends = ZERO
    points: List[InvestmentForecastPoint] = []
    for index, label in enumerate(labels):
        if contribution_months == 0 or index < contribution_months:
            contribution = monthly_deposit
        else:
            contribution = ZERO
        # Surplus sweep: the month's income−payments surplus (non-negative)
        # is invested on top of the deposit, at the same compounding rate.
        swept = ZERO
        if sweep_amounts is not None and index < len(sweep_amounts):
            candidate = money(parse_decimal(sweep_amounts[index]))
            swept = candidate if candidate > ZERO else ZERO
        cumulative_contributions = money(
            cumulative_contributions + contribution + swept
        )
        cumulative_swept = money(cumulative_swept + swept)
        # Dividends accrue monthly on the invested value (annual yield / 12)
        # and are taxed at the dividend rate like income — they do not ride
        # on gain × tax_rate, so the forecast matches the Tax Center's
        # dividends/escrow view.
        dividends = money(value * dividend_yield / Decimal("12"))
        dividend_tax = money(dividends * dividend_tax_rate)
        cumulative_dividends = money(cumulative_dividends + dividends)
        value = money(
            (value + contribution + swept + dividends)
            * (Decimal("1") + monthly_rate)
        )
        projected_gain = money(
            value - starting_value - cumulative_contributions
        )
        tax_escrow = money(max(ZERO, projected_gain * tax_rate + dividend_tax))
        points.append(
            InvestmentForecastPoint(
                month=label,
                contributions=contribution,
                swept_surplus=swept,
                projected_dividends=dividends,
                projected_value=value,
                projected_gain=projected_gain,
                projected_tax_escrow=tax_escrow,
                after_tax_value=money(value - tax_escrow),
            )
        )
    assumptions = settings.model_copy(update={"forecast_months": count})
    return {
        "assumptions": assumptions,
        "starting_value": starting_value,
        "starting_principal": starting_principal,
        "swept_surplus_total": cumulative_swept,
        "dividend_total": cumulative_dividends,
        "points": points,
    }


# Spread of annual-return assumptions (decimal) used for the scenario
# comparison chart: current saved settings plus conservative / optimistic
# bands and a zero-growth floor.
_SCENARIO_SPREAD = (
    Decimal("-0.02"),
    Decimal("0.00"),
    Decimal("0.02"),
)
_SCENARIO_LABELS = {
    Decimal("-0.02"): "Conservative",
    Decimal("0.00"): "No growth",
    Decimal("0.02"): "Optimistic",
}


def investment_forecast_scenarios(
    db: Session,
    cfg: Mapping[str, Any],
) -> Dict[str, Any]:
    """
    Compare the saved-assumptions projection against alternative scenarios.

    Every scenario shares the ledger starting value, monthly deposit, tax
    rate and contribution duration; only the expected annual return varies.
    The horizon is the saved ``forecast_months``. The current scenario is
    always first so the UI can render it as the baseline curve.
    """
    settings: InvestmentsSettings = get_section_settings(db, "investments")
    count = int(settings.forecast_months)
    base_return = parse_decimal(
        settings.expected_annual_return, field="expected_annual_return"
    )
    if base_return < ZERO or base_return > Decimal("1"):
        raise ValueError("Expected annual return must be between 0 and 1")

    base = investment_forecast(db, cfg, months=count)
    scenarios: List[ForecastScenarioSeries] = []
    for delta in (None, *_SCENARIO_SPREAD):
        if delta is None:
            rate = base_return
            label = "Current"
            key = "current"
        elif delta == 0:
            # The no-growth floor forces the return to zero regardless of
            # the saved assumption.
            rate = ZERO
            label = _SCENARIO_LABELS.get(delta, "Scenario")
            key = "no_growth"
        else:
            rate = min(max(base_return + delta, ZERO), Decimal("1"))
            label = _SCENARIO_LABELS.get(delta, "Scenario")
            key = f"delta_{int(delta * 100):+d}bp"
        overrides: Dict[str, Any] = {"expected_annual_return": str(rate)}
        result = investment_forecast(db, cfg, months=count, overrides=overrides)
        scenarios.append(
            ForecastScenarioSeries(
                key=key,
                label=label,
                expected_annual_return=rate,
                points=[
                    ForecastScenarioPoint(
                        month=point.month, value=point.projected_value
                    )
                    for point in result["points"]
                ],
            )
        )

    return {
        "assumptions": settings,
        "starting_value": base["starting_value"],
        "starting_principal": base["starting_principal"],
        "horizon_months": count,
        "scenarios": scenarios,
    }


def _projection_value_at(
    db: Session,
    cfg: Mapping[str, Any],
    months: int,
    overrides: Mapping[str, object],
) -> Decimal:
    """Project the portfolio value ``months`` out under the given overrides."""
    result = investment_forecast(db, cfg, months=months, overrides=overrides)
    if not result["points"]:
        return ZERO
    last = result["points"][-1]
    return money(parse_decimal(last.projected_value))


def _rate_percent(value: Decimal) -> Decimal:
    """Format a decimal rate as a percentage with cents precision."""
    return (value * HUNDRED).quantize(CENT, rounding=ROUND_HALF_UP)


def investment_goal_solve(
    db: Session,
    cfg: Mapping[str, Any],
    payload: GoalSolveRequest,
) -> Dict[str, Any]:
    """
    Inverse forecast: solve one unknown against the saved investment plan.

    Deterministic binary search using the same Decimal compounding as
    ``investment_forecast``. Exactly one of ``target_value`` /
    ``target_deposit`` / ``target_return`` is the unknown being solved:
    a value solve finds the needed annual return; a deposit solve finds the
    needed monthly deposit and needs a companion target value; a return
    solve finds when the saved plan reaches a companion target value. The
    horizon comes from ``horizon_months`` or ``target_date`` (the saved
    ``forecast_months`` is the fallback).
    """
    settings: InvestmentsSettings = get_section_settings(db, "investments")
    # Exactly one unknown is being solved. target_value doubles as the
    # companion goal for the deposit/return solves, so it only counts as an
    # unknown when it is the sole field present (the value-solve form).
    unknowns = [
        payload.target_deposit is not None,
        payload.target_return is not None,
    ]
    value_only = (
        payload.target_value is not None
        and payload.target_deposit is None
        and payload.target_return is None
    )
    if value_only:
        unknowns.append(True)
    if not any(unknowns):
        raise ValueError("Provide a target value, deposit or return to solve")
    if sum(unknowns) > 1:
        raise ValueError("Solve exactly one unknown at a time")

    if payload.horizon_months is not None:
        horizon = payload.horizon_months
    elif payload.target_date is not None:
        today = date.today()
        horizon = (
            (payload.target_date.year - today.year) * 12
            + (payload.target_date.month - today.month)
        )
        if horizon < 1:
            raise ValueError("Target date must be at least one month ahead")
        if horizon > 120:
            raise ValueError("Target date is more than 120 months ahead")
    else:
        horizon = int(settings.forecast_months)

    buckets = ledger_service.get_buckets(db, {})
    starting_value = money(
        parse_decimal(buckets["principal"])
        + parse_decimal(buckets["unrealized"])
        + parse_decimal(buckets["safe_to_pocket"])
    )
    saved_deposit = money(parse_decimal(settings.monthly_deposit))
    saved_return = parse_decimal(settings.expected_annual_return)

    solved_deposit: Optional[Decimal] = None
    solved_return: Optional[Decimal] = None
    months_to_goal: Optional[int] = None
    month_label: Optional[str] = None
    achieved_value: Optional[Decimal] = None
    detail: str

    if value_only:
        # Value target at the saved deposit: solve the annual return.
        target = money(payload.target_value)
        low = ZERO
        high = Decimal("1")
        if _projection_value_at(
            db, cfg, horizon, {"expected_annual_return": str(high)}
        ) < target:
            raise ValueError(
                "Target unreachable even at a 100% annual return; shorten "
                "the horizon or lower the target"
            )
        for _ in range(80):
            mid = (low + high) / Decimal("2")
            if (
                _projection_value_at(
                    db,
                    cfg,
                    horizon,
                    {"expected_annual_return": str(mid)},
                )
                < target
            ):
                low = mid
            else:
                high = mid
        solved_return = high.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        # ROUND_HALF_UP can round down to a quantum that undershoots the
        # target; nudge up until the recomputed projection reaches it.
        while (
            _projection_value_at(
                db, cfg, horizon, {"expected_annual_return": str(solved_return)}
            )
            < target
        ):
            solved_return += Decimal("0.0001")
        achieved_value = _projection_value_at(
            db, cfg, horizon, {"expected_annual_return": str(solved_return)}
        )
        detail = (
            f"Reaching {target} in {horizon} month(s) needs about "
            f"{_rate_percent(solved_return)}% annual return at the saved "
            f"{saved_deposit} monthly deposit."
        )
    if payload.target_deposit is not None:
        # Deposit solve: the companion target_value defines the goal.
        if payload.target_value is None:
            raise ValueError("Solving a deposit needs a target value to reach")
        target = money(payload.target_value)
        low = ZERO
        high = Decimal("100000")
        if (
            _projection_value_at(
                db, cfg, horizon, {"monthly_deposit": str(high)}
            )
            < target
        ):
            raise ValueError(
                "Target unreachable even at a 100,000 monthly deposit; "
                "shorten the horizon or lower the target"
            )
        for _ in range(80):
            mid = (low + high) / Decimal("2")
            if (
                _projection_value_at(
                    db,
                    cfg,
                    horizon,
                    {"monthly_deposit": str(mid.quantize(CENT, rounding=ROUND_HALF_UP))},
                )
                < target
            ):
                low = mid
            else:
                high = mid
        solved_deposit = high.quantize(CENT, rounding=ROUND_HALF_UP)
        # ROUND_HALF_UP can round down to a cent that undershoots the
        # target; nudge up until the recomputed projection reaches it.
        while (
            _projection_value_at(
                db, cfg, horizon, {"monthly_deposit": str(solved_deposit)}
            )
            < target
        ):
            solved_deposit += CENT
        achieved_value = _projection_value_at(
            db, cfg, horizon, {"monthly_deposit": str(solved_deposit)}
        )
        detail = (
            f"Reaching {target} in {horizon} month(s) needs about "
            f"{solved_deposit} monthly deposit at the saved "
            f"{_rate_percent(saved_return)}% annual return."
        )
    elif payload.target_return is not None:
        # Return solve: find when the saved plan reaches the target value
        # (capped at the 120-month horizon; no reachability guard — the
        # solver simply reports the capped month when it cannot get there).
        if payload.target_value is None:
            raise ValueError("Solving a return needs a target value to reach")
        target = money(payload.target_value)
        achieved_value = _projection_value_at(db, cfg, horizon, {})
        if achieved_value >= target:
            months_to_goal = 0
            month_label = _next_month_labels(1)[0]
            detail = (
                f"The saved plan already reaches {target} "
                f"({achieved_value}) at the start of the horizon."
            )
        else:
            low, high = 1, 120
            for _ in range(40):
                mid = (low + high) // 2
                if (
                    _projection_value_at(db, cfg, int(mid), {})
                    < target
                ):
                    low = mid + 1
                else:
                    high = mid
            months_to_goal = int(high)
            month_label = _next_month_labels(months_to_goal)[-1]
            detail = (
                f"The saved plan reaches {target} after about "
                f"{months_to_goal} month(s) ({month_label})."
            )

    return {
        "assumptions": settings,
        "starting_value": starting_value,
        "solved_deposit": solved_deposit,
        "solved_return": solved_return,
        "months_to_goal": months_to_goal,
        "month_label": month_label,
        "achieved_value": achieved_value,
        "detail": detail,
    }


def overall_forecast(
    db: Session,
    cfg: Mapping[str, Any],
    months: Optional[int] = None,
    overrides: Optional[Mapping[str, object]] = None,
) -> Dict[str, Any]:
    settings: OverallSettings = get_section_settings(db, "overall")
    count = months if months is not None else int(settings.forecast_months)
    if count < 1 or count > 120:
        raise ValueError("Forecast months must be between 1 and 120")

    income = income_forecast(
        db,
        months=count,
        overrides=_pick(overrides, INCOME_QUERY_OVERRIDE_FIELDS),
        monthly_amounts=_pick_dict(overrides, "monthly_amounts"),
    )
    payments = payment_forecast(
        db,
        months=count,
        overrides=_pick(overrides, PAYMENT_QUERY_OVERRIDE_FIELDS),
        monthly_amounts=_pick_dict(overrides, "monthly_amounts"),
    )
    # Surplus sweep: when enabled, each month's non-negative income−payments
    # surplus is invested at the expected return instead of sitting at 0% in
    # the cumulative net cash flow.
    sweep_amounts: Optional[List[Decimal]] = None
    if settings.sweep_surplus:
        sweep_amounts = [
            money(
                parse_decimal(income["points"][idx].projected_income)
                - parse_decimal(payments["points"][idx].projected_payments)
            )
            for idx in range(count)
        ]
    investments = investment_forecast(
        db,
        cfg,
        months=count,
        sweep_amounts=sweep_amounts,
        overrides=_pick(overrides, OVERALL_SENSITIVITY_INVESTMENT_FIELDS),
    )

    starting_investment_value = money(
        parse_decimal(investments["starting_value"])
    )
    starting_net_worth = starting_investment_value
    starting_cash = money(
        parse_decimal(settings.starting_cash, field="starting_cash")
    )
    cumulative_net = ZERO
    cumulative_swept = ZERO
    lowest_cash = starting_cash
    lowest_cash_month: Optional[str] = None
    points: List[OverallForecastPoint] = []
    for idx in range(count):
        income_point = income["points"][idx]
        payment_point = payments["points"][idx]
        investment_point = investments["points"][idx]
        net = money(
            parse_decimal(income_point.projected_income)
            - parse_decimal(payment_point.projected_payments)
        )
        cumulative_net = money(cumulative_net + net)
        swept = parse_decimal(investment_point.swept_surplus)
        cumulative_swept = money(cumulative_swept + swept)
        # With the sweep on, the surplus is invested, so only the unswept
        # remainder (net − swept) stays in liquid cash.
        cash_balance = money(
            starting_cash + cumulative_net - cumulative_swept
        )
        if cash_balance < lowest_cash:
            lowest_cash = cash_balance
            lowest_cash_month = income_point.month
        projected_value = money(
            parse_decimal(investment_point.projected_value)
        )
        points.append(
            OverallForecastPoint(
                month=income_point.month,
                projected_income=parse_decimal(
                    income_point.projected_income
                ),
                projected_payments=parse_decimal(
                    payment_point.projected_payments
                ),
                projected_net_cash_flow=net,
                cumulative_net_cash_flow=cumulative_net,
                projected_cash_balance=cash_balance,
                projected_investment_value=projected_value,
                projected_tax_escrow=parse_decimal(
                    investment_point.projected_tax_escrow
                ),
                # With the sweep on, the surplus already lives inside the
                # investment value (and is excluded from cash), so the
                # cumulative cash side only counts the unswept remainder.
                projected_net_worth=money(
                    projected_value
                    + cumulative_net
                    - (cumulative_swept if settings.sweep_surplus else ZERO)
                ),
            )
        )
    assumptions = settings.model_copy(update={"forecast_months": count})
    return {
        "assumptions": assumptions,
        "starting_investment_value": starting_investment_value,
        "starting_net_worth": starting_net_worth,
        "starting_cash": starting_cash,
        "lowest_cash_month": lowest_cash_month,
        "lowest_cash_balance": lowest_cash,
        "swept_surplus_total": cumulative_swept,
        "points": points,
    }


def _month_day(last: date, day: int) -> date:
    """Day ``day`` of ``last``'s month, clamped to the month's last day."""
    return date(last.year, last.month, min(day, calendar.monthrange(last.year, last.month)[1]))


def overall_cash_flow_calendar(
    db: Session,
    months: int = 6,
) -> Dict[str, Any]:
    """
    Day-level cash-flow calendar: every scheduled recurring income/payment
    occurrence across the next ``months`` months (starting NEXT month, the
    same month basis the section forecasts use), with a running balance
    starting from ``OverallSettings.starting_cash``.

    Deterministic and Decimal-only. Cadence semantics, the one-time start
    month and the ``duration_months`` cut-off mirror :func:`_occurrence_offsets`
    (whole-month offsets from the schedule's start month), so the calendar
    agrees with the section forecasts' month labeling. Income entries add
    ``+amount`` and payment entries subtract ``-amount`` (amounts are stored
    positive); each entry carries its signed delta and the running
    ``balance_after``. The balance low-water mark (including the starting
    point) is reported as ``lowest_balance`` / ``lowest_balance_date``.

    v1 excludes category-baseline averages and the surplus sweep: the
    calendar is scheduled obligations only, so it intentionally may
    disagree with the monthly combined forecast (which includes baselines).
    """
    if months < 1 or months > 120:
        raise ValueError("Cash-flow calendar months must be between 1 and 120")
    settings: OverallSettings = get_section_settings(db, "overall")
    starting_cash = money(
        parse_decimal(settings.starting_cash, field="starting_cash")
    )
    labels = _next_month_labels(months)
    # Occurrence offsets are computed against each entry's OWN start index
    # so a schedule's start day never re-triggers its own month
    # (``_month_offset`` compares day-of-month, which would count a start on
    # the 15th as offset 0 for every label month). The indices use the
    # ``year * 12 + month - 1`` convention so the offset is exact.

    rows: List[Tuple[date, str, str, str, Decimal, int, int]] = []
    for kind in ("income", "payment"):
        entries = tracker_service.list_recurring_entries(db, kind)
        sign = Decimal("1") if kind == "income" else Decimal("-1")
        for entry in entries:
            raw_start = entry.start_date
            start = raw_start.date() if isinstance(raw_start, datetime) else raw_start
            amount = money(parse_decimal(entry.amount, field="recurring.amount"))
            duration = int(entry.duration_months or 0)
            start_index = start.year * 12 + start.month - 1
            cadence = str(getattr(entry, "cadence", None) or "monthly")
            for label in labels:
                label_year, label_month = map(int, label.split("-"))
                months_from_start = (
                    label_year * 12 + label_month - 1
                ) - start_index
                if months_from_start < 0:
                    continue
                if cadence == "one_time":
                    if months_from_start != 0:
                        continue
                elif months_from_start % _CADENCE_MONTHS[cadence] != 0:
                    continue
                if duration > 0 and months_from_start >= duration:
                    continue
                # The label month is always the occurrence's own month for
                # ``months_from_start >= 0`` (offset 0 is the start month
                # itself), so the due date comes from the label month with
                # the schedule's day clamped to the month length.
                due = _month_day(date(label_year, label_month, 1), start.day)
                delta = money(sign * amount)
                rows.append(
                    (
                        due,
                        kind,
                        entry.description,
                        entry.category,
                        delta,
                        months_from_start,
                        int(entry.id),
                    )
                )

    # Deterministic ordering: date, then income before payment, then
    # description/category, then the schedule's own occurrence offset and id
    # (so rows with identical labels keep a stable, explainable order).
    rows.sort(
        key=lambda row: (
            row[0],
            0 if row[1] == "income" else 1,
            row[2],
            row[3],
            row[5],
            row[6],
        )
    )

    balance = starting_cash
    lowest_balance = starting_cash
    lowest_balance_date: Optional[date] = None
    calendar_entries: List[Dict[str, Any]] = []
    for due, kind, description, category, delta, _months_from_start, _id in rows:
        balance = money(balance + delta)
        if balance < lowest_balance:
            lowest_balance = balance
            lowest_balance_date = due
        calendar_entries.append(
            {
                "date": due,
                "kind": kind,
                "description": description,
                "category": category,
                "amount": delta,
                "balance_after": balance,
            }
        )

    return {
        "starting_cash": starting_cash,
        "months": months,
        "entries": calendar_entries,
        "ending_balance": balance,
        "lowest_balance": lowest_balance,
        "lowest_balance_date": lowest_balance_date,
        "assumptions": (
            "scheduled recurring + one-time entries only · starting cash $"
            f"{format(starting_cash)} · no category baselines or surplus sweep"
        ),
    }


def overall_scenario(
    db: Session,
    cfg: Mapping[str, Any],
    months: Optional[int] = None,
    income_amounts: Optional[Mapping[str, Decimal]] = None,
    payment_amounts: Optional[Mapping[str, Decimal]] = None,
) -> Dict[str, Any]:
    """
    Playground projection: the saved combined forecast versus a what-if
    scenario built from per-category income/payment levers.

    Both curves share the ledger starting values and investment assumptions;
    the scenario curve replaces the monthly income/payments with the levered
    category totals. The horizon is the saved ``forecast_months`` unless
    overridden. Returns two ``OverallScenarioCurve``-shaped series.
    """
    settings: OverallSettings = get_section_settings(db, "overall")
    count = months if months is not None else int(settings.forecast_months)
    if count < 1 or count > 120:
        raise ValueError("Forecast months must be between 1 and 120")

    baseline = overall_forecast(db, cfg, months=count)
    scenario_points: List[OverallForecastPoint] = []
    if income_amounts is not None or payment_amounts is not None:
        income = income_forecast(
            db, months=count, monthly_amounts=income_amounts or {}
        )
        payments = payment_forecast(
            db, months=count, monthly_amounts=payment_amounts or {}
        )
        # The what-if curve respects the saved surplus-sweep switch too, so
        # levers compared against the saved plan use identical mechanics.
        lever_sweep: Optional[List[Decimal]] = None
        if settings.sweep_surplus:
            lever_sweep = [
                money(
                    parse_decimal(income["points"][idx].projected_income)
                    - parse_decimal(payments["points"][idx].projected_payments)
                )
                for idx in range(count)
            ]
        investments = investment_forecast(
            db, cfg, months=count, sweep_amounts=lever_sweep
        )
        starting_cash = money(
            parse_decimal(settings.starting_cash, field="starting_cash")
        )
        cumulative_net = ZERO
        cumulative_swept = ZERO
        for idx in range(count):
            income_point = income["points"][idx]
            payment_point = payments["points"][idx]
            investment_point = investments["points"][idx]
            net = money(
                parse_decimal(income_point.projected_income)
                - parse_decimal(payment_point.projected_payments)
            )
            cumulative_net = money(cumulative_net + net)
            cumulative_swept = money(
                cumulative_swept + parse_decimal(investment_point.swept_surplus)
            )
            scenario_points.append(
                OverallForecastPoint(
                    month=income_point.month,
                    projected_income=parse_decimal(
                        income_point.projected_income
                    ),
                    projected_payments=parse_decimal(
                        payment_point.projected_payments
                    ),
                    projected_net_cash_flow=net,
                    cumulative_net_cash_flow=cumulative_net,
                    projected_cash_balance=money(
                        starting_cash
                        + cumulative_net
                        - (cumulative_swept if settings.sweep_surplus else ZERO)
                    ),
                    projected_investment_value=money(
                        parse_decimal(investment_point.projected_value)
                    ),
                    projected_tax_escrow=parse_decimal(
                        investment_point.projected_tax_escrow
                    ),
                    # Mirrors overall_forecast: the swept surplus already
                    # lives inside the investment value, so the cash side
                    # only counts the unswept remainder.
                    projected_net_worth=money(
                        money(parse_decimal(investment_point.projected_value))
                        + cumulative_net
                        - (
                            cumulative_swept
                            if settings.sweep_surplus
                            else ZERO
                        )
                    ),
                )
            )

    def _net_worth_points(
        points: List[OverallForecastPoint],
    ) -> List[ForecastScenarioPoint]:
        return [
            ForecastScenarioPoint(month=point.month, value=point.projected_net_worth)
            for point in points
        ]

    scenarios = [
        ForecastScenarioSeries(
            key="saved",
            label="Saved plan",
            expected_annual_return=ZERO,
            points=_net_worth_points(baseline["points"]),
        )
    ]
    if scenario_points:
        scenarios.append(
            ForecastScenarioSeries(
                key="scenario",
                label="What-if",
                expected_annual_return=ZERO,
                points=_net_worth_points(scenario_points),
            )
        )

    return {
        "assumptions": settings,
        "starting_investment_value": baseline["starting_investment_value"],
        "starting_net_worth": baseline["starting_net_worth"],
        "starting_cash": baseline["starting_cash"],
        "horizon_months": count,
        "scenarios": scenarios,
    }


def overall_sensitivity(
    db: Session,
    cfg: Mapping[str, Any],
    payload: SensitivityRequest,
) -> Dict[str, Any]:
    """
    One-lever-at-a-time sensitivity ranking (tornado) for the combined
    playground.

    Each lever nudges exactly one saved assumption by its delta and measures
    the change in projected net worth at the horizon versus the saved plan:

    - ``return_delta_percent`` — expected annual return (percentage points).
    - ``deposit_delta`` — monthly investment deposit (dollars).
    - ``growth_delta_percent`` — monthly income growth (percentage points).
    - ``inflation_delta_percent`` — monthly payment inflation (percentage
      points).
    - ``payments_delta`` — every payment category shifts by the delta
      (dollars; negative deltas shrink payments).

    The horizon is the saved ``forecast_months`` unless overridden. Entries
    are ranked by absolute net-worth impact, largest first.
    """
    settings: OverallSettings = get_section_settings(db, "overall")
    count = payload.months if payload.months is not None else int(settings.forecast_months)
    if count < 1 or count > 120:
        raise ValueError("Forecast months must be between 1 and 120")

    baseline = overall_forecast(db, cfg, months=count)
    baseline_net_worth = money(
        parse_decimal(baseline["points"][-1].projected_net_worth)
    )

    investments_settings: InvestmentsSettings = get_section_settings(
        db, "investments"
    )
    incomes_settings: IncomesSettings = get_section_settings(db, "incomes")
    payments_settings: PaymentsSettings = get_section_settings(db, "payments")

    saved_return = parse_decimal(
        investments_settings.expected_annual_return,
        field="expected_annual_return",
    )
    saved_deposit = money(parse_decimal(investments_settings.monthly_deposit))
    saved_growth = parse_decimal(
        incomes_settings.monthly_growth_percent,
        field="monthly_growth_percent",
    )
    saved_inflation = parse_decimal(
        payments_settings.monthly_inflation_percent,
        field="monthly_inflation_percent",
    )

    def _clamped(value: Decimal, low: Decimal, high: Decimal) -> Decimal:
        return min(max(value, low), high)

    def _nudged_net_worth(overrides: Mapping[str, object]) -> Decimal:
        result = overall_forecast(
            db, cfg, months=count, overrides=overrides
        )
        return money(parse_decimal(result["points"][-1].projected_net_worth))

    entries: List[SensitivityEntry] = []

    if payload.return_delta_percent is not None:
        nudged = _clamped(
            saved_return + payload.return_delta_percent, ZERO, Decimal("1")
        )
        value = _nudged_net_worth(
            {"expected_annual_return": str(nudged)}
        )
        entries.append(
            SensitivityEntry(
                lever="return",
                label="Expected annual return",
                delta=payload.return_delta_percent,
                baseline_net_worth=baseline_net_worth,
                nudged_net_worth=value,
                net_worth_delta=money(value - baseline_net_worth),
            )
        )

    if payload.deposit_delta is not None:
        nudged = _clamped(saved_deposit + payload.deposit_delta, ZERO, Decimal("100000"))
        value = _nudged_net_worth({"monthly_deposit": str(nudged)})
        entries.append(
            SensitivityEntry(
                lever="deposit",
                label="Monthly deposit",
                delta=payload.deposit_delta,
                baseline_net_worth=baseline_net_worth,
                nudged_net_worth=value,
                net_worth_delta=money(value - baseline_net_worth),
            )
        )

    if payload.growth_delta_percent is not None:
        nudged = _clamped(
            saved_growth + payload.growth_delta_percent,
            Decimal("-100"),
            Decimal("100"),
        )
        value = _nudged_net_worth({"monthly_growth_percent": str(nudged)})
        entries.append(
            SensitivityEntry(
                lever="growth",
                label="Income growth %",
                delta=payload.growth_delta_percent,
                baseline_net_worth=baseline_net_worth,
                nudged_net_worth=value,
                net_worth_delta=money(value - baseline_net_worth),
            )
        )

    if payload.inflation_delta_percent is not None:
        nudged = _clamped(
            saved_inflation + payload.inflation_delta_percent,
            Decimal("-100"),
            Decimal("100"),
        )
        value = _nudged_net_worth({"monthly_inflation_percent": str(nudged)})
        entries.append(
            SensitivityEntry(
                lever="inflation",
                label="Payment inflation %",
                delta=payload.inflation_delta_percent,
                baseline_net_worth=baseline_net_worth,
                nudged_net_worth=value,
                net_worth_delta=money(value - baseline_net_worth),
            )
        )

    if payload.payments_delta is not None:
        # Shift every payment category by the delta (dollars). The lever
        # override replaces the schedule/history basis with the shifted
        # per-category totals.
        payment_baselines = _category_baselines(db, "payment")
        shifted = {
            category: money(
                max(ZERO, amount + payload.payments_delta)
            )
            for category, amount in payment_baselines.items()
        }
        value = _nudged_net_worth({"monthly_amounts": shifted})
        entries.append(
            SensitivityEntry(
                lever="payments",
                label="Payments (all categories)",
                delta=payload.payments_delta,
                baseline_net_worth=baseline_net_worth,
                nudged_net_worth=value,
                net_worth_delta=money(value - baseline_net_worth),
            )
        )

    entries.sort(
        key=lambda entry: (abs(entry.net_worth_delta), entry.label),
        reverse=True,
    )

    return {
        "assumptions": settings,
        "horizon_months": count,
        "baseline_net_worth": baseline_net_worth,
        "entries": entries,
    }


# ---------------------------------------------------------------------------
# Incomes section
# ---------------------------------------------------------------------------


def income_report(
    db: Session,
    days: int = 90,
    *,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> Dict[str, Any]:
    start, end = (
        (start, end)
        if start is not None and end is not None
        else _period(days)
    )
    transfers = _transfer_category_names(db)
    transactions = [
        tx
        for tx in _transactions(db, start, end)
        if tx.category not in transfers
        and parse_decimal(tx.amount, field="transactions.amount") > ZERO
    ]
    total_income, income_by_category, _, _ = _split(db, transactions)
    percentages = {
        category: _percent(amount, total_income)
        for category, amount in income_by_category.items()
    }
    monthly: Dict[str, Decimal] = defaultdict(lambda: ZERO)
    for transaction in transactions:
        monthly[_month_key(transaction.date)] += parse_decimal(
            transaction.amount, field="transactions.amount"
        )
    monthly_points = [
        {
            "month": key,
            "income": money(value),
        }
        for key, value in sorted(monthly.items())
    ]
    # S4 (§5.1/R1): surface the persisted gross-to-net allocation slices.
    allocations_by_transaction = _allocations_by_transaction(db)
    # §12.7zh: how much of the window's income has NO bound source (the
    # waterfall's "Unassigned" row) — the surface that tells the user a
    # source still needs creating/binding instead of hiding it in a grid.
    source_ids = {
        transaction.source_id
        for transaction in transactions
        if transaction.source_id is not None
    }
    unassigned_income = money(
        sum(
            (
                parse_decimal(transaction.amount, field="transactions.amount")
                for transaction in transactions
                if transaction.source_id is None
            ),
            ZERO,
        )
    )
    unassigned_count = sum(
        1 for transaction in transactions if transaction.source_id is None
    )
    return {
        "period_start": start,
        "period_end": end,
        "total_income": total_income,
        "income_by_category": income_by_category,
        "income_percentages": percentages,
        "monthly": monthly_points,
        "transactions": transactions,
        "unassigned_income": unassigned_income,
        "unassigned_count": unassigned_count,
        "bound_source_count": len(source_ids),
        "allocations_by_transaction": {
            tx_id: [
                {"allocation": entry["allocation"], "amount": money(entry["amount"])}
                for entry in entries
            ]
            for tx_id, entries in allocations_by_transaction.items()
        },
    }


#: §12.7zl: how many source rows the monthly series keeps (the rest fold
#: into "Other sources" — the chart stays readable).
SOURCE_MONTHLY_TOP = 8

#: §12.7zl: the label for the no-source bucket (matches the waterfall's
#: "Unassigned" row so the two surfaces agree).
UNASSIGNED_SOURCE_LABEL = "Unassigned"

#: §12.7zl: the label the per-category monthly series folds the tail into.
OTHER_CATEGORY_LABEL = "Other"


def _source_labels(db: Session) -> Dict[int, str]:
    """The income-source id → name map (the monthly series' row labels)."""
    from api.models import IncomeSource

    return {
        source.id: source.name
        for source in db.scalars(select(IncomeSource)).all()
    }


def income_source_monthly(
    db: Session,
    days: int = 90,
    *,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> Dict[str, Any]:
    """§12.7zl: the per-source monthly income series — the "did a payment
    stop or dip" graph's data.

    Positive non-transfer income rows grouped by their BOUND source
    (``Unassigned`` for the rows with no source), one curve per source
    over the window's calendar months. Every month appears on every row
    (zeros included) so the chart's x-axis is shared and a stopped payment
    reads as a drop to zero. The top ``SOURCE_MONTHLY_TOP`` sources by
    window total stay individual; the rest fold into ``Other sources``.
    """
    start, end = (
        (start, end)
        if start is not None and end is not None
        else _period(days)
    )
    transfers = _transfer_category_names(db)
    transactions = [
        tx
        for tx in _transactions(db, start, end)
        if tx.category not in transfers
        and parse_decimal(tx.amount, field="transactions.amount") > ZERO
    ]
    labels = _source_labels(db)
    months = sorted({_month_key(tx.date) for tx in transactions})
    if not months:
        # An empty window still needs a shared axis: the current month.
        months = [_month_key(end)]

    per_source: Dict[str, Dict[str, Decimal]] = defaultdict(
        lambda: defaultdict(lambda: ZERO)
    )
    for transaction in transactions:
        source_id = transaction.source_id
        if source_id is not None and source_id in labels:
            label = labels[source_id]
        else:
            label = UNASSIGNED_SOURCE_LABEL
        amount = parse_decimal(transaction.amount, field="transactions.amount")
        per_source[label][_month_key(transaction.date)] += amount

    rows: List[Dict[str, Any]] = []
    for label, monthly in per_source.items():
        total = money(sum(monthly.values(), ZERO), field="source.total")
        rows.append(
            {
                "source": label,
                "months": [
                    {"month": month, "amount": money(monthly.get(month, ZERO), field="source.amount")}
                    for month in months
                ],
                "total": total,
            }
        )
    rows.sort(key=lambda row: (-row["total"], row["source"]))
    if len(rows) > SOURCE_MONTHLY_TOP:
        kept = rows[:SOURCE_MONTHLY_TOP]
        folded = rows[SOURCE_MONTHLY_TOP:]
        folded_total = money(
            sum((row["total"] for row in folded), ZERO),
            field="source.folded_total",
        )
        folded_months: Dict[str, Decimal] = defaultdict(lambda: ZERO)
        for row in folded:
            for point in row["months"]:
                folded_months[point["month"]] += parse_decimal(
                    point["amount"], field="source.amount"
                )
        kept.append(
            {
                "source": "Other sources",
                "months": [
                    {
                        "month": month,
                        "amount": money(folded_months.get(month, ZERO), field="source.amount"),
                    }
                    for month in months
                ],
                "total": folded_total,
            }
        )
        rows = kept
    return {
        "period_start": start,
        "period_end": end,
        "months": months,
        "sources": rows,
    }


# ---------------------------------------------------------------------------
# Payments section
# ---------------------------------------------------------------------------


def payment_report(
    db: Session,
    days: int = 90,
    *,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> Dict[str, Any]:
    start, end = (
        (start, end)
        if start is not None and end is not None
        else _period(days)
    )
    all_transactions = _transactions(db, start, end)
    transfers = _transfer_category_names(db)
    transactions = [
        tx
        for tx in all_transactions
        if tx.category not in transfers
        and parse_decimal(tx.amount, field="transactions.amount") < ZERO
    ]
    _, _, total_payments, payments_by_category = _split(db, transactions)
    percentages = {
        category: _percent(amount, total_payments)
        for category, amount in payments_by_category.items()
    }
    monthly: Dict[str, Decimal] = defaultdict(lambda: ZERO)
    for transaction in transactions:
        monthly[_month_key(transaction.date)] += -parse_decimal(
            transaction.amount, field="transactions.amount"
        )
    monthly_points = [
        {
            "month": key,
            "payments": money(value),
        }
        for key, value in sorted(monthly.items())
    ]
    child_support = tracker_service._child_support_impact(all_transactions)
    # §12.7zh: rows sitting in a catchall (``Uncategorized`` / the rule
    # engine's ``Other Expenses``) — the rule set's own health, surfaced so
    # the user can fix mis-filed imports instead of trusting the totals.
    uncategorized = [
        tx
        for tx in all_transactions
        if tx.category in _CATCHALL_NAMES
    ]
    uncategorized_amount = money(
        sum(
            (
                -parse_decimal(tx.amount, field="transactions.amount")
                for tx in uncategorized
                if parse_decimal(tx.amount, field="transactions.amount") < ZERO
            ),
            ZERO,
        )
    )
    return {
        "period_start": start,
        "period_end": end,
        "total_payments": total_payments,
        "payments_by_category": payments_by_category,
        "payment_percentages": percentages,
        "child_support_paid": money(
            child_support["total_child_support_paid"]
        ),
        # §12.7zxy: the structural mirror of the grid's Mortgages rule —
        # mortgage-account rows plus the legacy Mortgage category, minus
        # the loan-bucket rows (they file under Loans). Computed over the
        # SAME transfer-excluded row list the payments totals use.
        "mortgage_paid": _mortgage_paid(db, transactions),
        "monthly": monthly_points,
        "transactions": transactions,
        "uncategorized_count": len(uncategorized),
        "uncategorized_amount": uncategorized_amount,
    }


#: §12.7zl: how many category rows the monthly spend series keeps (the rest
#: fold into ``Other`` — the stacked chart stays readable).
CATEGORY_MONTHLY_TOP = 6


def category_monthly(
    db: Session,
    days: int = 90,
    *,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> Dict[str, Any]:
    """§12.7zl: the per-category monthly spend series — the stacked
    composition chart's data.

    Negative non-transfer transactions grouped by category, one row per
    category over the window's calendar months. The top ``CATEGORY_MONTHLY_TOP``
    categories by window total stay individual; the rest fold into
    ``Other``. Every month appears on every row (zeros included) so the
    stacked chart's x-axis is shared.
    """
    start, end = (
        (start, end)
        if start is not None and end is not None
        else _period(days)
    )
    transfers = _transfer_category_names(db)
    transactions = [
        tx
        for tx in _transactions(db, start, end)
        if tx.category not in transfers
        and parse_decimal(tx.amount, field="transactions.amount") < ZERO
    ]
    months = sorted({_month_key(tx.date) for tx in transactions})
    if not months:
        months = [_month_key(end)]

    per_category: Dict[str, Dict[str, Decimal]] = defaultdict(
        lambda: defaultdict(lambda: ZERO)
    )
    for transaction in transactions:
        amount = -parse_decimal(transaction.amount, field="transactions.amount")
        per_category[transaction.category][_month_key(transaction.date)] += amount

    rows: List[Dict[str, Any]] = []
    for category, monthly in per_category.items():
        total = money(sum(monthly.values(), ZERO), field="category.total")
        rows.append(
            {
                "category": category,
                "months": [
                    {
                        "month": month,
                        "amount": money(monthly.get(month, ZERO), field="category.amount"),
                    }
                    for month in months
                ],
                "total": total,
            }
        )
    rows.sort(key=lambda row: (-row["total"], row["category"]))
    if len(rows) > CATEGORY_MONTHLY_TOP:
        kept = rows[:CATEGORY_MONTHLY_TOP]
        folded = rows[CATEGORY_MONTHLY_TOP:]
        folded_total = money(
            sum((row["total"] for row in folded), ZERO),
            field="category.folded_total",
        )
        folded_months: Dict[str, Decimal] = defaultdict(lambda: ZERO)
        for row in folded:
            for point in row["months"]:
                folded_months[point["month"]] += parse_decimal(
                    point["amount"], field="category.amount"
                )
        kept.append(
            {
                "category": OTHER_CATEGORY_LABEL,
                "months": [
                    {
                        "month": month,
                        "amount": money(folded_months.get(month, ZERO), field="category.amount"),
                    }
                    for month in months
                ],
                "total": folded_total,
            }
        )
        rows = kept
    return {
        "period_start": start,
        "period_end": end,
        "months": months,
        "categories": rows,
    }


BUDGET_STATUS_DEFAULT_MONTHS = 3


def budget_status(db: Session, months: int = BUDGET_STATUS_DEFAULT_MONTHS) -> Dict[str, Any]:
    """
    §11.8: compare each saved budget target against the category's actual
    mean monthly spend over the trailing ``months`` calendar months (this
    month included — the same window as the category baselines).

    Actuals follow the mean-baseline convention: the window total divided by
    ``months``, so inactive months count as zero. Rows are sorted by delta
    descending (worst overruns first); categories with no target are not
    included, and a target with no history reports ``actual: 0``.
    """
    if months < 1 or months > 12:
        raise ValueError("Budget months must be between 1 and 12")
    settings = get_section_settings(db, "payments")
    assert isinstance(settings, PaymentsSettings)
    targets = settings.budget_targets

    today = date.today()
    first_index = today.year * 12 + (today.month - 1)
    start_index = first_index - (months - 1)
    start_year, start_month0 = divmod(start_index, 12)
    start = datetime(start_year, start_month0 + 1, 1)
    transactions = _transactions(db, start, datetime.now())
    transfers = _transfer_category_names(db)

    totals: Dict[str, Decimal] = defaultdict(lambda: ZERO)
    for transaction in transactions:
        if transaction.category in transfers:
            continue
        amount = parse_decimal(transaction.amount, field="transactions.amount")
        if amount < ZERO:
            totals[transaction.category] += -amount

    divisor = Decimal(months)
    rows: List[Dict[str, Any]] = []
    total_target = ZERO
    total_actual = ZERO
    for category, target in targets.items():
        actual = money(totals.get(category, ZERO) / divisor, field="budget.actual")
        delta = money(actual - target, field="budget.delta")
        rows.append(
            {
                "category": category,
                "target": money(target, field="budget.target"),
                "actual": actual,
                "delta": delta,
                "over": delta > ZERO,
            }
        )
        total_target += money(target, field="budget.target")
        total_actual += actual
    rows.sort(key=lambda row: (-row["delta"], row["category"]))
    return {
        "months": months,
        "rows": rows,
        "total_target": money(total_target, field="budget.total_target"),
        "total_actual": money(total_actual, field="budget.total_actual"),
    }


def deflate_values(payload: DeflateRequest) -> List[Decimal]:
    """Re-export the deterministic deflation helper for the routers."""
    return _deflate_values(payload)


# ---------------------------------------------------------------------------
# Forecast export + assumption provenance
# ---------------------------------------------------------------------------


def forecast_export_csv(
    db: Session, cfg: Mapping[str, Any], months: Optional[int] = None
) -> str:
    """Render the saved combined forecast as a CSV download.

    The first row carries the one-line assumption provenance stamp; the
    remaining rows are the monthly projection. Deterministic: the saved
    plan at the saved horizon (or ``months`` when overridden).
    """
    data = overall_forecast(db, cfg, months=months)
    provenance = forecast_provenance(db, cfg, months=months)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["# provenance", provenance])
    writer.writerow(
        [
            "month",
            "projected_income",
            "projected_payments",
            "projected_net_cash_flow",
            "cumulative_net_cash_flow",
            "projected_cash_balance",
            "projected_investment_value",
            "projected_tax_escrow",
            "projected_net_worth",
        ]
    )
    for point in data["points"]:
        writer.writerow(
            [
                point.month,
                point.projected_income,
                point.projected_payments,
                point.projected_net_cash_flow,
                point.cumulative_net_cash_flow,
                point.projected_cash_balance,
                point.projected_investment_value,
                point.projected_tax_escrow,
                point.projected_net_worth,
            ]
        )
    return buffer.getvalue()


def forecast_provenance(
    db: Session, cfg: Mapping[str, Any], months: Optional[int] = None
) -> str:
    """One-line assumption provenance stamp for the saved forecast.

    Format: ``saved plan · N mo · H-mo mean income · I income schedules ·
    growth ±X%/mo · P payment schedules · inflation ±Y%/mo · return ±R%/yr
    · deposit $D/mo``. The horizon is the saved ``forecast_months`` (or the
    ``months`` override); every value comes from the saved section settings
    so the stamp always matches the exported curve.
    """
    overall_settings: OverallSettings = get_section_settings(db, "overall")
    income_settings: IncomesSettings = get_section_settings(db, "incomes")
    payment_settings: PaymentsSettings = get_section_settings(db, "payments")
    investments_settings: InvestmentsSettings = get_section_settings(
        db, "investments"
    )

    count = months if months is not None else int(overall_settings.forecast_months)

    income_schedules = len(tracker_service.list_recurring_entries(db, "income"))
    payment_schedules = len(tracker_service.list_recurring_entries(db, "payment"))

    income_growth = parse_decimal(
        income_settings.monthly_growth_percent,
        field="monthly_growth_percent",
    )
    payment_inflation = parse_decimal(
        payment_settings.monthly_inflation_percent,
        field="monthly_inflation_percent",
    )
    annual_return = parse_decimal(
        investments_settings.expected_annual_return,
        field="expected_annual_return",
    )
    deposit = money(parse_decimal(investments_settings.monthly_deposit))

    return (
        f"saved plan · {count} mo"
        f" · {income_settings.history_months}-mo mean income"
        f" · {income_schedules} income schedules"
        f" · growth {_signed_percent(income_growth)}%/mo"
        f" · {payment_schedules} payment schedules"
        f" · inflation {_signed_percent(payment_inflation)}%/mo"
        f" · return {_rate_percent(annual_return)}%/yr"
        f" · deposit ${deposit}/mo"
    )


def _signed_percent(value: Decimal) -> str:
    """Format a decimal fraction (e.g. 0.02) as a signed percent.

    The value is already a fraction, so it is multiplied by 100 and shown
    with one decimal place and an explicit sign (``+2.0`` / ``-1.5``).
    """
    scaled = (value * HUNDRED).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP
    )
    return f"{scaled:+}"


# ---------------------------------------------------------------------------
# Saved-scenario overlays
# ---------------------------------------------------------------------------


def _scenario_payload(record: Any) -> Dict[str, Any]:
    """Parse a stored scenario payload (JSON text or dict)."""
    raw = record.payload
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("Stored scenario payload is not valid JSON") from exc
    else:
        parsed = raw
    if not isinstance(parsed, dict):
        raise ValueError("Stored scenario payload must be a JSON object")
    return parsed


def _replay_investments_overlay(
    db: Session,
    cfg: Mapping[str, Any],
    scenario: Dict[str, Any],
    count: int,
) -> List[Decimal]:
    """Replay a saved investments scenario; returns the plotted values."""
    overrides: Dict[str, Any] = {}
    for field in (
        "expected_annual_return",
        "monthly_deposit",
        "tax_rate",
        "dividend_yield",
        "dividend_tax_rate",
    ):
        value = scenario.get(field)
        if value is not None:
            overrides[field] = str(value)
    if scenario.get("return_convention") in ("nominal", "effective"):
        overrides["return_convention"] = scenario["return_convention"]
    if scenario.get("contribution_months") is not None:
        overrides["contribution_months"] = int(scenario["contribution_months"])
    result = investment_forecast(db, cfg, months=count, overrides=overrides)
    return [
        money(parse_decimal(point.projected_value)) for point in result["points"]
    ]


def _replay_flow_overlay(
    db: Session,
    section: str,
    scenario: Dict[str, Any],
    count: int,
) -> List[Decimal]:
    """Replay a saved income/payment scenario; returns the plotted values."""
    overrides: Dict[str, Any] = {}
    rate_field = (
        "monthly_growth_percent"
        if section == "incomes"
        else "monthly_inflation_percent"
    )
    if scenario.get(rate_field) is not None:
        overrides[rate_field] = str(scenario[rate_field])
    if scenario.get("recurring_monthly_income") is not None:
        overrides["recurring_monthly_income"] = str(
            scenario["recurring_monthly_income"]
        )
    if scenario.get("recurring_monthly_payments") is not None:
        overrides["recurring_monthly_payments"] = str(
            scenario["recurring_monthly_payments"]
        )
    monthly_amounts: Optional[Dict[str, Decimal]] = None
    amounts = scenario.get("monthly_amounts")
    if isinstance(amounts, dict) and amounts:
        monthly_amounts = {
            str(key): money(parse_decimal(value, field=f"monthly_amounts.{key}"))
            for key, value in amounts.items()
        }
    entries = None
    schedules = scenario.get("schedules")
    if isinstance(schedules, list) and schedules:
        entries = []
        for row in schedules:
            if not isinstance(row, dict):
                continue
            amount = row.get("amount")
            start = row.get("start_date")
            if amount is None or start is None:
                continue
            entries.append(
                _ScenarioScheduleRow(
                    amount=str(amount),
                    start_date=str(start),
                    duration_months=int(row.get("duration_months") or 0),
                    cadence=str(row.get("cadence") or "monthly"),
                )
            )
    if section == "incomes":
        result = income_forecast(
            db,
            months=count,
            overrides=overrides,
            scenario_entries=entries,
            monthly_amounts=monthly_amounts,
        )
        return [
            money(parse_decimal(point.projected_income))
            for point in result["points"]
        ]
    result = payment_forecast(
        db,
        months=count,
        overrides=overrides,
        scenario_entries=entries,
        monthly_amounts=monthly_amounts,
    )
    return [
        money(parse_decimal(point.projected_payments))
        for point in result["points"]
    ]


class _ScenarioScheduleRow:
    """Duck-typed recurring schedule row for ``_schedule_values``."""

    def __init__(
        self,
        amount: str,
        start_date: str,
        duration_months: int,
        cadence: str,
    ) -> None:
        self.amount = amount
        self.start_date = date.fromisoformat(start_date)
        self.duration_months = duration_months
        self.cadence = cadence


def _replay_overall_overlay(
    db: Session,
    cfg: Mapping[str, Any],
    scenario: Dict[str, Any],
    count: int,
) -> List[Decimal]:
    """Replay a saved overall scenario; returns the net-worth values."""
    income_amounts: Optional[Dict[str, Decimal]] = None
    payment_amounts: Optional[Dict[str, Decimal]] = None
    income = scenario.get("income_amounts")
    if isinstance(income, dict) and income:
        income_amounts = {
            str(key): money(parse_decimal(value, field=f"income_amounts.{key}"))
            for key, value in income.items()
        }
    payments = scenario.get("payment_amounts")
    if isinstance(payments, dict) and payments:
        payment_amounts = {
            str(key): money(parse_decimal(value, field=f"payment_amounts.{key}"))
            for key, value in payments.items()
        }
    result = overall_scenario(
        db, cfg, months=count, income_amounts=income_amounts,
        payment_amounts=payment_amounts,
    )
    curve = next(
        (item for item in result["scenarios"] if item.key == "scenario"),
        None,
    )
    if curve is None:
        curve = result["scenarios"][0]
    return [money(parse_decimal(point.value)) for point in curve.points]


def scenario_overlays(
    db: Session,
    cfg: Mapping[str, Any],
    payload: ScenarioOverlayRequest,
) -> Dict[str, Any]:
    """
    Replay selected saved scenarios as overlay curves for the chart.

    Each overlay replays its stored payload through the section's forecast
    machinery at the saved horizon (or the ``months`` override) and reports
    the value at the horizon plus the delta versus the saved plan, so the UI
    can render the curve with a ``+$4,210 at 36 mo vs saved`` readout.
    """
    from api.services import scenarios as scenarios_service

    settings: OverallSettings = get_section_settings(db, "overall")
    count = payload.months if payload.months is not None else int(settings.forecast_months)
    if count < 1 or count > 120:
        raise ValueError("Forecast months must be between 1 and 120")

    # Baseline curve for the delta readout.
    if payload.section == "investments":
        baseline_result = investment_forecast(db, cfg, months=count)
        baseline_values = [
            money(parse_decimal(point.projected_value))
            for point in baseline_result["points"]
        ]
    elif payload.section == "incomes":
        baseline_result = income_forecast(db, months=count)
        baseline_values = [
            money(parse_decimal(point.projected_income))
            for point in baseline_result["points"]
        ]
    elif payload.section == "payments":
        baseline_result = payment_forecast(db, months=count)
        baseline_values = [
            money(parse_decimal(point.projected_payments))
            for point in baseline_result["points"]
        ]
    else:
        baseline_result = overall_forecast(db, cfg, months=count)
        baseline_values = [
            money(parse_decimal(point.projected_net_worth))
            for point in baseline_result["points"]
        ]
    baseline_value = baseline_values[-1] if baseline_values else ZERO

    overlays: List[ScenarioOverlaySeries] = []
    for scenario_id in payload.ids:
        record = scenarios_service.get_scenario(db, scenario_id)
        if record is None:
            raise ValueError(f"Scenario {scenario_id} not found")
        if record.section != payload.section:
            raise ValueError(
                f"Scenario {scenario_id} belongs to {record.section}, not {payload.section}"
            )
        stored = _scenario_payload(record)
        body = stored.get("scenario")
        if not isinstance(body, dict):
            raise ValueError(f"Scenario {scenario_id} payload is malformed")

        if payload.section == "investments":
            values = _replay_investments_overlay(db, cfg, body, count)
        elif payload.section in ("incomes", "payments"):
            values = _replay_flow_overlay(db, payload.section, body, count)
        else:
            values = _replay_overall_overlay(db, cfg, body, count)

        if not values:
            raise ValueError(f"Scenario {scenario_id} produced no projection")
        scenario_value = values[-1]
        labels = _next_month_labels(len(values))
        overlays.append(
            ScenarioOverlaySeries(
                id=record.id,
                name=record.name,
                key=f"scenario-{record.id}",
                label=record.name,
                points=[
                    ForecastScenarioPoint(month=label, value=value)
                    for label, value in zip(labels, values)
                ],
                baseline_value=baseline_value,
                scenario_value=scenario_value,
                delta_at_horizon=money(scenario_value - baseline_value),
            )
        )

    return {
        "section": payload.section,
        "horizon_months": count,
        "baseline_value": baseline_value,
        "overlays": overlays,
    }


# ---------------------------------------------------------------------------
# Deterministic confidence bands
# ---------------------------------------------------------------------------


def confidence_bands(
    db: Session,
    cfg: Mapping[str, Any],
    payload: ConfidenceBandsRequest,
) -> Dict[str, Any]:
    """
    Deterministic low/base/high envelope for the combined forecast.

    Not stochastic: the pessimistic curve nudges the expected annual
    return, income growth and payment inflation DOWN by the request deltas
    (clamped to their valid ranges) and the optimistic curve nudges them
    UP; the base curve is the saved plan. All three run through the full
    net-worth chain, so the envelope includes the surplus sweep when the
    saved settings enable it.
    """
    settings: OverallSettings = get_section_settings(db, "overall")
    count = payload.months if payload.months is not None else int(settings.forecast_months)
    if count < 1 or count > 120:
        raise ValueError("Forecast months must be between 1 and 120")

    investments_settings: InvestmentsSettings = get_section_settings(
        db, "investments"
    )
    incomes_settings: IncomesSettings = get_section_settings(db, "incomes")
    payments_settings: PaymentsSettings = get_section_settings(db, "payments")

    saved_return = parse_decimal(
        investments_settings.expected_annual_return,
        field="expected_annual_return",
    )
    saved_growth = parse_decimal(
        incomes_settings.monthly_growth_percent,
        field="monthly_growth_percent",
    )
    saved_inflation = parse_decimal(
        payments_settings.monthly_inflation_percent,
        field="monthly_inflation_percent",
    )

    def _clamp(value: Decimal, low: Decimal, high: Decimal) -> Decimal:
        return min(max(value, low), high)

    base = overall_forecast(db, cfg, months=count)
    low_result = overall_forecast(
        db,
        cfg,
        months=count,
        overrides={
            "expected_annual_return": str(
                _clamp(
                    saved_return - payload.return_delta_percent / HUNDRED,
                    ZERO,
                    Decimal("1"),
                )
            ),
            "monthly_growth_percent": str(
                _clamp(
                    saved_growth - payload.growth_delta_percent,
                    Decimal("-100"),
                    Decimal("100"),
                )
            ),
            "monthly_inflation_percent": str(
                _clamp(
                    saved_inflation - payload.inflation_delta_percent,
                    Decimal("-100"),
                    Decimal("100"),
                )
            ),
        },
    )
    high_result = overall_forecast(
        db,
        cfg,
        months=count,
        overrides={
            "expected_annual_return": str(
                _clamp(
                    saved_return + payload.return_delta_percent / HUNDRED,
                    ZERO,
                    Decimal("1"),
                )
            ),
            "monthly_growth_percent": str(
                _clamp(
                    saved_growth + payload.growth_delta_percent,
                    Decimal("-100"),
                    Decimal("100"),
                )
            ),
            "monthly_inflation_percent": str(
                _clamp(
                    saved_inflation + payload.inflation_delta_percent,
                    Decimal("-100"),
                    Decimal("100"),
                )
            ),
        },
    )

    points = base["points"]
    months = [point.month for point in points]
    return {
        "assumptions": settings,
        "horizon_months": count,
        "months": months,
        "low": [
            money(parse_decimal(point.projected_net_worth))
            for point in low_result["points"]
        ],
        "base": [
            money(parse_decimal(point.projected_net_worth)) for point in points
        ],
        "high": [
            money(parse_decimal(point.projected_net_worth))
            for point in high_result["points"]
        ],
        "return_delta_percent": payload.return_delta_percent,
        "growth_delta_percent": payload.growth_delta_percent,
        "inflation_delta_percent": payload.inflation_delta_percent,
    }


# ---------------------------------------------------------------------------
# Calibration (forecast-vs-actual)
# ---------------------------------------------------------------------------

CALIBRATION_METRIC_FIELDS: Dict[str, str] = {
    # section -> the calibration metric label reported for that section.
    "incomes": "income",
    "payments": "payments",
    "overall": "net_worth",
}


def _snapshot_month_bounds(month: str) -> Tuple[datetime, datetime]:
    """First/last instant of a ``YYYY-MM`` month (naive, like the services)."""
    year_text, month_text = month.split("-")
    year = int(year_text)
    number = int(month_text)
    if year < 1900 or year > 2200 or number < 1 or number > 12:
        raise ValueError(f"Snapshot month must be YYYY-MM: {month}")
    last_day = calendar.monthrange(year, number)[1]
    start = datetime(year, number, 1, 0, 0, 0)
    end = datetime(year, number, last_day, 23, 59, 59, 999999)
    return start, end


def _snapshot_value(
    section: str, data: Dict[str, Any], point_index: int
) -> Decimal:
    """Extract the metric the snapshot stores for one section/month."""
    point = data["points"][point_index]
    if section == "incomes":
        return money(parse_decimal(point.projected_income))
    if section == "payments":
        return money(parse_decimal(point.projected_payments))
    # overall: net worth for the month.
    return money(parse_decimal(point.projected_net_worth))


def _provenance_for_section(db: Session, section: str) -> str:
    """One-line provenance for a section's saved plan."""
    if section == "overall":
        return forecast_provenance(db, {})
    settings = get_section_settings(db, section)
    if section == "incomes":
        assert isinstance(settings, IncomesSettings)
        growth = parse_decimal(
            settings.monthly_growth_percent, field="monthly_growth_percent"
        )
        return (
            f"saved plan · {settings.forecast_months} mo"
            f" · {settings.history_months}-mo mean income"
            f" · growth {_signed_percent(growth)}%/mo"
        )
    assert isinstance(settings, PaymentsSettings)
    inflation = parse_decimal(
        settings.monthly_inflation_percent,
        field="monthly_inflation_percent",
    )
    return (
        f"saved plan · {settings.forecast_months} mo"
        f" · {settings.history_months}-mo mean payments"
        f" · inflation {_signed_percent(inflation)}%/mo"
    )


def capture_forecast_snapshots(
    db: Session,
    cfg: Mapping[str, Any],
    sections: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """
    Idempotently upsert one ``forecast_snapshots`` row per (section, month)
    for the saved plan's projection.

    Called both when assumptions are saved (one section) and by the daily
    runner (all sections), so the calibration always compares the latest
    saved plan against realized actuals. Existing rows for the same
    (section, month) are refreshed in place. Returns the captured month
    labels, the sections written and the sections that raised.
    """
    wanted = list(sections) if sections is not None else list(CALIBRATION_SECTIONS)
    captured: List[str] = []
    captured_sections: List[str] = []
    skipped: List[str] = []
    for section in wanted:
        try:
            if section == "overall":
                data = overall_forecast(db, cfg)
                provenance = forecast_provenance(db, cfg)
            elif section == "incomes":
                data = income_forecast(db)
                provenance = _provenance_for_section(db, section)
            elif section == "payments":
                data = payment_forecast(db)
                provenance = _provenance_for_section(db, section)
            else:
                raise ValueError(f"Unknown calibration section: {section}")
            for index, point in enumerate(data["points"]):
                label = point.month
                value = _snapshot_value(section, data, index)
                row = db.scalar(
                    select(ForecastSnapshot).where(
                        ForecastSnapshot.section == section,
                        ForecastSnapshot.month == label,
                    )
                )
                if row is None:
                    row = ForecastSnapshot(
                        section=section, month=label,
                        projected_value=value, provenance=provenance,
                    )
                    db.add(row)
                else:
                    row.projected_value = value
                    row.provenance = provenance
                captured.append(label)
            captured_sections.append(section)
        except ValueError as exc:
            skipped.append(f"{section}: {exc}")
    db.commit()
    return {
        "captured": captured,
        "sections": captured_sections,
        "skipped_sections": skipped,
    }


def _decimal_totals(
    rows: List[Any],
    transfer_names: Optional[frozenset] = None,
) -> Tuple[Decimal, Decimal]:
    """(positive income total, absolute negative payments total).

    ``transfer_names`` (S2) lists the ``is_transfer`` category names to
    exclude: transfer legs are inter-account moves (D2), never income or
    payments, so they leave both totals regardless of sign. §12.7zxy: the
    STRUCTURAL guard rides the same exclusion — a row carrying a
    ``transfer_pair_id`` is a transfer leg whatever its category says.
    """
    transfers = transfer_names if transfer_names is not None else frozenset()
    income = ZERO
    payments = ZERO
    for row in rows:
        if getattr(row, "category", None) in transfers:
            continue
        if getattr(row, "transfer_pair_id", None) is not None:
            continue
        amount = parse_decimal(row.amount, field="transactions.amount")
        if amount > ZERO:
            income += amount
        elif amount < ZERO:
            payments += -amount
    return money(income), money(payments)


def _realized_actual(
    db: Session, section: str, month: str
) -> Optional[Decimal]:
    """
    Realized tracker/ledger actuals for one snapshot month.

    incomes/payments compare against tracker transactions (income rows are
    positive amounts, payment rows their absolute negative amounts; S2:
    transfer-category legs are excluded from both totals); a month with no
    transactions at all reports ``None`` (not yet realized). The overall
    net-worth comparison uses the ledger's bucket snapshot — the same
    point-in-time measure the investment starting value uses — which is
    reported for every snapshot month (the buckets do not vary by month).
    """
    start, end = _snapshot_month_bounds(month)
    if section in ("incomes", "payments"):
        rows = tracker_service.list_transactions(db, start, end)
        if not rows:
            return None
        income, payments = _decimal_totals(rows, _transfer_category_names(db))
        return income if section == "incomes" else payments
    # overall: net worth = buckets (principal + unrealized + safe to pocket).
    buckets = ledger_service.get_buckets(db, {})
    return money(
        parse_decimal(buckets["principal"])
        + parse_decimal(buckets["unrealized"])
        + parse_decimal(buckets["safe_to_pocket"])
    )


def calibration_report(
    db: Session, cfg: Mapping[str, Any], section: str = "overall"
) -> Dict[str, Any]:
    """
    Compare saved-forecast snapshots against realized actuals, month by
    month, plus an aggregate verdict (e.g. "6-month income forecast
    averaged 8% high").

    Only months that have realized actuals count toward the summary; a
    snapshot whose month has no transactions yet reports ``actual: null``.
    """
    if section not in CALIBRATION_SECTIONS:
        raise ValueError(f"Unknown calibration section: {section}")
    metric = CALIBRATION_METRIC_FIELDS[section]
    rows = calibration_snapshots(db, section)
    entries: List[CalibrationEntry] = []
    errors: List[Decimal] = []
    for row in rows:
        projected = money(parse_decimal(row.projected_value))
        actual = _realized_actual(db, section, row.month)
        if actual is None:
            entries.append(
                CalibrationEntry(
                    month=row.month, projected=projected,
                    actual=None, delta=None, error_percent=None,
                )
            )
            continue
        delta = money(actual - projected)
        if projected == ZERO:
            error_percent: Optional[Decimal] = None
        else:
            error_percent = (
                ((actual - projected) / abs(projected)) * HUNDRED
            ).quantize(CENT, rounding=ROUND_HALF_UP)
        entries.append(
            CalibrationEntry(
                month=row.month, projected=projected, actual=actual,
                delta=delta, error_percent=error_percent,
            )
        )
        if error_percent is not None:
            errors.append(error_percent)

    summary: Optional[CalibrationSummary] = None
    if errors:
        mean_error = (sum(errors, ZERO) / Decimal(len(errors))).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        mean_abs = (
            sum((abs(value) for value in errors), ZERO) / Decimal(len(errors))
        ).quantize(CENT, rounding=ROUND_HALF_UP)
        if mean_error > ZERO:
            direction = "high"
        elif mean_error < ZERO:
            direction = "low"
        else:
            direction = "on target"
        metric_label = {
            "income": "income",
            "payments": "payments",
            "net_worth": "net worth",
        }[metric]
        # The errors are already percents — format them directly (a second
        # _rate_percent multiply would scale by 100 twice).
        summary = CalibrationSummary(
            section=section,
            metric=metric,
            months_compared=len(errors),
            mean_error_percent=mean_error,
            mean_abs_error_percent=mean_abs,
            verdict=(
                f"{len(errors)}-month {metric_label} forecast averaged "
                f"{mean_error.quantize(CENT, rounding=ROUND_HALF_UP)}% {direction}"
            ),
        )
    return {
        "section": section,
        "metric": metric,
        "entries": entries,
        "summary": summary,
    }


def calibration_snapshots(db: Session, section: str) -> List[ForecastSnapshot]:
    """Stored snapshots for one section, oldest month first."""
    if section not in CALIBRATION_SECTIONS:
        raise ValueError(f"Unknown calibration section: {section}")
    return list(
        db.scalars(
            select(ForecastSnapshot)
            .where(ForecastSnapshot.section == section)
            .order_by(ForecastSnapshot.month)
        ).all()
    )
