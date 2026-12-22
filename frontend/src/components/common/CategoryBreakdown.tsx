import { useState } from "react";
import type { ColDef } from "ag-grid-community";
import { ChartPie, Table2 } from "lucide-react";

import { DataGrid } from "@/components/grid/DataGrid";
import { moneyFormatter, percentFormatter } from "@/components/grid/renderers";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

export interface CategoryRow {
  category: string;
  amount: string;
  percentage: string;
}

/**
 * Slice colors: the same palette the hand-rolled MultiLineChart uses
 * (no chart library in the app), plus two extra hues so >6 categories
 * stay distinguishable; beyond that the palette repeats.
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
];

const DONUT_SIZE = 180;
const DONUT_RADIUS = 72;
const DONUT_HOLE_RATIO = 0.58;

const columns: ColDef<CategoryRow>[] = [
  { field: "category", headerName: "Category", minWidth: 160 },
  { field: "amount", headerName: "Amount", valueFormatter: moneyFormatter },
  {
    field: "percentage",
    headerName: "Share",
    maxWidth: 140,
    valueFormatter: percentFormatter,
  },
];

export function categoryRows(
  amounts: Record<string, string>,
  percentages: Record<string, string>,
): CategoryRow[] {
  return Object.entries(amounts).map(([category, amount]) => ({
    category,
    amount,
    percentage: percentages[category] ?? "0.00",
  }));
}

/**
 * Hand-rolled SVG donut chart for a category breakdown: one arc per
 * category sized by its share of the total, the largest slice drawn from
 * 12 o'clock clockwise. Decimal strings convert to numbers for geometry
 * only — the labels re-render the original decimal strings, so money
 * never passes through float math.
 *
 * A single category (or a 100% share) draws a full ring; zero/negative
 * amounts are skipped. The chart is decorative-by-accessibility: the
 * legend list next to it carries the exact amounts and shares.
 */
export function CategoryPieChart({
  rows,
  ariaLabel,
}: {
  rows: CategoryRow[];
  ariaLabel: string;
}) {
  const positive = rows
    .map((row) => ({ ...row, value: Number(row.amount) }))
    .filter((row) => Number.isFinite(row.value) && row.value > 0)
    .map((row) => ({ ...row, value: Math.abs(row.value) }));
  if (positive.length === 0) return null;

  const total = positive.reduce((sum, row) => sum + row.value, 0);
  const center = DONUT_SIZE / 2;
  const innerRadius = DONUT_RADIUS * DONUT_HOLE_RATIO;

  // One category: a full ring (two arcs so the donut renders).
  if (positive.length === 1) {
    const row = positive[0];
    return (
      <svg
        viewBox={`0 0 ${DONUT_SIZE} ${DONUT_SIZE}`}
        className="mx-auto h-44 w-44"
        role="img"
        aria-label={`${ariaLabel}: ${row.category} is the entire total`}
      >
        <circle
          cx={center}
          cy={center}
          r={(DONUT_RADIUS + innerRadius) / 2}
          fill="none"
          stroke={PALETTE[0]}
          strokeWidth={DONUT_RADIUS - innerRadius}
        />
      </svg>
    );
  }

  let angle = -Math.PI / 2; // start at 12 o'clock
  const arcs = positive.map((row, index) => {
    const sweep = (row.value / total) * Math.PI * 2;
    const start = angle;
    angle += sweep;
    const end = angle;
    // A near-full-circle slice would collapse the path; clamp the sweep
    // just short of 2π so the arc stays renderable.
    const clampedEnd = Math.min(end, start + Math.PI * 2 - 1e-6);
    const x1 = center + DONUT_RADIUS * Math.cos(start);
    const y1 = center + DONUT_RADIUS * Math.sin(start);
    const x2 = center + DONUT_RADIUS * Math.cos(clampedEnd);
    const y2 = center + DONUT_RADIUS * Math.sin(clampedEnd);
    const largeArc = clampedEnd - start > Math.PI ? 1 : 0;
    const mid = (start + clampedEnd) / 2;
    const labelX = center + (innerRadius + 4) * Math.cos(mid);
    const labelY = center + (innerRadius + 4) * Math.sin(mid);
    return {
      key: row.category,
      color: PALETTE[index % PALETTE.length],
      d: `M ${x1} ${y1} A ${DONUT_RADIUS} ${DONUT_RADIUS} 0 ${largeArc} 1 ${x2} ${y2}`,
      labelX,
      labelY,
      row,
      percentage: `${((row.value / total) * 100).toFixed(1)}%`,
    };
  });

  return (
    <svg
      viewBox={`0 0 ${DONUT_SIZE} ${DONUT_SIZE}`}
      className="mx-auto h-44 w-44"
      role="img"
      aria-label={ariaLabel}
    >
      {arcs.map((arc) => (
        <path
          key={arc.key}
          d={arc.d}
          fill="none"
          stroke={arc.color}
          strokeWidth={DONUT_RADIUS - innerRadius}
        >
          <title>
            {arc.row.category}: {arc.row.amount} ({arc.percentage})
          </title>
        </path>
      ))}
      {arcs
        .filter((arc) => Number(arc.row.percentage) >= 6)
        .map((arc) => (
          <text
            key={`label-${arc.key}`}
            x={arc.labelX}
            y={arc.labelY}
            textAnchor="middle"
            dominantBaseline="middle"
            className="fill-white"
            style={{ fontSize: 9, fontWeight: 600 }}
          >
            {arc.percentage}
          </text>
        ))}
    </svg>
  );
}

/**
 * The category-breakdown card with a pie/table view toggle: the pie
 * (donut + legend) is the compact default that saves space; the table
 * view is the old AG-Grid row list for precise values.
 */
export function CategoryBreakdownCard({
  title,
  description,
  amounts,
  percentages,
  emptyMessage,
}: {
  title: string;
  description: string;
  amounts: Record<string, string>;
  percentages: Record<string, string>;
  emptyMessage: string;
}) {
  const rows = categoryRows(amounts, percentages);
  const [view, setView] = useState<"pie" | "table">("pie");
  const showPie = view === "pie" && rows.length > 0;

  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle>{title}</CardTitle>
          <CardDescription>{description}</CardDescription>
        </div>
        {rows.length > 0 && (
          <div className="flex gap-1" role="group" aria-label={`${title} view`}>
            <Button
              type="button"
              variant={showPie ? "secondary" : "ghost"}
              size="sm"
              aria-pressed={showPie}
              onClick={() => setView("pie")}
            >
              <ChartPie className="size-3.5" />
              Chart
            </Button>
            <Button
              type="button"
              variant={showPie ? "ghost" : "secondary"}
              size="sm"
              aria-pressed={!showPie}
              onClick={() => setView("table")}
            >
              <Table2 className="size-3.5" />
              Table
            </Button>
          </div>
        )}
      </CardHeader>
      <CardContent>
        {rows.length === 0 ? (
          <DataGrid<CategoryRow>
            rowData={rows}
            columnDefs={columns}
            height={180}
            emptyMessage={emptyMessage}
            getRowId={({ data }) => data.category}
          />
        ) : showPie ? (
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center">
            <CategoryPieChart rows={rows} ariaLabel={title} />
            <ul className="flex-1 space-y-1.5">
              {rows.map((row, index) => (
                <li
                  key={row.category}
                  className="flex items-center gap-2 text-sm"
                >
                  <span
                    className="inline-block size-3 shrink-0 rounded-sm"
                    style={{ backgroundColor: PALETTE[index % PALETTE.length] }}
                  />
                  <span className="min-w-0 flex-1 truncate">{row.category}</span>
                  <span className="tabular-nums font-medium">
                    {moneyFormatter({ value: row.amount } as never)}
                  </span>
                  <span className="tabular-nums text-muted-foreground">
                    {percentFormatter({ value: row.percentage } as never)}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <DataGrid<CategoryRow>
            rowData={rows}
            columnDefs={columns}
            height={Math.min(360, Math.max(180, 92 + rows.length * 40))}
            emptyMessage={emptyMessage}
            getRowId={({ data }) => data.category}
          />
        )}
      </CardContent>
    </Card>
  );
}