import { useEffect, useMemo, useState } from "react";
import { BarChart3, History, RefreshCw, TrendingUp, Waves } from "lucide-react";
import { Link } from "react-router-dom";
import { toast } from "sonner";

import {
  ForecastPlaygroundCard,
  type OverlayCurve,
} from "@/components/charts/ForecastPlaygroundCard";
import { CashFlowCalendarCard } from "@/components/charts/CashFlowCalendarCard";
import { StatCard } from "@/components/common/StatCard";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { Field } from "@/components/forms/Field";
import { MultiLineChart } from "@/components/charts/MultiLineChart";
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api";
import {
  addMoneyStrings,
  CALIBRATION_SECTIONS,
  CALIBRATION_SECTION_LABELS,
  formatMoney,
  formatPercent,
  formatSignedMoney,
  isCalibrationSection,
  isDecimalInRange,
  isIntegerInRange,
  isNegativeMoneyString,
  safeErrorMessage,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import {
  overlayCurves,
  toScenarioControls,
  useNamedScenarios,
  useScenarioOverlays,
  type ScenarioControls,
} from "@/lib/scenarios";
import { cn } from "@/lib/utils";
import type {
  Calibration,
  CalibrationSection,
  ConfidenceBands,
  ForecastScenarioSeries,
  OverallForecast,
  OverallForecastPoint,
  OverallScenario,
  PaymentsSettings,
  Sensitivity,
  SensitivityRequest,
} from "@/types";

const forecastColumns: DataTableColumn<OverallForecastPoint>[] = [
  { id: "month", header: "Month", accessor: (row) => row.month, width: "sm" },
  {
    id: "projected_income",
    header: "Projected income",
    accessor: (row) => row.projected_income,
    cell: (row) => formatMoney(row.projected_income),
    width: "sm",
  },
  {
    id: "projected_payments",
    header: "Projected payments",
    accessor: (row) => row.projected_payments,
    cell: (row) => formatMoney(row.projected_payments),
    width: "sm",
  },
  {
    id: "projected_net_cash_flow",
    header: "Monthly net cash flow",
    accessor: (row) => row.projected_net_cash_flow,
    cell: (row) => formatMoney(row.projected_net_cash_flow),
    width: "sm",
  },
  {
    id: "cumulative_net_cash_flow",
    header: "Cumulative net cash flow",
    accessor: (row) => row.cumulative_net_cash_flow,
    cell: (row) => formatMoney(row.cumulative_net_cash_flow),
    width: "sm",
  },
  {
    id: "projected_cash_balance",
    header: "Projected cash balance",
    accessor: (row) => row.projected_cash_balance,
    cell: (row) => formatMoney(row.projected_cash_balance),
    width: "sm",
  },
  {
    id: "projected_investment_value",
    header: "Investment value",
    accessor: (row) => row.projected_investment_value,
    cell: (row) => formatMoney(row.projected_investment_value),
    width: "sm",
  },
  {
    id: "projected_tax_escrow",
    header: "Tax escrow",
    accessor: (row) => row.projected_tax_escrow,
    cell: (row) => formatMoney(row.projected_tax_escrow),
    width: "sm",
  },
  {
    id: "projected_net_worth",
    header: "Projected net position",
    accessor: (row) => row.projected_net_worth,
    cell: (row) => formatMoney(row.projected_net_worth),
    width: "sm",
  },
];

export function OverallForecastTab() {
  const [monthsDraft, setMonthsDraft] = useState("");
  const [appliedMonths, setAppliedMonths] = useState<number | null>(null);
  const [inputError, setInputError] = useState<string | null>(null);
  const [exportBusy, setExportBusy] = useState(false);
  const forecast = useAsyncData(
    () =>
      api.get<OverallForecast>(
        appliedMonths
          ? `/api/overall/forecast?months=${appliedMonths}`
          : "/api/overall/forecast",
      ),
    [appliedMonths],
  );

  // The today's-dollars toggle deflates at the saved monthly payment
  // inflation rate, so fetch the payments settings once.
  const payments = useAsyncData(
    () => api.get<PaymentsSettings>("/api/payments/settings"),
    [],
  );

  // One-line assumption provenance stamp for the saved plan.
  const provenance = useAsyncData(
    () =>
      api.get<{ provenance: string }>(
        appliedMonths
          ? `/api/overall/forecast/provenance?months=${appliedMonths}`
          : "/api/overall/forecast/provenance",
      ),
    [appliedMonths],
  );

  async function exportForecastCsv() {
    setExportBusy(true);
    try {
      await api.download(
        "/api/overall/forecast/export.csv",
        "micro-allocator-forecast.csv",
      );
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setExportBusy(false);
    }
  }

  const named = useNamedScenarios({
    section: "overall",
    applyScenario: (payload) => {
      const months = payload.months;
      if (typeof months !== "string") {
        toast.error("Scenario payload is malformed.");
        return false;
      }
      if (!isIntegerInRange(months, 1, 120)) {
        toast.error("Horizon must be a whole number of months between 1 and 120.");
        return false;
      }
      setMonthsDraft(months);
      return true;
    },
  });

  // Saved-scenario overlays: replay toggled scenarios and plot them as
  // extra chart curves with a delta-at-horizon readout. The horizon follows
  // the applied months draft when valid, otherwise the saved plan.
  const overlayHorizon = useMemo(() => {
    const parsed = Number.parseInt(monthsDraft, 10);
    if (Number.isFinite(parsed) && parsed >= 1 && parsed <= 120) return parsed;
    return forecast.data?.assumptions.forecast_months ?? 12;
  }, [monthsDraft, forecast.data]);

  const savedOverlays = useScenarioOverlays({
    section: "overall",
    months: overlayHorizon,
  });
  const savedOverlayCurves = useMemo(
    () => overlayCurves(savedOverlays.overlays),
    [savedOverlays],
  );

  const scenarioControls = toScenarioControls(
    named,
    () => ({
      months: monthsDraft,
    }),
    savedOverlays,
  );

  useEffect(() => {
    if (forecast.data) {
      setMonthsDraft(String(forecast.data.assumptions.forecast_months));
    }
  }, [forecast.data]);

  function applyMonths() {
    if (!isIntegerInRange(monthsDraft, 1, 120)) {
      setInputError("Horizon must be a whole number of months between 1 and 120.");
      return;
    }
    setInputError(null);
    const parsed = Number.parseInt(monthsDraft, 10);
    if (parsed === appliedMonths || (appliedMonths === null && parsed === forecast.data?.assumptions.forecast_months)) {
      forecast.reload();
    } else {
      setAppliedMonths(parsed);
    }
  }

  const data = forecast.data;

  return (
    <div className="space-y-6">
      <Alert>
        <TrendingUp className="size-4" />
        <AlertTitle>Projection — deterministic estimate</AlertTitle>
        <AlertDescription>
          This combined projection chains the Incomes, Payments and Investments
          projections using each section&apos;s saved settings. It is not a
          guarantee. Open a section&apos;s forecast tab to test temporary what-if
          overrides.
        </AlertDescription>
      </Alert>

      <Card>
        <CardHeader className="flex-row flex-wrap items-end justify-between gap-3">
          <div>
            <CardTitle>Projection horizon</CardTitle>
            <CardDescription>
              Override how many future months to project without saving.
            </CardDescription>
          </div>
          <div className="flex items-end gap-2">
            <Field label="Months" htmlFor="overall-months">
              <Input
                id="overall-months"
                inputMode="numeric"
                className="w-28"
                value={monthsDraft}
                onChange={(event) => setMonthsDraft(event.target.value)}
              />
            </Field>
            <Button
              type="button"
              variant="outline"
              onClick={applyMonths}
              disabled={forecast.loading}
            >
              Apply
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={forecast.reload}
              disabled={forecast.loading}
            >
              <RefreshCw
                className={cn("size-3.5", forecast.loading && "animate-spin")}
              />
              Refresh
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {inputError && (
            <Alert variant="destructive">
              <AlertTitle>Check horizon</AlertTitle>
              <AlertDescription>{inputError}</AlertDescription>
            </Alert>
          )}
          {data && (
            <div className="flex flex-wrap gap-2 text-sm">
              <Badge variant="outline">
                Savings target {formatPercent(data.assumptions.savings_target_percent)}
              </Badge>
              <Badge variant="outline">
                Horizon {data.assumptions.forecast_months} months
              </Badge>
              <Button
                size="sm"
                variant="outline"
                onClick={() => void exportForecastCsv()}
                disabled={exportBusy}
              >
                {exportBusy ? "Exporting…" : "Export CSV"}
              </Button>
              <Button size="sm" variant="outline" asChild>
                <Link to="/incomes/forecast">Income assumptions</Link>
              </Button>
              <Button size="sm" variant="outline" asChild>
                <Link to="/payments/forecast">Payment assumptions</Link>
              </Button>
              <Button size="sm" variant="outline" asChild>
                <Link to="/investments/forecast">Investment assumptions</Link>
              </Button>
            </div>
          )}
          {provenance.data?.provenance ? (
            <p className="break-words text-xs text-muted-foreground">
              {provenance.data.provenance}
            </p>
          ) : null}
        </CardContent>
      </Card>

      {forecast.loading && !data && (
        <LoadingState label="Calculating combined projection…" />
      )}
      {forecast.error && !data && (
        <ErrorState message={forecast.error} onRetry={forecast.reload} />
      )}
      {forecast.error && data && (
        <ErrorState message={forecast.error} onRetry={forecast.reload} />
      )}

      {data && (
        <>
          {data.lowest_cash_month !== null &&
            isNegativeMoneyString(data.lowest_cash_balance) && (
              <Alert variant="warning">
                <AlertTitle>Cash runway dips negative</AlertTitle>
                <AlertDescription>
                  Projected cash reaches {formatMoney(data.lowest_cash_balance)}{" "}
                  in {data.lowest_cash_month} before recoveries. Increase
                  starting cash or trim payments to keep the runway positive.
                </AlertDescription>
              </Alert>
            )}
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="Starting investment value"
              value={formatMoney(data.starting_investment_value)}
              hint="Principal + unrealized + safe to pocket"
            />
            <StatCard
              label="Starting net position"
              value={formatMoney(data.starting_net_worth)}
              hint="Baseline before projected months"
            />
            <StatCard
              label="Projected net position at horizon"
              value={formatMoney(
                data.points[data.points.length - 1]?.projected_net_worth,
              )}
              hint={
                data.points.length > 0
                  ? `As of ${data.points[data.points.length - 1].month}`
                  : "No projected months"
              }
              tone="positive"
            />
            <StatCard
              label="Cumulative net cash flow"
              value={formatMoney(
                data.points[data.points.length - 1]?.cumulative_net_cash_flow,
              )}
              hint="Income minus payments across the horizon"
            />
            <StatCard
              label="Starting cash"
              value={formatMoney(data.starting_cash)}
              hint="Overall settings runway baseline"
            />
            <StatCard
              label="Lowest projected cash"
              value={formatMoney(data.lowest_cash_balance)}
              hint={
                data.lowest_cash_month
                  ? `Lowest month: ${data.lowest_cash_month}`
                  : "Never below the starting cash"
              }
              tone={
                isNegativeMoneyString(data.lowest_cash_balance)
                  ? "negative"
                  : "positive"
              }
            />
            {data.assumptions.sweep_surplus && (
              <StatCard
                label="Surplus swept to investments"
                value={formatMoney(data.swept_surplus_total)}
                hint="Monthly surplus compounded at the investment return"
              />
            )}
          </div>

          <OverallPlaygroundCard
            savedForecast={data}
            monthsDraft={monthsDraft}
            onMonthsDraft={setMonthsDraft}
            onApplyMonths={applyMonths}
            applying={forecast.loading}
            scenarios={scenarioControls}
            overlays={savedOverlayCurves}
            deflateRatePercent={
              payments.data?.monthly_inflation_percent ?? "0.00"
            }
            table={
              <DataTable<OverallForecastPoint>
                data={data.points}
                columns={forecastColumns}
                height={360}
                loading={forecast.loading}
                emptyMessage="No projection months."
                getRowId={(row) => row.month}
              />
            }
          />

          <CashFlowCalendarCard />

          <SensitivityCard horizon={data.assumptions.forecast_months} />

          <ConfidenceBandCard horizon={data.assumptions.forecast_months} />

          <CalibrationCard />
        </>
      )}
    </div>
  );
}

/**
 * Deterministic confidence bands: the saved combined plan (base) plotted
 * against a pessimistic curve (return/growth/inflation nudged down by the
 * deltas) and an optimistic curve (nudged up). Explainable envelope — every
 * point is a full deterministic replay, not a simulation.
 */
function ConfidenceBandCard({ horizon }: { horizon: number }) {
  const [result, setResult] = useState<ConfidenceBands | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [returnDelta, setReturnDelta] = useState("2.00");
  const [growthDelta, setGrowthDelta] = useState("1.00");
  const [inflationDelta, setInflationDelta] = useState("1.00");

  async function run() {
    setBusy(true);
    setError(null);
    try {
      const bands = await api.post<ConfidenceBands>(
        "/api/overall/confidence-bands",
        {
          months: horizon,
          return_delta_percent: returnDelta.trim() || "2.00",
          growth_delta_percent: growthDelta.trim() || "1.00",
          inflation_delta_percent: inflationDelta.trim() || "1.00",
        },
      );
      setResult(bands);
    } catch (err) {
      setError(safeErrorMessage(err));
      setResult(null);
    } finally {
      setBusy(false);
    }
  }

  const bandSeries = useMemo(() => {
    if (!result) return [];
    return [
      {
        key: "confidence_low",
        label: "Pessimistic",
        values: result.low,
      },
      {
        key: "confidence_base",
        label: "Saved plan",
        values: result.base,
      },
      {
        key: "confidence_high",
        label: "Optimistic",
        values: result.high,
      },
    ];
  }, [result]);

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Waves className="size-4" />
          Confidence bands
        </CardTitle>
        <CardDescription>
          Deterministic low/base/high envelope: the pessimistic curve nudges
          the return, income growth and payment inflation down; the optimistic
          curve nudges them up. The base curve is the saved plan.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Return Δ (pt/yr)" htmlFor="bands-return">
            <Input
              id="bands-return"
              inputMode="decimal"
              value={returnDelta}
              onChange={(event) => setReturnDelta(event.target.value)}
              disabled={busy}
            />
          </Field>
          <Field label="Growth Δ (pt/mo)" htmlFor="bands-growth">
            <Input
              id="bands-growth"
              inputMode="decimal"
              value={growthDelta}
              onChange={(event) => setGrowthDelta(event.target.value)}
              disabled={busy}
            />
          </Field>
          <Field label="Inflation Δ (pt/mo)" htmlFor="bands-inflation">
            <Input
              id="bands-inflation"
              inputMode="decimal"
              value={inflationDelta}
              onChange={(event) => setInflationDelta(event.target.value)}
              disabled={busy}
            />
          </Field>
        </div>
        <Button type="button" onClick={() => void run()} disabled={busy}>
          {busy ? "Projecting…" : "Compute bands"}
        </Button>
        {error ? (
          <Alert variant="destructive">
            <AlertTitle>Could not project the envelope</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : null}
        {result ? (
          <div className="space-y-3">
            <MultiLineChart
              series={bandSeries}
              horizonMonths={result.horizon_months}
              ariaLabel="Confidence band chart of projected net worth"
            />
            <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
              <Badge variant="outline">
                Pessimistic {formatMoney(result.low[result.low.length - 1])}
              </Badge>
              <Badge variant="outline">
                Saved plan {formatMoney(result.base[result.base.length - 1])}
              </Badge>
              <Badge variant="outline">
                Optimistic {formatMoney(result.high[result.high.length - 1])}
              </Badge>
              <Badge variant="outline">
                Spread at horizon{" "}
                {formatSignedMoney(
                  addMoneyStrings(
                    result.high[result.high.length - 1],
                    "-" + result.low[result.low.length - 1],
                  ),
                )}
              </Badge>
            </div>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

/**
 * Calibration card: compares saved-forecast snapshots against realized
 * tracker/ledger actuals with a section selector and an aggregate verdict.
 * Snapshots are captured automatically when assumptions are saved (and by
 * the daily runner); the "Capture now" button refreshes them on demand.
 */
function CalibrationCard() {
  const [section, setSection] = useState<CalibrationSection>("overall");
  const [capturing, setCapturing] = useState(false);
  const calibration = useAsyncData(
    () => api.get<Calibration>(`/api/calibration?section=${section}`),
    [section],
  );

  async function captureNow() {
    setCapturing(true);
    try {
      await api.post("/api/calibration/capture");
      calibration.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setCapturing(false);
    }
  }

  const sectionLabels = CALIBRATION_SECTION_LABELS;

  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle className="flex items-center gap-2">
            <History className="size-4" />
            Forecast vs. actual
          </CardTitle>
          <CardDescription>
            Saved projections are snapshotted whenever assumptions are saved
            (and refreshed by the daily runner), then compared against the
            realized tracker actuals month by month.
          </CardDescription>
        </div>
        <div className="flex items-end gap-2">
          <Field label="Compare" htmlFor="calibration-section">
            <select
              id="calibration-section"
              className="h-9 w-36 rounded-md border border-input bg-transparent px-3 text-sm"
              value={section}
              onChange={(event) => {
                const next = event.target.value;
                if (isCalibrationSection(next)) setSection(next);
              }}
              disabled={calibration.loading}
            >
              {CALIBRATION_SECTIONS.map((key) => (
                <option key={key} value={key}>
                  {sectionLabels[key]}
                </option>
              ))}
            </select>
          </Field>
          <Button
            type="button"
            variant="outline"
            onClick={() => void captureNow()}
            disabled={capturing || calibration.loading}
          >
            {capturing ? "Capturing…" : "Capture now"}
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {calibration.loading && !calibration.data && (
          <LoadingState label="Comparing forecasts against actuals…" />
        )}
        {calibration.error && !calibration.data && (
          <ErrorState message={calibration.error} onRetry={calibration.reload} />
        )}
        {calibration.data && calibration.data.entries.length === 0 && (
          <EmptyState
            title="No snapshots yet"
            description="Save assumptions or press Capture now to snapshot the saved plan."
          />
        )}
        {calibration.data && calibration.data.entries.length > 0 && (
          <>
            {calibration.data.summary && (
              <Alert>
                <AlertTitle>Calibration verdict</AlertTitle>
                <AlertDescription>
                  {calibration.data.summary.verdict} · mean absolute error{" "}
                  {formatPercent(calibration.data.summary.mean_abs_error_percent)}.
                </AlertDescription>
              </Alert>
            )}
            <div className="overflow-x-auto rounded-md border">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b bg-muted/40 text-left text-xs text-muted-foreground">
                    <th className="px-3 py-2 font-medium">Month</th>
                    <th className="px-3 py-2 font-medium">Projected</th>
                    <th className="px-3 py-2 font-medium">Actual</th>
                    <th className="px-3 py-2 font-medium">Δ</th>
                    <th className="px-3 py-2 font-medium">Error</th>
                  </tr>
                </thead>
                <tbody>
                  {calibration.data.entries.map((entry) => (
                    <tr key={entry.month} className="border-b last:border-0">
                      <td className="px-3 py-2 font-medium">{entry.month}</td>
                      <td className="px-3 py-2">{formatMoney(entry.projected)}</td>
                      <td className="px-3 py-2">
                        {entry.actual === null ? (
                          <span className="text-muted-foreground">—</span>
                        ) : (
                          formatMoney(entry.actual)
                        )}
                      </td>
                      <td className="px-3 py-2">
                        {entry.delta === null ? (
                          <span className="text-muted-foreground">—</span>
                        ) : (
                          <span
                            className={
                              isNegativeMoneyString(entry.delta)
                                ? "text-red-600"
                                : "text-emerald-600"
                            }
                          >
                            {formatSignedMoney(entry.delta)}
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2">
                        {entry.error_percent === null ? (
                          <span className="text-muted-foreground">—</span>
                        ) : (
                          formatPercent(entry.error_percent)
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="text-xs text-muted-foreground">
              Months without realized actuals are pending. Error = (actual −
              projected) / |projected|; positive means the forecast ran high.
            </p>
          </>
        )}
      </CardContent>
    </Card>
  );
}

/**
 * Tornado card: nudge one saved assumption at a time and rank the levers by
 * their net-worth impact at the horizon.
 */
function SensitivityCard({ horizon }: { horizon: number }) {
  const [deltas, setDeltas] = useState({
    return_delta_percent: "1.00",
    deposit_delta: "100.00",
    growth_delta_percent: "1.00",
    inflation_delta_percent: "1.00",
    payments_delta: "50.00",
  });
  const [result, setResult] = useState<Sensitivity | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      const request: SensitivityRequest = { months: horizon };
      for (const [key, value] of Object.entries(deltas)) {
        if (
          isDecimalInRange(value, "-100000000", "100000000") &&
          value.trim() !== ""
        ) {
          (request as Record<string, unknown>)[key] = value.trim();
        }
      }
      const solved = await api.post<Sensitivity>(
        "/api/overall/sensitivity",
        request,
      );
      setResult(solved);
    } catch (err) {
      setError(safeErrorMessage(err));
      setResult(null);
    } finally {
      setBusy(false);
    }
  }

  const labels: Record<string, string> = {
    return_delta_percent: "Return Δ (pt/yr)",
    deposit_delta: "Deposit Δ (USD/mo)",
    growth_delta_percent: "Income growth Δ (pt/mo)",
    inflation_delta_percent: "Inflation Δ (pt/mo)",
    payments_delta: "Payments Δ (USD/mo)",
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <BarChart3 className="size-4" />
          Sensitivity ranking
        </CardTitle>
        <CardDescription>
          Nudge one saved assumption at a time and see which lever moves the
          horizon net worth the most.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
          {Object.entries(deltas).map(([key, value]) => (
            <Field key={key} label={labels[key]} htmlFor={`sens-${key}`}>
              <Input
                id={`sens-${key}`}
                inputMode="decimal"
                value={value}
                onChange={(event) =>
                  setDeltas((prev) => ({ ...prev, [key]: event.target.value }))
                }
                disabled={busy}
              />
            </Field>
          ))}
        </div>
        <Button type="button" onClick={() => void run()} disabled={busy}>
          {busy ? "Ranking…" : "Rank levers"}
        </Button>
        {error ? (
          <Alert variant="destructive">
            <AlertTitle>Could not rank the levers</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : null}
        {result && result.entries.length > 0 ? (
          <div className="space-y-2">
            {result.entries.map((entry) => (
              <div
                key={entry.lever}
                className="flex flex-wrap items-center justify-between gap-2 rounded-md border px-3 py-2 text-sm"
              >
                <span className="font-medium">{entry.label}</span>
                <span className="text-muted-foreground">
                  Δ {formatMoney(entry.delta)} →{" "}
                  <span
                    className={
                      isNegativeMoneyString(entry.net_worth_delta)
                        ? "text-red-600"
                        : "text-emerald-600"
                    }
                  >
                    {formatMoney(entry.net_worth_delta)} net worth
                  </span>
                </span>
              </div>
            ))}
            <p className="text-xs text-muted-foreground">
              Baseline net worth at {result.horizon_months} month(s):{" "}
              {formatMoney(result.baseline_net_worth)}. Ranked by absolute
              impact.
            </p>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

/**
 * Combined playground: category income AND payment levers in one card,
 * charting the saved combined net-worth plan versus the what-if scenario
 * with a timeline slider. Nothing persists until assumptions are saved.
 */
function OverallPlaygroundCard({
  savedForecast,
  monthsDraft,
  onMonthsDraft,
  onApplyMonths,
  applying,
  scenarios,
  overlays = [],
  deflateRatePercent,
  table,
}: {
  savedForecast: OverallForecast;
  monthsDraft: string;
  onMonthsDraft: (value: string) => void;
  onApplyMonths: () => void;
  applying: boolean;
  scenarios: ScenarioControls;
  /** Saved-scenario overlay curves (replayed named scenarios). */
  overlays?: OverlayCurve[];
  /** Monthly payment inflation percent used by the today's-dollars toggle. */
  deflateRatePercent: string;
  table: React.ReactNode;
}) {
  const horizon = savedForecast.assumptions.forecast_months;

  async function buildWhatIf(
    levers: Array<{ category: string; amount: string }>,
  ): Promise<ForecastScenarioSeries[]> {
    const incomeAmounts: Record<string, string> = {};
    const paymentAmounts: Record<string, string> = {};
    for (const lever of levers) {
      if (lever.category.startsWith("Payment:")) {
        paymentAmounts[lever.category.slice("Payment:".length)] =
          lever.amount.trim() || "0.00";
      } else {
        incomeAmounts[lever.category] = lever.amount.trim() || "0.00";
      }
    }
    const result = await api.post<OverallScenario>("/api/overall/scenario", {
      months: horizon,
      income_amounts: incomeAmounts,
      payment_amounts: paymentAmounts,
    });
    return result.scenarios
      .filter((item) => item.key === "scenario")
      .map((item) => ({ ...item, label: "Your what-if" }));
  }

  const savedCurve: ForecastScenarioSeries = {
    key: "saved",
    label: "Saved plan",
    expected_annual_return: "0",
    points: savedForecast.points.map((point) => ({
      month: point.month,
      value: point.projected_net_worth,
    })),
  };

  return (
    <ForecastPlaygroundCard
      title="Combined forecast playground"
      description="Income and payment levers together: drag them to see how the combined net-worth plan responds. Nothing persists until you save the section assumptions."
      baselinesUrl="/api/overall/category-baselines"
      leversEnabled
      globalLevers={[
        {
          id: "overall-horizon",
          label: "Projection horizon (months)",
          value: monthsDraft,
          onChange: onMonthsDraft,
          min: 1,
          max: 120,
          baseline: String(horizon),
          onReset: () => onMonthsDraft(String(horizon)),
          hint: `Saved plan projects ${horizon} months`,
          formatValue: (value: string) => `${value || "?"} mo`,
        },
      ]}
      extraControls={
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onApplyMonths}
            disabled={applying}
          >
            Apply horizon to saved plan
          </Button>
          <Button size="sm" variant="outline" asChild>
            <Link to="/incomes/forecast">Income assumptions</Link>
          </Button>
          <Button size="sm" variant="outline" asChild>
            <Link to="/payments/forecast">Payment assumptions</Link>
          </Button>
          <Button size="sm" variant="outline" asChild>
            <Link to="/investments/forecast">Investment assumptions</Link>
          </Button>
        </div>
      }
      valueLabel="net worth"
      baseline={savedCurve}
      overlays={overlays}
      buildWhatIf={buildWhatIf}
      maxHorizon={horizon}
      scenarios={scenarios}
      deflate={{
        monthlyRatePercent: deflateRatePercent,
        label: "Show net worth in today's dollars",
      }}
      table={table}
    />
  );
}