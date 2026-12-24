import { useEffect, useMemo, useState } from "react";
import { Info, TrendingUp } from "lucide-react";
import { toast } from "sonner";

import {
  ForecastPlaygroundCard,
  type BaselineBasis,
} from "@/components/charts/ForecastPlaygroundCard";
import { ErrorState, LoadingState } from "@/components/common/States";
import {
  ScenarioScheduleEditor,
  scenarioFromRecurring,
  scenarioRequestEntries,
  validateScenarioSchedules,
  type ScenarioScheduleDraft,
} from "@/components/recurring/ScenarioScheduleEditor";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { DataTable } from "@/components/grid/DataTable";
import { api } from "@/lib/api";
import {
  formatMoney,
  isDecimalInRange,
  isIntegerInRange,
  isNonNegativeDecimal,
  safeErrorMessage,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import {
  overlayCurves,
  toScenarioControls,
  useNamedScenarios,
  useScenarioOverlays,
} from "@/lib/scenarios";
import type {
  ForecastScenarioSeries,
  IncomeForecast,
  IncomeForecastPoint,
  IncomesSettings,
  RecurringEntry,
} from "@/types";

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

export function IncomesForecastTab() {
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

  const named = useNamedScenarios({
    section: "incomes",
    applyScenario: (payload) => {
      const months = payload.months;
      const history_months = payload.history_months;
      const monthly_growth_percent = payload.monthly_growth_percent;
      const recurring_monthly_income = payload.recurring_monthly_income;
      const schedules = payload.schedules;
      if (
        typeof months !== "string" ||
        typeof history_months !== "string" ||
        typeof monthly_growth_percent !== "string" ||
        typeof recurring_monthly_income !== "string" ||
        !Array.isArray(schedules) ||
        !schedules.every(
          (row) =>
            typeof row === "object" &&
            row !== null &&
            typeof (row as ScenarioScheduleDraft).key === "string" &&
            typeof (row as ScenarioScheduleDraft).label === "string" &&
            typeof (row as ScenarioScheduleDraft).amount === "string" &&
            typeof (row as ScenarioScheduleDraft).start_date === "string" &&
            typeof (row as ScenarioScheduleDraft).duration_months === "string" &&
            // Cadence is optional: scenarios saved before the cadence
            // feature default to "monthly" instead of being rejected.
            ((row as ScenarioScheduleDraft).cadence === undefined ||
              typeof (row as ScenarioScheduleDraft).cadence === "string"),
        )
      ) {
        toast.error("Scenario payload is malformed.");
        return false;
      }
      const candidate: IncomeScenario = {
        months,
        history_months,
        monthly_growth_percent,
        recurring_monthly_income,
        schedules: schedules.map((row) => ({
          key: (row as ScenarioScheduleDraft).key,
          label: (row as ScenarioScheduleDraft).label,
          amount: (row as ScenarioScheduleDraft).amount,
          start_date: (row as ScenarioScheduleDraft).start_date,
          duration_months: (row as ScenarioScheduleDraft).duration_months,
          // Saved scenarios created before cadence existed default to
          // monthly, matching the backend's default.
          cadence:
            typeof (row as ScenarioScheduleDraft).cadence === "string"
              ? (row as ScenarioScheduleDraft).cadence
              : "monthly",
        })),
      };
      const validation = validateIncomeScenario(candidate);
      if (validation) {
        toast.error(validation);
        return false;
      }
      setScenario(candidate);
      return true;
    },
  });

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

  const maxHorizon = Math.min(
    Math.max(
      Number.parseInt(scenario.months, 10) || 1,
      savedSettings.forecast_months,
    ),
    120,
  );

  // Saved-scenario overlays: replay toggled scenarios and plot them as
  // extra chart curves with a delta-at-horizon readout.
  const savedOverlays = useScenarioOverlays({
    section: "incomes",
    months: maxHorizon,
  });
  const savedOverlayCurves = useMemo(
    () => overlayCurves(savedOverlays.overlays),
    [savedOverlays],
  );

  const scenarioControls = toScenarioControls(
    named,
    () => ({
      ...scenario,
      schedules: scenario.schedules.map((row) => ({ ...row })),
    }),
    savedOverlays,
  );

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

  const savedCurve: ForecastScenarioSeries | null = forecast
    ? {
        key: "saved",
        label: "Saved plan",
        expected_annual_return: "0",
        points: forecast.points.map((point) => ({
          month: point.month,
          value: point.projected_income,
        })),
      }
    : null;

  async function buildWhatIf(
    levers: Array<{ category: string; amount: string }>,
    basis?: BaselineBasis,
  ): Promise<ForecastScenarioSeries[]> {
    const incomeAmounts: Record<string, string> = {};
    for (const lever of levers) {
      incomeAmounts[lever.category] = lever.amount.trim() || "0.00";
    }
    const result = await api.post<IncomeForecast>(
      "/api/incomes/forecast/preview",
      {
        months: maxHorizon,
        monthly_growth_percent: scenario.monthly_growth_percent.trim(),
        monthly_amounts: incomeAmounts,
        baseline_method: basis?.method ?? "mean",
        baseline_exclude_outliers: basis?.excludeOutliers ?? false,
      },
    );
    return [
      {
        key: "what-if",
        label: "Your what-if",
        expected_annual_return: "0",
        points: result.points.map((point) => ({
          month: point.month,
          value: point.projected_income,
        })),
      },
    ];
  }

  const savedIncome = savedSettings.recurring_monthly_income.trim();

  return (
    <div className="space-y-6">
      <Alert>
        <TrendingUp className="size-4" />
        <AlertTitle>Forecast playground — drag the levers</AlertTitle>
        <AlertDescription>
          Deterministic estimates, not guarantees. Category sliders start at
          each category&apos;s rolling 3-month average; drag them (or the
          growth lever) to see the what-if curve diverge from your saved plan.
          Save assumptions to make a scenario the new plan. Recurring
          schedules (below the levers) drive the saved projection when present.
        </AlertDescription>
      </Alert>

      {(previewError || saveError) && (
        <>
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
        </>
      )}

      <ForecastPlaygroundCard
        title="Income forecast playground"
        description="Sliders for every lever, one chart comparing your what-if against the saved plan."
        baselinesUrl="/api/incomes/category-baselines"
        leversEnabled
        globalLevers={[
          {
            id: "inc-horizon",
            label: "Projection horizon (months)",
            value: scenario.months,
            onChange: (months) =>
              setScenario((prev) => ({ ...prev, months })),
            min: 1,
            max: 120,
            baseline: String(savedSettings.forecast_months),
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                months: String(savedSettings.forecast_months),
              })),
            formatValue: (value) => `${value || "?"} mo`,
          },
          {
            id: "inc-history",
            label: "History window (months)",
            value: scenario.history_months,
            onChange: (history) =>
              setScenario((prev) => ({ ...prev, history_months: history })),
            min: 1,
            max: 60,
            baseline: String(savedSettings.history_months),
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                history_months: String(savedSettings.history_months),
              })),
            formatValue: (value) => `${value || "?"} mo`,
          },
          {
            id: "inc-growth",
            label: "Monthly growth",
            value: scenario.monthly_growth_percent,
            onChange: (growth) =>
              setScenario((prev) => ({ ...prev, monthly_growth_percent: growth })),
            min: -10,
            max: 10,
            step: 0.1,
            baseline: savedSettings.monthly_growth_percent,
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                monthly_growth_percent: savedSettings.monthly_growth_percent,
              })),
            formatValue: (value) => `${value || "?"}% / mo`,
          },
          {
            id: "inc-override",
            label: "Recurring monthly override (USD)",
            value: scenario.recurring_monthly_income,
            onChange: (override) =>
              setScenario((prev) => ({ ...prev, recurring_monthly_income: override })),
            min: 0,
            max: 20000,
            step: 50,
            hint: "Used only when no schedules exist",
            baseline: savedIncome,
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                recurring_monthly_income: savedSettings.recurring_monthly_income,
              })),
          },
        ]}
        extraControls={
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
        }
        valueLabel="income"
        baseline={savedCurve}
        overlays={savedOverlayCurves}
        buildWhatIf={buildWhatIf}
        onSave={() => void saveAssumptions()}
        saveBusy={saveBusy}
        onResetAll={() =>
          setScenario(incomeScenarioFrom(savedSettings, savedEntries))
        }
        isDirty={isDirty}
        maxHorizon={maxHorizon}
        scenarios={scenarioControls}
        table={
          forecast ? (
            <DataTable<IncomeForecastPoint>
              data={forecast.points}
              columns={[
                { id: "month", header: "Month", accessor: (row) => row.month, width: "sm" },
                {
                  id: "projected_income",
                  header: "Projected income",
                  accessor: (row) => row.projected_income,
                  cell: (row) => formatMoney(row.projected_income),
                  width: "sm",
                },
                {
                  id: "cumulative_income",
                  header: "Cumulative income",
                  accessor: (row) => row.cumulative_income,
                  cell: (row) => formatMoney(row.cumulative_income),
                  width: "sm",
                },
              ]}
              height={360}
              loading={loading}
              emptyMessage="No projection months."
              getRowId={(row) => row.month}
            />
          ) : null
        }
      />
    </div>
  );
}