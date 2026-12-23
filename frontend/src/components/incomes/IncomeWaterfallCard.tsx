import type { ColDef } from "ag-grid-community";
import { ArrowRightLeft, BadgeDollarSign, Landmark, PiggyBank } from "lucide-react";
import { useEffect, useState } from "react";

import { StatCard } from "@/components/common/StatCard";
import { rangeQuery, type PeriodRange } from "@/components/common/PeriodPicker";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { DataGrid } from "@/components/grid/DataGrid";
import { moneyFormatter } from "@/components/grid/renderers";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { api } from "@/lib/api";
import { formatMoney, formatPercent } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { waterfallVarianceLabel } from "@/lib/incomes";
import type {
  IncomeWaterfallResponse,
  WaterfallAllocationRow,
  WaterfallSourceRow,
} from "@/types";

/**
 * S4 gross-to-net waterfall card (§5.6 Incomes row, D4/D5/D12): net
 * deposits split into allocated vs unallocated, the source and
 * allocation breakdowns, and the W-2 baseline variance (a placeholder
 * until the W-2 document exists). Deterministic — no LLM.
 *
 * ``period`` is the page's PeriodPicker selection — the card fetches the
 * waterfall for THAT window (an explicit start/end range or a trailing
 * ``days`` preset), never its own fixed window.
 */

const allocationColumns: ColDef<WaterfallAllocationRow>[] = [
  { field: "allocation", headerName: "Allocation", minWidth: 160 },
  { field: "amount", headerName: "Allocated", valueFormatter: moneyFormatter },
];

export function IncomeWaterfallCard({ period }: { period: PeriodRange }) {
  const waterfall = useAsyncData<IncomeWaterfallResponse>(
    () => api.get<IncomeWaterfallResponse>(`/api/incomes/waterfall${rangeQuery(period)}`),
    [period],
  );
  const data = waterfall.data;

  // Share percentages are derived from the net-deposit total (the grid
  // needs a per-row value; the response carries plain amounts).
  const [shares, setShares] = useState<Record<string, string>>({});
  useEffect(() => {
    if (!data) return;
    const total = Number(data.net_deposits);
    const next: Record<string, string> = {};
    for (const row of data.by_source) {
      next[row.source] =
        total > 0 ? formatPercent((Number(row.amount) / total) * 100) : "0.0%";
    }
    setShares(next);
  }, [data]);

  const varianceLabel = data ? waterfallVarianceLabel(data) : null;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          Gross-to-net waterfall
          {data && data.w2_baseline !== null && (
            <Badge variant="secondary">
              W-2 {data.w2_year ?? ""} · {data.w2_issuer}
            </Badge>
          )}
        </CardTitle>
        <CardDescription>
          Net deposits over the selected period, split into allocated slices
          (401k, taxes, garnishment, …) and the unallocated remainder — the
          deposit side of the gross-to-net model (D12). The W-2 baseline
          variance lights up once a W-2 document exists.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        {waterfall.loading && !data && (
          <LoadingState label="Loading the waterfall…" />
        )}
        {waterfall.error && (
          <ErrorState message={waterfall.error} onRetry={waterfall.reload} />
        )}
        {data && (
          <>
            <div className="grid gap-4 sm:grid-cols-3">
              <StatCard
                label="Net deposits"
                value={formatMoney(data.net_deposits)}
                icon={<Landmark className="size-4" />}
                hint="Income transactions in the window"
              />
              <StatCard
                label="Allocated"
                value={formatMoney(data.allocated)}
                icon={<PiggyBank className="size-4" />}
                hint="401k, taxes, garnishment and other slices"
                tone="warning"
              />
              <StatCard
                label="Unallocated"
                value={formatMoney(data.unallocated)}
                icon={<BadgeDollarSign className="size-4" />}
                hint="The net deposited part of gross"
                tone="positive"
              />
            </div>

            {data.w2_baseline !== null ? (
              <div className="rounded-lg border bg-muted/30 p-3 text-sm">
                <p className="font-medium">
                  W-2 baseline {data.w2_year} · {data.w2_issuer}:{" "}
                  {formatMoney(data.w2_baseline)} gross
                </p>
                <p className="text-muted-foreground">
                  Deposits vs gross:{" "}
                  <span className="font-mono">{varianceLabel}</span> — the
                  gap is the deferred/withheld side (D5).
                </p>
              </div>
            ) : (
              <div className="rounded-lg border border-dashed p-3 text-sm text-muted-foreground">
                <p className="flex items-center gap-2 font-medium">
                  <ArrowRightLeft className="size-3.5" />
                  W-2 baseline pending
                </p>
                <p>
                  Upload a W-2 in Tax and the deposits-vs-gross variance
                  appears here (D5/D12).
                </p>
              </div>
            )}

            <div className="grid gap-6 lg:grid-cols-2">
              <div className="space-y-2">
                <h3 className="text-sm font-semibold">By source</h3>
                {data.by_source.length > 0 ? (
                  <DataGrid<WaterfallSourceRow>
                    rowData={data.by_source}
                    columnDefs={[
                      { field: "source", headerName: "Source", minWidth: 160 },
                      {
                        field: "amount",
                        headerName: "Deposited",
                        valueFormatter: moneyFormatter,
                      },
                      {
                        colId: "share",
                        headerName: "Share",
                        maxWidth: 120,
                        valueGetter: (params) =>
                          params.data ? shares[params.data.source] ?? "0.0%" : "",
                      },
                    ]}
                    height={Math.min(
                      280,
                      Math.max(140, 92 + data.by_source.length * 40),
                    )}
                    getRowId={({ data: row }) => row.source}
                  />
                ) : (
                  <EmptyState
                    title="No deposits yet"
                    description="Record income transactions (or import statements) to populate the source breakdown."
                  />
                )}
              </div>

              <div className="space-y-2">
                <h3 className="text-sm font-semibold">By allocation</h3>
                {data.by_allocation.length > 0 ? (
                  <DataGrid<WaterfallAllocationRow>
                    rowData={data.by_allocation}
                    columnDefs={allocationColumns}
                    height={Math.min(
                      280,
                      Math.max(140, 92 + data.by_allocation.length * 40),
                    )}
                    getRowId={({ data: row }) => row.allocation}
                  />
                ) : (
                  <EmptyState
                    title="No allocations yet"
                    description="Attach allocation slices (401k, taxes, …) to income transactions to see where gross went."
                  />
                )}
              </div>
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}