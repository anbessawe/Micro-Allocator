import { useEffect, useMemo, useState, type FormEvent } from "react";
import type { ColDef } from "ag-grid-community";
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  Lightbulb,
  Pause,
  Play,
  Power,
  RefreshCw,
  ShieldAlert,
  TrendingUp,
} from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { toast } from "sonner";

import { PerformanceChart } from "@/components/charts/PerformanceChart";
import { ScenarioChart } from "@/components/charts/ScenarioChart";
import {
  MultiLineChart,
  TimelineSlider,
  toChartSeries,
} from "@/components/charts/MultiLineChart";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { StatCard } from "@/components/common/StatCard";
import { Field } from "@/components/forms/Field";
import { DataGrid } from "@/components/grid/DataGrid";
import {
  moneyFormatter,
  quantityFormatter,
  signedMoneyFormatter,
  textFormatter,
  dateTimeFormatter,
} from "@/components/grid/renderers";
import { SectionTabs } from "@/components/section/SectionTabs";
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
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import { api } from "@/lib/api";
import {
  addMoneyStrings,
  formatMoney,
  isDecimalInRange,
  isIntegerInRange,
  isNonNegativeDecimal,
  isPositiveDecimal,
  safeErrorMessage,
  scaledSumEqualsOne,
  validatePositiveAmount,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  DashboardData,
  EngineBalance,
  ForecastScenarios,
  InvestmentForecastPoint,
  InvestmentsForecast,
  InvestmentsSettings,
  LedgerEntry,
  PositionView,
  ScorecardPoint,
  TradingModeResponse,
  WashLock,
  WatchlistSuggestionResponse,
  WatchlistSuggestionApplyResponse,
} from "@/types";

const scorecardColumns: ColDef<ScorecardPoint>[] = [
  { field: "month", headerName: "Month", maxWidth: 130 },
  { field: "principal_floor", headerName: "Principal floor", valueFormatter: moneyFormatter },
  { field: "expected_target", headerName: "10% target", valueFormatter: moneyFormatter },
  { field: "blind_voo", headerName: "Blind VOO", valueFormatter: moneyFormatter },
  {
    field: "actual_after_tax_net",
    headerName: "Actual after-tax net",
    valueFormatter: moneyFormatter,
  },
];

const positionColumns: ColDef<PositionView>[] = [
  { field: "ticker", headerName: "Ticker", maxWidth: 110 },
  { field: "engine", headerName: "Engine", maxWidth: 110 },
  { field: "shares", headerName: "Shares", valueFormatter: quantityFormatter },
  { field: "basis", headerName: "Cost basis", valueFormatter: moneyFormatter },
  { field: "stop_price", headerName: "Stop price", valueFormatter: moneyFormatter },
  { field: "price", headerName: "Price", valueFormatter: moneyFormatter },
  { field: "current_value", headerName: "Market value", valueFormatter: moneyFormatter },
  { field: "unrealized", headerName: "Unrealized", valueFormatter: moneyFormatter },
];

const engineColumns: ColDef<EngineBalance>[] = [
  { field: "engine", headerName: "Engine" },
  { field: "cash", headerName: "Cash", valueFormatter: moneyFormatter },
];

const washColumns: ColDef<WashLock>[] = [
  { field: "ticker", headerName: "Ticker", maxWidth: 130 },
  { field: "unlock_date", headerName: "Unlock date", maxWidth: 170 },
  {
    field: "active",
    headerName: "Status",
    maxWidth: 140,
    valueFormatter: (params) => (params.value ? "Locked" : "Expired"),
  },
];

const ledgerColumns: ColDef<LedgerEntry>[] = [
  { field: "ts", headerName: "Timestamp", valueFormatter: dateTimeFormatter },
  { field: "kind", headerName: "Kind", maxWidth: 140 },
  { field: "ticker", headerName: "Ticker", maxWidth: 100, valueFormatter: textFormatter },
  { field: "engine", headerName: "Engine", maxWidth: 100, valueFormatter: textFormatter },
  { field: "usd", headerName: "USD", valueFormatter: moneyFormatter },
  { field: "shares", headerName: "Shares", valueFormatter: quantityFormatter },
  { field: "pnl", headerName: "P&L", valueFormatter: signedMoneyFormatter },
];

const forecastColumns: ColDef<InvestmentForecastPoint>[] = [
  { field: "month", headerName: "Month", maxWidth: 120 },
  { field: "contributions", headerName: "Contribution", valueFormatter: moneyFormatter },
  { field: "projected_value", headerName: "Projected value", valueFormatter: moneyFormatter },
  { field: "projected_gain", headerName: "Projected gain", valueFormatter: signedMoneyFormatter },
  {
    field: "projected_tax_escrow",
    headerName: "Projected tax escrow",
    valueFormatter: moneyFormatter,
  },
  { field: "after_tax_value", headerName: "After-tax value", valueFormatter: moneyFormatter },
];

const TABS = ["report", "forecast", "settings"];

const TAB_DESCRIPTIONS: Record<string, string> = {
  report:
    "Read-only portfolio view: buckets, scorecard, positions, engine cash, wash-sale locks, and the recent ledger.",
  forecast:
    "Deterministic portfolio projection from strategy assumptions; what-if edits here stay temporary until saved.",
  settings:
    "Record deposits and payouts, pause or resume new buys, and tune the strategy settings that drive the engine.",
};

export function InvestmentsPage() {
  const { tab = "report" } = useParams<{ tab: string }>();
  const active = TABS.includes(tab) ? tab : "report";
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-sm font-medium text-muted-foreground">Section</p>
          <h1 className="text-3xl font-semibold tracking-tight">Investments</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            {TAB_DESCRIPTIONS[active]}
          </p>
        </div>
        <SectionTabs section="investments" tab={active} />
      </div>
      {active === "report" && <InvestmentsReportTab />}
      {active === "forecast" && <InvestmentsForecastTab />}
      {active === "settings" && <InvestmentsSettingsTab />}
    </div>
  );
}

function formatPercentString(value: string): string {
  const parsed = Number.parseFloat(value);
  if (!Number.isFinite(parsed)) return "—";
  const sign = parsed > 0 ? "+" : "";
  return `${sign}${parsed.toFixed(1)}%`;
}

function formatScore(value: string): string {
  const parsed = Number.parseFloat(value);
  if (!Number.isFinite(parsed)) return "—";
  return parsed.toFixed(0);
}

function formatScanDate(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

/**
 * "Engine suggestions" card: the scanner's ranked watchlist proposal with
 * Apply / Dismiss actions. Read-only report convention — display plus
 * approve/dismiss only; all editing forms live in Settings.
 */
function WatchlistSuggestionCard({
  reportReload,
}: {
  reportReload: () => void;
}) {
  const state = useAsyncData(
    () => api.get<WatchlistSuggestionResponse>("/api/investments/watchlist-suggestion"),
    [],
  );
  const [busy, setBusy] = useState(false);

  if (state.loading && !state.data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Lightbulb className="size-4" />
            Engine suggestions
          </CardTitle>
          <CardDescription>
            Ranked watchlist candidates from the daily scanner.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <LoadingState label="Loading engine suggestions…" />
        </CardContent>
      </Card>
    );
  }
  if (state.error && !state.data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Lightbulb className="size-4" />
            Engine suggestions
          </CardTitle>
        </CardHeader>
        <CardContent>
          <ErrorState message={state.error} onRetry={state.reload} />
        </CardContent>
      </Card>
    );
  }

  const payload = state.data;
  if (!payload) return null;
  const { suggestion } = payload;

  const mutate = async (action: "apply" | "dismiss") => {
    setBusy(true);
    try {
      if (action === "apply") {
        const result = await api.post<WatchlistSuggestionApplyResponse>(
          "/api/investments/watchlist-suggestion/apply",
        );
        toast.success(`Applied ${result.watchlist.length} tickers to the watchlist.`);
        reportReload();
      } else {
        await api.post<WatchlistSuggestionResponse>(
          "/api/investments/watchlist-suggestion/dismiss",
        );
        toast.success("Suggestion dismissed until the next scan.");
      }
      state.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-2">
        <div>
          <CardTitle className="flex items-center gap-2">
            <Lightbulb className="size-4" />
            Engine suggestions
          </CardTitle>
          <CardDescription>
            {suggestion
              ? `Ranked by momentum and volatility across ${suggestion.universe_size} candidates${
                  suggestion.generated_at
                    ? ` · scanned ${formatScanDate(suggestion.generated_at)}`
                    : ""
                }. Auto-applied to the effective watchlist until you dismiss.`
              : payload.suppressed_reason
                ? `Next scan waiting: ${payload.suppressed_reason}.`
                : "No suggestion yet — the scanner proposes one on its next trading run (at most every 14 days)."}
          </CardDescription>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={state.reload}
            disabled={state.loading}
          >
            <RefreshCw className={cn("size-3.5", state.loading && "animate-spin")} />
          </Button>
          {suggestion && !payload.applied && (
            <>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void mutate("dismiss")}
                disabled={busy}
              >
                Dismiss
              </Button>
              <Button type="button" size="sm" onClick={() => void mutate("apply")} disabled={busy}>
                Apply
              </Button>
            </>
          )}
          {payload.applied && <Badge variant="success">Applied</Badge>}
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {suggestion && suggestion.scores.length > 0 ? (
          <>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {suggestion.scores.map((item) => (
                <div
                  key={item.ticker}
                  className="flex items-center justify-between rounded-lg border p-3"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-semibold">{item.ticker}</span>
                      <Badge variant="outline">Score {formatScore(item.score)}</Badge>
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      6mo {formatPercentString(item.mom_6m)} · 3mo{" "}
                      {formatPercentString(item.mom_3m)} · 1d{" "}
                      {formatPercentString(item.mom_1d)} · vol{" "}
                      {item.vol_3m}%
                    </p>
                  </div>
                </div>
              ))}
            </div>
            {suggestion.notes && (
              <p className="text-xs text-muted-foreground">{suggestion.notes}</p>
            )}
          </>
        ) : (
          <EmptyState
            title="No candidates yet"
            description="The scanner needs price history for at least 20 trading days per ticker; it will populate after the next run with market data."
          />
        )}
      </CardContent>
    </Card>
  );
}

function InvestmentsReportTab() {
  const report = useAsyncData(
    () => api.get<DashboardData>("/api/investments/report"),
    [],
  );
  const data = report.data;

  if (report.loading && !data) return <LoadingState label="Loading portfolio…" />;
  if (report.error && !data) {
    return <ErrorState message={report.error} onRetry={report.reload} />;
  }
  if (!data) return null;

  const { buckets, scorecard } = data;
  const netValue = addMoneyStrings(
    buckets.principal,
    buckets.unrealized,
    buckets.safe_to_pocket,
  );
  const verdictTone =
    scorecard.verdict === "GREEN LIGHT"
      ? "success"
      : scorecard.verdict === "RED LIGHT"
        ? "destructive"
        : "warning";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={verdictTone}>{scorecard.verdict}</Badge>
          {scorecard.exit_signal && (
            <Badge variant="outline">Signal: {scorecard.exit_signal}</Badge>
          )}
          <Badge variant="outline">Regime: {data.regime}</Badge>
          <Badge variant="outline">Mode: {data.mode}</Badge>
        </div>
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-2">
            {data.paused ? (
              <Pause className="size-4 text-amber-600" />
            ) : (
              <Play className="size-4 text-emerald-600" />
            )}
            <span className="text-sm">
              {data.paused ? "New buys paused" : "Trading active"}
            </span>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={report.reload}
            disabled={report.loading}
          >
            <RefreshCw
              className={cn("size-3.5", report.loading && "animate-spin")}
            />
            Refresh
          </Button>
        </div>
      </div>

      {report.error && <ErrorState message={report.error} onRetry={report.reload} />}
      {data.paused && (
        <Alert variant="warning">
          <ShieldAlert className="size-4" />
          <AlertTitle>Trading is paused</AlertTitle>
          <AlertDescription>
            New buys are blocked while paused. Deposits and payouts remain
            subject to ledger rules.
          </AlertDescription>
        </Alert>
      )}
      {data.price_warnings.length > 0 && (
        <Alert variant="warning">
          <ShieldAlert className="size-4" />
          <AlertTitle>Price data warnings</AlertTitle>
          <AlertDescription>
            {data.price_warnings.map((warning) => (
              <span key={warning} className="block">
                {warning}
              </span>
            ))}
          </AlertDescription>
        </Alert>
      )}

      <WatchlistSuggestionCard reportReload={report.reload} />

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <StatCard
          label="Investment net value"
          value={formatMoney(netValue)}
          hint="Principal + unrealized + safe to pocket"
          icon={<TrendingUp className="size-4" />}
        />
        <StatCard
          label="Principal"
          value={formatMoney(buckets.principal)}
          hint="Total deposits recorded"
        />
        <StatCard
          label="Unrealized"
          value={formatMoney(buckets.unrealized)}
          hint="Market value minus cost basis"
          tone={buckets.unrealized.startsWith("-") ? "negative" : "neutral"}
        />
        <StatCard
          label="Safe to pocket"
          value={formatMoney(buckets.safe_to_pocket)}
          hint={`Net taxable ${formatMoney(buckets.net_taxable)}`}
        />
        <StatCard
          label="Tax escrow"
          value={formatMoney(buckets.tax_escrow)}
          hint="Reserved for federal + Georgia tax"
        />
        <StatCard
          label="Scorecard actual net"
          value={formatMoney(scorecard.actual_net)}
          hint={`Blind VOO ${formatMoney(scorecard.blind_voo)}`}
        />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Monthly scorecard</CardTitle>
          <CardDescription>
            Actual after-tax net compared with the 10% target and a blind VOO
            control.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {scorecard.monthly.length > 0 ? (
            <>
              <PerformanceChart data={scorecard.monthly} />
              <DataGrid<ScorecardPoint>
                rowData={scorecard.monthly}
                columnDefs={scorecardColumns}
                height={340}
              />
            </>
          ) : (
            <EmptyState
              title="No monthly scorecard data yet"
              description="Record a deposit or ledger activity to start building the monthly series."
            />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-row items-center justify-between gap-2">
          <div>
            <CardTitle>Positions</CardTitle>
            <CardDescription>
              Holdings by engine with quantity, basis, price and unrealized P&L.
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent>
          <DataGrid<PositionView>
            rowData={data.positions}
            columnDefs={positionColumns}
            height={340}
            emptyMessage="No open positions."
          />
        </CardContent>
      </Card>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Engine cash</CardTitle>
            <CardDescription>Available cash by engine.</CardDescription>
          </CardHeader>
          <CardContent>
            <DataGrid<EngineBalance>
              rowData={data.engine_balances}
              columnDefs={engineColumns}
              height={200}
            />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Wash-sale locks</CardTitle>
            <CardDescription>
              A realized loss locks that ticker for 31 days.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <DataGrid<WashLock>
              rowData={data.wash_locks}
              columnDefs={washColumns}
              height={200}
              emptyMessage="No wash-sale locks."
            />
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="flex-row items-center justify-between gap-2">
          <div>
            <CardTitle>Recent ledger</CardTitle>
            <CardDescription>
              Latest 25 recorded ledger entries, newest first.
            </CardDescription>
          </div>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" asChild>
              <Link to="/investments/forecast">Open forecast</Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link to="/investments/settings">Edit strategy</Link>
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          <DataGrid<LedgerEntry>
            rowData={data.recent_ledger}
            columnDefs={ledgerColumns}
            height={380}
            emptyMessage="No ledger entries yet."
          />
        </CardContent>
      </Card>
    </div>
  );
}

interface InvestmentScenario {
  months: string;
  expected_annual_return: string;
  monthly_deposit: string;
  tax_rate: string;
  contribution_months: string;
}

function scenarioFromSettings(settings: InvestmentsSettings): InvestmentScenario {
  return {
    months: String(settings.forecast_months),
    expected_annual_return: settings.expected_annual_return,
    monthly_deposit: settings.monthly_deposit,
    tax_rate: settings.tax_rate,
    contribution_months: String(settings.contribution_months),
  };
}

function validateScenario(scenario: InvestmentScenario): string | null {
  if (!isIntegerInRange(scenario.months, 1, 120)) {
    return "Forecast horizon must be a whole number of months between 1 and 120.";
  }
  if (!isDecimalInRange(scenario.expected_annual_return, "0", "1")) {
    return "Expected annual return must be between 0 and 1 (e.g. 0.10).";
  }
  if (!isPositiveDecimal(scenario.monthly_deposit, 2)) {
    return "Monthly deposit must be a positive amount.";
  }
  if (!isDecimalInRange(scenario.tax_rate, "0", "1")) {
    return "Tax rate must be between 0 and 1 (e.g. 0.27).";
  }
  if (!isIntegerInRange(scenario.contribution_months, 0, 600)) {
    return "Contribution duration must be 0 (whole horizon) or a month count up to 600.";
  }
  return null;
}

function InvestmentsForecastTab() {
  const settingsState = useAsyncData(
    () => api.get<InvestmentsSettings>("/api/investments/settings"),
    [],
  );
  if (settingsState.loading && !settingsState.data) {
    return <LoadingState label="Loading forecast assumptions…" />;
  }
  if (settingsState.error && !settingsState.data) {
    return (
      <ErrorState
        message={settingsState.error}
        onRetry={settingsState.reload}
      />
    );
  }
  if (!settingsState.data) return null;
  return (
    <InvestmentsForecastContent
      savedSettings={settingsState.data}
      onSettingsSaved={(updated) => settingsState.setData(updated)}
    />
  );
}

function InvestmentsForecastContent({
  savedSettings,
  onSettingsSaved,
}: {
  savedSettings: InvestmentsSettings;
  onSettingsSaved: (settings: InvestmentsSettings) => void;
}) {
  const [scenario, setScenario] = useState<InvestmentScenario>(() =>
    scenarioFromSettings(savedSettings),
  );
  const [forecast, setForecast] = useState<InvestmentsForecast | null>(null);
  const [loading, setLoading] = useState(true);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [saveBusy, setSaveBusy] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    setScenario(scenarioFromSettings(savedSettings));
  }, [savedSettings]);

  useEffect(() => {
    const validation = validateScenario(scenario);
    if (validation) {
      setPreviewError(validation);
      setForecast(null);
      setLoading(false);
      return;
    }
    let active = true;
    setLoading(true);
    const timer = setTimeout(() => {
      api
        .post<InvestmentsForecast>("/api/investments/forecast/preview", {
          months: Number.parseInt(scenario.months, 10),
          expected_annual_return: scenario.expected_annual_return.trim(),
          monthly_deposit: scenario.monthly_deposit.trim(),
          tax_rate: scenario.tax_rate.trim(),
          contribution_months: Number.parseInt(scenario.contribution_months, 10),
        })
        .then((result) => {
          if (!active) return;
          setForecast(result);
          setPreviewError(null);
        })
        .catch((err: unknown) => {
          if (active) {
            setPreviewError(safeErrorMessage(err));
            setForecast(null);
          }
        })
        .finally(() => {
          if (active) setLoading(false);
        });
    }, 300);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [
    scenario.months,
    scenario.expected_annual_return,
    scenario.monthly_deposit,
    scenario.tax_rate,
    scenario.contribution_months,
  ]);

  const isDirty =
    scenario.months !== String(savedSettings.forecast_months) ||
    scenario.expected_annual_return !== savedSettings.expected_annual_return ||
    scenario.monthly_deposit !== savedSettings.monthly_deposit ||
    scenario.tax_rate !== savedSettings.tax_rate ||
    scenario.contribution_months !== String(savedSettings.contribution_months);

  async function saveScenario() {
    const validation = validateScenario(scenario);
    if (validation) {
      setSaveError(validation);
      return;
    }
    setSaveBusy(true);
    setSaveError(null);
    try {
      const payload: InvestmentsSettings = {
        ...savedSettings,
        forecast_months: Number.parseInt(scenario.months, 10),
        expected_annual_return: scenario.expected_annual_return.trim(),
        monthly_deposit: scenario.monthly_deposit.trim(),
        tax_rate: scenario.tax_rate.trim(),
        contribution_months: Number.parseInt(scenario.contribution_months, 10),
      };
      const updated = await api.put<InvestmentsSettings>(
        "/api/investments/settings",
        payload,
      );
      onSettingsSaved(updated);
      toast.success("Forecast assumptions saved");
    } catch (err) {
      setSaveError(safeErrorMessage(err));
    } finally {
      setSaveBusy(false);
    }
  }

  const lastPoint = forecast?.points[forecast.points.length - 1];
  const totalContributions = useMemo(
    () =>
      (forecast?.points ?? []).reduce(
        (total, point) => addMoneyStrings(total, point.contributions),
        "0.00",
      ),
    [forecast],
  );

  return (
    <div className="space-y-6">
      <Alert>
        <TrendingUp className="size-4" />
        <AlertTitle>Projection — what-if scenario</AlertTitle>
        <AlertDescription>
          These figures are deterministic estimates based on your scenario
          inputs, not guarantees. Changes here are temporary until you save them
          as settings. Contribution duration 0 means every month in the horizon.
        </AlertDescription>
      </Alert>

      <Card>
        <CardHeader>
          <CardTitle>Scenario assumptions</CardTitle>
          <CardDescription>
            Adjust values to see the projected effect immediately.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {previewError && (
            <Alert variant="destructive">
              <AlertTitle>Check scenario inputs</AlertTitle>
              <AlertDescription>{previewError}</AlertDescription>
            </Alert>
          )}
          {saveError && (
            <Alert variant="destructive">
              <AlertTitle>Could not save assumptions</AlertTitle>
              <AlertDescription>{saveError}</AlertDescription>
            </Alert>
          )}
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
            <Field label="Forecast horizon (months)" htmlFor="inv-months">
              <Input
                id="inv-months"
                inputMode="numeric"
                value={scenario.months}
                onChange={(event) =>
                  setScenario((prev) => ({
                    ...prev,
                    months: event.target.value,
                  }))
                }
              />
            </Field>
            <Field
              label="Expected annual return"
              htmlFor="inv-return"
              hint="Decimal, 0 to 1 (e.g. 0.10)"
            >
              <Input
                id="inv-return"
                inputMode="decimal"
                value={scenario.expected_annual_return}
                onChange={(event) =>
                  setScenario((prev) => ({
                    ...prev,
                    expected_annual_return: event.target.value,
                  }))
                }
              />
            </Field>
            <Field label="Monthly deposit (USD)" htmlFor="inv-deposit">
              <Input
                id="inv-deposit"
                inputMode="decimal"
                value={scenario.monthly_deposit}
                onChange={(event) =>
                  setScenario((prev) => ({
                    ...prev,
                    monthly_deposit: event.target.value,
                  }))
                }
              />
            </Field>
            <Field
              label="Contribution duration (months)"
              htmlFor="inv-duration"
              hint="0 = entire horizon"
            >
              <Input
                id="inv-duration"
                inputMode="numeric"
                value={scenario.contribution_months}
                onChange={(event) =>
                  setScenario((prev) => ({
                    ...prev,
                    contribution_months: event.target.value,
                  }))
                }
              />
            </Field>
            <Field
              label="Tax rate"
              htmlFor="inv-tax"
              hint="Decimal, 0 to 1 (e.g. 0.27)"
            >
              <Input
                id="inv-tax"
                inputMode="decimal"
                value={scenario.tax_rate}
                onChange={(event) =>
                  setScenario((prev) => ({
                    ...prev,
                    tax_rate: event.target.value,
                  }))
                }
              />
            </Field>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              onClick={() => void saveScenario()}
              disabled={saveBusy || !isDirty}
            >
              {saveBusy ? "Saving…" : "Save assumptions"}
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => setScenario(scenarioFromSettings(savedSettings))}
              disabled={!isDirty}
            >
              Reset to saved
            </Button>
          </div>

          {forecast ? (
            <InvestmentsWhatIfChart
              savedSettings={savedSettings}
              whatIfPoints={forecast.points}
              isDirty={isDirty}
            />
          ) : null}
        </CardContent>
      </Card>

      {loading && !forecast ? (
        <LoadingState label="Calculating projection…" />
      ) : forecast ? (
        <>
          <ScenarioComparisonCard />
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="Starting investment value"
              value={formatMoney(forecast.starting_value)}
              hint={`Principal ${formatMoney(forecast.starting_principal)}`}
            />
            <StatCard
              label="Total planned contributions"
              value={formatMoney(totalContributions)}
              hint={
                Number(forecast.assumptions.contribution_months) === 0
                  ? "Every month in horizon"
                  : `${forecast.assumptions.contribution_months} month(s)`
              }
            />
            <StatCard
              label="Projected value at horizon"
              value={formatMoney(lastPoint?.projected_value)}
              hint={lastPoint ? `As of ${lastPoint.month}` : undefined}
              tone={
                lastPoint?.projected_gain.startsWith("-") ? "negative" : "positive"
              }
            />
            <StatCard
              label="After-tax value at horizon"
              value={formatMoney(lastPoint?.after_tax_value)}
              hint={`Tax escrow ${formatMoney(lastPoint?.projected_tax_escrow)}`}
            />
          </div>
          <Card>
            <CardHeader>
              <CardTitle>Monthly projection</CardTitle>
              <CardDescription>
                Recurring contributions applied for the chosen duration, growing
                at the monthly equivalent of the expected annual return.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <DataGrid<InvestmentForecastPoint>
                rowData={forecast.points}
                columnDefs={forecastColumns}
                height={400}
                loading={loading}
                emptyMessage="No projection months."
              />
            </CardContent>
          </Card>
        </>
      ) : null}
    </div>
  );
}

/**
 * Investments playground chart: the saved projection versus the current
 * what-if levers, with a timeline slider that truncates both curves.
 * Always rendered so the levers always have a visible playground — when
 * nothing is dragged the two curves overlap, which itself shows that the
 * what-if equals the saved plan.
 */
function InvestmentsWhatIfChart({
  savedSettings,
  whatIfPoints,
  isDirty,
}: {
  savedSettings: InvestmentsSettings;
  whatIfPoints: InvestmentForecastPoint[];
  isDirty: boolean;
}) {
  const saved = useAsyncData(
    () =>
      api.post<InvestmentsForecast>("/api/investments/forecast/preview", {
        months: savedSettings.forecast_months,
        expected_annual_return: savedSettings.expected_annual_return,
        monthly_deposit: savedSettings.monthly_deposit,
        tax_rate: savedSettings.tax_rate,
        contribution_months: savedSettings.contribution_months,
      }),
    [savedSettings],
  );

  const maxHorizon = Math.max(savedSettings.forecast_months, whatIfPoints.length);
  const [timeline, setTimeline] = useState<number | null>(null);
  const effectiveHorizon =
    timeline !== null && timeline <= maxHorizon
      ? timeline
      : Math.max(maxHorizon, 1);

  const series = toChartSeries(
    [
      {
        key: "saved",
        label: "Saved plan",
        expected_annual_return: savedSettings.expected_annual_return,
        points: (saved.data?.points ?? []) as unknown as Record<string, unknown>[],
      },
      {
        key: "what-if",
        label: "Your what-if",
        expected_annual_return: "0",
        points: whatIfPoints as unknown as Record<string, unknown>[],
      },
    ],
    "projected_value",
  );

  return (
    <div className="space-y-3 border-t pt-4">
      <div>
        <h4 className="text-sm font-medium">Saved plan vs your what-if</h4>
        <p className="text-xs text-muted-foreground">
          {isDirty
            ? "Projected value comparison while your levers differ from the saved assumptions. Nothing persists until you save."
            : "Both curves overlap while your levers match the saved settings. Drag a lever above to see the gap open."}
        </p>
      </div>
      {saved.loading && !saved.data ? (
        <LoadingState label="Calculating saved baseline…" />
      ) : saved.error && !saved.data ? (
        <ErrorState message={saved.error} onRetry={saved.reload} />
      ) : (
        <>
          <MultiLineChart
            series={series}
            horizonMonths={effectiveHorizon}
            ariaLabel={`Saved plan versus what-if investment projection over ${effectiveHorizon} months`}
          />
          <TimelineSlider
            id="whatif-timeline"
            value={effectiveHorizon}
            max={maxHorizon}
            onChange={(next) => setTimeline(next)}
            onReset={() => setTimeline(null)}
          />
        </>
      )}
    </div>
  );
}

/**
 * Scenario comparison: the saved projection versus conservative /
 * optimistic / no-growth curves, with a timeline slider that truncates
 * every curve to a chosen horizon. Read-only display card. The slider
 * defaults to the full saved horizon and can only shorten it.
 */
function ScenarioComparisonCard() {
  const state = useAsyncData(
    () => api.get<ForecastScenarios>("/api/investments/forecast/scenarios"),
    [],
  );
  const [timeline, setTimeline] = useState<number | null>(null);
  const maxHorizon = state.data?.horizon_months ?? 0;
  // The slider can only shorten the saved horizon; while the scenarios
  // load (or if the horizon shrinks below the selection) fall back to it.
  const effectiveHorizon =
    timeline !== null && timeline <= maxHorizon
      ? timeline
      : Math.max(maxHorizon, 1);

  if (state.loading && !state.data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Projection vs scenarios</CardTitle>
          <CardDescription>
            Loading scenario projections…
          </CardDescription>
        </CardHeader>
        <CardContent>
          <LoadingState label="Calculating scenario curves…" />
        </CardContent>
      </Card>
    );
  }
  if (state.error && !state.data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Projection vs scenarios</CardTitle>
        </CardHeader>
        <CardContent>
          <ErrorState message={state.error} onRetry={state.reload} />
        </CardContent>
      </Card>
    );
  }
  if (!state.data || state.data.scenarios.length === 0) return null;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Projection vs scenarios</CardTitle>
        <CardDescription>
          Your saved projection compared against alternative annual returns.
          Drag the timeline to see how each curve evolves month by month.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {state.error && (
          <Alert variant="destructive">
            <AlertTitle>Scenario refresh failed</AlertTitle>
            <AlertDescription>
              {state.error} Showing the last loaded curves.
            </AlertDescription>
          </Alert>
        )}
        <ScenarioChart scenarios={state.data.scenarios} horizonMonths={effectiveHorizon} />
        <TimelineSlider
          id="scenario-timeline"
          value={effectiveHorizon}
          max={maxHorizon}
          onChange={(next) => setTimeline(next)}
          onReset={() => setTimeline(null)}
        />
      </CardContent>
    </Card>
  );
}

const DEFAULT_INVESTMENT_SETTINGS: InvestmentsSettings = {
  expected_annual_return: "0.10",
  monthly_deposit: "100.00",
  tax_rate: "0.27",
  min_order: "10.00",
  forecast_months: 12,
  contribution_months: 0,
  splits: { core: "0.60", radar: "0.20", shield: "0.10", income: "0.10" },
  core_weights: { VOO: "0.75", QQQ: "0.25" },
  shield_ticker: "SGOV",
  watchlist: [],
  radar_etf: "",
  income_ticker: "",
  bear_core_dip: false,
  core_rotation: false,
  rotation_floor: "0.25",
};

interface WeightRow {
  ticker: string;
  weight: string;
}

function InvestmentsSettingsTab() {
  const state = useAsyncData(
    () => api.get<InvestmentsSettings>("/api/investments/settings"),
    [],
  );
  const report = useAsyncData(
    () => api.get<DashboardData>("/api/investments/report"),
    [],
  );
  if (state.loading && !state.data) {
    return <LoadingState label="Loading investment settings…" />;
  }
  if (state.error && !state.data) {
    return <ErrorState message={state.error} onRetry={state.reload} />;
  }
  if (!state.data) return null;
  return (
    <div className="space-y-6">
      <InvestmentsTradingModeCard
        mode={report.data?.mode ?? "paper"}
        ready={report.data !== null}
        onMutated={report.reload}
      />
      <InvestmentsLedgerActions
        paused={report.data?.paused ?? false}
        pausedReady={report.data !== null}
        onMutated={report.reload}
      />
      <InvestmentsSettingsForm
        initial={state.data}
        onSaved={(updated) => state.setData(updated)}
      />
    </div>
  );
}

/** Paper/Live/Off trading-mode control with password confirmation for Live. */
function InvestmentsTradingModeCard({
  mode,
  ready,
  onMutated,
}: {
  mode: "paper" | "live" | "off";
  ready: boolean;
  onMutated: () => void;
}) {
  const [password, setPassword] = useState("");
  const [pendingLive, setPendingLive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function switchMode(next: "paper" | "live" | "off") {
    if (next === mode) return;
    if (next === "live") {
      setPendingLive(true);
      setError(null);
      return;
    }
    if (
      next === "off" &&
      !window.confirm(
        "Switch to Off? This zeroes the ledger, positions and engine cash.",
      )
    ) {
      return;
    }
    await sendMode(next);
  }

  async function sendMode(next: "paper" | "live" | "off") {
    setBusy(true);
    setError(null);
    try {
      await api.put<TradingModeResponse>("/api/trading-mode", {
        mode: next,
        password,
      });
      toast.success(
        next === "off"
          ? "Engine off — ledger reset to zero"
          : next === "live"
            ? "Live trading enabled"
            : "Paper trading enabled",
      );
      setPassword("");
      setPendingLive(false);
      onMutated();
    } catch (err) {
      setError(safeErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const MODE_COPY: Record<string, string> = {
    paper: "Paper trading: simulated fills, buys capped by virtual capital.",
    live: "Live trading: real Alpaca orders, real money.",
    off: "Engine off: trading stopped and the ledger zeroed out.",
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Power className="size-4" />
          Trading mode
        </CardTitle>
        <CardDescription>
          Paper simulates with virtual capital; Live trades real money on
          Alpaca; Off zeroes everything.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {error && (
          <Alert variant="destructive">
            <AlertTitle>Mode not changed</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        <div className="flex flex-wrap items-center gap-2">
          {(["paper", "live", "off"] as const).map((value) => (
            <Button
              key={value}
              type="button"
              variant={mode === value ? "default" : "outline"}
              size="sm"
              disabled={busy || !ready}
              onClick={() => void switchMode(value)}
            >
              {busy ? "Switching…" : value === "paper" ? "Paper" : value === "live" ? "Live" : "Off"}
            </Button>
          ))}
          <Badge
            variant={
              mode === "live" ? "warning" : mode === "off" ? "outline" : "secondary"
            }
          >
            {MODE_COPY[mode]}
          </Badge>
        </div>
        {pendingLive && (
          <div className="flex flex-wrap items-end gap-3">
            <Field
              label="Password"
              htmlFor="trading-mode-password"
              hint="Required to switch to Live trading."
              className="w-full max-w-xs"
            >
              <Input
                id="trading-mode-password"
                type="password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                disabled={busy}
                autoComplete="current-password"
              />
            </Field>
            <Button
              type="button"
              disabled={busy}
              onClick={() => void sendMode("live")}
            >
              {busy ? "Switching…" : "Confirm Live"}
            </Button>
            <Button
              type="button"
              variant="ghost"
              disabled={busy}
              onClick={() => {
                setPendingLive(false);
                setPassword("");
              }}
            >
              Cancel
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

/** Deposit/payout entry forms and the pause switch, moved out of the Report tab. */
function InvestmentsLedgerActions({
  paused,
  pausedReady,
  onMutated,
}: {
  paused: boolean;
  pausedReady: boolean;
  onMutated: () => void;
}) {
  const [pauseBusy, setPauseBusy] = useState(false);
  const [depositForm, setDepositForm] = useState({ amount: "", vooPrice: "" });
  const [depositBusy, setDepositBusy] = useState(false);
  const [depositError, setDepositError] = useState<string | null>(null);
  const [payoutForm, setPayoutForm] = useState({ amount: "" });
  const [payoutBusy, setPayoutBusy] = useState(false);
  const [payoutError, setPayoutError] = useState<string | null>(null);

  async function togglePause(next: boolean) {
    setPauseBusy(true);
    try {
      await api.put("/api/pause", { paused: next });
      toast.success(next ? "New buys paused" : "Trading resumed");
      onMutated();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setPauseBusy(false);
    }
  }

  async function submitDeposit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const amount = validatePositiveAmount(depositForm.amount);
    if (!amount) {
      setDepositError("Enter a positive amount with up to 2 decimals.");
      return;
    }
    const rawPrice = depositForm.vooPrice.trim();
    if (rawPrice && !isPositiveDecimal(rawPrice, 4)) {
      setDepositError("VOO price must be a positive decimal (up to 4 decimals).");
      return;
    }
    setDepositBusy(true);
    setDepositError(null);
    try {
      await api.post("/api/deposit", {
        amount,
        voo_price: rawPrice || null,
      });
      toast.success("Deposit recorded");
      setDepositForm({ amount: "", vooPrice: "" });
      onMutated();
    } catch (err) {
      setDepositError(safeErrorMessage(err));
    } finally {
      setDepositBusy(false);
    }
  }

  async function submitPayout(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const amount = validatePositiveAmount(payoutForm.amount);
    if (!amount) {
      setPayoutError("Enter a positive amount with up to 2 decimals.");
      return;
    }
    setPayoutBusy(true);
    setPayoutError(null);
    try {
      await api.post("/api/payout", { amount });
      toast.success("Payout recorded");
      setPayoutForm({ amount: "" });
      onMutated();
    } catch (err) {
      setPayoutError(safeErrorMessage(err));
    } finally {
      setPayoutBusy(false);
    }
  }

  return (
    <div className="grid gap-6 xl:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ArrowDownToLine className="size-4" />
            Record deposit
          </CardTitle>
          <CardDescription>
            Splits across engines using your saved split settings.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {depositError && (
            <Alert variant="destructive" className="mb-4">
              <AlertTitle>Deposit not recorded</AlertTitle>
              <AlertDescription>{depositError}</AlertDescription>
            </Alert>
          )}
          <form onSubmit={submitDeposit} className="grid gap-4 sm:grid-cols-2">
            <Field label="Amount (USD)" htmlFor="deposit-amount">
              <Input
                id="deposit-amount"
                inputMode="decimal"
                placeholder="100.00"
                value={depositForm.amount}
                onChange={(event) =>
                  setDepositForm((prev) => ({
                    ...prev,
                    amount: event.target.value,
                  }))
                }
                disabled={depositBusy}
              />
            </Field>
            <Field
              label="VOO price (optional)"
              htmlFor="deposit-voo-price"
              hint="Leave blank to fetch the current price."
            >
              <Input
                id="deposit-voo-price"
                inputMode="decimal"
                placeholder="e.g. 540.25"
                value={depositForm.vooPrice}
                onChange={(event) =>
                  setDepositForm((prev) => ({
                    ...prev,
                    vooPrice: event.target.value,
                  }))
                }
                disabled={depositBusy}
              />
            </Field>
            <div className="sm:col-span-2">
              <Button type="submit" disabled={depositBusy}>
                {depositBusy ? "Recording…" : "Record deposit"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ArrowUpFromLine className="size-4" />
            Record payout
          </CardTitle>
          <CardDescription>
            Payouts are limited to current safe-to-pocket funds.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-6">
          {payoutError && (
            <Alert variant="destructive" className="mb-4">
              <AlertTitle>Payout not recorded</AlertTitle>
              <AlertDescription>{payoutError}</AlertDescription>
            </Alert>
          )}
          <form onSubmit={submitPayout} className="space-y-4">
            <Field label="Amount (USD)" htmlFor="payout-amount">
              <Input
                id="payout-amount"
                inputMode="decimal"
                placeholder="25.00"
                value={payoutForm.amount}
                onChange={(event) =>
                  setPayoutForm({ amount: event.target.value })
                }
                disabled={payoutBusy}
              />
            </Field>
            <Button type="submit" variant="outline" disabled={payoutBusy}>
              {payoutBusy ? "Recording…" : "Record payout"}
            </Button>
          </form>

          <div className="flex items-center gap-2 border-t pt-4">
            <div className="flex items-center gap-2">
              {paused ? (
                <Pause className="size-4 text-amber-600" />
              ) : (
                <Play className="size-4 text-emerald-600" />
              )}
              <Label htmlFor="pause-switch" className="text-sm">
                Pause new buys
              </Label>
              <Switch
                id="pause-switch"
                checked={paused}
                disabled={pauseBusy || !pausedReady}
                onCheckedChange={(checked) => void togglePause(checked)}
              />
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

function InvestmentsSettingsForm({
  initial,
  onSaved,
}: {
  initial: InvestmentsSettings;
  onSaved: (settings: InvestmentsSettings) => void;
}) {
  const [form, setForm] = useState({
    expected_annual_return: initial.expected_annual_return,
    monthly_deposit: initial.monthly_deposit,
    tax_rate: initial.tax_rate,
    min_order: initial.min_order,
    forecast_months: String(initial.forecast_months),
    contribution_months: String(initial.contribution_months),
    shield_ticker: initial.shield_ticker,
    watchlist: initial.watchlist.join(", "),
    radar_etf: initial.radar_etf ?? "",
    income_ticker: initial.income_ticker ?? "",
    bear_core_dip: initial.bear_core_dip ?? false,
    core_rotation: initial.core_rotation ?? false,
    rotation_floor: initial.rotation_floor ?? "0.25",
    splits: {
      core: initial.splits.core ?? "0.65",
      radar: initial.splits.radar ?? "0.20",
      shield: initial.splits.shield ?? "0.15",
      income: initial.splits.income ?? "0.00",
    },
  });
  const [weights, setWeights] = useState<WeightRow[]>(() =>
    Object.entries(initial.core_weights).map(([ticker, weight]) => ({
      ticker,
      weight,
    })),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function validate(): string | null {
    if (!isDecimalInRange(form.expected_annual_return, "0", "1")) {
      return "Expected annual return must be between 0 and 1.";
    }
    if (!isNonNegativeDecimal(form.monthly_deposit, 2)) {
      return "Monthly deposit must be a non-negative money amount.";
    }
    if (!isDecimalInRange(form.tax_rate, "0", "1")) {
      return "Tax rate must be between 0 and 1.";
    }
    if (!isNonNegativeDecimal(form.min_order, 2)) {
      return "Minimum order must be a non-negative money amount.";
    }
    if (!isIntegerInRange(form.forecast_months, 1, 120)) {
      return "Forecast horizon must be between 1 and 120 months.";
    }
    if (!isIntegerInRange(form.contribution_months, 0, 600)) {
      return "Contribution duration must be 0 or up to 600 months.";
    }
    if (!scaledSumEqualsOne(Object.values(form.splits))) {
      return "Engine splits (core, radar, shield, income) must sum to 1.0.";
    }
    if (weights.length === 0) {
      return "Add at least one core weight.";
    }
    const tickers = weights.map((row) => row.ticker.trim().toUpperCase());
    if (tickers.some((ticker) => !ticker)) {
      return "Core weight tickers must not be empty.";
    }
    if (new Set(tickers).size !== tickers.length) {
      return "Core weight tickers must be unique.";
    }
    if (
      !scaledSumEqualsOne(weights.map((row) => row.weight)) ||
      weights.some((row) => !isNonNegativeDecimal(row.weight, 4))
    ) {
      return "Core weights must be non-negative and sum to 1.0.";
    }
    if (!form.shield_ticker.trim()) {
      return "Shield ticker is required.";
    }
    if (
      form.rotation_floor.trim() &&
      !isDecimalInRange(form.rotation_floor, "0", "1")
    ) {
      return "Rotation floor must be between 0 and 1.";
    }
    const tickerPattern = /^[A-Z0-9.\-]{1,16}$/;
    if (
      form.radar_etf.trim() &&
      !tickerPattern.test(form.radar_etf.trim().toUpperCase())
    ) {
      return "Radar ETF must be a valid ticker (e.g. QQQ).";
    }
    if (
      form.income_ticker.trim() &&
      !tickerPattern.test(form.income_ticker.trim().toUpperCase())
    ) {
      return "Income ticker must be a valid ticker (e.g. JEPQ).";
    }
    return null;
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const validation = validate();
    if (validation) {
      setError(validation);
      return;
    }
    setBusy(true);
    setError(null);
    const watchlist = form.watchlist
      .split(",")
      .map((item) => item.trim().toUpperCase())
      .filter((item) => item.length > 0);
    const core_weights: Record<string, string> = {};
    for (const row of weights) {
      core_weights[row.ticker.trim().toUpperCase()] = row.weight.trim();
    }
    try {
      const updated = await api.put<InvestmentsSettings>(
        "/api/investments/settings",
        {
          expected_annual_return: form.expected_annual_return.trim(),
          monthly_deposit: form.monthly_deposit.trim(),
          tax_rate: form.tax_rate.trim(),
          min_order: form.min_order.trim(),
          forecast_months: Number.parseInt(form.forecast_months, 10),
          contribution_months: Number.parseInt(form.contribution_months, 10),
          splits: {
            core: form.splits.core.trim(),
            radar: form.splits.radar.trim(),
            shield: form.splits.shield.trim(),
            income: (form.splits.income ?? "0").trim(),
          },
          core_weights,
          shield_ticker: form.shield_ticker.trim().toUpperCase(),
          watchlist,
          radar_etf: form.radar_etf.trim().toUpperCase(),
          income_ticker: form.income_ticker.trim().toUpperCase(),
          bear_core_dip: form.bear_core_dip,
          core_rotation: form.core_rotation,
          rotation_floor: form.rotation_floor.trim() || "0.25",
        },
      );
      onSaved(updated);
      toast.success("Investment settings saved");
    } catch (err) {
      setError(safeErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  function resetDefaults() {
    setForm({
      expected_annual_return: DEFAULT_INVESTMENT_SETTINGS.expected_annual_return,
      monthly_deposit: DEFAULT_INVESTMENT_SETTINGS.monthly_deposit,
      tax_rate: DEFAULT_INVESTMENT_SETTINGS.tax_rate,
      min_order: DEFAULT_INVESTMENT_SETTINGS.min_order,
      forecast_months: String(DEFAULT_INVESTMENT_SETTINGS.forecast_months),
      contribution_months: String(
        DEFAULT_INVESTMENT_SETTINGS.contribution_months,
      ),
      shield_ticker: DEFAULT_INVESTMENT_SETTINGS.shield_ticker,
      watchlist: DEFAULT_INVESTMENT_SETTINGS.watchlist.join(", "),
      radar_etf: DEFAULT_INVESTMENT_SETTINGS.radar_etf,
      income_ticker: DEFAULT_INVESTMENT_SETTINGS.income_ticker,
      bear_core_dip: DEFAULT_INVESTMENT_SETTINGS.bear_core_dip,
      core_rotation: DEFAULT_INVESTMENT_SETTINGS.core_rotation,
      rotation_floor: DEFAULT_INVESTMENT_SETTINGS.rotation_floor,
      splits: {
        core: DEFAULT_INVESTMENT_SETTINGS.splits.core ?? "0.60",
        radar: DEFAULT_INVESTMENT_SETTINGS.splits.radar ?? "0.20",
        shield: DEFAULT_INVESTMENT_SETTINGS.splits.shield ?? "0.10",
        income: DEFAULT_INVESTMENT_SETTINGS.splits.income ?? "0.10",
      },
    });
    setWeights(
      Object.entries(DEFAULT_INVESTMENT_SETTINGS.core_weights).map(
        ([ticker, weight]) => ({ ticker, weight }),
      ),
    );
  }

  return (
    <form onSubmit={submit} className="space-y-6">
      <Alert>
        <ShieldAlert className="size-4" />
        <AlertTitle>These settings drive the live application</AlertTitle>
        <AlertDescription>
          Saved values override config.yaml for reports, deposits, payouts and
          forecasts. Engine splits must sum to 1.0 and core weights must sum to
          1.0.
        </AlertDescription>
      </Alert>

      {error && (
        <Alert variant="destructive">
          <AlertTitle>Could not save settings</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Forecast & ledger assumptions</CardTitle>
          <CardDescription>
            Numeric strategy assumptions applied across the Investments section.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          <Field
            label="Expected annual return"
            htmlFor="set-return"
            hint="Decimal from 0 to 1 (e.g. 0.10)"
          >
            <Input
              id="set-return"
              inputMode="decimal"
              value={form.expected_annual_return}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  expected_annual_return: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field label="Monthly deposit (USD)" htmlFor="set-deposit">
            <Input
              id="set-deposit"
              inputMode="decimal"
              value={form.monthly_deposit}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  monthly_deposit: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Tax rate"
            htmlFor="set-tax"
            hint="Decimal from 0 to 1 (e.g. 0.27)"
          >
            <Input
              id="set-tax"
              inputMode="decimal"
              value={form.tax_rate}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, tax_rate: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field label="Minimum order (USD)" htmlFor="set-min-order">
            <Input
              id="set-min-order"
              inputMode="decimal"
              value={form.min_order}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, min_order: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field label="Forecast horizon (months)" htmlFor="set-horizon">
            <Input
              id="set-horizon"
              inputMode="numeric"
              value={form.forecast_months}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  forecast_months: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Contribution duration (months)"
            htmlFor="set-duration"
            hint="0 = every month in the horizon"
          >
            <Input
              id="set-duration"
              inputMode="numeric"
              value={form.contribution_months}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  contribution_months: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field label="Shield ticker" htmlFor="set-shield">
            <Input
              id="set-shield"
              value={form.shield_ticker}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  shield_ticker: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Watchlist"
            htmlFor="set-watchlist"
            hint="Comma-separated tickers"
            className="sm:col-span-2"
          >
            <Input
              id="set-watchlist"
              placeholder="VOO, QQQ"
              value={form.watchlist}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, watchlist: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Strategy sleeves</CardTitle>
          <CardDescription>
            Diversified radar ETF, income (dividend) sleeve ticker, and the
            BEAR buy-the-dip and core-rotation toggles. All optional; empty
            tickers disable the sleeve.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          <Field
            label="Radar diversified ETF"
            htmlFor="set-radar-etf"
            hint="e.g. QQQ — half of radar cash"
          >
            <Input
              id="set-radar-etf"
              placeholder="QQQ"
              value={form.radar_etf}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, radar_etf: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Income sleeve ticker"
            htmlFor="set-income"
            hint="e.g. JEPQ or SCHD — dividend holding"
          >
            <Input
              id="set-income"
              placeholder="JEPQ"
              value={form.income_ticker}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, income_ticker: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Rotation floor"
            htmlFor="set-rotation-floor"
            hint="Minimum core weight per holding when rotation is on (0-1)"
          >
            <Input
              id="set-rotation-floor"
              inputMode="decimal"
              value={form.rotation_floor}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  rotation_floor: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <div className="flex items-center gap-2 sm:col-span-2">
            <Switch
              id="set-bear-dip"
              checked={form.bear_core_dip}
              disabled={busy}
              onCheckedChange={(checked) =>
                setForm((prev) => ({ ...prev, bear_core_dip: checked }))
              }
            />
            <Label htmlFor="set-bear-dip" className="text-sm">
              BEAR buy-the-dip: route half of core cash into core weights
              instead of all to the shield ticker
            </Label>
          </div>
          <div className="flex items-center gap-2 sm:col-span-2">
            <Switch
              id="set-core-rotation"
              checked={form.core_rotation}
              disabled={busy}
              onCheckedChange={(checked) =>
                setForm((prev) => ({ ...prev, core_rotation: checked }))
              }
            />
            <Label htmlFor="set-core-rotation" className="text-sm">
              Core rotation: tilt core weights toward 6-month momentum
              (relative strength) instead of fixed weights
            </Label>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Engine splits</CardTitle>
          <CardDescription>
            Share of each deposit routed to core, radar, shield and income
            engines. Must sum to 1.0.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-4">
          {(["core", "radar", "shield", "income"] as const).map((engine) => (
            <Field
              key={engine}
              label={`${engine[0].toUpperCase()}${engine.slice(1)} weight`}
              htmlFor={`split-${engine}`}
            >
              <Input
                id={`split-${engine}`}
                inputMode="decimal"
                value={form.splits[engine] ?? "0"}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    splits: { ...prev.splits, [engine]: event.target.value },
                  }))
                }
                disabled={busy}
              />
            </Field>
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-row items-start justify-between gap-3">
          <div>
            <CardTitle>Core weights</CardTitle>
            <CardDescription>
              Target allocation within the core engine. Must sum to 1.0.
            </CardDescription>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() =>
              setWeights((prev) => [...prev, { ticker: "", weight: "0.00" }])
            }
            disabled={busy}
          >
            Add ticker
          </Button>
        </CardHeader>
        <CardContent className="space-y-3">
          {weights.map((row, index) => (
            <div
              key={`weight-${index}`}
              className="grid gap-3 sm:grid-cols-[1fr_1fr_auto]"
            >
              <div className="space-y-1.5">
                <Label htmlFor={`weight-ticker-${index}`}>Ticker</Label>
                <Input
                  id={`weight-ticker-${index}`}
                  placeholder="VOO"
                  value={row.ticker}
                  onChange={(event) =>
                    setWeights((prev) =>
                      prev.map((item, itemIndex) =>
                        itemIndex === index
                          ? { ...item, ticker: event.target.value }
                          : item,
                      ),
                    )
                  }
                  disabled={busy}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor={`weight-value-${index}`}>Weight</Label>
                <Input
                  id={`weight-value-${index}`}
                  inputMode="decimal"
                  value={row.weight}
                  onChange={(event) =>
                    setWeights((prev) =>
                      prev.map((item, itemIndex) =>
                        itemIndex === index
                          ? { ...item, weight: event.target.value }
                          : item,
                      ),
                    )
                  }
                  disabled={busy}
                />
              </div>
              <div className="flex items-end">
                <Button
                  type="button"
                  variant="ghost"
                  className="text-destructive"
                  onClick={() =>
                    setWeights((prev) =>
                      prev.filter((_, itemIndex) => itemIndex !== index),
                    )
                  }
                  disabled={busy || weights.length <= 1}
                >
                  Remove
                </Button>
              </div>
            </div>
          ))}
        </CardContent>
      </Card>

      <Separator />

      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save investment settings"}
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={resetDefaults}
          disabled={busy}
        >
          Reset to defaults
        </Button>
      </div>
    </form>
  );
}
