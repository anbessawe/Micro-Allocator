import { useEffect, useMemo, useState } from "react";
import { Info, TrendingUp } from "lucide-react";
import { toast } from "sonner";

import {
  ForecastPlaygroundCard,
  type BaselineBasis,
} from "@/components/charts/ForecastPlaygroundCard";
import { ErrorState, LoadingState } from "@/components/common/States";
import { DataTable } from "@/components/grid/DataTable";
import {
  ScenarioScheduleEditor,
  scenarioFromRecurring,
  scenarioRequestEntries,
  validateScenarioSchedules,
  type ScenarioScheduleDraft,
} from "@/components/recurring/ScenarioScheduleEditor";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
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
  PaymentForecast,
  PaymentForecastPoint,
  PaymentsSettings,
  RecurringEntry,
} from "@/types";

interface PaymentScenario {
  months: string;
  history_months: string;
  monthly_inflation_percent: string;
  recurring_monthly_payments: string;
  schedules: ScenarioScheduleDraft[];
}

function paymentScenarioFrom(
  settings: PaymentsSettings,
  entries: RecurringEntry[],
): PaymentScenario {
  return {
    months: String(settings.forecast_months),
    history_months: String(settings.history_months),
    monthly_inflation_percent: settings.monthly_inflation_percent,
    recurring_monthly_payments: settings.recurring_monthly_payments,
    schedules: scenarioFromRecurring(entries),
  };
}

function validatePaymentScenario(scenario: PaymentScenario): string | null {
  if (!isIntegerInRange(scenario.months, 1, 120)) {
    return "Forecast horizon must be a whole number of months between 1 and 120.";
  }
  if (!isIntegerInRange(scenario.history_months, 1, 60)) {
    return "History window must be a whole number of months between 1 and 60.";
  }
  if (!isDecimalInRange(scenario.monthly_inflation_percent, "-100", "100")) {
    return "Monthly inflation % must be between -100 and 100.";
  }
  if (!isNonNegativeDecimal(scenario.recurring_monthly_payments, 2)) {
    return "Recurring monthly payments must be a non-negative amount with up to 2 decimals.";
  }
  return validateScenarioSchedules(scenario.schedules);
}

export function PaymentsForecastTab() {
  const setup = useAsyncData(
    () =>
      Promise.all([
        api.get<PaymentsSettings>("/api/payments/settings"),
        api.get<RecurringEntry[]>("/api/tracker/recurring?kind=payment"),
      ]),
    [],
  );
  if (setup.loading && !setup.data) {
    return <LoadingState label="Loading payment forecast assumptions…" />;
  }
  if (setup.error && !setup.data) {
    return <ErrorState message={setup.error} onRetry={setup.reload} />;
  }
  if (!setup.data) return null;
  const [savedSettings, savedEntries] = setup.data;
  return (
    <PaymentsForecastContent
      savedSettings={savedSettings}
      savedEntries={savedEntries}
      onSettingsSaved={(updated) => setup.setData([updated, savedEntries])}
    />
  );
}

function PaymentsForecastContent({
  savedSettings,
  savedEntries,
  onSettingsSaved,
}: {
  savedSettings: PaymentsSettings;
  savedEntries: RecurringEntry[];
  onSettingsSaved: (settings: PaymentsSettings) => void;
}) {
  const [scenario, setScenario] = useState<PaymentScenario>(() =>
    paymentScenarioFrom(savedSettings, savedEntries),
  );
  const [forecast, setForecast] = useState<PaymentForecast | null>(null);
  const [loading, setLoading] = useState(true);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [saveBusy, setSaveBusy] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const named = useNamedScenarios({
    section: "payments",
    applyScenario: (payload) => {
      const months = payload.months;
      const history_months = payload.history_months;
      const monthly_inflation_percent = payload.monthly_inflation_percent;
      const recurring_monthly_payments = payload.recurring_monthly_payments;
      const schedules = payload.schedules;
      if (
        typeof months !== "string" ||
        typeof history_months !== "string" ||
        typeof monthly_inflation_percent !== "string" ||
        typeof recurring_monthly_payments !== "string" ||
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
      const candidate: PaymentScenario = {
        months,
        history_months,
        monthly_inflation_percent,
        recurring_monthly_payments,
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
      const validation = validatePaymentScenario(candidate);
      if (validation) {
        toast.error(validation);
        return false;
      }
      setScenario(candidate);
      return true;
    },
  });

  useEffect(() => {
    setScenario(paymentScenarioFrom(savedSettings, savedEntries));
  }, [savedSettings, savedEntries]);

  useEffect(() => {
    const validation = validatePaymentScenario(scenario);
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
        .post<PaymentForecast>("/api/payments/forecast/preview", {
          months: Number.parseInt(scenario.months, 10),
          history_months: Number.parseInt(scenario.history_months, 10),
          monthly_inflation_percent: scenario.monthly_inflation_percent.trim(),
          recurring_monthly_payments: scenario.recurring_monthly_payments.trim(),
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
    scenario.monthly_inflation_percent !==
      savedSettings.monthly_inflation_percent ||
    scenario.recurring_monthly_payments !==
      savedSettings.recurring_monthly_payments;

  async function saveAssumptions() {
    const validation = validatePaymentScenario(scenario);
    if (validation) {
      setSaveError(validation);
      return;
    }
    setSaveBusy(true);
    setSaveError(null);
    try {
      const updated = await api.put<PaymentsSettings>("/api/payments/settings", {
        ...savedSettings,
        forecast_months: Number.parseInt(scenario.months, 10),
        history_months: Number.parseInt(scenario.history_months, 10),
        monthly_inflation_percent: scenario.monthly_inflation_percent.trim(),
        recurring_monthly_payments: scenario.recurring_monthly_payments.trim(),
      });
      onSettingsSaved(updated);
      toast.success("Payment forecast assumptions saved");
    } catch (err) {
      setSaveError(safeErrorMessage(err));
    } finally {
      setSaveBusy(false);
    }
  }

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
    section: "payments",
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

  const savedCurve: ForecastScenarioSeries | null = forecast
    ? {
        key: "saved",
        label: "Saved plan",
        expected_annual_return: "0",
        points: forecast.points.map((point) => ({
          month: point.month,
          value: point.projected_payments,
        })),
      }
    : null;

  async function buildWhatIf(
    levers: Array<{ category: string; amount: string }>,
    basis?: BaselineBasis,
  ): Promise<ForecastScenarioSeries[]> {
    const paymentAmounts: Record<string, string> = {};
    for (const lever of levers) {
      paymentAmounts[lever.category] = lever.amount.trim() || "0.00";
    }
    const result = await api.post<PaymentForecast>(
      "/api/payments/forecast/preview",
      {
        months: maxHorizon,
        monthly_inflation_percent: scenario.monthly_inflation_percent.trim(),
        monthly_amounts: paymentAmounts,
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
          value: point.projected_payments,
        })),
      },
    ];
  }

  const savedOverride = savedSettings.recurring_monthly_payments.trim();

  return (
    <div className="space-y-6">
      <Alert>
        <TrendingUp className="size-4" />
        <AlertTitle>Forecast playground — drag the levers</AlertTitle>
        <AlertDescription>
          Deterministic estimates, not guarantees. Category sliders start at
          each category&apos;s rolling 3-month average; drag them (or the
          inflation lever) to see the what-if curve diverge from your saved
          plan. Save assumptions to make a scenario the new plan. Recurring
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
        title="Payment forecast playground"
        description="Sliders for every lever, one chart comparing your what-if against the saved plan."
        baselinesUrl="/api/payments/category-baselines"
        leversEnabled
        globalLevers={[
          {
            id: "pay-horizon",
            label: "Projection horizon (months)",
            value: scenario.months,
            onChange: (months: string) =>
              setScenario((prev) => ({ ...prev, months })),
            min: 1,
            max: 120,
            baseline: String(savedSettings.forecast_months),
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                months: String(savedSettings.forecast_months),
              })),
            formatValue: (value: string) => `${value || "?"} mo`,
          },
          {
            id: "pay-history",
            label: "History window (months)",
            value: scenario.history_months,
            onChange: (history: string) =>
              setScenario((prev) => ({ ...prev, history_months: history })),
            min: 1,
            max: 60,
            baseline: String(savedSettings.history_months),
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                history_months: String(savedSettings.history_months),
              })),
            formatValue: (value: string) => `${value || "?"} mo`,
          },
          {
            id: "pay-inflation",
            label: "Monthly inflation",
            value: scenario.monthly_inflation_percent,
            onChange: (inflation: string) =>
              setScenario((prev) => ({
                ...prev,
                monthly_inflation_percent: inflation,
              })),
            min: -10,
            max: 10,
            step: 0.1,
            baseline: savedSettings.monthly_inflation_percent,
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                monthly_inflation_percent: savedSettings.monthly_inflation_percent,
              })),
            formatValue: (value: string) => `${value || "?"}% / mo`,
          },
          {
            id: "pay-override",
            label: "Recurring monthly override (USD)",
            value: scenario.recurring_monthly_payments,
            onChange: (override: string) =>
              setScenario((prev) => ({
                ...prev,
                recurring_monthly_payments: override,
              })),
            min: 0,
            max: 20000,
            step: 50,
            hint: "Used only when no schedules exist",
            baseline: savedOverride,
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                recurring_monthly_payments: savedSettings.recurring_monthly_payments,
              })),
          },
        ]}
        extraControls={
          <div className="space-y-2">
            <div className="flex items-center gap-2 text-sm font-medium">
              <Info className="size-4" />
              Recurring payment schedules (what-if)
            </div>
            <ScenarioScheduleEditor
              rows={scenario.schedules}
              onChange={(schedules) =>
                setScenario((prev) => ({ ...prev, schedules }))
              }
              idPrefix="pay-scenario"
            />
          </div>
        }
        valueLabel="payments"
        baseline={savedCurve}
        overlays={savedOverlayCurves}
        buildWhatIf={buildWhatIf}
        onSave={() => void saveAssumptions()}
        saveBusy={saveBusy}
        onResetAll={() =>
          setScenario(paymentScenarioFrom(savedSettings, savedEntries))
        }
        isDirty={isDirty}
        maxHorizon={maxHorizon}
        scenarios={scenarioControls}
        deflate={{
          monthlyRatePercent:
            scenario.monthly_inflation_percent.trim() || "0.00",
          label: "Show payments in today's dollars",
        }}
        table={
          forecast ? (
            <DataTable<PaymentForecastPoint>
              data={forecast.points}
              columns={[
                { id: "month", header: "Month", accessor: (row) => row.month, width: "sm" },
                {
                  id: "projected_payments",
                  header: "Projected payments",
                  accessor: (row) => row.projected_payments,
                  cell: (row) => formatMoney(row.projected_payments),
                  width: "sm",
                },
                {
                  id: "cumulative_payments",
                  header: "Cumulative payments",
                  accessor: (row) => row.cumulative_payments,
                  cell: (row) => formatMoney(row.cumulative_payments),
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
