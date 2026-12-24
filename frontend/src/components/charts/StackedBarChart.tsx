/**
 * §12.7zl: the stacked-bar chart primitive — one bar per month, each bar
 * split into the per-series segments that sum to it (the spending
 * composition, the budget-vs-actual bars, the transfer totals). Hand-rolled
 * SVG like MultiLineChart/PerformanceChart (no chart library in the app).
 *
 * Decimal strings convert to numbers for geometry only; money formatting
 * stays the caller's job. Zero-sum months render an axis marker (a zero
 * segment has no height) so the x-axis never loses a month.
 */

export interface StackedBarSeries {
  key: string;
  label: string;
  /**
   * Money value per month (decimal string); segment index aligns with the
   * chart's ``months``. Zero/negative entries render as no segment.
   */
  values: (string | null)[];
}

interface StackedBarChartProps {
  /** The shared month axis, one label per bar ("YYYY-MM"). */
  months: string[];
  /** One series per stacked segment (the palette assigns colors by index). */
  series: StackedBarSeries[];
  /** Aria label for the chart. */
  ariaLabel: string;
}

/**
 * Slice colors: the same palette the hand-rolled charts use (the app has
 * no chart library), extended past the source/category fold rows so >8
 * segments stay distinguishable; beyond that the palette repeats.
 */
const PALETTE = [
  "#4f46e5",
  "#0ea5e9",
  "#f59e0b",
  "#10b981",
  "#f43f5e",
  "#8b5cf6",
  "#14b8a6",
  "#f97316",
  "#84cc16",
  "#e11d48",
  "#06b6d4",
  "#a855f7",
];

const WIDTH = 680;
const HEIGHT = 260;
const PADDING = { top: 16, right: 16, bottom: 34, left: 58 };

/** Month index labels, capped at ~8 x-axis ticks regardless of bar count. */
function monthLabel(index: number, total: number): string {
  if (total <= 1) return String(index);
  const step = Math.max(1, Math.ceil((total - 1) / 7));
  if (index % step !== 0 && index !== total - 1) return "";
  return String(index);
}

/** A compact "26/12"-style tick from a "YYYY-MM" month key. */
function tickLabel(month: string): string {
  const parts = month.split("-");
  if (parts.length !== 2) return month;
  return `${parts[0].slice(2)}/${parts[1]}`;
}

export function StackedBarChart({
  months,
  series,
  ariaLabel,
}: StackedBarChartProps) {
  if (months.length === 0 || series.length === 0) return null;

  const perMonth = (index: number): number =>
    series.reduce((total, item) => {
      const raw = item.values[index];
      const value = raw === null || raw === undefined ? 0 : Number(raw);
      return total + (Number.isFinite(value) && value > 0 ? value : 0);
    }, 0);

  const totals = months.map((_month, index) => perMonth(index));
  const maxValue = Math.max(1, ...totals);
  const plotWidth = WIDTH - PADDING.left - PADDING.right;
  const plotHeight = HEIGHT - PADDING.top - PADDING.bottom;
  const barWidth = plotWidth / months.length;
  const barBody = Math.max(4, barWidth * 0.62);
  const xFor = (index: number) =>
    PADDING.left + index * barWidth + (barWidth - barBody) / 2;
  const yFor = (value: number) =>
    PADDING.top + plotHeight - (value / maxValue) * plotHeight;

  const gridLines = [0, 0.25, 0.5, 0.75, 1].map((ratio) => {
    const value = ratio * maxValue;
    return { y: yFor(value), value };
  });

  return (
    <div className="w-full" role="img" aria-label={ariaLabel}>
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="h-auto w-full"
        aria-hidden="true"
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

        {months.map((month, index) => {
          const label = monthLabel(index, months.length);
          const x = xFor(index) + barBody / 2;
          // A zero month: the bar has no height — keep an axis tick so the
          // x-axis stays continuous (the "stopped payment" reads as zero).
          const total = totals[index];
          return (
            <g key={month}>
              {total === 0 && (
                <line
                  x1={xFor(index)}
                  x2={xFor(index) + barBody}
                  y1={PADDING.top + plotHeight}
                  y2={PADDING.top + plotHeight}
                  stroke="var(--border)"
                  strokeWidth={1.5}
                />
              )}
              {label && (
                <text
                  x={x}
                  y={HEIGHT - 8}
                  textAnchor="middle"
                  className="fill-slate-500"
                  style={{ fontSize: 10 }}
                >
                  {tickLabel(month)}
                </text>
              )}
            </g>
          );
        })}

        {months.map((_month, index) => {
          // Stack the segments bottom-up; each segment's y is the running
          // sum below it, height is its own magnitude.
          let running = 0;
          return (
            <g key={`bar-${index}`}>
              {series.map((item, seriesIndex) => {
                const raw = item.values[index];
                const value =
                  raw === null || raw === undefined ? 0 : Number(raw);
                if (!Number.isFinite(value) || value <= 0) return null;
                const bottom = running;
                running += value;
                const y = yFor(running);
                const height = Math.max(1, yFor(bottom) - y);
                return (
                  <rect
                    key={item.key}
                    x={xFor(index)}
                    y={y}
                    width={barBody}
                    height={height}
                    fill={PALETTE[seriesIndex % PALETTE.length]}
                  >
                    <title>
                      {`${item.label}: $${value.toLocaleString(undefined, {
                        maximumFractionDigits: 0,
                      })} (${monthLabelForTooltip(months[index])})`}
                    </title>
                  </rect>
                );
              })}
            </g>
          );
        })}
      </svg>
      <div className="mt-2 flex flex-wrap gap-4 text-xs text-muted-foreground">
        {series.map((item, index) => (
          <span key={item.key} className="inline-flex items-center gap-2">
            <span
              className="inline-block size-3 rounded-sm"
              style={{ backgroundColor: PALETTE[index % PALETTE.length] }}
            />
            {item.label}
          </span>
        ))}
      </div>
    </div>
  );
}

/** "2026-01" → "Jan 2026" for the per-segment tooltips. */
function monthLabelForTooltip(month: string): string {
  const parts = month.split("-");
  if (parts.length !== 2) return month;
  const names = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
  ];
  const index = Number(parts[1]) - 1;
  return `${names[index] ?? parts[1]} ${parts[0]}`;
}