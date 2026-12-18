import { useEffect, useMemo, useState } from "react";

import {
  MultiLineChart,
  TimelineSlider,
} from "@/components/charts/MultiLineChart";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Field } from "@/components/forms/Field";
import { ErrorState } from "@/components/common/States";
import { Input } from "@/components/ui/input";
import { safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { api } from "@/lib/api";
import type {
  CategoryBaselines,
  ForecastScenarioSeries,
} from "@/types";

export interface CategoryLever {
  category: string;
  amount: string;
}

interface CategoryLeversCardProps {
  /** Baseline fetcher; defaults to the incomes/payments category baselines. */
  kind?: "income" | "payment";
  /** Baseline endpoint override (used by the combined Overall playground). */
  baselinesUrl?: string;
  /** Which point field the chart plots (e.g. projected_income). */
  valueKey: string;
  /** Value plotted per month on the chart (e.g. cumulative or monthly). */
  valueLabel: string;
  /**
   * Build the what-if curve from the current lever amounts. Called with the
   * debounced lever state; returns one series per lever plus the saved
   * baseline curve.
   */
  buildScenario: (
    levers: CategoryLever[],
  ) => Promise<ForecastScenarioSeries[]>;
  /** Baseline (saved plan) curve to compare against. */
  baseline: ForecastScenarioSeries | null;
  /** Saved horizon (max timeline). */
  maxHorizon: number;
  /** Whether the playground has any levers to play with. */
  leversAvailable: boolean;
}

/**
 * Playground card: per-category sliders seeded from the rolling 3-month
 * averages, charting the saved plan versus the what-if scenario live, with
 * a timeline slider that truncates every curve.
 */
export function CategoryLeversCard({
  kind = "income",
  baselinesUrl,
  valueKey,
  valueLabel,
  buildScenario,
  baseline,
  maxHorizon,
  leversAvailable,
}: CategoryLeversCardProps) {
  const baselines = useAsyncData(
    () =>
      api.get<CategoryBaselines>(
        baselinesUrl ??
          `/api/${kind === "income" ? "incomes" : "payments"}/category-baselines`,
      ),
    [baselinesUrl, kind],
  );

  const seeded = useMemo<CategoryLever[]>(() => {
    const categories = baselines.data?.categories ?? {};
    return Object.entries(categories)
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([category, amount]) => ({ category, amount }));
  }, [baselines.data]);

  const [levers, setLevers] = useState<CategoryLever[] | null>(null);
  const active = levers ?? seeded;
  const dirty = useMemo(() => {
    if (levers === null) return false;
    const seededMap = new Map(seeded.map((item) => [item.category, item.amount]));
    return active.some(
      (item) => seededMap.get(item.category) !== item.amount,
    );
  }, [active, levers, seeded]);

  const [timeline, setTimeline] = useState<number | null>(null);
  const effectiveHorizon =
    timeline !== null && timeline <= maxHorizon
      ? timeline
      : Math.max(maxHorizon, 1);

  const [scenario, setScenario] = useState<ForecastScenarioSeries[]>([]);
  const [scenarioError, setScenarioError] = useState<string | null>(null);

  // Debounced recompute whenever the levers change.
  const scenarioKey = JSON.stringify(active.map((item) => [item.category, item.amount]));
  useEffect(() => {
    let cancelled = false;
    const timer = setTimeout(() => {
      buildScenario(active)
        .then((result) => {
          if (!cancelled) {
            setScenario(result);
            setScenarioError(null);
          }
        })
        .catch((err: unknown) => {
          if (!cancelled) setScenarioError(safeErrorMessage(err));
        });
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scenarioKey, kind]);

  function updateLever(category: string, amount: string) {
    setLevers(
      active.map((item) => (item.category === category ? { ...item, amount } : item)),
    );
  }

  function resetLevers() {
    setLevers(null);
    setScenario([]);
  }

  if (baselines.loading && !baselines.data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Category levers</CardTitle>
          <CardDescription>Loading category baselines…</CardDescription>
        </CardHeader>
      </Card>
    );
  }
  if (baselines.error && !baselines.data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Category levers</CardTitle>
        </CardHeader>
        <CardContent>
          <ErrorState message={baselines.error} onRetry={baselines.reload} />
        </CardContent>
      </Card>
    );
  }

  if (!leversAvailable || active.length === 0) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Category levers</CardTitle>
          <CardDescription>
            No recorded {kind === "income" ? "income" : "payment"} categories in
            the trailing {baselines.data?.baseline_months ?? 3} months to lever
            yet. Record transactions and the sliders will appear here.
          </CardDescription>
        </CardHeader>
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
    ...scenario.map((item) => ({
      key: item.key,
      label: item.label,
      values: item.points.map((point) =>
        String((point as Record<string, unknown>)[valueKey] ?? "0"),
      ),
    })),
  ];

  return (
    <Card>
      <CardHeader>
        <CardTitle>Category levers</CardTitle>
        <CardDescription>
          Each slider starts at the category&apos;s rolling{" "}
          {baselines.data?.baseline_months ?? 3}-month monthly average. Drag to
          experiment; the chart compares your what-if against the saved plan.
          Nothing is saved until you save assumptions.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {scenarioError && (
          <Alert variant="destructive">
            <AlertTitle>Scenario failed</AlertTitle>
            <AlertDescription>{scenarioError}</AlertDescription>
          </Alert>
        )}

        <div className="grid gap-4 sm:grid-cols-2">
          {active.map((lever) => (
            <Field
              key={lever.category}
              label={`${lever.category} (USD/month)`}
              htmlFor={`lever-${kind}-${lever.category}`}
              hint={seeded.find((item) => item.category === lever.category)?.amount}
            >
              <div className="flex items-center gap-2">
                <Input
                  id={`lever-${kind}-${lever.category}`}
                  inputMode="decimal"
                  value={lever.amount}
                  onChange={(event) => updateLever(lever.category, event.target.value)}
                  className="w-32"
                />
                <input
                  type="range"
                  min={0}
                  max={Math.max(
                    Number(
                      seeded.find((item) => item.category === lever.category)?.amount ?? "0",
                    ) * 3,
                    100,
                  )}
                  step={1}
                  aria-label={`${lever.category} slider`}
                  value={Number(lever.amount) || 0}
                  onChange={(event) => updateLever(lever.category, event.target.value)}
                  className="h-2 w-full cursor-pointer appearance-none rounded-full bg-muted accent-indigo-600"
                />
              </div>
            </Field>
          ))}
        </div>

        {dirty && (
          <div className="flex flex-wrap gap-2">
            <Button type="button" variant="outline" size="sm" onClick={resetLevers}>
              Reset levers
            </Button>
          </div>
        )}

        {chartSeries.length > 0 && (
          <MultiLineChart
            series={chartSeries}
            horizonMonths={effectiveHorizon}
            ariaLabel={`${valueLabel} comparison: saved plan versus category lever scenarios over ${effectiveHorizon} months`}
          />
        )}

        <TimelineSlider
          id={`timeline-${kind}-${valueKey}`}
          value={effectiveHorizon}
          max={maxHorizon}
          onChange={(next) => setTimeline(next)}
          onReset={() => setTimeline(null)}
        />
      </CardContent>
    </Card>
  );
}