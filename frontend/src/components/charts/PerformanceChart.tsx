import type { ScorecardPoint } from "@/types";

interface PerformanceChartProps {
  data: ScorecardPoint[];
}

interface Series {
  key: keyof Pick<
    ScorecardPoint,
    "actual_after_tax_net" | "expected_target" | "blind_voo"
  >;
  label: string;
  color: string;
  dashed?: boolean;
}

const SERIES: Series[] = [
  {
    key: "actual_after_tax_net",
    label: "Actual after-tax net",
    color: "#4f46e5",
  },
  {
    key: "expected_target",
    label: "Expected 10% target",
    color: "#0ea5e9",
    dashed: true,
  },
  {
    key: "blind_voo",
    label: "Blind VOO control",
    color: "#10b981",
  },
];

const WIDTH = 680;
const HEIGHT = 240;
const PADDING = { top: 16, right: 16, bottom: 30, left: 54 };

/** Lightweight SVG chart; Decimal strings convert to numbers for geometry only. */
export function PerformanceChart({ data }: PerformanceChartProps) {
  if (data.length === 0) return null;

  const values = data.flatMap((point) =>
    SERIES.map((series) => Number(point[series.key])),
  );
  const finiteValues = values.filter((value) => Number.isFinite(value));
  const minValue = Math.min(0, ...finiteValues);
  const maxValue = Math.max(1, ...finiteValues);
  const range = maxValue - minValue || 1;
  const plotWidth = WIDTH - PADDING.left - PADDING.right;
  const plotHeight = HEIGHT - PADDING.top - PADDING.bottom;
  const xFor = (index: number) =>
    PADDING.left +
    (data.length === 1 ? plotWidth / 2 : (index / (data.length - 1)) * plotWidth);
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
        aria-label="Monthly performance chart comparing actual net, expected target and blind VOO control"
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

        {data.map((point, index) => (
          <text
            key={point.month}
            x={xFor(index)}
            y={HEIGHT - 8}
            textAnchor="middle"
            className="fill-slate-500"
            style={{ fontSize: 10 }}
          >
            {point.month.slice(2)}
          </text>
        ))}

        {SERIES.map((series) => {
          const path = data
            .map((point, index) => {
              const value = Number(point[series.key]);
              const command = index === 0 ? "M" : "L";
              return `${command} ${xFor(index)} ${yFor(value)}`;
            })
            .join(" ");
          return (
            <g key={series.key}>
              <path
                d={path}
                fill="none"
                stroke={series.color}
                strokeWidth={2.5}
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeDasharray={series.dashed ? "6 4" : undefined}
              />
              {data.map((point, index) => (
                <circle
                  key={`${series.key}-${point.month}`}
                  cx={xFor(index)}
                  cy={yFor(Number(point[series.key]))}
                  r={3}
                  fill={series.color}
                />
              ))}
            </g>
          );
        })}
      </svg>
      <div className="mt-2 flex flex-wrap gap-4 text-xs text-muted-foreground">
        {SERIES.map((series) => (
          <span key={series.key} className="inline-flex items-center gap-2">
            <span
              className="inline-block h-0.5 w-5 rounded"
              style={{ backgroundColor: series.color }}
            />
            {series.label}
          </span>
        ))}
      </div>
    </div>
  );
}
