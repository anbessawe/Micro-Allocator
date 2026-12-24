"""Section endpoints for Overall, Investments, Incomes and Payments."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from api.auth import require_user
from api.config import get_settings
from api.database import get_db, parse_decimal
from api.routers._errors import bad_request
from api.schemas import (
    AlertAckRequest,
    AlertAckResponse,
    AlertsResponse,
    BudgetStatusResponse,
    CalibrationEntry,
    CalibrationResponse,
    CalibrationSnapshotResponse,
    CalibrationSummary,
    CaptureSnapshotsResponse,
    CategoryBaselineResponse,
    CategoryMonthlyResponse,
    CashFlowCalendarEntry,
    CashFlowCalendarResponse,
    ConfidenceBandsRequest,
    ConfidenceBandsResponse,
    DashboardResponse,
    DeflateRequest,
    DeflateResponse,
    ForecastScenariosResponse,
    GoalSolveRequest,
    GoalSolveResponse,
    IncomeForecastPreviewRequest,
    IncomeForecastResponse,
    IncomeReportResponse,
    InvestmentForecastPreviewRequest,
    InvestmentsForecastResponse,
    InvestmentsSettings,
    InvestmentsTaxResponse,
    OverallForecastResponse,
    OverallReportResponse,
    OverallScenarioRequest,
    OverallScenarioResponse,
    OverallSettings,
    PaymentForecastPreviewRequest,
    PaymentForecastResponse,
    PaymentReportResponse,
    PaymentsSettings,
    ProvenanceResponse,
    ScenarioOverlayRequest,
    ScenarioOverlayResponse,
    SensitivityRequest,
    SensitivityResponse,
    IncomesSettings,
    InvestAdviceResponse,
    InvestTransferRequest,
    InvestTransferResponse,
    SourceMonthlyResponse,
    TaxSafeHarborResponse,
    TaxWashCalendarResponse,
    WatchlistSuggestionApplyResponse,
    WatchlistSuggestionResponse,
)
from api.services import alerts as alerts_service
from api.services import invest_advisor as invest_advisor_service
from api.services import ledger as ledger_service
from api.services import sections as sections_service
from api.services import tax as tax_service
from ops.config import load_config

router = APIRouter(prefix="/api", tags=["sections"])


def _runtime_config(db: Session) -> dict:
    settings = get_settings()
    try:
        cfg = load_config(settings.config_path)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Invalid configuration: {exc}",
        ) from exc
    cfg["_paper_mode"] = "true" if settings.alpaca_paper else "false"
    cfg["alpaca_api_key"] = settings.alpaca_api_key
    cfg["alpaca_secret_key"] = settings.alpaca_secret_key
    return sections_service.effective_investment_config(db, cfg)


def _days(days: int) -> int:
    if days < 1 or days > 3650:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Days must be between 1 and 3650",
        )
    return days


def _period_range(
    start: Optional[date], end: Optional[date], days: int
) -> Tuple[datetime, datetime]:
    """Resolve a report window: explicit ``start``/``end`` dates win, else ``days``.

    The PeriodPicker UI sends an explicit range (month preset, year+month,
    or a custom from/to); ``days`` remains the legacy day-count fallback for
    callers that only know the trailing-window API. ``start``/``end`` arrive
    as ISO dates from the query string; an inverted or oversized range is a
    400 with the picker's wording.
    """
    if start is not None and end is not None:
        if start > end:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The range start must be on or before its end.",
            )
        if (end - start).days > 3650:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The range must span at most 3650 days.",
            )
        return (
            datetime(start.year, start.month, start.day),
            datetime(end.year, end.month, end.day, 23, 59, 59, 999999),
        )
    return sections_service._period(_days(days))


def _months(months: Optional[int]) -> Optional[int]:
    if months is not None and (months < 1 or months > 120):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Months must be between 1 and 120",
        )
    return months


# ---------------------------------------------------------------------------
# Overall
# ---------------------------------------------------------------------------


@router.get("/overall/report", response_model=OverallReportResponse)
def overall_report(
    days: int = Query(default=90, ge=1, le=3650),
    start: Optional[date] = Query(default=None),
    end: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> OverallReportResponse:
    try:
        window_start, window_end = _period_range(start, end, days)
        data = sections_service.overall_report(
            db, _runtime_config(db), days, start=window_start, end=window_end
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return OverallReportResponse.model_validate(data)


@router.get("/overall/category-monthly", response_model=CategoryMonthlyResponse)
def overall_category_monthly(
    days: int = Query(default=90, ge=1, le=3650),
    start: Optional[date] = Query(default=None),
    end: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> CategoryMonthlyResponse:
    """§12.7zl: the per-category monthly spend series — the stacked
    composition chart's data (top 6 categories, the rest fold into "Other").

    Same window semantics as the reports: an explicit ``start``/``end``
    range wins over the trailing ``days`` count.
    """
    try:
        window_start, window_end = _period_range(start, end, days)
        data = sections_service.category_monthly(
            db, days, start=window_start, end=window_end
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return CategoryMonthlyResponse.model_validate(data)


@router.get(
    "/overall/cash-flow-calendar", response_model=CashFlowCalendarResponse
)
def overall_cash_flow_calendar(
    months: Optional[int] = Query(default=None, ge=1, le=120),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> CashFlowCalendarResponse:
    """Day-level scheduled income/payments with a running cash balance."""
    try:
        data = sections_service.overall_cash_flow_calendar(
            db, months if months is not None else 6
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return CashFlowCalendarResponse.model_validate(data)


@router.get("/overall/forecast", response_model=OverallForecastResponse)
def overall_forecast(
    months: Optional[int] = Query(default=None, ge=1, le=120),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> OverallForecastResponse:
    try:
        data = sections_service.overall_forecast(
            db, _runtime_config(db), _months(months)
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return OverallForecastResponse.model_validate(data)


@router.post("/overall/scenario", response_model=OverallScenarioResponse)
def overall_scenario(
    payload: OverallScenarioRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> OverallScenarioResponse:
    """
    Playground projection: the saved combined forecast versus a what-if
    scenario built from per-category income/payment levers.
    """
    try:
        data = sections_service.overall_scenario(
            db,
            _runtime_config(db),
            _months(payload.months),
            payload.income_amounts,
            payload.payment_amounts,
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return OverallScenarioResponse.model_validate(data)


@router.get("/overall/forecast/export.csv")
def overall_forecast_export_csv(
    months: Optional[int] = Query(default=None, ge=1, le=120),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> Response:
    """Saved combined forecast as a CSV download with a provenance stamp."""
    try:
        content = sections_service.forecast_export_csv(
            db, _runtime_config(db), _months(months)
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return Response(
        content=content,
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="micro-allocator-forecast.csv"'
        },
    )


@router.post("/scenario-overlays", response_model=ScenarioOverlayResponse)
def scenario_overlays(
    payload: ScenarioOverlayRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> ScenarioOverlayResponse:
    """
    Replay selected saved scenarios as overlay curves with a delta-at-
    horizon readout versus the saved plan.
    """
    try:
        data = sections_service.scenario_overlays(
            db, _runtime_config(db), payload
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return ScenarioOverlayResponse.model_validate(data)


@router.get("/overall/forecast/provenance", response_model=ProvenanceResponse)
def overall_forecast_provenance(
    months: Optional[int] = Query(default=None, ge=1, le=120),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> ProvenanceResponse:
    """One-line assumption provenance stamp for the saved forecast."""
    return ProvenanceResponse(
        provenance=sections_service.forecast_provenance(
            db, _runtime_config(db), _months(months)
        )
    )


@router.post("/overall/sensitivity", response_model=SensitivityResponse)
def overall_sensitivity(
    payload: SensitivityRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> SensitivityResponse:
    """
    One-lever-at-a-time sensitivity ranking: which saved assumption moves
    the horizon net worth the most.
    """
    try:
        data = sections_service.overall_sensitivity(
            db, _runtime_config(db), payload
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return SensitivityResponse.model_validate(data)


@router.post("/overall/confidence-bands", response_model=ConfidenceBandsResponse)
def overall_confidence_bands(
    payload: ConfidenceBandsRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> ConfidenceBandsResponse:
    """
    Deterministic low/base/high envelope for the combined forecast: the
    pessimistic curve nudges return/growth/inflation down and the
    optimistic curve nudges them up, all through the full net-worth chain.
    """
    try:
        data = sections_service.confidence_bands(
            db, _runtime_config(db), payload
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return ConfidenceBandsResponse.model_validate(data)


@router.post("/deflate", response_model=DeflateResponse)
def deflate(
    payload: DeflateRequest,
    _user: str = Depends(require_user),
) -> DeflateResponse:
    """
    Deflate a money curve to today's purchasing power at a monthly rate.
    """
    try:
        values = sections_service.deflate_values(payload)
    except ValueError as exc:
        raise bad_request(exc) from exc
    return DeflateResponse(values=values)


# ---------------------------------------------------------------------------
# Calibration (forecast-vs-actual)
# ---------------------------------------------------------------------------


@router.get("/calibration", response_model=CalibrationResponse)
def calibration(
    section: Literal["incomes", "payments", "overall"] = Query(default="overall"),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> CalibrationResponse:
    """
    Compare saved-forecast snapshots against realized actuals, month by
    month, with an aggregate verdict (e.g. "6-month income forecast
    averaged 8% high").
    """
    try:
        data = sections_service.calibration_report(db, _runtime_config(db), section)
    except ValueError as exc:
        raise bad_request(exc) from exc
    return CalibrationResponse.model_validate(data)


@router.get("/alerts", response_model=AlertsResponse)
def alerts_feed(
    horizon_days: int = Query(default=14, ge=1, le=90),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> AlertsResponse:
    """
    §11.7: deterministic web-only alerts feed — bills due within the
    horizon, projected balance dips (§11.2 calendar), calibration drift
    over the threshold, and low-OCR-confidence committed documents. Every
    source is fail-safe: a raising source contributes no alerts.
    """
    data = alerts_service.alerts(db, cfg=_runtime_config(db), horizon_days=horizon_days)
    return AlertsResponse.model_validate(data)


@router.post("/alerts/acknowledge", response_model=AlertAckResponse)
def acknowledge_alerts(
    payload: AlertAckRequest,
    horizon_days: int = Query(default=14, ge=1, le=90),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> AlertAckResponse:
    """§12.7zc: clear acknowledged alerts until they happen again.

    Each key is stored with the due-date the current feed computes for it
    ("" for the no-due-date alerts), so an acknowledged bill alert stays
    cleared and re-fires when its next occurrence arrives. The horizon
    mirrors the feed's own ``horizon_days`` so the stored due-date matches
    what the feed will compute later.
    """
    acknowledged = alerts_service.acknowledge_alerts(
        db, payload.keys, horizon_days=horizon_days
    )
    return AlertAckResponse(acknowledged=acknowledged)


@router.get(
    "/calibration/snapshots", response_model=List[CalibrationSnapshotResponse]
)
def calibration_snapshot_list(
    section: Literal["incomes", "payments", "overall"] = Query(default="overall"),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> List[CalibrationSnapshotResponse]:
    """Stored forecast snapshots for one section, oldest month first."""
    try:
        rows = sections_service.calibration_snapshots(db, section)
    except ValueError as exc:
        raise bad_request(exc) from exc
    return [CalibrationSnapshotResponse.model_validate(row) for row in rows]


@router.post(
    "/calibration/capture", response_model=CaptureSnapshotsResponse
)
def calibration_capture(
    sections: Optional[List[Literal["incomes", "payments", "overall"]]] = Query(
        default=None
    ),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> CaptureSnapshotsResponse:
    """
    Idempotently capture (refresh) forecast snapshots for the saved plan.

    Defaults to every calibration section; pass ``sections`` to capture a
    subset. Existing (section, month) rows are refreshed in place.
    """
    try:
        data = sections_service.capture_forecast_snapshots(
            db, _runtime_config(db), sections=sections
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return CaptureSnapshotsResponse.model_validate(data)


@router.get("/overall/settings", response_model=OverallSettings)
def overall_settings(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> OverallSettings:
    return sections_service.get_section_settings(db, "overall")


@router.put("/overall/settings", response_model=OverallSettings)
def update_overall_settings(
    payload: OverallSettings,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> OverallSettings:
    return sections_service.save_section_settings(db, "overall", payload)


# ---------------------------------------------------------------------------
# Investments
# ---------------------------------------------------------------------------


@router.get("/investments/report", response_model=DashboardResponse)
def investments_report(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> DashboardResponse:
    try:
        data = ledger_service.get_dashboard_data(db, _runtime_config(db))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unable to load investments report: {exc}",
        ) from exc
    return DashboardResponse.model_validate(data)


@router.get("/investments/forecast", response_model=InvestmentsForecastResponse)
def investments_forecast(
    months: Optional[int] = Query(default=None, ge=1, le=120),
    expected_annual_return: Optional[str] = Query(default=None),
    monthly_deposit: Optional[str] = Query(default=None),
    tax_rate: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> InvestmentsForecastResponse:
    overrides = {
        "expected_annual_return": expected_annual_return,
        "monthly_deposit": monthly_deposit,
        "tax_rate": tax_rate,
    }
    try:
        data = sections_service.investment_forecast(
            db, _runtime_config(db), _months(months), overrides
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return InvestmentsForecastResponse.model_validate(data)


@router.post(
    "/investments/forecast/preview",
    response_model=InvestmentsForecastResponse,
)
def investments_forecast_preview(
    payload: InvestmentForecastPreviewRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> InvestmentsForecastResponse:
    overrides = {
        "expected_annual_return": payload.expected_annual_return,
        "monthly_deposit": payload.monthly_deposit,
        "tax_rate": payload.tax_rate,
        "contribution_months": payload.contribution_months,
        "dividend_yield": (
            str(payload.dividend_yield)
            if payload.dividend_yield is not None
            else None
        ),
        "dividend_tax_rate": (
            str(payload.dividend_tax_rate)
            if payload.dividend_tax_rate is not None
            else None
        ),
        "return_convention": payload.return_convention,
    }
    try:
        data = sections_service.investment_forecast(
            db, _runtime_config(db), payload.months, overrides
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return InvestmentsForecastResponse.model_validate(data)


@router.post("/investments/goal", response_model=GoalSolveResponse)
def investments_goal(
    payload: GoalSolveRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> GoalSolveResponse:
    """
    Inverse forecast: solve the deposit, return or month count that reaches
    a target portfolio value under the saved investment assumptions.
    """
    try:
        data = sections_service.investment_goal_solve(
            db, _runtime_config(db), payload
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return GoalSolveResponse.model_validate(data)


@router.get(
    "/investments/forecast/scenarios", response_model=ForecastScenariosResponse
)
def investments_forecast_scenarios(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> ForecastScenariosResponse:
    """
    Current saved projection versus alternative return scenarios.

    All curves share the ledger starting value, monthly deposit, tax
    rate and contribution duration; only the expected annual return varies
    (±2 points plus a zero-growth floor). The horizon follows the saved
    ``forecast_months``.
    """
    try:
        data = sections_service.investment_forecast_scenarios(
            db, _runtime_config(db)
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return ForecastScenariosResponse.model_validate(data)


@router.get("/investments/settings", response_model=InvestmentsSettings)
def investments_settings(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> InvestmentsSettings:
    return sections_service.get_section_settings(db, "investments")


@router.get(
    "/investments/watchlist-suggestion", response_model=WatchlistSuggestionResponse
)
def watchlist_suggestion(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> WatchlistSuggestionResponse:
    """The engine scanner's latest ranked watchlist proposal and gate state."""
    return WatchlistSuggestionResponse.model_validate(
        sections_service.get_watchlist_suggestion(db)
    )


@router.post(
    "/investments/watchlist-suggestion/apply",
    response_model=WatchlistSuggestionApplyResponse,
)
def apply_watchlist_suggestion(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> WatchlistSuggestionApplyResponse:
    """Accept the proposal into the saved watchlist (idempotent)."""
    try:
        result = sections_service.apply_watchlist_suggestion(db)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    return WatchlistSuggestionApplyResponse.model_validate(result)


@router.post(
    "/investments/watchlist-suggestion/dismiss",
    response_model=WatchlistSuggestionResponse,
)
def dismiss_watchlist_suggestion(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> WatchlistSuggestionResponse:
    """Stop auto-applying the current proposal until the next scan."""
    return WatchlistSuggestionResponse.model_validate(
        sections_service.dismiss_watchlist_suggestion(db)
    )


@router.put("/investments/settings", response_model=InvestmentsSettings)
def update_investments_settings(
    payload: InvestmentsSettings,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> InvestmentsSettings:
    return sections_service.save_section_settings(db, "investments", payload)


@router.get("/investments/invest-advice", response_model=InvestAdviceResponse)
def invest_advice(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> InvestAdviceResponse:
    """The investable-cash advisor: projected month-end cash minus the
    emergency-reserve floor, plus the omlx-gated AI verdict (Slice B)."""
    return invest_advisor_service.invest_advice(db)


@router.post(
    "/investments/invest",
    response_model=InvestTransferResponse,
    status_code=status.HTTP_201_CREATED,
)
def invest_transfer(
    payload: InvestTransferRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> InvestTransferResponse:
    """One-click invest: the bank→brokerage transfer pair plus the ledger
    deposit, recorded together (Slice B)."""
    cfg = _runtime_config(db)
    cfg["trading_mode"] = ledger_service.get_trading_mode(db)
    try:
        return invest_advisor_service.invest(db, payload, cfg)
    except invest_advisor_service.accounts_service.AccountNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise bad_request(exc) from exc


# ---------------------------------------------------------------------------
# Incomes
# ---------------------------------------------------------------------------


def _investments_tax_rate(db: Session) -> Decimal:
    """Use the persisted Investments tax rate so the Tax tab matches forecasts."""
    settings = sections_service.get_section_settings(db, "investments")
    return parse_decimal(settings.tax_rate, field="tax_rate")


@router.get("/investments/tax", response_model=InvestmentsTaxResponse)
def investments_tax(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> InvestmentsTaxResponse:
    """Realized gains, dividends, estimated tax, escrow and wash locks."""
    return InvestmentsTaxResponse.model_validate(
        tax_service.investments_tax(db, tax_rate=_investments_tax_rate(db))
    )


@router.get("/investments/tax/export.csv")
def investments_tax_export_csv(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> Response:
    """Per-year tax summary as a CSV download for filing records."""
    return Response(
        content=tax_service.tax_summary_csv(db, tax_rate=_investments_tax_rate(db)),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="micro-allocator-tax-summary.csv"'
        },
    )


@router.get("/tax/safe-harbor", response_model=TaxSafeHarborResponse)
def tax_safe_harbor(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> TaxSafeHarborResponse:
    """§11.6a: withholding + passed-quarter estimates vs the 90% target."""
    return TaxSafeHarborResponse.model_validate(
        tax_service.safe_harbor(db, tax_rate=_investments_tax_rate(db))
    )


@router.get("/tax/wash-calendar", response_model=TaxWashCalendarResponse)
def tax_wash_calendar(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> TaxWashCalendarResponse:
    """§11.6b: wash-sale locks grouped by unlock week, ascending."""
    return TaxWashCalendarResponse.model_validate(
        tax_service.wash_sale_calendar(db)
    )


@router.get("/tax/package.csv")
def tax_package_csv(
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> Response:
    """§11.6c: tax documents + ledger totals as one filing-season CSV."""
    return Response(
        content=tax_service.tax_package_csv(db, tax_rate=_investments_tax_rate(db)),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="micro-allocator-tax-package.csv"'
        },
    )


@router.get("/incomes/report", response_model=IncomeReportResponse)
def incomes_report(
    days: int = Query(default=90, ge=1, le=3650),
    start: Optional[date] = Query(default=None),
    end: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> IncomeReportResponse:
    try:
        window_start, window_end = _period_range(start, end, days)
        data = sections_service.income_report(
            db, days, start=window_start, end=window_end
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return IncomeReportResponse.model_validate(data)


@router.get("/incomes/sources/monthly", response_model=SourceMonthlyResponse)
def incomes_source_monthly(
    days: int = Query(default=90, ge=1, le=3650),
    start: Optional[date] = Query(default=None),
    end: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> SourceMonthlyResponse:
    """§12.7zl: the per-source monthly income series — the "did a payment
    stop or dip" graph's data.

    One curve per income source (plus the ``Unassigned`` bucket) over the
    window's calendar months; every month appears on every row so the chart
    shares one x-axis. Same window semantics as ``/incomes/report``.
    """
    try:
        window_start, window_end = _period_range(start, end, days)
        data = sections_service.income_source_monthly(
            db, days, start=window_start, end=window_end
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return SourceMonthlyResponse.model_validate(data)


@router.get("/incomes/category-baselines", response_model=CategoryBaselineResponse)
def incomes_category_baselines(
    method: Literal["mean", "median"] = Query(default="mean"),
    exclude_outliers: bool = Query(default=False),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> CategoryBaselineResponse:
    """Rolling 3-month per-category income baselines that seed the levers."""
    return CategoryBaselineResponse(
        categories=sections_service._category_baselines(
            db, "income", method=method, exclude_outliers=exclude_outliers
        ),
        baseline_months=sections_service.CATEGORY_BASELINE_MONTHS,
        method=method,
        exclude_outliers=exclude_outliers,
    )


@router.get("/incomes/forecast", response_model=IncomeForecastResponse)
def incomes_forecast(
    months: Optional[int] = Query(default=None, ge=1, le=120),
    history_months: Optional[int] = Query(default=None, ge=1, le=60),
    monthly_growth_percent: Optional[str] = Query(default=None),
    recurring_monthly_income: Optional[str] = Query(default=None),
    baseline_method: Literal["mean", "median"] = Query(default="mean"),
    baseline_exclude_outliers: bool = Query(default=False),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> IncomeForecastResponse:
    overrides = {
        "history_months": history_months,
        "monthly_growth_percent": monthly_growth_percent,
        "recurring_monthly_income": recurring_monthly_income,
    }
    try:
        data = sections_service.income_forecast(
            db,
            _months(months),
            overrides,
            baseline_method=baseline_method,
            baseline_exclude_outliers=baseline_exclude_outliers,
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return IncomeForecastResponse.model_validate(data)


@router.post(
    "/incomes/forecast/preview",
    response_model=IncomeForecastResponse,
)
def incomes_forecast_preview(
    payload: IncomeForecastPreviewRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> IncomeForecastResponse:
    overrides = {
        "history_months": payload.history_months,
        "monthly_growth_percent": payload.monthly_growth_percent,
        "recurring_monthly_income": payload.recurring_monthly_income,
    }
    scenario = (
        list(payload.recurring_entries)
        if payload.recurring_entries is not None
        else None
    )
    try:
        data = sections_service.income_forecast(
            db,
            payload.months,
            overrides,
            scenario,
            monthly_amounts=payload.monthly_amounts,
            baseline_method=payload.baseline_method,
            baseline_exclude_outliers=payload.baseline_exclude_outliers,
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return IncomeForecastResponse.model_validate(data)


@router.get("/incomes/settings", response_model=IncomesSettings)
def incomes_settings(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> IncomesSettings:
    return sections_service.get_section_settings(db, "incomes")


@router.put("/incomes/settings", response_model=IncomesSettings)
def update_incomes_settings(
    payload: IncomesSettings,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> IncomesSettings:
    return sections_service.save_section_settings(db, "incomes", payload)


# ---------------------------------------------------------------------------
# Payments
# ---------------------------------------------------------------------------


@router.get("/payments/report", response_model=PaymentReportResponse)
def payments_report(
    days: int = Query(default=90, ge=1, le=3650),
    start: Optional[date] = Query(default=None),
    end: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> PaymentReportResponse:
    try:
        window_start, window_end = _period_range(start, end, days)
        data = sections_service.payment_report(
            db, days, start=window_start, end=window_end
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return PaymentReportResponse.model_validate(data)


@router.get("/payments/category-baselines", response_model=CategoryBaselineResponse)
def payments_category_baselines(
    method: Literal["mean", "median"] = Query(default="mean"),
    exclude_outliers: bool = Query(default=False),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> CategoryBaselineResponse:
    """Rolling 3-month per-category payment baselines that seed the levers."""
    return CategoryBaselineResponse(
        categories=sections_service._category_baselines(
            db, "payment", method=method, exclude_outliers=exclude_outliers
        ),
        baseline_months=sections_service.CATEGORY_BASELINE_MONTHS,
        method=method,
        exclude_outliers=exclude_outliers,
    )


@router.get("/overall/category-baselines", response_model=CategoryBaselineResponse)
def overall_category_baselines(
    method: Literal["mean", "median"] = Query(default="mean"),
    exclude_outliers: bool = Query(default=False),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> CategoryBaselineResponse:
    """
    Merged income + payment baselines for the combined playground.

    Income categories keep their names; payment categories are prefixed with
    ``Payment:`` so the two lever sets never collide. The client strips the
    prefix when submitting the scenario.
    """
    income = sections_service._category_baselines(
        db, "income", method=method, exclude_outliers=exclude_outliers
    )
    payments = sections_service._category_baselines(
        db, "payment", method=method, exclude_outliers=exclude_outliers
    )
    merged = dict(income)
    merged.update(
        {f"Payment:{category}": amount for category, amount in payments.items()}
    )
    return CategoryBaselineResponse(
        categories=merged,
        baseline_months=sections_service.CATEGORY_BASELINE_MONTHS,
        method=method,
        exclude_outliers=exclude_outliers,
    )


@router.get("/payments/forecast", response_model=PaymentForecastResponse)
def payments_forecast(
    months: Optional[int] = Query(default=None, ge=1, le=120),
    history_months: Optional[int] = Query(default=None, ge=1, le=60),
    monthly_inflation_percent: Optional[str] = Query(default=None),
    recurring_monthly_payments: Optional[str] = Query(default=None),
    baseline_method: Literal["mean", "median"] = Query(default="mean"),
    baseline_exclude_outliers: bool = Query(default=False),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> PaymentForecastResponse:
    overrides = {
        "history_months": history_months,
        "monthly_inflation_percent": monthly_inflation_percent,
        "recurring_monthly_payments": recurring_monthly_payments,
    }
    try:
        data = sections_service.payment_forecast(
            db,
            _months(months),
            overrides,
            baseline_method=baseline_method,
            baseline_exclude_outliers=baseline_exclude_outliers,
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return PaymentForecastResponse.model_validate(data)


@router.post(
    "/payments/forecast/preview",
    response_model=PaymentForecastResponse,
)
def payments_forecast_preview(
    payload: PaymentForecastPreviewRequest,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> PaymentForecastResponse:
    overrides = {
        "history_months": payload.history_months,
        "monthly_inflation_percent": payload.monthly_inflation_percent,
        "recurring_monthly_payments": payload.recurring_monthly_payments,
    }
    scenario = (
        list(payload.recurring_entries)
        if payload.recurring_entries is not None
        else None
    )
    try:
        data = sections_service.payment_forecast(
            db,
            payload.months,
            overrides,
            scenario,
            monthly_amounts=payload.monthly_amounts,
            baseline_method=payload.baseline_method,
            baseline_exclude_outliers=payload.baseline_exclude_outliers,
        )
    except ValueError as exc:
        raise bad_request(exc) from exc
    return PaymentForecastResponse.model_validate(data)


@router.get("/payments/budget-status", response_model=BudgetStatusResponse)
def payments_budget_status(
    months: int = Query(default=3, ge=1, le=12),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> BudgetStatusResponse:
    """§11.8: budget targets vs. trailing-month actual spend (mean basis)."""
    try:
        data = sections_service.budget_status(db, months)
    except ValueError as exc:
        raise bad_request(exc) from exc
    return BudgetStatusResponse.model_validate(data)


@router.get("/payments/settings", response_model=PaymentsSettings)
def payments_settings(
    db: Session = Depends(get_db), _user: str = Depends(require_user)
) -> PaymentsSettings:
    return sections_service.get_section_settings(db, "payments")


@router.put("/payments/settings", response_model=PaymentsSettings)
def update_payments_settings(
    payload: PaymentsSettings,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> PaymentsSettings:
    return sections_service.save_section_settings(db, "payments", payload)
