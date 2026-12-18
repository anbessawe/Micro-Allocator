import type { ForecastScenarioSeries } from "@/types";

interface ScenarioChartProps {
  scenarios: ForecastScenarioSeries[];
  /** Number of months to display (the timeline slider); >= 1. */
  horizonMonths: number;
}

/** Deterministic colors per scenario key; unknown keys fall back to slate. */
const SCENARIO_STYLES: Record<string, { color: string; dashed?: boolean; width: number }> = {
  current: { color: "#4f46e5", width: 3 },
  "delta_-2bp": { color: "#f59e0b", dashed: true, width: 2 },
  "delta_+2bp": { color: "#10b981", dashed: true, width: 2 },
  no_growth: { color: "#64748b", dashed: true, width: 2 },
};

const WIDTH = 680;
const HEIGHT = 260;
const PADDING = { top: 16, right: 16, bottom: 30, left: 58 };

function styleFor(key: string) {
  return (
    SCENARIO_STYLES[key] ?? { color: "#64748b", dashed: true, width: 2 }
  );
}

function monthLabel(index: number, total: number): string {
  // Keep at most ~8 x-labels regardless of horizon length.
  if (total <= 1) return String(index);
  const step = Math.max(1, Math.ceil((total - 1) / 7));
  if (index % step !== 0 && index !== total - 1) return "";
  return String(index);
}

/**
 * Multi-line SVG projection chart: the current saved scenario plus
 * alternative return scenarios, sharing a single value axis. Decimal
 * strings convert to numbers for geometry only.
 */
export function ScenarioChart({ scenarios, horizonMonths }: ScenarioChartProps) {
  const visible = scenarios
    .map((scenario) => ({
      ...scenario,
      points: scenario.points.slice(0, Math.max(1, horizonMonths)),
    }))
    .filter((scenario) => scenario.points.length > 0);
  if (visible.length === 0) return null;

  const maxPoints = Math.max(...visible.map((scenario) => scenario.points.length));
  const values = visible.flatMap((scenario) =>
    scenario.points.flatMap((point) => [
      Number(point.projected_value),
      Number(point.after_tax_value),
    ]),
  );
  const finiteValues = values.filter((value) => Number.isFinite(value));
  const minValue = Math.min(0, ...finiteValues);
  const maxValue = Math.max(1, ...finiteValues);
  const range = maxValue - minValue || 1;
  const plotWidth = WIDTH - PADDING.left - PADDING.right;
  const plotHeight = HEIGHT - PADDING.top - PADDING.bottom;
  const xFor = (index: number) =>
    PADDING.left +
    (maxPoints === 1 ? plotWidth / 2 : (index / (maxPoints - 1)) * plotWidth);
  const yFor = (value: number) =>
    PADDING.top + plotHeight - ((value - minValue) / range) * plotHeight;

  const gridLines = [0, 0.25, 0.5, 0.75, 1].map((ratio) => {
    const value = minValue + ratio * range;
    return { y: yFor(value), value };
  });

  return (
    <div className="w-full">
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="h-auto w-full"
        role="img"
        aria-label={`Portfolio projection chart comparing ${visible
          .map((scenario) => scenario.label)
          .join(", ")} over ${maxPoints} months`}
      >
        {gridLines.map((line) => (
          <g key={line.y}>
            <line
              x1={PADDING.left}
              x2={WIDTH - PADDING.right}
              y1={line.y}
              y2={line.y}
              stroke="var(--border)"
              strokeDasharray="3 3"
            />
            <text
              x={PADDING.left - 8}
              y={line.y + 4}
              textAnchor="end"
              className="fill-slate-500"
              style={{ fontSize: 10 }}
            >
              ${Math.round(line.value).toLocaleString()}
            </text>
          </g>
        ))}

        {Array.from({ length: maxPoints }, (_, index) => {
          const label = monthLabel(index, maxPoints);
          if (!label) return null;
          return (
            <text
              key={`label-${index}`}
              x={xFor(index)}
              y={HEIGHT - 8}
              textAnchor="middle"
              className="fill-slate-500"
              style={{ fontSize: 10 }}
            >
              {label}
            </text>
          );
        })}

        {visible.map((scenario) => {
          const style = styleFor(scenario.key);
          const path = scenario.points
            .map((point, index) => {
              const value = Number(point.projected_value);
              const command = index === 0 ? "M" : "L";
              return `${command} ${xFor(index)} ${yFor(value)}`;
            })
            .join(" ");
          const last = scenario.points[scenario.points.length - 1];
          return (
            <path
              key={scenario.key}
              d={path}
              fill="none"
              stroke={style.color}
              strokeWidth={style.width}
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeDasharray={style.dashed ? "6 4" : undefined}
            >
              <title>
                {scenario.label}: ${Number(last.projected_value).toLocaleString(undefined, {
                  maximumFractionDigits: 0,
                })} at month {scenario.points.length}
              </title>
            </path>
          );
        })}
      </svg>
      <div className="mt-2 flex flex-wrap gap-4 text-xs text-muted-foreground">
        {visible.map((scenario) => {
          const style = styleFor(scenario.key);
          const pct = Number(scenario.expected_annual_return) * 100;
          return (
            <span key={scenario.key} className="inline-flex items-center gap-2">
              <span
                className="inline-block h-0.5 w-5 rounded"
                style={{
                  backgroundColor: style.color,
                  ...(style.dashed
                    ? {
                        backgroundImage:
                          "repeating-linear-gradient(90deg, currentColor 0 4px, transparent 4px 7px)",
                      }
                    : undefined),
                  color: style.color,
                }}
              />
              {scenario.label} ({pct.toFixed(1)}%/yr)
            </span>
          );
        })}
      </div>
    </div>
  );
}