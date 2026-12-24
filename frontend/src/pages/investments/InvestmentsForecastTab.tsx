import { useEffect, useMemo, useState } from "react";
import { Target, TrendingUp } from "lucide-react";
import { toast } from "sonner";

import { ForecastPlaygroundCard } from "@/components/charts/ForecastPlaygroundCard";
import { ErrorState, LoadingState } from "@/components/common/States";
import { StatCard } from "@/components/common/StatCard";
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { api } from "@/lib/api";
import {
  addMoneyStrings,
  formatMoney,
  formatSignedMoney,
  isDecimalInRange,
  isIntegerInRange,
  isNegativeMoneyString,
  isPositiveDecimal,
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
  ForecastScenarios,
  GoalSolve,
  GoalSolveRequest,
  InvestmentForecastPoint,
  InvestmentsForecast,
  InvestmentsSettings,
} from "@/types";

const forecastColumns: DataTableColumn<InvestmentForecastPoint>[] = [
  { id: "month", header: "Month", accessor: (row) => row.month, width: "sm" },
  { id: "contributions", header: "Contribution", accessor: (row) => row.contributions, cell: (row) => formatMoney(row.contributions), width: "sm" },
  {
    id: "swept_surplus",
    header: "Swept surplus",
    accessor: (row) => row.swept_surplus,
    cell: (row) => formatMoney(row.swept_surplus),
    width: "sm",
  },
  {
    id: "projected_dividends",
    header: "Dividends",
    accessor: (row) => row.projected_dividends,
    cell: (row) => formatMoney(row.projected_dividends),
    width: "sm",
  },
  { id: "projected_value", header: "Projected value", accessor: (row) => row.projected_value, cell: (row) => formatMoney(row.projected_value), width: "sm" },
  { id: "projected_gain", header: "Projected gain", accessor: (row) => row.projected_gain, cell: (row) => formatSignedMoney(row.projected_gain), width: "sm" },
  {
    id: "projected_tax_escrow",
    header: "Projected tax escrow",
    accessor: (row) => row.projected_tax_escrow,
    cell: (row) => formatMoney(row.projected_tax_escrow),
    width: "sm",
  },
  { id: "after_tax_value", header: "After-tax value", accessor: (row) => row.after_tax_value, cell: (row) => formatMoney(row.after_tax_value), width: "sm" },
];

interface InvestmentScenario {
  months: string;
  expected_annual_return: string;
  monthly_deposit: string;
  tax_rate: string;
  contribution_months: string;
  dividend_yield: string;
  dividend_tax_rate: string;
  return_convention: "nominal" | "effective";
}

function scenarioFromSettings(settings: InvestmentsSettings): InvestmentScenario {
  return {
    months: String(settings.forecast_months),
    expected_annual_return: settings.expected_annual_return,
    monthly_deposit: settings.monthly_deposit,
    tax_rate: settings.tax_rate,
    contribution_months: String(settings.contribution_months),
    dividend_yield: settings.dividend_yield ?? "0.00",
    dividend_tax_rate: settings.dividend_tax_rate ?? "0.15",
    return_convention: settings.return_convention ?? "nominal",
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
  if (!isDecimalInRange(scenario.dividend_yield, "0", "1")) {
    return "Dividend yield must be between 0 and 1 (e.g. 0.015).";
  }
  if (!isDecimalInRange(scenario.dividend_tax_rate, "0", "1")) {
    return "Dividend tax rate must be between 0 and 1 (e.g. 0.15).";
  }
  if (
    scenario.return_convention !== "nominal" &&
    scenario.return_convention !== "effective"
  ) {
    return "Return convention must be nominal or effective.";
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
        dividend_yield:
          typeof payload.dividend_yield === "string"
            ? payload.dividend_yield
            : "0.00",
        dividend_tax_rate:
          typeof payload.dividend_tax_rate === "string"
            ? payload.dividend_tax_rate
            : "0.15",
        return_convention:
          payload.return_convention === "effective" ? "effective" : "nominal",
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
          dividend_yield: scenario.dividend_yield.trim(),
          dividend_tax_rate: scenario.dividend_tax_rate.trim(),
          return_convention: scenario.return_convention,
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
    scenario.dividend_yield,
    scenario.dividend_tax_rate,
    scenario.return_convention,
  ]);

  const isDirty =
    scenario.months !== String(savedSettings.forecast_months) ||
    scenario.expected_annual_return !== savedSettings.expected_annual_return ||
    scenario.monthly_deposit !== savedSettings.monthly_deposit ||
    scenario.tax_rate !== savedSettings.tax_rate ||
    scenario.contribution_months !== String(savedSettings.contribution_months) ||
    scenario.dividend_yield !== (savedSettings.dividend_yield ?? "0.00") ||
    scenario.dividend_tax_rate !== (savedSettings.dividend_tax_rate ?? "0.15") ||
    scenario.return_convention !== (savedSettings.return_convention ?? "nominal");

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
        dividend_yield: scenario.dividend_yield.trim(),
        dividend_tax_rate: scenario.dividend_tax_rate.trim(),
        return_convention: scenario.return_convention,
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

  // Saved-scenario overlays: replay toggled scenarios through the goal
  // endpoint and plot them as extra chart curves with a delta readout.
  const savedOverlays = useScenarioOverlays({
    section: "investments",
    months: maxHorizon,
  });
  const savedOverlayCurves = useMemo(
    () => overlayCurves(savedOverlays.overlays ?? []),
    [savedOverlays],
  );

  const scenarioControls = toScenarioControls(
    named,
    () => ({ ...scenario }),
    savedOverlays,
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
    if (!data) return savedOverlayCurves;
    const spread = data.scenarios
      .filter((item) => item.key !== "current")
      .map((item) => ({
        key: item.key,
        label: item.label,
        note: `${(Number(item.expected_annual_return) * 100).toFixed(1)}%/yr`,
        points: item.points,
      }));
    return [...spread, ...savedOverlayCurves];
  }, [scenarios.data, savedOverlayCurves]);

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
          {
            id: "inv-dividend-yield",
            label: "Dividend yield",
            value: scenario.dividend_yield,
            onChange: (value: string) =>
              setScenario((prev) => ({ ...prev, dividend_yield: value })),
            min: 0,
            max: 0.1,
            step: 0.001,
            baseline: savedSettings.dividend_yield ?? "0.00",
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                dividend_yield: savedSettings.dividend_yield ?? "0.00",
              })),
            formatValue: (value: string) =>
              `${(Number(value || 0) * 100).toFixed(1)}% / yr`,
          },
          {
            id: "inv-dividend-tax",
            label: "Dividend tax rate",
            value: scenario.dividend_tax_rate,
            onChange: (value: string) =>
              setScenario((prev) => ({ ...prev, dividend_tax_rate: value })),
            min: 0,
            max: 0.5,
            step: 0.01,
            baseline: savedSettings.dividend_tax_rate ?? "0.15",
            onReset: () =>
              setScenario((prev) => ({
                ...prev,
                dividend_tax_rate: savedSettings.dividend_tax_rate ?? "0.15",
              })),
            formatValue: (value: string) =>
              `${(Number(value || 0) * 100).toFixed(0)}%`,
          },
        ]}
        extraControls={
          <div className="flex flex-wrap items-center gap-2">
            <Label htmlFor="inv-return-convention" className="text-sm">
              Return convention
            </Label>
            <Select
              value={scenario.return_convention}
              onValueChange={(value) =>
                setScenario((prev) => ({
                  ...prev,
                  return_convention: value as "nominal" | "effective",
                }))
              }
            >
              <SelectTrigger
                id="inv-return-convention"
                className="h-8 w-48"
                aria-label="Return convention"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="nominal">
                  Nominal (APR / 12 monthly)
                </SelectItem>
                <SelectItem value="effective">
                  Effective annual
                </SelectItem>
              </SelectContent>
            </Select>
            <span className="text-xs text-muted-foreground">
              Nominal compounds the APR monthly; effective converts an annual
              effective rate to its monthly equivalent.
            </span>
          </div>
        }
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
        deflate={{
          monthlyRatePercent: savedSettings.dividend_yield?.trim() || "0.00",
          label: "Show portfolio value in today's dollars",
        }}
        table={
          forecast ? (
            <DataTable<InvestmentForecastPoint>
              data={forecast.points}
              columns={forecastColumns}
              height={360}
              loading={loading}
              emptyMessage="No projection months."
              getRowId={(row) => row.month}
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
              isNegativeMoneyString(lastPoint?.projected_gain)
                ? "negative"
                : "positive"
            }
          />
          <StatCard
            label="After-tax value at horizon"
            value={formatMoney(lastPoint?.after_tax_value)}
            hint={`Tax escrow ${formatMoney(lastPoint?.projected_tax_escrow)}`}
          />
          {Number(forecast.assumptions.dividend_yield ?? "0") > 0 ? (
            <StatCard
              label="Projected dividends"
              value={formatMoney(forecast.dividend_total)}
              hint={`Dividend tax ${(Number(forecast.assumptions.dividend_tax_rate ?? "0") * 100).toFixed(0)}%`}
            />
          ) : null}
        </div>
      ) : null}

      <GoalSolverCard savedSettings={savedSettings} />
    </div>
  );
}

/**
 * Compact inverse-forecast card: solve the deposit, return or month count
 * that reaches a target portfolio value under the saved assumptions.
 */
function GoalSolverCard({
  savedSettings,
}: {
  savedSettings: InvestmentsSettings;
}) {
  const [mode, setMode] = useState<"value" | "deposit" | "return">("value");
  const [targetValue, setTargetValue] = useState("");
  const [horizonMonths, setHorizonMonths] = useState(
    String(savedSettings.forecast_months),
  );
  const [result, setResult] = useState<GoalSolve | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function solve() {
    setBusy(true);
    setError(null);
    try {
      const request: GoalSolveRequest = {};
      const months = Number.parseInt(horizonMonths, 10);
      if (Number.isFinite(months) && months >= 1 && months <= 120) {
        request.horizon_months = months;
      }
      if (mode === "value") {
        if (!isDecimalInRange(targetValue, "0", "100000000")) {
          setError("Target value must be between 0 and 100,000,000.");
          setBusy(false);
          return;
        }
        request.target_value = targetValue.trim();
      } else if (mode === "deposit") {
        if (!isDecimalInRange(targetValue, "0", "100000000")) {
          setError("Target value must be between 0 and 100,000,000.");
          setBusy(false);
          return;
        }
        request.target_value = targetValue.trim();
        request.target_deposit = "0.00";
      } else {
        if (!isDecimalInRange(targetValue, "0", "100000000")) {
          setError("Target value must be between 0 and 100,000,000.");
          setBusy(false);
          return;
        }
        request.target_value = targetValue.trim();
        request.target_return =
          savedSettings.expected_annual_return.trim() || "0.00";
      }
      const solved = await api.post<GoalSolve>("/api/investments/goal", request);
      setResult(solved);
    } catch (err) {
      setError(safeErrorMessage(err));
      setResult(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Target className="size-4" />
          Goal solver
        </CardTitle>
        <CardDescription>
          Solve the deposit, return or month count that reaches a target
          portfolio value under the saved assumptions.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-center gap-2">
          {(["value", "deposit", "return"] as const).map((option) => (
            <Button
              key={option}
              type="button"
              size="sm"
              variant={mode === option ? "default" : "outline"}
              aria-pressed={mode === option}
              onClick={() => setMode(option)}
              disabled={busy}
            >
              {option === "value"
                ? "Needed return"
                : option === "deposit"
                  ? "Needed deposit"
                  : "Months to goal"}
            </Button>
          ))}
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="space-y-2">
            <Label htmlFor="goal-target">Target portfolio value (USD)</Label>
            <Input
              id="goal-target"
              inputMode="decimal"
              value={targetValue}
              placeholder="e.g. 100000.00"
              onChange={(event) => setTargetValue(event.target.value)}
              disabled={busy}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="goal-horizon">Horizon (months)</Label>
            <Input
              id="goal-horizon"
              inputMode="numeric"
              value={horizonMonths}
              onChange={(event) => setHorizonMonths(event.target.value)}
              disabled={busy}
            />
          </div>
        </div>
        <Button type="button" onClick={() => void solve()} disabled={busy}>
          {busy ? "Solving…" : "Solve"}
        </Button>
        {error ? (
          <Alert variant="destructive">
            <AlertTitle>Could not solve the goal</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : null}
        {result ? (
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="Solved annual return"
              value={
                result.solved_return !== null
                  ? `${(Number(result.solved_return) * 100).toFixed(2)}% / yr`
                  : "—"
              }
              hint="At the saved monthly deposit"
            />
            <StatCard
              label="Solved monthly deposit"
              value={
                result.solved_deposit !== null
                  ? formatMoney(result.solved_deposit)
                  : "—"
              }
              hint="At the saved annual return"
            />
            <StatCard
              label="Months to goal"
              value={
                result.months_to_goal !== null
                  ? `${result.months_to_goal} month(s)`
                  : "—"
              }
              hint={
                result.month_label
                  ? `Goal reached: ${result.month_label}`
                  : undefined
              }
            />
            <StatCard
              label="Projected value"
              value={
                result.achieved_value !== null
                  ? formatMoney(result.achieved_value)
                  : "—"
              }
              hint={result.detail}
            />
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
