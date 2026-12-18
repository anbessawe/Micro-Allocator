import { useEffect, useState, type FormEvent } from "react";
import type { ColDef } from "ag-grid-community";
import {
  Download,
  Info,
  RefreshCw,
  TrendingUp,
  Wallet,
} from "lucide-react";
import { useParams } from "react-router-dom";
import { toast } from "sonner";

import { CategoryBreakdownCard } from "@/components/common/CategoryBreakdown";
import { CategoryLeversCard } from "@/components/charts/CategoryLeversCard";
import { PeriodSelect } from "@/components/common/PeriodSelect";
import { StatCard } from "@/components/common/StatCard";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { Field } from "@/components/forms/Field";
import { DataGrid } from "@/components/grid/DataGrid";
import {
  DeleteActionCell,
  dateFormatter,
  moneyFormatter,
  textFormatter,
  type GridActionContext,
} from "@/components/grid/renderers";
import {
  RecurringSchedulesCard,
} from "@/components/recurring/RecurringSchedulesCard";
import {
  ScenarioScheduleEditor,
  scenarioFromRecurring,
  scenarioRequestEntries,
  validateScenarioSchedules,
  type ScenarioScheduleDraft,
} from "@/components/recurring/ScenarioScheduleEditor";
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import {
  formatDate,
  formatMoney,
  isDecimalInRange,
  isIntegerInRange,
  isIsoDateString,
  isNonNegativeDecimal,
  isPositiveDecimal,
  safeErrorMessage,
  todayIsoDate,
  toIsoDateTime,
  validatePositiveAmount,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  Category,
  ForecastScenarioSeries,
  IncomeForecast,
  IncomeForecastPoint,
  IncomeMonthPoint,
  IncomeReport,
  IncomesSettings,
  RecurringEntry,
  Transaction,
} from "@/types";

const monthColumns: ColDef<IncomeMonthPoint>[] = [
  { field: "month", headerName: "Month", maxWidth: 140 },
  { field: "income", headerName: "Income", valueFormatter: moneyFormatter },
];

const TABS = ["report", "forecast", "settings"];

const TAB_DESCRIPTIONS: Record<string, string> = {
  report:
    "Read-only summary of recorded income: totals, category breakdown, monthly series, and the transaction ledger with exports.",
  forecast:
    "Deterministic income projection from saved assumptions; what-if edits here stay temporary until saved.",
  settings:
    "Record one-time income transactions, manage recurring income schedules, and set the assumptions that drive forecasts.",
};

export function IncomesPage() {
  const { tab = "report" } = useParams<{ tab: string }>();
  const active = TABS.includes(tab) ? tab : "report";
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-sm font-medium text-muted-foreground">Section</p>
          <h1 className="text-3xl font-semibold tracking-tight">Incomes</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            {TAB_DESCRIPTIONS[active]}
          </p>
        </div>
        <SectionTabs section="incomes" tab={active} />
      </div>
      {active === "report" && <IncomesReportTab />}
      {active === "forecast" && <IncomesForecastTab />}
      {active === "settings" && <IncomesSettingsTab />}
    </div>
  );
}

function IncomesReportTab() {
  const [days, setDays] = useState(90);
  const report = useAsyncData(
    () => api.get<IncomeReport>(`/api/incomes/report?days=${days}`),
    [days],
  );

  const [busyIds, setBusyIds] = useState<number[]>([]);
  const [exportBusy, setExportBusy] = useState(false);

  async function deleteIncome(id: number) {
    if (!window.confirm("Delete this income transaction?")) return;
    setBusyIds((prev) => [...prev, id]);
    try {
      await api.delete(`/api/tracker/transactions/${id}`);
      toast.success("Income transaction deleted");
      report.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setBusyIds((prev) => prev.filter((item) => item !== id));
    }
  }

  async function exportCsv() {
    setExportBusy(true);
    try {
      await api.download(
        "/api/tracker/export/transactions.csv",
        "transactions.csv",
      );
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setExportBusy(false);
    }
  }

  const data = report.data;
  const transactionColumns: ColDef<Transaction>[] = [
    { field: "date", headerName: "Date", valueFormatter: dateFormatter },
    { field: "description", headerName: "Description", minWidth: 180 },
    { field: "category", headerName: "Category" },
    { field: "subcategory", headerName: "Subcategory", valueFormatter: textFormatter },
    { field: "amount", headerName: "Amount", valueFormatter: moneyFormatter },
    { field: "notes", headerName: "Notes", valueFormatter: textFormatter },
    {
      colId: "actions",
      headerName: "",
      maxWidth: 110,
      sortable: false,
      filter: false,
      resizable: false,
      cellRenderer: DeleteActionCell,
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <PeriodSelect value={days} onChange={setDays} />
          {data && (
            <span className="text-sm text-muted-foreground">
              {formatDate(data.period_start)} – {formatDate(data.period_end)}
            </span>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void exportCsv()}
            disabled={exportBusy}
          >
            <Download className="size-3.5" />
            {exportBusy ? "Exporting…" : "Export CSV"}
          </Button>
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

      {report.loading && !data && (
        <LoadingState label="Loading income report…" />
      )}
      {report.error && <ErrorState message={report.error} onRetry={report.reload} />}

      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="Total income"
              value={formatMoney(data.total_income)}
              hint="Positive-amount transactions in period"
              icon={<Wallet className="size-4" />}
            />
            <StatCard
              label="Income transactions"
              value={String(data.transactions.length)}
              hint="Recorded income entries"
            />
            <StatCard
              label="Income categories"
              value={String(Object.keys(data.income_by_category).length)}
              hint="Categories with recorded income"
            />
            <StatCard
              label="Period"
              value={formatDate(data.period_start)}
              hint={`Through ${formatDate(data.period_end)}`}
            />
          </div>

          <CategoryBreakdownCard
            title="Income by category"
            description="Share of total recorded income in the selected period."
            amounts={data.income_by_category}
            percentages={data.income_percentages}
            emptyMessage="No income recorded in this period."
          />

          <Card>
            <CardHeader>
              <CardTitle>Monthly income</CardTitle>
              <CardDescription>
                Recorded income by calendar month in the selected period.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {data.monthly.length > 0 ? (
                <DataGrid<IncomeMonthPoint>
                  rowData={data.monthly}
                  columnDefs={monthColumns}
                  height={Math.min(320, Math.max(180, 92 + data.monthly.length * 40))}
                  getRowId={({ data: row }) => row.month}
                />
              ) : (
                <EmptyState
                  title="No monthly income yet"
                  description="Add an income transaction to see the monthly series."
                />
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Income transactions</CardTitle>
              <CardDescription>
                Positive-amount transactions in the selected period, newest
                first.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <DataGrid<Transaction>
                rowData={data.transactions}
                columnDefs={transactionColumns}
                height={380}
                emptyMessage="No income transactions in this period."
                context={{ onDelete: (id: number) => void deleteIncome(id), busyIds } satisfies GridActionContext}
                getRowId={({ data: row }) => String(row.id)}
              />
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}

interface IncomeScenario {
  months: string;
  history_months: string;
  monthly_growth_percent: string;
  recurring_monthly_income: string;
  schedules: ScenarioScheduleDraft[];
}

function incomeScenarioFrom(
  settings: IncomesSettings,
  entries: RecurringEntry[],
): IncomeScenario {
  return {
    months: String(settings.forecast_months),
    history_months: String(settings.history_months),
    monthly_growth_percent: settings.monthly_growth_percent,
    recurring_monthly_income: settings.recurring_monthly_income,
    schedules: scenarioFromRecurring(entries),
  };
}

function validateIncomeScenario(scenario: IncomeScenario): string | null {
  if (!isIntegerInRange(scenario.months, 1, 120)) {
    return "Forecast horizon must be a whole number of months between 1 and 120.";
  }
  if (!isIntegerInRange(scenario.history_months, 1, 60)) {
    return "History window must be a whole number of months between 1 and 60.";
  }
  if (!isDecimalInRange(scenario.monthly_growth_percent, "-100", "100")) {
    return "Monthly growth % must be between -100 and 100.";
  }
  if (!isNonNegativeDecimal(scenario.recurring_monthly_income, 2)) {
    return "Recurring monthly income must be a non-negative amount with up to 2 decimals.";
  }
  return validateScenarioSchedules(scenario.schedules);
}

function IncomesForecastTab() {
  const setup = useAsyncData(
    () =>
      Promise.all([
        api.get<IncomesSettings>("/api/incomes/settings"),
        api.get<RecurringEntry[]>("/api/tracker/recurring?kind=income"),
      ]),
    [],
  );
  if (setup.loading && !setup.data) {
    return <LoadingState label="Loading income forecast assumptions…" />;
  }
  if (setup.error && !setup.data) {
    return <ErrorState message={setup.error} onRetry={setup.reload} />;
  }
  if (!setup.data) return null;
  const [savedSettings, savedEntries] = setup.data;
  return (
    <IncomesForecastContent
      savedSettings={savedSettings}
      savedEntries={savedEntries}
      onSettingsSaved={(updated) => setup.setData([updated, savedEntries])}
    />
  );
}

function IncomesForecastContent({
  savedSettings,
  savedEntries,
  onSettingsSaved,
}: {
  savedSettings: IncomesSettings;
  savedEntries: RecurringEntry[];
  onSettingsSaved: (settings: IncomesSettings) => void;
}) {
  const [scenario, setScenario] = useState<IncomeScenario>(() =>
    incomeScenarioFrom(savedSettings, savedEntries),
  );
  const [forecast, setForecast] = useState<IncomeForecast | null>(null);
  const [loading, setLoading] = useState(true);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [saveBusy, setSaveBusy] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    setScenario(incomeScenarioFrom(savedSettings, savedEntries));
  }, [savedSettings, savedEntries]);

  useEffect(() => {
    const validation = validateIncomeScenario(scenario);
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
        .post<IncomeForecast>("/api/incomes/forecast/preview", {
          months: Number.parseInt(scenario.months, 10),
          history_months: Number.parseInt(scenario.history_months, 10),
          monthly_growth_percent: scenario.monthly_growth_percent.trim(),
          recurring_monthly_income: scenario.recurring_monthly_income.trim(),
          recurring_entries: scenarioRequestEntries(scenario.schedules),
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
  }, [scenario]);

  const isDirty =
    scenario.months !== String(savedSettings.forecast_months) ||
    scenario.history_months !== String(savedSettings.history_months) ||
    scenario.monthly_growth_percent !== savedSettings.monthly_growth_percent ||
    scenario.recurring_monthly_income !==
      savedSettings.recurring_monthly_income;

  async function saveAssumptions() {
    const validation = validateIncomeScenario(scenario);
    if (validation) {
      setSaveError(validation);
      return;
    }
    setSaveBusy(true);
    setSaveError(null);
    try {
      const updated = await api.put<IncomesSettings>("/api/incomes/settings", {
        ...savedSettings,
        forecast_months: Number.parseInt(scenario.months, 10),
        history_months: Number.parseInt(scenario.history_months, 10),
        monthly_growth_percent: scenario.monthly_growth_percent.trim(),
        recurring_monthly_income: scenario.recurring_monthly_income.trim(),
      });
      onSettingsSaved(updated);
      toast.success("Income forecast assumptions saved");
    } catch (err) {
      setSaveError(safeErrorMessage(err));
    } finally {
      setSaveBusy(false);
    }
  }

  const lastPoint = forecast?.points[forecast.points.length - 1];

  return (
    <div className="space-y-6">
      <Alert>
        <TrendingUp className="size-4" />
        <AlertTitle>Projection — what-if scenario</AlertTitle>
        <AlertDescription>
          Deterministic estimate, not a guarantee. When recurring schedules
          exist, they drive monthly amounts (with growth applied) and take
          precedence over the recurring monthly override and history average.
          Scenario edits are temporary until saved; saved schedules are managed
          in the Settings tab.
        </AlertDescription>
      </Alert>

      <Card>
        <CardHeader>
          <CardTitle>Scenario assumptions</CardTitle>
          <CardDescription>
            Adjust values to see the projected income effect immediately.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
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
            <Field label="Forecast horizon (months)" htmlFor="inc-months">
              <Input
                id="inc-months"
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
            <Field label="History window (months)" htmlFor="inc-history">
              <Input
                id="inc-history"
                inputMode="numeric"
                value={scenario.history_months}
                onChange={(event) =>
                  setScenario((prev) => ({
                    ...prev,
                    history_months: event.target.value,
                  }))
                }
              />
            </Field>
            <Field
              label="Monthly growth (%)"
              htmlFor="inc-growth"
              hint="-100 to 100"
            >
              <Input
                id="inc-growth"
                inputMode="decimal"
                value={scenario.monthly_growth_percent}
                onChange={(event) =>
                  setScenario((prev) => ({
                    ...prev,
                    monthly_growth_percent: event.target.value,
                  }))
                }
              />
            </Field>
            <Field
              label="Recurring monthly override (USD)"
              htmlFor="inc-override"
              hint="Used only when no schedules exist"
            >
              <Input
                id="inc-override"
                inputMode="decimal"
                value={scenario.recurring_monthly_income}
                onChange={(event) =>
                  setScenario((prev) => ({
                    ...prev,
                    recurring_monthly_income: event.target.value,
                  }))
                }
              />
            </Field>
          </div>

          <div className="space-y-2">
            <div className="flex items-center gap-2 text-sm font-medium">
              <Info className="size-4" />
              Recurring income schedules (what-if)
            </div>
            <ScenarioScheduleEditor
              rows={scenario.schedules}
              onChange={(schedules) =>
                setScenario((prev) => ({ ...prev, schedules }))
              }
              idPrefix="inc-scenario"
            />
          </div>

          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              onClick={() => void saveAssumptions()}
              disabled={saveBusy || !isDirty}
            >
              {saveBusy ? "Saving…" : "Save assumptions"}
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() =>
                setScenario(incomeScenarioFrom(savedSettings, savedEntries))
              }
            >
              Reset to saved
            </Button>
          </div>
        </CardContent>
      </Card>

      {loading && !forecast && (
        <LoadingState label="Calculating income projection…" />
      )}
      {forecast && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="History monthly average"
              value={formatMoney(forecast.history_monthly_average)}
              hint={`Trailing ${forecast.assumptions.history_months} months`}
            />
            <StatCard
              label="Projection basis"
              value={
                forecast.recurring_schedule_count > 0
                  ? `${forecast.recurring_schedule_count} schedule(s)`
                  : isPositiveDecimal(
                        forecast.assumptions.recurring_monthly_income,
                      )
                    ? "Monthly override"
                    : "History average"
              }
              hint={
                forecast.recurring_schedule_count > 0
                  ? "Schedule rows drive the projection"
                  : "No schedules in scenario"
              }
            />
            <StatCard
              label="Projected income at horizon"
              value={formatMoney(lastPoint?.projected_income)}
              hint={lastPoint ? `For ${lastPoint.month}` : undefined}
            />
            <StatCard
              label="Cumulative projected income"
              value={formatMoney(lastPoint?.cumulative_income)}
              hint={`Over ${forecast.points.length} month(s)`}
              tone="positive"
            />
          </div>

          <Card>
            <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
              <div>
                <CardTitle>Monthly income projection</CardTitle>
                <CardDescription>
                  Projected monthly income and cumulative total for each future
                  month.
                </CardDescription>
              </div>
              <Badge variant="outline">
                {forecast.recurring_schedule_count > 0
                  ? "Recurring schedules applied"
                  : "No recurring schedules"}
              </Badge>
            </CardHeader>
            <CardContent>
              <DataGrid<IncomeForecastPoint>
                rowData={forecast.points}
                columnDefs={[
                  { field: "month", headerName: "Month", maxWidth: 130 },
                  {
                    field: "projected_income",
                    headerName: "Projected income",
                    valueFormatter: moneyFormatter,
                  },
                  {
                    field: "cumulative_income",
                    headerName: "Cumulative income",
                    valueFormatter: moneyFormatter,
                  },
                ]}
                height={400}
                loading={loading}
                emptyMessage="No projection months."
              />
            </CardContent>
          </Card>

          <IncomeLeversCard
            savedForecast={forecast}
            months={Number.parseInt(scenario.months, 10)}
            growthPercent={scenario.monthly_growth_percent.trim()}
          />
        </>
      )}
    </div>
  );
}

/**
 * Income playground: per-category levers seeded from the rolling 3-month
 * averages, charted against the saved plan with a timeline slider. The
 * levers replace the monthly income base; growth still applies on top.
 */
function IncomeLeversCard({
  savedForecast,
  months,
  growthPercent,
}: {
  savedForecast: IncomeForecast;
  months: number;
  growthPercent: string;
}) {
  const baseline: ForecastScenarioSeries = {
    key: "saved",
    label: "Saved plan",
    expected_annual_return: "0",
    points: savedForecast.points.map((point) => ({
      month: point.month,
      projected_income: point.projected_income,
      projected_payments: "0",
      projected_gain: "0",
      projected_tax_escrow: "0",
      after_tax_value: "0",
      contributions: "0",
      cumulative_income: point.cumulative_income,
    })),
  };

  async function buildScenario(
    levers: Array<{ category: string; amount: string }>,
  ): Promise<ForecastScenarioSeries[]> {
    const incomeAmounts: Record<string, string> = {};
    for (const lever of levers) {
      incomeAmounts[lever.category] = lever.amount.trim() || "0.00";
    }
    const result = await api.post<IncomeForecast>(
      "/api/incomes/forecast/preview",
      {
        months,
        monthly_growth_percent: growthPercent,
        monthly_amounts: incomeAmounts,
      },
    );
    return [
      {
        key: "what-if",
        label: "What-if",
        expected_annual_return: "0",
        points: result.points.map((point) => ({
          month: point.month,
          projected_income: point.projected_income,
          projected_payments: "0",
          projected_gain: "0",
          projected_tax_escrow: "0",
          after_tax_value: "0",
          contributions: "0",
          cumulative_income: point.cumulative_income,
        })),
      },
    ];
  }

  return (
    <CategoryLeversCard
      kind="income"
      valueKey="projected_income"
      valueLabel="projected income"
      buildScenario={buildScenario}
      baseline={baseline}
      maxHorizon={savedForecast.points.length}
      leversAvailable
    />
  );
}

const DEFAULT_INCOMES_SETTINGS: IncomesSettings = {
  forecast_months: 12,
  history_months: 6,
  monthly_growth_percent: "0.00",
  recurring_monthly_income: "0.00",
};

function IncomesSettingsTab() {
  const state = useAsyncData(
    () => api.get<IncomesSettings>("/api/incomes/settings"),
    [],
  );
  const categories = useAsyncData(
    () => api.get<Category[]>("/api/tracker/categories"),
    [],
  );
  const incomeCategories = (categories.data ?? []).filter(
    (category) => category.is_income,
  );
  const categoryNames = incomeCategories.map((category) => category.name);

  const [form, setForm] = useState({
    date: todayIsoDate(),
    description: "",
    amount: "",
    category: "",
    subcategory: "",
    notes: "",
  });
  const [formError, setFormError] = useState<string | null>(null);
  const [formBusy, setFormBusy] = useState(false);

  useEffect(() => {
    if (form.category === "" && incomeCategories.length > 0) {
      setForm((prev) => ({ ...prev, category: incomeCategories[0].name }));
    }
  }, [incomeCategories, form.category]);

  async function submitIncome(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form.description.trim()) {
      setFormError("Description is required.");
      return;
    }
    const amount = validatePositiveAmount(form.amount);
    if (amount === null) {
      setFormError("Amount must be positive with up to 2 decimals.");
      return;
    }
    if (!form.category) {
      setFormError("Select an income category.");
      return;
    }
    if (!isIsoDateString(form.date)) {
      setFormError("Enter a valid date.");
      return;
    }
    setFormBusy(true);
    setFormError(null);
    try {
      await api.post<Transaction>("/api/tracker/transactions", {
        date: toIsoDateTime(form.date),
        description: form.description.trim(),
        amount,
        category: form.category,
        subcategory: form.subcategory.trim(),
        notes: form.notes.trim(),
        source: "Manual",
      });
      toast.success("Income recorded");
      setForm((prev) => ({
        ...prev,
        description: "",
        amount: "",
        subcategory: "",
        notes: "",
      }));
    } catch (err) {
      setFormError(safeErrorMessage(err));
    } finally {
      setFormBusy(false);
    }
  }

  if (state.loading && !state.data) {
    return <LoadingState label="Loading income settings…" />;
  }
  if (state.error && !state.data) {
    return <ErrorState message={state.error} onRetry={state.reload} />;
  }
  if (!state.data) return null;
  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle>Add income</CardTitle>
          <CardDescription>
            Record a one-time income transaction. Recurring income belongs in
            the Recurring schedules card below this form.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {formError && (
            <Alert variant="destructive" className="mb-4">
              <AlertTitle>Could not add income</AlertTitle>
              <AlertDescription>{formError}</AlertDescription>
            </Alert>
          )}
          <form onSubmit={submitIncome} className="grid gap-4 sm:grid-cols-2">
            <Field label="Date" htmlFor="income-date">
              <Input
                id="income-date"
                type="date"
                value={form.date}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    date: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field label="Amount (USD)" htmlFor="income-amount">
              <Input
                id="income-amount"
                inputMode="decimal"
                placeholder="5000.00"
                value={form.amount}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    amount: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field
              label="Description"
              htmlFor="income-description"
              className="sm:col-span-2"
            >
              <Input
                id="income-description"
                placeholder="Salary"
                value={form.description}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    description: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field label="Category" htmlFor="income-category">
              <Select
                value={form.category}
                onValueChange={(value) =>
                  setForm((prev) => ({ ...prev, category: value }))
                }
                disabled={formBusy || categoryNames.length === 0}
              >
                <SelectTrigger id="income-category">
                  <SelectValue placeholder="Select category" />
                </SelectTrigger>
                <SelectContent>
                  {categoryNames.map((name) => (
                    <SelectItem key={name} value={name}>
                      {name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field label="Subcategory (optional)" htmlFor="income-subcategory">
              <Input
                id="income-subcategory"
                value={form.subcategory}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    subcategory: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field
              label="Notes (optional)"
              htmlFor="income-notes"
              className="sm:col-span-2"
            >
              <Textarea
                id="income-notes"
                rows={2}
                value={form.notes}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    notes: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <div className="sm:col-span-2">
              <Button type="submit" disabled={formBusy || categoryNames.length === 0}>
                {formBusy ? "Recording…" : "Add income"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <RecurringSchedulesCard
        kind="income"
        categoryOptions={categoryNames}
      />

      <IncomesSettingsForm
        initial={state.data}
        onSaved={(updated) => state.setData(updated)}
      />
    </div>
  );
}

function IncomesSettingsForm({
  initial,
  onSaved,
}: {
  initial: IncomesSettings;
  onSaved: (settings: IncomesSettings) => void;
}) {
  const [form, setForm] = useState({
    forecast_months: String(initial.forecast_months),
    history_months: String(initial.history_months),
    monthly_growth_percent: initial.monthly_growth_percent,
    recurring_monthly_income: initial.recurring_monthly_income,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isIntegerInRange(form.forecast_months, 1, 120)) {
      setError("Forecast horizon must be between 1 and 120 months.");
      return;
    }
    if (!isIntegerInRange(form.history_months, 1, 60)) {
      setError("History window must be between 1 and 60 months.");
      return;
    }
    if (!isDecimalInRange(form.monthly_growth_percent, "-100", "100")) {
      setError("Monthly growth % must be between -100 and 100.");
      return;
    }
    if (!isNonNegativeDecimal(form.recurring_monthly_income, 2)) {
      setError(
        "Recurring monthly income must be a non-negative amount with up to 2 decimals.",
      );
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const updated = await api.put<IncomesSettings>("/api/incomes/settings", {
        forecast_months: Number.parseInt(form.forecast_months, 10),
        history_months: Number.parseInt(form.history_months, 10),
        monthly_growth_percent: form.monthly_growth_percent.trim(),
        recurring_monthly_income: form.recurring_monthly_income.trim(),
      });
      onSaved(updated);
      toast.success("Income settings saved");
    } catch (err) {
      setError(safeErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-6">
      <Alert>
        <Info className="size-4" />
        <AlertTitle>Income forecast assumptions</AlertTitle>
        <AlertDescription>
          Saved values drive income forecasts and combined Overall projections.
          Recurring schedules are managed in the Incomes Schedules card above;
          when any schedule exists it takes precedence over the recurring
          monthly override.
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
          <CardTitle>Forecast assumptions</CardTitle>
          <CardDescription>
            Trailing history window, growth, and optional recurring override.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2">
          <Field
            label="Forecast horizon (months)"
            htmlFor="income-set-months"
            hint="1 to 120 months"
          >
            <Input
              id="income-set-months"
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
            label="History window (months)"
            htmlFor="income-set-history"
            hint="1 to 60 months"
          >
            <Input
              id="income-set-history"
              inputMode="numeric"
              value={form.history_months}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  history_months: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Monthly growth (%)"
            htmlFor="income-set-growth"
            hint="-100 to 100 (e.g. 0.50)"
          >
            <Input
              id="income-set-growth"
              inputMode="decimal"
              value={form.monthly_growth_percent}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  monthly_growth_percent: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Recurring monthly income override (USD)"
            htmlFor="income-set-recurring"
            hint="Used when no recurring schedules exist"
          >
            <Input
              id="income-set-recurring"
              inputMode="decimal"
              value={form.recurring_monthly_income}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  recurring_monthly_income: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
        </CardContent>
      </Card>

      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save income settings"}
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={() =>
            setForm({
              forecast_months: String(DEFAULT_INCOMES_SETTINGS.forecast_months),
              history_months: String(DEFAULT_INCOMES_SETTINGS.history_months),
              monthly_growth_percent:
                DEFAULT_INCOMES_SETTINGS.monthly_growth_percent,
              recurring_monthly_income:
                DEFAULT_INCOMES_SETTINGS.recurring_monthly_income,
            })
          }
          disabled={busy}
        >
          Reset to defaults
        </Button>
      </div>
    </form>
  );
}
