import { useState } from "react";
import { Download, RefreshCw } from "lucide-react";
import { toast } from "sonner";

import { CategoryBreakdownCard } from "@/components/common/CategoryBreakdown";
import {
  TransactionEditDialog,
  type EditableTransactionRow,
} from "@/components/common/TransactionEditDialog";
import { PeriodPicker, rangeQuery, thisMonthRange, type PeriodRange } from "@/components/common/PeriodPicker";
import { StatCard } from "@/components/common/StatCard";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { MultiLineChart } from "@/components/charts/MultiLineChart";
import { IncomeWaterfallCard } from "@/components/incomes/IncomeWaterfallCard";
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import {
  DeleteActionCell,
  EditActionCell,
} from "@/components/grid/renderers";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { api } from "@/lib/api";
import { formatDate, formatMoney, safeErrorMessage, toIsoDateTime } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  Category,
  IncomeMonthPoint,
  IncomeReport,
  SourceMonthlyResponse,
  Transaction,
  TransactionUpdate,
} from "@/types";

const monthColumns: DataTableColumn<IncomeMonthPoint>[] = [
  { id: "month", header: "Month", accessor: (row) => row.month, width: "sm" },
  { id: "income", header: "Income", accessor: (row) => row.income, cell: (row) => formatMoney(row.income), width: "sm" },
];

export function IncomesReportTab() {
  const [period, setPeriod] = useState<PeriodRange>(thisMonthRange);
  const report = useAsyncData(
    () => api.get<IncomeReport>(`/api/incomes/report${rangeQuery(period)}`),
    [period],
  );
  /** §12.7zl: the per-source monthly income series (the trend graph). */
  const sourceMonthly = useAsyncData<SourceMonthlyResponse>(
    () =>
      api.get<SourceMonthlyResponse>(
        `/api/incomes/sources/monthly${rangeQuery(period)}`,
      ),
    [period],
  );

  const [busyIds, setBusyIds] = useState<number[]>([]);
  const [exportBusy, setExportBusy] = useState(false);
  /** The row currently open in the inline edit dialog (null = closed). */
  const [editRow, setEditRow] = useState<EditableTransactionRow | null>(null);
  const categories = useAsyncData(
    () => api.get<Category[]>("/api/tracker/categories"),
    [],
  );

  async function deleteIncome(id: number) {
    if (!window.confirm("Delete this income transaction?")) return;
    setBusyIds((prev) => [...prev, id]);
    try {
      await api.delete(`/api/tracker/transactions/${id}`);
      toast.success("Income transaction deleted");
      report.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setBusyIds((prev) => prev.filter((item) => item !== id));
    }
  }

  async function exportCsv() {
    setExportBusy(true);
    try {
      await api.download(
        "/api/tracker/export/transactions.csv",
        "transactions.csv",
      );
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setExportBusy(false);
    }
  }

  const data = report.data;

  /** The category names present in the loaded data, for the bulk dropdowns. */
  function categoryOptionsFor(rows: Transaction[]): { value: string; label: string }[] {
    const names = new Set<string>();
    for (const row of rows) {
      if (row.category !== "") names.add(row.category);
    }
    for (const category of categories.data ?? []) names.add(category.name);
    return [...names]
      .sort((left, right) => left.localeCompare(right))
      .map((name) => ({ value: name, label: name }));
  }

  /** One row, one field — the in-cell dropdown commit path. */
  async function updateTransactionField(
    row: Transaction,
    columnId: string,
    value: string,
  ): Promise<void> {
    const payload: TransactionUpdate = {
      date: toIsoDateTime(row.date),
      description: row.description,
      amount: row.amount,
      category: row.category,
      subcategory: row.subcategory,
      is_child_support: row.is_child_support,
      source: row.source,
      notes: row.notes,
      account_id: row.account_id ?? null,
      source_id: row.source_id ?? null,
      bucket: row.bucket ?? null,
    };
    switch (columnId) {
      case "category":
        payload.category = value;
        break;
      case "subcategory":
        payload.subcategory = value;
        break;
      case "source":
        payload.source = value;
        break;
      case "bucket":
        payload.bucket = value === "" ? null : (value as TransactionUpdate["bucket"]);
        break;
      default:
        return;
    }
    try {
      await api.put(`/api/tracker/transactions/${row.id}`, payload);
      toast.success("Transaction updated");
      report.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    }
  }

  /** Bulk apply: the selected rows × one committed value (§12.7zn). */
  async function applyBulk(
    rows: Transaction[],
    columnId: string,
    value: string,
  ): Promise<void> {
    const results = await Promise.allSettled(
      rows.map((row) => updateTransactionField(row, columnId, value)),
    );
    const failed = results.filter(
      (result) => result.status === "rejected",
    ).length;
    if (failed > 0) {
      toast.error(
        `Applied to ${rows.length - failed} of ${rows.length} rows; ${failed} failed.`,
      );
    }
  }

  /**
   * §12.7zn: the transaction grid's columns — the same surface as the old
   * AG Grid defs. Category/Subcategory/Source are in-place dropdown cells;
   * the Edit/Delete action cells carry the old renderers over verbatim.
   */
  const transactionColumns: DataTableColumn<Transaction>[] = [
    {
      id: "date",
      header: "Date",
      accessor: (row) => row.date,
      cell: (row) => formatDate(row.date),
      width: "sm",
    },
    { id: "description", header: "Description", accessor: (row) => row.description },
    {
      id: "category",
      header: "Category",
      accessor: (row) => row.category,
      ...(data !== null
        ? {
            edit: {
              kind: "select" as const,
              options: categoryOptionsFor(data.transactions),
            },
          }
        : {}),
    },
    {
      id: "subcategory",
      header: "Subcategory",
      accessor: (row) => row.subcategory,
      cell: (row) => (row.subcategory === "" ? "—" : row.subcategory),
      ...(data !== null
        ? {
            edit: {
              kind: "select" as const,
              options: [
                { value: "", label: "— none —" },
                ...[...new Set(
                  data.transactions
                    .map((row) => row.subcategory)
                    .filter((value) => value !== ""),
                )]
                  .sort((left, right) => left.localeCompare(right))
                  .map((value) => ({ value, label: value })),
              ],
            },
          }
        : {}),
    },
    {
      id: "amount",
      header: "Amount",
      accessor: (row) => row.amount,
      cell: (row) => formatMoney(row.amount),
      width: "sm",
    },
    {
      id: "source",
      header: "Source",
      accessor: (row) => row.source,
      cell: (row) => (row.source === "" ? "—" : row.source),
      width: "sm",
      ...(data !== null
        ? {
            edit: {
              kind: "select" as const,
              options: [
                { value: "", label: "— none —" },
                ...[...new Set(
                  data.transactions
                    .map((row) => row.source)
                    .filter((value) => value !== ""),
                )]
                  .sort((left, right) => left.localeCompare(right))
                  .map((value) => ({ value, label: value })),
              ],
            },
          }
        : {}),
    },
    {
      // §12.7zxk: the direction bucket tag — editable (deposit/payment/
      // loan or the untagged null).
      id: "bucket",
      header: "Bucket",
      accessor: (row) => row.bucket ?? "",
      cell: (row) => (row.bucket == null ? "—" : row.bucket),
      width: "sm",
      edit: {
        kind: "select" as const,
        options: [
          { value: "deposit", label: "Deposit" },
          { value: "payment", label: "Payment" },
          { value: "loan", label: "Loan" },
          { value: "", label: "— none — (untagged)" },
        ],
      },
    },
    { id: "notes", header: "Notes", accessor: (row) => row.notes, width: "lg" },
    {
      id: "edit",
      header: "",
      width: "sm",
      cell: (row) => (
        <EditActionCell
          row={row as unknown as Record<string, unknown>}
          busy={busyIds.includes(row.id)}
          onEdit={(raw) => setEditRow(raw as unknown as EditableTransactionRow)}
        />
      ),
    },
    {
      id: "delete",
      header: "",
      width: "sm",
      cell: (row) => (
        <DeleteActionCell
          row={row as unknown as Record<string, unknown>}
          busy={busyIds.includes(row.id)}
          onDelete={(id) => void deleteIncome(id)}
        />
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <PeriodPicker value={period} onChange={setPeriod} />
          {data && (
            <span className="text-sm text-muted-foreground">
              {formatDate(data.period_start)} – {formatDate(data.period_end)}
            </span>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void exportCsv()}
            disabled={exportBusy}
          >
            <Download className="size-3.5" />
            {exportBusy ? "Exporting…" : "Export CSV"}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={report.reload}
            disabled={report.loading}
          >
            <RefreshCw
              className={cn("size-3.5", report.loading && "animate-spin")}
            />
            Refresh
          </Button>
        </div>
      </div>

      {report.loading && !data && (
        <LoadingState label="Loading income report…" />
      )}
      {report.error && <ErrorState message={report.error} onRetry={report.reload} />}

      {data && (
        <>
          <IncomeWaterfallCard period={period} />

          <SourceTrendCard state={sourceMonthly} />

          {Number(data.unassigned_income) > 0 && (
            <UnassignedIncomeCallout data={data} />
          )}

          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            <StatCard
              label="Income transactions"
              value={String(data.transactions.length)}
              hint="Recorded income entries in the period"
            />
            <StatCard
              label="Bound sources"
              value={String(data.bound_source_count)}
              hint="Distinct income sources these rows bind to"
            />
            <StatCard
              label="Unassigned income"
              value={formatMoney(data.unassigned_income)}
              hint={
                data.unassigned_count === 0
                  ? "Every row has a source"
                  : `${data.unassigned_count} row(s) with no source bound`
              }
              tone={Number(data.unassigned_income) > 0 ? "warning" : "neutral"}
            />
          </div>

          <CategoryBreakdownCard
            title="Income by category"
            description="Share of total recorded income in the selected period."
            amounts={data.income_by_category}
            percentages={data.income_percentages}
            emptyMessage="No income recorded in this period."
          />

          <Card>
            <CardHeader>
              <CardTitle>Monthly income</CardTitle>
              <CardDescription>
                Recorded income by calendar month in the selected period.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {data.monthly.length > 0 ? (
                <DataTable<IncomeMonthPoint>
                  data={data.monthly}
                  columns={monthColumns}
                  height={Math.min(320, Math.max(180, 92 + data.monthly.length * 40))}
                  getRowId={(row) => row.month}
                />
              ) : (
                <EmptyState
                  title="No monthly income yet"
                  description="Add an income transaction to see the monthly series."
                />
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Income transactions</CardTitle>
              <CardDescription>
                Positive-amount transactions in the selected period, newest
                first.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <DataTable<Transaction>
                data={data.transactions}
                columns={transactionColumns}
                height={380}
                emptyMessage="No income transactions in this period."
                editable
                onCellEdit={updateTransactionField}
                onBulkApply={applyBulk}
                getRowId={(row) => String(row.id)}
              />
            </CardContent>
          </Card>

          {editRow !== null && (
            <TransactionEditDialog
              row={editRow}
              categories={categories.data ?? []}
              categoriesLoading={categories.loading && categories.data === null}
              categoriesError={categories.error}
              onRetryCategories={categories.reload}
              onCancel={() => setEditRow(null)}
              onSaved={() => {
                setEditRow(null);
                toast.success("Transaction updated");
                report.reload();
              }}
            />
          )}
        </>
      )}
    </div>
  );
}

/**
 * §12.7zl: the per-source monthly income curves — "did a payment stop or
 * dip" made visible. One curve per income source over the selected
 * period; the backend fills every month on every row (zeros included), so
 * a stopped payment reads as a drop to zero on the shared x-axis.
 */
function SourceTrendCard({
  state,
}: {
  state: ReturnType<typeof useAsyncData<SourceMonthlyResponse>>;
}) {
  if (state.loading && state.data === null) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Income per source over time</CardTitle>
        </CardHeader>
        <CardContent>
          <LoadingState label="Loading the source trend…" />
        </CardContent>
      </Card>
    );
  }
  if (state.error !== null && state.data === null) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Income per source over time</CardTitle>
        </CardHeader>
        <CardContent>
          <ErrorState message={state.error} onRetry={state.reload} />
        </CardContent>
      </Card>
    );
  }
  const data = state.data;
  if (data === null || data.sources.length === 0) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Income per source over time</CardTitle>
          <CardDescription>
            One curve per income source across the selected period — a
            payment that stops or dips reads as a drop to zero.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <EmptyState
            title="No source income yet"
            description="Record income transactions (or bind a source in Incomes → Income sources) to build the trend."
          />
        </CardContent>
      </Card>
    );
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle>Income per source over time</CardTitle>
        <CardDescription>
          One curve per income source across the selected period — a payment
          that stops or dips reads as a drop to zero. Sources beyond the top
          8 fold into "Other sources".
        </CardDescription>
      </CardHeader>
      <CardContent>
        <MultiLineChart
          series={data.sources.map((row) => ({
            key: row.source,
            label: row.source,
            values: row.months.map((point) => point.amount),
          }))}
          horizonMonths={data.months.length}
          xLabels={data.months.map((month) => month.slice(2))}
          ariaLabel="Income per source by month"
        />
      </CardContent>
    </Card>
  );
}

/**
 * §12.7zh: the actionable callout for income the waterfall files under
 * "Unassigned" — a source still needs creating/binding for these rows.
 */
function UnassignedIncomeCallout({ data }: { data: IncomeReport }) {
  return (
    <div className="rounded-lg border border-dashed bg-muted/30 p-3 text-sm">
      <p className="font-medium">
        {formatMoney(data.unassigned_income)} has no income source
      </p>
      <p className="text-muted-foreground">
        {data.unassigned_count} row(s) sit in the waterfall's "Unassigned"
        bucket. Create the source in Incomes → Income sources, then bind it
        from a row's edit dialog.
      </p>
    </div>
  );
}