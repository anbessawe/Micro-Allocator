import { useEffect, useMemo, useState } from "react";
import type { ColDef } from "ag-grid-community";
import { TrendingUp } from "lucide-react";
import { toast } from "sonner";

import { ForecastPlaygroundCard } from "@/components/charts/ForecastPlaygroundCard";
import { ErrorState, LoadingState } from "@/components/common/States";
import { StatCard } from "@/components/common/StatCard";
import { DataGrid } from "@/components/grid/DataGrid";
import { moneyFormatter, signedMoneyFormatter } from "@/components/grid/renderers";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { api } from "@/lib/api";
import {
  addMoneyStrings,
  formatMoney,
  isDecimalInRange,
  isIntegerInRange,
  isPositiveDecimal,
  safeErrorMessage,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { toScenarioControls, useNamedScenarios } from "@/lib/scenarios";
import type {
  ForecastScenarioSeries,
  ForecastScenarios,
  InvestmentForecastPoint,
  InvestmentsForecast,
  InvestmentsSettings,
} from "@/types";

const forecastColumns: ColDef<InvestmentForecastPoint>[] = [
  { field: "month", headerName: "Month", maxWidth: 120 },
  { field: "contributions", headerName: "Contribution", valueFormatter: moneyFormatter },
  {
    field: "swept_surplus",
    headerName: "Swept surplus",
    valueFormatter: moneyFormatter,
  },
  { field: "projected_value", headerName: "Projected value", valueFormatter: moneyFormatter },
  { field: "projected_gain", headerName: "Projected gain", valueFormatter: signedMoneyFormatter },
  {
    field: "projected_tax_escrow",
    headerName: "Projected tax escrow",
    valueFormatter: moneyFormatter,
  },
  { field: "after_tax_value", headerName: "After-tax value", valueFormatter: moneyFormatter },
];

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

export function InvestmentsForecastTab() {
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
  const scenarios = useAsyncData(
    () => api.get<ForecastScenarios>("/api/investments/forecast/scenarios"),
    [],
  );

  const named = useNamedScenarios({
    section: "investments",
    applyScenario: (payload) => {
      const months = payload.months;
      const expected_annual_return = payload.expected_annual_return;
      const monthly_deposit = payload.monthly_deposit;
      const tax_rate = payload.tax_rate;
      const contribution_months = payload.contribution_months;
      if (
        typeof months !== "string" ||
        typeof expected_annual_return !== "string" ||
        typeof monthly_deposit !== "string" ||
        typeof tax_rate !== "string" ||
        typeof contribution_months !== "string"
      ) {
        toast.error("Scenario payload is malformed.");
        return false;
      }
      const candidate: InvestmentScenario = {
        months,
        expected_annual_return,
        monthly_deposit,
        tax_rate,
        contribution_months,
      };
      const validation = validateScenario(candidate);
      if (validation) {
        toast.error(validation);
        return false;
      }
      setScenario(candidate);
      return true;
    },
  });

  const scenarioControls = toScenarioControls(named, () => ({ ...scenario }));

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

  const maxHorizon = Math.min(
    Math.max(
      Number.parseInt(scenario.months, 10) || 1,
      savedSettings.forecast_months,
    ),
    120,
  );

  const savedCurve: ForecastScenarioSeries | null = forecast
    ? {
        key: "saved",
        label: "Saved plan",
        expected_annual_return: savedSettings.expected_annual_return,
        points: forecast.points.map((point) => ({
          month: point.month,
          value: point.projected_value,
        })),
      }
    : null;

  // The ±2-point and no-growth comparison curves become toggleable overlays
  // on the single playground chart instead of a separate card.
  const scenarioOverlays = useMemo(() => {
    const data = scenarios.data;
    if (!data) return [];
    return data.scenarios
      .filter((item) => item.key !== "current")
      .map((item) => ({
        key: item.key,
        label: item.label,
        note: `${(Number(item.expected_annual_return) * 100).toFixed(1)}%/yr`,
        points: item.points,
      }));
  }, [scenarios.data]);

  async function buildWhatIf(): Promise<ForecastScenarioSeries[]> {
    if (!forecast) return [];
    return [
      {
        key: "what-if",
        label: "Your what-if",
        expected_annual_return: "0",
        points: forecast.points.map((point) => ({
          month: point.month,
          value: point.projected_value,
        })),
      },
    ];
  }

  return (
    <div className="space-y-6">
      <Alert>
        <TrendingUp className="size-4" />
        <AlertTitle>Forecast playground — drag the levers</AlertTitle>
        <AlertDescription>
          Deterministic estimates, not guarantees. Drag return, deposit,
          duration or tax to see the what-if curve diverge from your saved
          plan; toggle the scenario badges to compare ±2-point and no-growth
          projections on the same chart. Save assumptions to make a scenario
          the new plan. Contribution duration 0 means every month in the
          horizon.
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
        title="Investment forecast playground"
        description="Sliders for every lever, one chart comparing your what-if against the saved plan plus toggleable scenario curves."
        globalLevers={[
          {
            id: "inv-horizon",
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
            id: "inv-return",
            label: "Expected annual return",
            value: scenario.expected_annual_return,
            onChange: (value: string) =>
              setScenario((prev) => ({ ...prev, expected_annual_return: value })),
            min: 0,
            max: 0.3,
            step: 0.005,
            baseline: savedSettings.expected_annual_return,
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                expected_annual_return: savedSettings.expected_annual_return,
              })),
            formatValue: (value: string) =>
              `${(Number(value || 0) * 100).toFixed(1)}% / yr`,
          },
          {
            id: "inv-deposit",
            label: "Monthly deposit (USD)",
            value: scenario.monthly_deposit,
            onChange: (value: string) =>
              setScenario((prev) => ({ ...prev, monthly_deposit: value })),
            min: 0,
            max: 2000,
            step: 5,
            baseline: savedSettings.monthly_deposit,
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                monthly_deposit: savedSettings.monthly_deposit,
              })),
          },
          {
            id: "inv-duration",
            label: "Contribution duration (months)",
            value: scenario.contribution_months,
            onChange: (value: string) =>
              setScenario((prev) => ({ ...prev, contribution_months: value })),
            min: 0,
            max: 120,
            baseline: String(savedSettings.contribution_months),
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                contribution_months: String(savedSettings.contribution_months),
              })),
            formatValue: (value: string) =>
              value === "0" ? "whole horizon" : `${value || "?"} mo`,
          },
          {
            id: "inv-tax",
            label: "Tax rate",
            value: scenario.tax_rate,
            onChange: (value: string) =>
              setScenario((prev) => ({ ...prev, tax_rate: value })),
            min: 0,
            max: 0.5,
            step: 0.01,
            baseline: savedSettings.tax_rate,
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                tax_rate: savedSettings.tax_rate,
              })),
            formatValue: (value: string) =>
              `${(Number(value || 0) * 100).toFixed(0)}%`,
          },
        ]}
        valueLabel="portfolio value"
        baseline={savedCurve}
        overlays={scenarioOverlays}
        buildWhatIf={buildWhatIf}
        onSave={() => void saveScenario()}
        saveBusy={saveBusy}
        onResetAll={() => setScenario(scenarioFromSettings(savedSettings))}
        isDirty={isDirty}
        maxHorizon={maxHorizon}
        scenarios={scenarioControls}
        table={
          forecast ? (
            <DataGrid<InvestmentForecastPoint>
              rowData={forecast.points}
              columnDefs={forecastColumns}
              height={360}
              loading={loading}
              emptyMessage="No projection months."
            />
          ) : null
        }
      />

      {forecast ? (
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
      ) : null}
    </div>
  );
}
