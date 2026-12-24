import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";

export interface ChartSeriesStyle {
  color: string;
  dashed?: boolean;
  width: number;
}

export interface ChartSeries {
  key: string;
  label: string;
  /**
   * Money value per month (decimal string); the chart plots this. ``null``
   * entries render as gaps — the polyline skips them and the tooltip/legend
   * fall back to the last finite value (used by the S5 banking balance
   * curves, where accounts share a combined month axis).
   */
  values: (string | null)[];
  /** Optional secondary annotation rendered in the legend. */
  note?: string;
}

interface MultiLineChartProps {
  series: ChartSeries[];
  /** Number of months to display; truncates every curve. >= 1. */
  horizonMonths: number;
  /** Aria label for the chart. */
  ariaLabel: string;
  /**
   * Optional x-axis tick labels (one per data point, e.g. "YYYY-MM" keys
   * sliced for display). When provided the chart renders these instead of
   * the numeric month index — the §12.7zl monthly series want the real
   * months. Ticks are capped at ~7 regardless of length.
   */
  xLabels?: string[];
}

/** Default colors by key; unknown keys fall back to slate. */
const KEY_STYLES: Record<string, ChartSeriesStyle> = {
  current: { color: "#4f46e5", width: 3 },
  saved: { color: "#4f46e5", width: 3 },
  scenario: { color: "#0ea5e9", width: 2.5 },
  "delta_-2bp": { color: "#f59e0b", dashed: true, width: 2 },
  "delta_+2bp": { color: "#10b981", dashed: true, width: 2 },
  no_growth: { color: "#64748b", dashed: true, width: 2 },
};

const PALETTE = ["#4f46e5", "#0ea5e9", "#f59e0b", "#10b981", "#f43f5e", "#8b5cf6"];

const WIDTH = 680;
const HEIGHT = 260;
const PADDING = { top: 16, right: 16, bottom: 30, left: 58 };

function styleFor(key: string, index: number): ChartSeriesStyle {
  return (
    KEY_STYLES[key] ?? {
      color: PALETTE[index % PALETTE.length],
      dashed: true,
      width: 2,
    }
  );
}

/** Month index labels, capped at ~8 x-axis ticks regardless of horizon. */
function monthLabel(index: number, total: number): string {
  if (total <= 1) return String(index);
  const step = Math.max(1, Math.ceil((total - 1) / 7));
  if (index % step !== 0 && index !== total - 1) return "";
  return String(index);
}

/**
 * The tick label for one point when the caller supplies ``xLabels``: the
 * same ~7-tick cap as the numeric path (the first and last point always
 * render so the axis never loses its endpoints).
 */
function suppliedLabel(
  index: number,
  total: number,
  labels: string[] | undefined,
): string {
  if (labels === undefined) return monthLabel(index, total);
  if (total <= 1) return labels[0] ?? "";
  const step = Math.max(1, Math.ceil((total - 1) / 7));
  if (index % step !== 0 && index !== total - 1) return "";
  return labels[index] ?? "";
}

/**
 * Generic multi-line SVG projection chart: one curve per series sharing a
 * single value axis. Decimal strings convert to numbers for geometry only.
 */
export function MultiLineChart({
  series,
  horizonMonths,
  ariaLabel,
  xLabels,
}: MultiLineChartProps) {
  const visible = series
    .map((item, index) => ({
      ...item,
      style: styleFor(item.key, index),
      values: item.values.slice(0, Math.max(1, horizonMonths)),
    }))
    .filter((item) => item.values.length > 0);
  if (visible.length === 0) return null;

  const maxPoints = Math.max(...visible.map((item) => item.values.length));
  const values = visible.flatMap((item) =>
    item.values.map((value) => Number(value)),
  );
  const finiteValues = values.filter(
    (value) => value !== null && Number.isFinite(value),
  );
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
        aria-label={ariaLabel}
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
          const label = suppliedLabel(index, maxPoints, xLabels);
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

        {visible.map((item) => {
          // Null entries break the line into segments (gaps) instead of
          // plotting a point; the tooltip falls back to the last finite
          // value so the legend never shows "NaN".
          const path = item.values
            .map((value, index) => {
              if (value === null || !Number.isFinite(Number(value))) {
                return "";
              }
              const previousFinite =
                index === 0
                  ? false
                  : item.values
                      .slice(0, index)
                      .some(
                        (entry) =>
                          entry !== null && Number.isFinite(Number(entry)),
                      );
              // A gap (null) before this point restarts the path: the next
              // finite value moves (M); mid-segment joins stay L.
              const command =
                index === 0 || !previousFinite ? "M" : "L";
              return `${command} ${xFor(index)} ${yFor(Number(value))}`;
            })
            .join(" ");
          let last: string | null = item.values[item.values.length - 1];
          for (let probe = item.values.length - 1; probe >= 0; probe -= 1) {
            if (item.values[probe] !== null) {
              last = item.values[probe];
              break;
            }
          }
          if (last === null) last = "0";
          return (
            <path
              key={item.key}
              d={path}
              fill="none"
              stroke={item.style.color}
              strokeWidth={item.style.width}
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeDasharray={item.style.dashed ? "6 4" : undefined}
            >
              <title>
                {item.label}: ${Number(last).toLocaleString(undefined, {
                  maximumFractionDigits: 0,
                })} at month {item.values.length}
              </title>
            </path>
          );
        })}
      </svg>
      <div className="mt-2 flex flex-wrap gap-4 text-xs text-muted-foreground">
        {visible.map((item) => (
          <span key={item.key} className="inline-flex items-center gap-2">
            <span
              className="inline-block h-0.5 w-5 rounded"
              style={{ backgroundColor: item.style.color }}
            />
            {item.label}
            {item.note ? ` (${item.note})` : ""}
          </span>
        ))}
      </div>
    </div>
  );
}

interface TimelineSliderProps {
  /** Selected horizon in months. */
  value: number;
  /** Maximum selectable months (the saved horizon). */
  max: number;
  onChange: (value: number) => void;
  /** Reset to the full horizon (shown when a custom horizon is active). */
  onReset?: () => void;
  id?: string;
}

/**
 * Timeline lever: truncates every chart curve to a chosen horizon. The
 * slider can only shorten the maximum; reset restores the full horizon.
 */
export function TimelineSlider({
  value,
  max,
  onChange,
  onReset,
  id = "timeline-slider",
}: TimelineSliderProps) {
  const safeMax = Math.max(max, 1);
  const clamped = Math.min(Math.max(value, 1), safeMax);
  const custom = clamped !== safeMax;
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between text-sm">
        <Label htmlFor={id}>Timeline</Label>
        <span className="text-muted-foreground tabular-nums">
          Month {clamped} of {safeMax}
          {custom ? " (custom)" : ""}
        </span>
      </div>
      <input
        id={id}
        type="range"
        min={1}
        max={safeMax}
        step={1}
        value={clamped}
        aria-valuetext={`Month ${clamped} of ${safeMax}`}
        onChange={(event) => onChange(Number(event.target.value))}
        className="h-2 w-full cursor-pointer appearance-none rounded-full bg-muted accent-indigo-600"
      />
      <div className="flex justify-between text-xs text-muted-foreground">
        <span>1 month</span>
        <span>{safeMax} months</span>
      </div>
      {custom && onReset && (
        <Button type="button" variant="outline" size="sm" onClick={onReset}>
          Reset to full horizon
        </Button>
      )}
    </div>
  );
}
