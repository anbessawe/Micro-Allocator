import { useEffect, useMemo, useState, type ReactNode } from "react";

import { MultiLineChart, TimelineSlider } from "@/components/charts/MultiLineChart";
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
import { formatMoney, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { api } from "@/lib/api";
import type { CategoryBaselines, ForecastScenarioSeries } from "@/types";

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
  points: Record<string, unknown>[];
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
  /** Which point field the chart plots. */
  valueKey: string;
  valueLabel: string;
  /** Baseline (saved plan) curve. */
  baseline: ForecastScenarioSeries | null;
  /** Optional toggleable comparison curves (scenario presets). */
  overlays?: OverlayCurve[];
  /** Build the what-if curve from the current lever state. */
  buildWhatIf: (
    levers: CategoryLever[],
  ) => Promise<ForecastScenarioSeries[]>;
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
  valueKey,
  valueLabel,
  baseline,
  overlays = [],
  buildWhatIf,
  onSave,
  saveBusy = false,
  onResetAll,
  isDirty = false,
  maxHorizon,
  table,
}: ForecastPlaygroundCardProps) {
  const baselines = useAsyncData<CategoryBaselines | null>(
    () =>
      baselinesUrl
        ? api.get<CategoryBaselines>(baselinesUrl)
        : Promise.resolve(null),
    [baselinesUrl],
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

  const whatIfKey = JSON.stringify([
    active.map((lever) => [lever.category, lever.amount]),
    globalLevers.map((lever) => [lever.id, lever.value]),
  ]);
  useEffect(() => {
    if (!buildWhatIf) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      buildWhatIf(active)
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

  const chartSeries = [
    ...(baseline
      ? [
          {
            key: "saved",
            label: "Saved plan",
            values: baseline.points.map((point) =>
              String((point as Record<string, unknown>)[valueKey] ?? "0"),
            ),
          },
        ]
      : []),
    ...whatIf.map((item) => ({
      key: item.key,
      label: item.label,
      values: item.points.map((point) =>
        String((point as Record<string, unknown>)[valueKey] ?? "0"),
      ),
    })),
    ...overlays
      .filter((overlay) => overlayKeys.includes(overlay.key))
      .map((overlay) => ({
        key: overlay.key,
        label: overlay.label,
        note: overlay.note,
        values: overlay.points.map((point) =>
          String(point[valueKey] ?? "0"),
        ),
      })),
  ];

  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle>{title}</CardTitle>
          <CardDescription>{description}</CardDescription>
        </div>
        {onSave ? (
          <div className="flex flex-wrap gap-2">
            <Button type="button" onClick={onSave} disabled={saveBusy || !anyDirty}>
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
                )} (rolling ${baselines.data?.baseline_months ?? 3}-month average)`}
                baseline={
                  seeded.find((item) => item.category === lever.category)?.amount
                }
                onReset={() => resetLever(lever.category)}
              />
            ))}
          </div>
        ) : null}

        {extraControls}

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
                  role="button"
                  aria-pressed={on}
                >
                  {overlay.label}
                  {overlay.note ? ` (${overlay.note})` : ""}
                </Badge>
              );
            })}
          </div>
        ) : null}

        <div className="space-y-3 border-t pt-4">
          {chartSeries.length > 0 ? (
            <MultiLineChart
              series={chartSeries}
              horizonMonths={effectiveHorizon}
              ariaLabel={`${valueLabel} comparison: saved plan versus scenarios over ${effectiveHorizon} months`}
            />
          ) : (
            <p className="text-sm text-muted-foreground">
              The projection chart appears once a curve is available.
            </p>
          )}
          <TimelineSlider
            id={`timeline-${valueKey}`}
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