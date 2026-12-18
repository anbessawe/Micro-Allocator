import { useEffect, useState, type FormEvent } from "react";
import type { ColDef } from "ag-grid-community";
import {
  ArrowRightLeft,
  CreditCard,
  Landmark,
  PiggyBank,
  RefreshCw,
  ShieldAlert,
  TrendingUp,
  Wallet,
} from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { toast } from "sonner";

import { CategoryBreakdownCard } from "@/components/common/CategoryBreakdown";
import { ForecastPlaygroundCard } from "@/components/charts/ForecastPlaygroundCard";
import { PeriodSelect } from "@/components/common/PeriodSelect";
import { StatCard } from "@/components/common/StatCard";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { Field } from "@/components/forms/Field";
import { DataGrid } from "@/components/grid/DataGrid";
import {
  dateTimeFormatter,
  moneyFormatter,
  textFormatter,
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
import { api } from "@/lib/api";
import {
  formatMoney,
  formatPercent,
  isDecimalInRange,
  isIntegerInRange,
  safeErrorMessage,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  ForecastScenarioSeries,
  LedgerEntry,
  MonthlyCashFlowPoint,
  OverallForecast,
  OverallForecastPoint,
  OverallReport,
  OverallScenario,
  OverallSettings,
} from "@/types";

const cashFlowColumns: ColDef<MonthlyCashFlowPoint>[] = [
  { field: "month", headerName: "Month", maxWidth: 130 },
  { field: "income", headerName: "Income", valueFormatter: moneyFormatter },
  { field: "payments", headerName: "Payments", valueFormatter: moneyFormatter },
  { field: "net", headerName: "Net", valueFormatter: moneyFormatter },
];

const ledgerColumns: ColDef<LedgerEntry>[] = [
  { field: "ts", headerName: "Timestamp", valueFormatter: dateTimeFormatter },
  { field: "kind", headerName: "Kind", maxWidth: 140 },
  { field: "ticker", headerName: "Ticker", maxWidth: 100, valueFormatter: textFormatter },
  { field: "engine", headerName: "Engine", maxWidth: 100, valueFormatter: textFormatter },
  { field: "usd", headerName: "USD", valueFormatter: moneyFormatter },
  { field: "shares", headerName: "Shares" },
  { field: "pnl", headerName: "P&L", valueFormatter: moneyFormatter },
];

const forecastColumns: ColDef<OverallForecastPoint>[] = [
  { field: "month", headerName: "Month", maxWidth: 120 },
  {
    field: "projected_income",
    headerName: "Projected income",
    valueFormatter: moneyFormatter,
  },
  {
    field: "projected_payments",
    headerName: "Projected payments",
    valueFormatter: moneyFormatter,
  },
  {
    field: "projected_net_cash_flow",
    headerName: "Monthly net cash flow",
    valueFormatter: moneyFormatter,
  },
  {
    field: "cumulative_net_cash_flow",
    headerName: "Cumulative net cash flow",
    valueFormatter: moneyFormatter,
  },
  {
    field: "projected_investment_value",
    headerName: "Investment value",
    valueFormatter: moneyFormatter,
  },
  {
    field: "projected_tax_escrow",
    headerName: "Tax escrow",
    valueFormatter: moneyFormatter,
  },
  {
    field: "projected_net_worth",
    headerName: "Projected net position",
    valueFormatter: moneyFormatter,
  },
];

const TABS = ["report", "forecast", "settings"];

const TAB_DESCRIPTIONS: Record<string, string> = {
  report:
    "Read-only consolidated standing: income, payments, investment flows, cash flow, and how they combine into net worth.",
  forecast:
    "Combined projection across income, payments, and investments from saved assumptions; what-ifs stay temporary until saved.",
  settings:
    "Set the planning targets and assumptions that drive the combined Overall projections.",
};

export function OverallPage() {
  const { tab = "report" } = useParams<{ tab: string }>();
  const active = TABS.includes(tab) ? tab : "report";
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-sm font-medium text-muted-foreground">Section</p>
          <h1 className="text-3xl font-semibold tracking-tight">Overall</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            {TAB_DESCRIPTIONS[active]}
          </p>
        </div>
        <SectionTabs section="overall" tab={active} />
      </div>
      {active === "report" && <OverallReportTab />}
      {active === "forecast" && <OverallForecastTab />}
      {active === "settings" && <OverallSettingsTab />}
    </div>
  );
}

function OverallReportTab() {
  const [days, setDays] = useState(90);
  const report = useAsyncData(
    () => api.get<OverallReport>(`/api/overall/report?days=${days}`),
    [days],
  );
  const data = report.data;

  if (report.loading && !data) {
    return <LoadingState label="Loading overall financial report…" />;
  }
  if (report.error && !data) {
    return <ErrorState message={report.error} onRetry={report.reload} />;
  }
  if (!data) return null;

  const belowTarget = data.savings_rate.startsWith("-");

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <Badge
            variant={data.mode === "live" ? "warning" : data.mode === "off" ? "outline" : "secondary"}
          >
            {data.mode === "live"
              ? "Live mode"
              : data.mode === "off"
                ? "Engine off"
                : "Paper mode"}
          </Badge>
          <Badge variant="outline">Health score: {data.health_score}</Badge>
          <Badge variant={data.paused ? "warning" : "outline"}>
            {data.paused ? "Investing paused" : "Investing active"}
          </Badge>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <PeriodSelect value={days} onChange={setDays} />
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

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Net financial position"
          value={formatMoney(data.net_worth)}
          hint="Investment value + free cash flow"
          icon={<Landmark className="size-4" />}
          tone={data.net_worth.startsWith("-") ? "negative" : "neutral"}
        />
        <StatCard
          label="Investment value"
          value={formatMoney(data.investment_value)}
          hint={`Principal ${formatMoney(data.investment_principal)} · Safe to pocket ${formatMoney(data.safe_to_pocket)}`}
          icon={<TrendingUp className="size-4" />}
        />
        <StatCard
          label="Total resources in"
          value={formatMoney(data.total_resources)}
          hint={`Income ${formatMoney(data.total_income)} + payouts ${formatMoney(data.investment_payouts)}`}
          icon={<ArrowRightLeft className="size-4" />}
        />
        <StatCard
          label="Free cash flow"
          value={formatMoney(data.free_cash_flow)}
          hint={`Resources − payments ${formatMoney(data.total_payments)} − contributions ${formatMoney(data.investment_contributions)}`}
          icon={<PiggyBank className="size-4" />}
          tone={data.free_cash_flow.startsWith("-") ? "negative" : "positive"}
        />
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="From income"
          value={formatMoney(data.total_income)}
          hint={`${Object.keys(data.income_by_category).length} income categories`}
          icon={<Wallet className="size-4" />}
        />
        <StatCard
          label="From investment payouts"
          value={formatMoney(data.investment_payouts)}
          hint="Payouts taken from the ledger in this period"
        />
        <StatCard
          label="Into investments"
          value={formatMoney(data.investment_contributions)}
          hint="Deposits contributed in this period"
        />
        <StatCard
          label="Out as payments"
          value={formatMoney(data.total_payments)}
          hint={`Child support ${formatMoney(data.child_support_paid)} · Mortgage ${formatMoney(data.mortgage_paid)}`}
          icon={<CreditCard className="size-4" />}
        />
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Savings rate"
          value={formatPercent(data.savings_rate)}
          hint={`Target ${formatPercent(data.savings_target_percent)} · ${belowTarget ? "negative cash flow" : "positive cash flow"}`}
          tone={belowTarget ? "negative" : "positive"}
        />
        <StatCard
          label="Tax escrow"
          value={formatMoney(data.investment_tax_escrow)}
          hint="Reserved for federal + Georgia tax"
        />
        <StatCard
          label="Safe to pocket"
          value={formatMoney(data.safe_to_pocket)}
          hint="Available payout capacity"
        />
        <StatCard
          label="Unrealized P&L"
          value={formatMoney(data.investment_unrealized)}
          hint="Market value minus cost basis"
          tone={data.investment_unrealized.startsWith("-") ? "negative" : "neutral"}
        />
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <CategoryBreakdownCard
          title="Income by category"
          description="Positive-amount transactions grouped by category for the selected period."
          amounts={data.income_by_category}
          percentages={data.income_percentages}
          emptyMessage="No income recorded in this period."
        />
        <CategoryBreakdownCard
          title="Payments by category"
          description="Outflows grouped by category, including child support and mortgage."
          amounts={data.payments_by_category}
          percentages={data.payment_percentages}
          emptyMessage="No payments recorded in this period."
        />
      </div>

      <Card>
        <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
          <div>
            <CardTitle>Monthly cash flow</CardTitle>
            <CardDescription>
              Recorded income and payments by calendar month in the selected
              period.
            </CardDescription>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" asChild>
              <Link to="/investments/report">Investments</Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link to="/incomes/report">Incomes</Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link to="/payments/report">Payments</Link>
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          {data.monthly_cash_flow.length > 0 ? (
            <DataGrid<MonthlyCashFlowPoint>
              rowData={data.monthly_cash_flow}
              columnDefs={cashFlowColumns}
              height={Math.min(360, Math.max(200, 92 + data.monthly_cash_flow.length * 40))}
              getRowId={({ data: row }) => row.month}
            />
          ) : (
            <EmptyState
              title="No cash flow in this period"
              description="Add income or payment transactions to populate monthly cash flow."
            />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Recent investment ledger</CardTitle>
          <CardDescription>
            Latest ledger entries recorded by the deterministic investing engine.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <DataGrid<LedgerEntry>
            rowData={data.recent_ledger}
            columnDefs={ledgerColumns}
            height={340}
            emptyMessage="No ledger entries yet."
          />
        </CardContent>
      </Card>
    </div>
  );
}

function OverallForecastTab() {
  const [monthsDraft, setMonthsDraft] = useState("");
  const [appliedMonths, setAppliedMonths] = useState<number | null>(null);
  const [inputError, setInputError] = useState<string | null>(null);
  const forecast = useAsyncData(
    () =>
      api.get<OverallForecast>(
        appliedMonths
          ? `/api/overall/forecast?months=${appliedMonths}`
          : "/api/overall/forecast",
      ),
    [appliedMonths],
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
          </div>

          <OverallPlaygroundCard
            savedForecast={data}
            monthsDraft={monthsDraft}
            onMonthsDraft={setMonthsDraft}
            onApplyMonths={applyMonths}
            applying={forecast.loading}
            table={
              <DataGrid<OverallForecastPoint>
                rowData={data.points}
                columnDefs={forecastColumns}
                height={360}
                loading={forecast.loading}
                emptyMessage="No projection months."
              />
            }
          />
        </>
      )}
    </div>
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
  table,
}: {
  savedForecast: OverallForecast;
  monthsDraft: string;
  onMonthsDraft: (value: string) => void;
  onApplyMonths: () => void;
  applying: boolean;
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
      projected_net_worth: point.projected_net_worth,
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
      valueKey="projected_net_worth"
      valueLabel="net worth"
      baseline={savedCurve}
      buildWhatIf={buildWhatIf}
      maxHorizon={horizon}
      table={table}
    />
  );
}

const DEFAULT_OVERALL_SETTINGS: OverallSettings = {
  forecast_months: 12,
  savings_target_percent: "20.00",
};

function OverallSettingsTab() {
  const state = useAsyncData(
    () => api.get<OverallSettings>("/api/overall/settings"),
    [],
  );
  if (state.loading && !state.data) {
    return <LoadingState label="Loading overall settings…" />;
  }
  if (state.error && !state.data) {
    return <ErrorState message={state.error} onRetry={state.reload} />;
  }
  if (!state.data) return null;
  return (
    <OverallSettingsForm
      initial={state.data}
      onSaved={(updated) => state.setData(updated)}
    />
  );
}

function OverallSettingsForm({
  initial,
  onSaved,
}: {
  initial: OverallSettings;
  onSaved: (settings: OverallSettings) => void;
}) {
  const [form, setForm] = useState({
    forecast_months: String(initial.forecast_months),
    savings_target_percent: initial.savings_target_percent,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isIntegerInRange(form.forecast_months, 1, 120)) {
      setError("Forecast horizon must be between 1 and 120 months.");
      return;
    }
    if (!isDecimalInRange(form.savings_target_percent, "0", "100")) {
      setError("Savings target must be a decimal between 0 and 100.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const updated = await api.put<OverallSettings>("/api/overall/settings", {
        forecast_months: Number.parseInt(form.forecast_months, 10),
        savings_target_percent: form.savings_target_percent.trim(),
      });
      onSaved(updated);
      toast.success("Overall settings saved");
    } catch (err) {
      setError(safeErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-6">
      <Alert>
        <PiggyBank className="size-4" />
        <AlertTitle>Overall targets</AlertTitle>
        <AlertDescription>
          These settings control the Overall section&apos;s default projection
          horizon and savings-rate target. Investment, income and payment
          assumptions live in their own Settings tabs.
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
          <CardTitle>Planning assumptions</CardTitle>
          <CardDescription>
            Used by the Overall report and combined forecast.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2">
          <Field
            label="Forecast horizon (months)"
            htmlFor="overall-set-months"
            hint="1 to 120 months"
          >
            <Input
              id="overall-set-months"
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
            label="Savings target (%)"
            htmlFor="overall-set-target"
            hint="Decimal between 0 and 100 (e.g. 20.00)"
          >
            <Input
              id="overall-set-target"
              inputMode="decimal"
              value={form.savings_target_percent}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  savings_target_percent: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
        </CardContent>
      </Card>

      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save overall settings"}
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={() =>
            setForm({
              forecast_months: String(DEFAULT_OVERALL_SETTINGS.forecast_months),
              savings_target_percent:
                DEFAULT_OVERALL_SETTINGS.savings_target_percent,
            })
          }
          disabled={busy}
        >
          Reset to defaults
        </Button>
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Investments assumptions</CardTitle>
            <CardDescription>
              Returns, deposits, tax rate, splits and allocations.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Button variant="outline" size="sm" asChild>
              <Link to="/investments/settings">Open investments settings</Link>
            </Button>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Income assumptions</CardTitle>
            <CardDescription>
              Growth rate, history window and recurring schedules.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Button variant="outline" size="sm" asChild>
              <Link to="/incomes/settings">Open incomes settings</Link>
            </Button>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Payment assumptions</CardTitle>
            <CardDescription>
              Inflation rate, history window and recurring schedules.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Button variant="outline" size="sm" asChild>
              <Link to="/payments/settings">Open payments settings</Link>
            </Button>
          </CardContent>
        </Card>
      </div>
    </form>
  );
}
