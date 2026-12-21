import { useEffect, useMemo, useState, type ReactNode } from "react";

import { MultiLineChart, TimelineSlider } from "@/components/charts/MultiLineChart";
import { ScenarioBar } from "@/components/scenarios/ScenarioBar";
import { SliderField } from "@/components/forms/SliderField";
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
import { ErrorState, LoadingState } from "@/components/common/States";
import { categoryBaselinesUrl } from "@/lib/baselines";
import { deflateMoneyCurve } from "@/lib/deflate";
import { formatMoney, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { api } from "@/lib/api";
import type { ScenarioControls } from "@/lib/scenarios";
import type {
  BaselineMethod,
  CategoryBaselines,
  ForecastScenarioPoint,
  ForecastScenarioSeries,
} from "@/types";

export interface CategoryLever {
  category: string;
  amount: string;
}

/** One global (non-category) lever rendered above the category sliders. */
export interface GlobalLever {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  min: number;
  max: number;
  step?: number;
  hint?: string;
  /** Saved baseline; enables the per-lever reset affordance. */
  baseline?: string;
  onReset?: () => void;
  formatValue?: (value: string) => string;
}

/** A toggleable comparison curve (e.g. Investments ±2pt scenarios). */
export interface OverlayCurve {
  key: string;
  label: string;
  note?: string;
  points: ForecastScenarioPoint[];
}

/** The playground's baseline basis, passed through to buildWhatIf. */
export interface BaselineBasis {
  method: BaselineMethod;
  excludeOutliers: boolean;
}

export interface ForecastPlaygroundCardProps {
  title?: string;
  description: string;
  /** Endpoint for category baselines; omit when there are no categories. */
  baselinesUrl?: string;
  /** Renders the per-category levers from the fetched baselines. */
  leversEnabled?: boolean;
  /** Extra levers (growth %, return, deposit...) rendered above categories. */
  globalLevers?: GlobalLever[];
  /** Extra controls (schedule editors, toggles) rendered under the levers. */
  extraControls?: ReactNode;
  /** Human label for the plotted metric (chart aria label + table summary). */
  valueLabel: string;
  /** Baseline (saved plan) curve. */
  baseline: ForecastScenarioSeries | null;
  /** Optional toggleable comparison curves (scenario presets). */
  overlays?: OverlayCurve[];
  /** Build the what-if curve from the current lever state. */
  buildWhatIf: (
    levers: CategoryLever[],
    basis?: BaselineBasis,
  ) => Promise<ForecastScenarioSeries[]>;
  /** Optional named-scenario controls (save/apply/delete saved what-ifs). */
  scenarios?: ScenarioControls;
  /** Saves the current scenario as the new plan (the primary action). */
  onSave?: () => void;
  saveBusy?: boolean;
  /** Restores every lever to its saved value. */
  onResetAll?: () => void;
  /** True when any lever differs from saved; gates the Save button. */
  isDirty?: boolean;
  maxHorizon: number;
  /** Monthly projection table rendered collapsed beneath the chart. */
  table?: ReactNode;
  /**
   * Enables the today's-dollars toggle. When provided, the card renders a
   * checkbox that deflates every plotted curve at the given monthly rate so
   * the chart shows real purchasing power. Pure presentation: the tables
   * keep the nominal values.
   */
  deflate?: {
    /** Monthly inflation rate as a decimal string (e.g. "0.02" = 2%/mo). */
    monthlyRatePercent: string;
    label?: string;
  };
}

const moneyFormat = (value: string) => formatMoney(value);

/**
 * The unified forecast playground: sliders for every lever, ONE chart
 * comparing the saved plan against the what-if (plus optional toggleable
 * scenario overlays), a timeline slider, and a collapsed detail table.
 * Controls, chart and table live in a single card so the eye never bounces.
 */
export function ForecastPlaygroundCard({
  title = "Forecast playground",
  description,
  baselinesUrl,
  leversEnabled = false,
  globalLevers = [],
  extraControls,
  valueLabel,
  baseline,
  overlays = [],
  scenarios,
  buildWhatIf,
  onSave,
  saveBusy = false,
  onResetAll,
  isDirty = false,
  maxHorizon,
  table,
  deflate,
}: ForecastPlaygroundCardProps) {
  const [baselineMethod, setBaselineMethod] = useState<BaselineMethod>("mean");
  const [excludeOutliers, setExcludeOutliers] = useState(false);

  const baselines = useAsyncData<CategoryBaselines | null>(
    () =>
      baselinesUrl
        ? api.get<CategoryBaselines>(
            categoryBaselinesUrl(baselinesUrl, baselineMethod, excludeOutliers),
          )
        : Promise.resolve(null),
    [baselinesUrl, baselineMethod, excludeOutliers],
  );

  const seeded = useMemo<CategoryLever[]>(() => {
    const categories = baselines.data?.categories ?? {};
    return Object.entries(categories)
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([category, amount]) => ({ category, amount: String(amount) }));
  }, [baselines.data]);

  const [leverOverrides, setLeverOverrides] = useState<
    Record<string, string> | null
  >(null);

  // Reseed sliders whenever the baseline method/outlier settings change:
  // the refetched baselines replace the seeded values, so any manual
  // overrides must be dropped or they would mask the new baseline.
  useEffect(() => {
    setLeverOverrides(null);
  }, [baselineMethod, excludeOutliers]);

  // Applying a saved scenario bumps appliedToken; restore its lever
  // overrides once per application (null when the scenario had no levers).
  const scenariosToken = scenarios?.appliedToken ?? 0;
  const scenariosLevers = scenarios?.appliedLevers ?? null;
  useEffect(() => {
    if (scenariosToken === 0) return;
    setLeverOverrides(
      scenariosLevers && Object.keys(scenariosLevers).length > 0
        ? scenariosLevers
        : null,
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scenariosToken]);

  const active = useMemo<CategoryLever[]>(
    () =>
      seeded.map((lever) => ({
        category: lever.category,
        amount: leverOverrides?.[lever.category] ?? lever.amount,
      })),
    [seeded, leverOverrides],
  );

  const leversDirty = useMemo(() => {
    if (leverOverrides === null) return false;
    return seeded.some(
      (lever) => (leverOverrides[lever.category] ?? lever.amount) !== lever.amount,
    );
  }, [active, leverOverrides, seeded]);

  const [timeline, setTimeline] = useState<number | null>(null);
  const effectiveHorizon =
    timeline !== null && timeline <= maxHorizon
      ? timeline
      : Math.max(maxHorizon, 1);

  const [whatIf, setWhatIf] = useState<ForecastScenarioSeries[]>([]);
  const [whatIfError, setWhatIfError] = useState<string | null>(null);
  const [overlayKeys, setOverlayKeys] = useState<string[]>([]);

  // Today's-dollars toggle: deflate every plotted curve at the monthly
  // inflation rate so the chart shows real purchasing power. The table keeps
  // the nominal values; only the chart is deflated.
  const [realDollars, setRealDollars] = useState(false);
  useEffect(() => {
    if (!deflate) setRealDollars(false);
  }, [deflate]);
  const [deflatedValues, setDeflatedValues] = useState<
    Map<string, string[]> | null
  >(null);
  const [deflateError, setDeflateError] = useState<string | null>(null);

  const nominalChartSeries = [
    ...(baseline
      ? [
          {
            key: "saved",
            label: "Saved plan",
            values: baseline.points.map((point) => point.value),
          },
        ]
      : []),
    ...whatIf.map((item) => ({
      key: item.key,
      label: item.label,
      values: item.points.map((point) => point.value),
    })),
    ...overlays
      .filter((overlay) => overlayKeys.includes(overlay.key))
      .map((overlay) => ({
        key: overlay.key,
        label: overlay.label,
        note: overlay.note,
        values: overlay.points.map((point) => point.value),
      })),
  ];

  const chartSeriesKey = JSON.stringify(
    nominalChartSeries.map((item) => [item.key, item.values]),
  );
  useEffect(() => {
    if (!deflate || !realDollars) {
      setDeflatedValues(null);
      return;
    }
    let cancelled = false;
    Promise.all(
      nominalChartSeries.map((item) =>
        deflateMoneyCurve(item.values, deflate.monthlyRatePercent),
      ),
    )
      .then((results) => {
        if (cancelled) return;
        setDeflatedValues(
          new Map(
            nominalChartSeries.map((item, index) => [item.key, results[index]]),
          ),
        );
        setDeflateError(null);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setDeflatedValues(null);
          setDeflateError(safeErrorMessage(err));
        }
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deflate?.monthlyRatePercent, realDollars, chartSeriesKey]);

  const chartSeries = useMemo(() => {
    if (!deflate || !realDollars || !deflatedValues) {
      return nominalChartSeries;
    }
    return nominalChartSeries.map((item) => ({
      ...item,
      values: deflatedValues.get(item.key) ?? item.values,
    }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deflate, realDollars, deflatedValues, chartSeriesKey]);

  const whatIfKey = JSON.stringify([
    active.map((lever) => [lever.category, lever.amount]),
    globalLevers.map((lever) => [lever.id, lever.value]),
    baselineMethod,
    excludeOutliers,
  ]);
  useEffect(() => {
    if (!buildWhatIf) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      buildWhatIf(active, {
        method: baselineMethod,
        excludeOutliers,
      })
        .then((result) => {
          if (!cancelled) {
            setWhatIf(result);
            setWhatIfError(null);
          }
        })
        .catch((err: unknown) => {
          if (!cancelled) setWhatIfError(safeErrorMessage(err));
        });
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [whatIfKey]);

  function updateLever(category: string, amount: string) {
    setLeverOverrides((prev) => ({ ...(prev ?? {}), [category]: amount }));
  }

  function resetLever(category: string) {
    setLeverOverrides((prev) => {
      const next = { ...(prev ?? {}) };
      delete next[category];
      return next;
    });
  }

  function resetAllLevers() {
    setLeverOverrides(null);
    onResetAll?.();
  }

  function toggleOverlay(key: string) {
    setOverlayKeys((prev) =>
      prev.includes(key) ? prev.filter((item) => item !== key) : [...prev, key],
    );
  }

  const anyDirty = isDirty || leversDirty || globalLevers.some((lever) =>
    lever.baseline !== undefined && lever.onReset !== undefined &&
    lever.value.trim() !== lever.baseline.trim(),
  );

  const [confirmingSave, setConfirmingSave] = useState(false);
  useEffect(() => {
    if (!anyDirty) setConfirmingSave(false);
  }, [anyDirty]);

  // Saved-baseline → what-if deltas for the "Save assumptions" confirmation.
  // Only global levers persist through Save assumptions; category levers are
  // playground-only unless kept via a named scenario.
  const saveChanges = useMemo(() => {
    const changes: Array<{
      label: string;
      from: string;
      to: string;
      format: (value: string) => string;
    }> = [];
    for (const lever of globalLevers) {
      if (lever.baseline === undefined) continue;
      const to = lever.value.trim();
      if (to === lever.baseline.trim()) continue;
      changes.push({
        label: lever.label,
        from: lever.baseline,
        to,
        format: lever.formatValue ?? moneyFormat,
      });
    }
    return changes;
  }, [globalLevers]);

  if (baselinesUrl && baselines.loading && !baselines.data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>{title}</CardTitle>
          <CardDescription>Loading category baselines…</CardDescription>
        </CardHeader>
        <CardContent>
          <LoadingState label="Loading playground…" />
        </CardContent>
      </Card>
    );
  }
  if (baselinesUrl && baselines.error && !baselines.data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>{title}</CardTitle>
        </CardHeader>
        <CardContent>
          <ErrorState message={baselines.error} onRetry={baselines.reload} />
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle>{title}</CardTitle>
          <CardDescription>{description}</CardDescription>
        </div>
        {onSave ? (
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              onClick={() => setConfirmingSave(true)}
              disabled={saveBusy || !anyDirty || confirmingSave}
            >
              {saveBusy ? "Saving…" : "Save assumptions"}
            </Button>
            {onResetAll || leversDirty ? (
              <Button
                type="button"
                variant="outline"
                onClick={resetAllLevers}
                disabled={!anyDirty}
              >
                Reset to saved
              </Button>
            ) : null}
          </div>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-5">
        {whatIfError && (
          <Alert variant="destructive">
            <AlertTitle>Scenario failed</AlertTitle>
            <AlertDescription>{whatIfError}</AlertDescription>
          </Alert>
        )}

        {confirmingSave ? (
          <div
            role="region"
            aria-label="Confirm assumption changes"
            className="space-y-2 rounded-md border p-3"
          >
            <p className="text-sm font-medium">
              Save this what-if as your new plan?
            </p>
            {saveChanges.length > 0 ? (
              <ul className="space-y-1 text-sm">
                {saveChanges.map((change) => (
                  <li
                    key={change.label}
                    className="flex flex-wrap items-center justify-between gap-2"
                  >
                    <span className="text-muted-foreground">
                      {change.label}
                    </span>
                    <span className="font-medium">
                      {change.format(change.from)} →{" "}
                      {change.format(change.to)}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-muted-foreground">
                Changed section assumptions (for example recurring schedules)
                will be saved. Category what-if levers are not persisted here;
                use Save scenario to keep them.
              </p>
            )}
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                size="sm"
                disabled={saveBusy}
                onClick={() => {
                  setConfirmingSave(false);
                  onSave?.();
                }}
              >
                {saveBusy ? "Saving…" : "Confirm save"}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={saveBusy}
                onClick={() => setConfirmingSave(false)}
              >
                Cancel
              </Button>
            </div>
          </div>
        ) : null}

        {globalLevers.length > 0 ? (
          <div className="grid gap-x-6 gap-y-4 sm:grid-cols-2 xl:grid-cols-3">
            {globalLevers.map((lever) => (
              <SliderField
                key={lever.id}
                id={lever.id}
                label={lever.label}
                value={lever.value}
                onChange={lever.onChange}
                min={lever.min}
                max={lever.max}
                step={lever.step}
                hint={lever.hint}
                baseline={lever.baseline}
                onReset={lever.onReset}
                formatValue={lever.formatValue ?? moneyFormat}
              />
            ))}
          </div>
        ) : null}

        {leversEnabled && baselinesUrl ? (
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-3">
              <div
                className="flex items-center gap-1"
                role="group"
                aria-label="Baseline method"
              >
                {(["mean", "median"] as const).map((option) => (
                  <Button
                    key={option}
                    type="button"
                    size="sm"
                    variant={baselineMethod === option ? "default" : "outline"}
                    aria-pressed={baselineMethod === option}
                    aria-label={`Baseline method: ${option}`}
                    onClick={() => setBaselineMethod(option)}
                  >
                    {option === "mean" ? "Mean" : "Median"}
                  </Button>
                ))}
              </div>
              <div className="flex items-center gap-2">
                <input
                  id="baseline-exclude-outliers"
                  type="checkbox"
                  checked={excludeOutliers}
                  onChange={(event) => setExcludeOutliers(event.target.checked)}
                  className="h-4 w-4 cursor-pointer accent-indigo-600"
                  aria-label="Exclude one-off outliers from category baselines"
                />
                <label
                  htmlFor="baseline-exclude-outliers"
                  className="cursor-pointer select-none text-sm"
                >
                  Exclude one-off outliers
                </label>
              </div>
            </div>
            <p className="text-xs text-muted-foreground">
              {baselineMethod === "median"
                ? "Median ignores one-off spikes like bonuses or annual premiums."
                : "Mean averages every month, including spikes and quiet stretches."}
            </p>
          </div>
        ) : null}

        {leversEnabled && seeded.length === 0 && !baselines.loading ? (
          <p className="text-sm text-muted-foreground">
            No recorded categories in the trailing{" "}
            {baselines.data?.baseline_months ?? 3} months to lever yet. Record
            transactions and the sliders will appear here.
          </p>
        ) : null}

        {leversEnabled && seeded.length > 0 ? (
          <div className="grid gap-x-6 gap-y-4 sm:grid-cols-2 xl:grid-cols-3">
            {active.map((lever) => (
              <SliderField
                key={lever.category}
                id={`lever-${lever.category}`}
                label={`${lever.category} (USD/month)`}
                value={lever.amount}
                onChange={(next) => updateLever(lever.category, next)}
                min={0}
                max={Math.max(
                  Number(
                    seeded.find((item) => item.category === lever.category)
                      ?.amount ?? "0",
                  ) * 3,
                  100,
                )}
                step={1}
                hint={`Baseline ${moneyFormat(
                  seeded.find((item) => item.category === lever.category)?.amount ?? "0",
                )} (rolling ${
                  baselines.data?.baseline_months ?? 3
                }-month ${baselineMethod === "median" ? "median" : "average"}${
                  excludeOutliers ? ", outliers excluded" : ""
                })`}
                baseline={
                  seeded.find((item) => item.category === lever.category)?.amount
                }
                onReset={() => resetLever(lever.category)}
              />
            ))}
          </div>
        ) : null}

        {extraControls}

        {scenarios ? (
          <ScenarioBar
            items={scenarios.items}
            loading={scenarios.loading}
            error={scenarios.error}
            busy={scenarios.busy}
            activeId={scenarios.activeId}
            levers={leverOverrides}
            onSave={scenarios.onSave}
            onApply={scenarios.onApply}
            onDelete={scenarios.onDelete}
            onReload={scenarios.onReload}
            overlayKeys={
              scenarios.overlays
                ? scenarios.overlays.overlayKeys.map((id) => `scenario-${id}`)
                : []
            }
            onToggleOverlay={
              scenarios.overlays
                ? (scenario) =>
                    scenarios.overlays?.onToggleOverlay(scenario)
                : undefined
            }
            overlayReadouts={scenarios.overlays?.readouts ?? {}}
          />
        ) : null}

        {overlays.length > 0 ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-muted-foreground">Compare:</span>
            {overlays.map((overlay) => {
              const on = overlayKeys.includes(overlay.key);
              return (
                <Badge
                  key={overlay.key}
                  variant={on ? "default" : "outline"}
                  className="cursor-pointer select-none"
                  onClick={() => toggleOverlay(overlay.key)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      toggleOverlay(overlay.key);
                    }
                  }}
                  role="button"
                  aria-pressed={on}
                  tabIndex={0}
                >
                  {overlay.label}
                  {overlay.note ? ` (${overlay.note})` : ""}
                </Badge>
              );
            })}
          </div>
        ) : null}

        {deflate ? (
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <input
                id="deflate-real-dollars"
                type="checkbox"
                checked={realDollars}
                onChange={(event) => setRealDollars(event.target.checked)}
                className="h-4 w-4 cursor-pointer accent-indigo-600"
                aria-label="Show the chart in today's dollars"
              />
              <label
                htmlFor="deflate-real-dollars"
                className="cursor-pointer select-none text-sm"
              >
                {deflate.label ?? "Show in today's dollars"}
              </label>
            </div>
            <p className="text-xs text-muted-foreground">
              Deflates the chart curves at{" "}
              {(Number(deflate.monthlyRatePercent) * 100).toFixed(2)}%/month
              so you see real purchasing power. The monthly table keeps the
              nominal values.
            </p>
            {deflateError ? (
              <p className="text-xs text-red-600">
                Deflation failed — showing nominal values.
              </p>
            ) : null}
          </div>
        ) : null}

        <div className="space-y-3 border-t pt-4">
          {chartSeries.length > 0 ? (
            <MultiLineChart
              series={chartSeries}
              horizonMonths={effectiveHorizon}
              ariaLabel={`${valueLabel} comparison: saved plan versus scenarios over ${effectiveHorizon} months${realDollars ? ", in today's dollars" : ""}`}
            />
          ) : (
            <p className="text-sm text-muted-foreground">
              The projection chart appears once a curve is available.
            </p>
          )}
          <TimelineSlider
            id={`timeline-${valueLabel.replace(/\s+/g, "-")}`}
            value={effectiveHorizon}
            max={maxHorizon}
            onChange={(next) => setTimeline(next)}
            onReset={() => setTimeline(null)}
          />
        </div>

        {table ? (
          <details className="group border-t pt-3">
            <summary className="cursor-pointer select-none text-sm font-medium text-muted-foreground hover:text-foreground">
              Monthly {valueLabel} table
            </summary>
            <div className="pt-3">{table}</div>
          </details>
        ) : null}
      </CardContent>
    </Card>
  );
}