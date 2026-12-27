import { useState } from "react";
import { CreditCard, Download, RefreshCw, Target } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { CategoryBreakdownCard } from "@/components/common/CategoryBreakdown";
import {
  TransactionEditDialog,
  type EditableTransactionRow,
} from "@/components/common/TransactionEditDialog";
import { PeriodPicker, rangeQuery, thisMonthRange, type PeriodRange } from "@/components/common/PeriodPicker";
import { StatCard } from "@/components/common/StatCard";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { StackedBarChart } from "@/components/charts/StackedBarChart";
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import {
  DeleteActionCell,
  EditActionCell,
} from "@/components/grid/renderers";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { api } from "@/lib/api";
import { budgetOverBadge } from "@/lib/budget";
import { formatDate, formatMoney, safeErrorMessage, toIsoDateTime } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  BudgetStatusResponse,
  BudgetStatusRow,
  Category,
  PaymentMonthPoint,
  PaymentReport,
  RecategorizeResponse,
  Transaction,
  TransactionUpdate,
} from "@/types";

const monthColumns: DataTableColumn<PaymentMonthPoint>[] = [
  { id: "month", header: "Month", accessor: (row) => row.month, width: "sm" },
  { id: "payments", header: "Payments", accessor: (row) => row.payments, cell: (row) => formatMoney(row.payments), width: "sm" },
];

const budgetColumns: DataTableColumn<BudgetStatusRow>[] = [
  { id: "category", header: "Category", accessor: (row) => row.category },
  { id: "target", header: "Target", accessor: (row) => row.target, cell: (row) => formatMoney(row.target), width: "sm" },
  { id: "actual", header: "Actual (3-mo avg)", accessor: (row) => row.actual, cell: (row) => formatMoney(row.actual), width: "sm" },
  {
    id: "delta",
    header: "Delta",
    accessor: (row) => row.delta,
    cell: (row) => {
      const raw = row.delta;
      const amount = raw.startsWith("-") ? raw.slice(1) : raw;
      const sign = raw.startsWith("-") ? "-" : "+";
      return `${sign}${formatMoney(amount)}`;
    },
    width: "sm",
  },
  {
    id: "status",
    header: "Status",
    accessor: (row) => (row.over ? "Over budget" : "On track"),
    width: "sm",
  },
];
export function PaymentsReportTab() {
  const [period, setPeriod] = useState<PeriodRange>(thisMonthRange);
  const report = useAsyncData(
    () => api.get<PaymentReport>(`/api/payments/report${rangeQuery(period)}`),
    [period],
  );
  /** §11.8: budget targets vs. trailing-3-month actual spend. */
  const budget = useAsyncData(
    () => api.get<BudgetStatusResponse>("/api/payments/budget-status"),
    [],
  );

  const [busyIds, setBusyIds] = useState<number[]>([]);
  const [exportBusy, setExportBusy] = useState(false);
  /** Walkthrough fix path: bulk re-tag one category into another. */
  const categories = useAsyncData(
    () => api.get<Category[]>("/api/tracker/categories"),
    [],
  );
  const [recatSource, setRecatSource] = useState("");
  const [recatTarget, setRecatTarget] = useState("");
  const [recatFilter, setRecatFilter] = useState("");
  const [recatBusy, setRecatBusy] = useState(false);
  /** The row currently open in the inline edit dialog (null = closed). */
  const [editRow, setEditRow] = useState<EditableTransactionRow | null>(null);

  async function deletePayment(id: number) {
    if (!window.confirm("Delete this payment transaction?")) return;
    setBusyIds((prev) => [...prev, id]);
    try {
      await api.delete(`/api/tracker/transactions/${id}`);
      toast.success("Payment transaction deleted");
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

  async function recategorize() {
    if (recatSource === "" || recatTarget === "" || recatSource === recatTarget) {
      toast.error("Pick a source and a different target category.");
      return;
    }
    setRecatBusy(true);
    try {
      const result = await api.put<RecategorizeResponse>(
        "/api/tracker/transactions/recategorize",
        {
          source: recatSource,
          target: recatTarget,
          description_contains: recatFilter.trim() === "" ? null : recatFilter,
        },
      );
      toast.success(result.message);
      report.reload();
      budget.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setRecatBusy(false);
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
      budget.reload();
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
   * AG Grid defs. Category/Subcategory/Source are in-place dropdown cells
   * (options computed from the loaded rows + the fetched categories); the
   * Edit/Delete action cells carry the old EditActionCell/DeleteActionCell
   * renderers over verbatim; the rest stay read-only displays.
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
      header: "Amount (signed)",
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
          onDelete={(id) => void deletePayment(id)}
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
        <LoadingState label="Loading payment report…" />
      )}
      {report.error && <ErrorState message={report.error} onRetry={report.reload} />}

      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-3">
            <StatCard
              label="Total payments"
              value={formatMoney(data.total_payments)}
              hint="Negative-amount outflows in period"
              icon={<CreditCard className="size-4" />}
            />
            <StatCard
              label="Mortgage paid"
              value={formatMoney(data.mortgage_paid)}
              hint="Payments category total"
            />
            <StatCard
              label="Uncategorized rows"
              value={String(data.uncategorized_count)}
              hint={
                data.uncategorized_count === 0
                  ? "Every row has a deliberate category"
                  : `${formatMoney(data.uncategorized_amount)} in catchall categories`
              }
              tone={data.uncategorized_count > 0 ? "warning" : "neutral"}
            />
          </div>

          {data.uncategorized_count > 0 && (
            <div className="rounded-lg border border-dashed bg-muted/30 p-3 text-sm">
              <p className="font-medium">
                {data.uncategorized_count} row(s) sit in a catchall category
              </p>
              <p className="text-muted-foreground">
                {formatMoney(data.uncategorized_amount)} landed in Uncategorized
                / Other Expenses. Re-categorize them below, or add a merchant
                rule in Imports → Rules so the next import files them.
              </p>
            </div>
          )}

          <CategoryBreakdownCard
            title="Payments by category"
            description="Share of total outflows in the selected period."
            amounts={data.payments_by_category}
            percentages={data.payment_percentages}
            emptyMessage="No payments recorded in this period."
          />

          <BudgetStatusCard budget={budget} />

          <Card>
            <CardHeader>
              <CardTitle>Re-categorize rows</CardTitle>
              <CardDescription>
                Move every transaction in one category into another — the
                walkthrough fix for mis-filed imports (e.g. a card payment
                landing in Other Expenses instead of Transfers).
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {categories.error !== null && categories.data === null && (
                <ErrorState
                  message={categories.error}
                  onRetry={categories.reload}
                />
              )}
              {categories.loading && categories.data === null && (
                <LoadingState label="Loading categories…" />
              )}
              {categories.data !== null && categories.data.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                  <Select
                    value={recatSource}
                    onValueChange={setRecatSource}
                    disabled={recatBusy}
                  >
                    <SelectTrigger
                      className="w-56"
                      aria-label="Source category to move from"
                    >
                      <SelectValue placeholder="Move from…" />
                    </SelectTrigger>
                    <SelectContent>
                      {categories.data.map((category) => (
                        <SelectItem
                          key={category.id}
                          value={category.name}
                        >
                          {category.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <span className="text-sm text-muted-foreground">→</span>
                  <Select
                    value={recatTarget}
                    onValueChange={setRecatTarget}
                    disabled={recatBusy}
                  >
                    <SelectTrigger
                      className="w-56"
                      aria-label="Target category to move into"
                    >
                      <SelectValue placeholder="Move into…" />
                    </SelectTrigger>
                    <SelectContent>
                      {categories.data
                        .filter((category) => category.name !== recatSource)
                        .map((category) => (
                          <SelectItem
                            key={category.id}
                            value={category.name}
                          >
                            {category.name}
                          </SelectItem>
                        ))}
                    </SelectContent>
                  </Select>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={recatBusy || recatSource === "" || recatTarget === ""}
                    onClick={() => void recategorize()}
                  >
                    {recatBusy ? "Moving…" : "Re-categorize"}
                  </Button>
                </div>
              )}
              <div className="flex flex-wrap items-center gap-2">
                <Input
                  type="text"
                  value={recatFilter}
                  onChange={(event) => setRecatFilter(event.target.value)}
                  disabled={recatBusy}
                  placeholder="Description contains (optional)"
                  aria-label="Only move rows whose description contains this text"
                  className="w-64"
                />
                {recatFilter.trim() !== "" && (
                  <span className="text-xs text-muted-foreground">
                    Only rows whose description contains
                    "{recatFilter.trim()}" move; leave blank to move the whole
                    category.
                  </span>
                )}
              </div>
              {recatSource !== "" && recatSource === recatTarget && (
                <p className="text-xs text-muted-foreground">
                  The source and target must differ.
                </p>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Monthly payments</CardTitle>
              <CardDescription>
                Recorded outflows by calendar month in the selected period.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {data.monthly.length > 0 ? (
                <DataTable<PaymentMonthPoint>
                  data={data.monthly}
                  columns={monthColumns}
                  height={Math.min(320, Math.max(180, 92 + data.monthly.length * 40))}
                  getRowId={(row) => row.month}
                />
              ) : (
                <EmptyState
                  title="No monthly payments yet"
                  description="Add a payment transaction to see the monthly series."
                />
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Payment transactions</CardTitle>
              <CardDescription>
                Negative-amount outflows in the selected period, newest first.
                Click a Category/Subcategory/Source cell to re-file it, or
                select rows and apply a value to all of them at once.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <DataTable<Transaction>
                data={data.transactions}
                columns={transactionColumns}
                height={380}
                emptyMessage="No payment transactions in this period."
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
                budget.reload();
              }}
            />
          )}
        </>
      )}
    </div>
  );
}

/**
 * §11.8: budget targets vs. trailing-3-month actual spend. Read-only —
 * targets are managed in Payments Settings. Loading/empty/error states
 * included; the card hides entirely when no targets are saved (the empty
 * state only shows once at least one target exists … actually the API
 * returns rows: [] for no targets, so the empty state covers it).
 */
function BudgetStatusCard({
  budget,
}: {
  budget: ReturnType<typeof useAsyncData<BudgetStatusResponse>>;
}) {
  if (budget.loading && budget.data === null) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Target className="size-4" />
            Budget vs actual
          </CardTitle>
        </CardHeader>
        <CardContent>
          <LoadingState label="Loading budget status…" />
        </CardContent>
      </Card>
    );
  }
  if (budget.error !== null && budget.data === null) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Target className="size-4" />
            Budget vs actual
          </CardTitle>
        </CardHeader>
        <CardContent>
          <ErrorState message={budget.error} onRetry={budget.reload} />
        </CardContent>
      </Card>
    );
  }
  const data = budget.data;
  if (data === null || data.rows.length === 0) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Target className="size-4" />
            Budget vs actual
          </CardTitle>
          <CardDescription>
            Monthly budget targets compared against the trailing{" "}
            {data?.months ?? 3}-month average spend.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <EmptyState
            title="No budget targets set"
            description="Add monthly targets per category in Payments Settings to track overruns here."
          />
        </CardContent>
      </Card>
    );
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Target className="size-4" />
          Budget vs actual
        </CardTitle>
        <CardDescription>
          Monthly budget targets compared against the trailing {data.months}-
          month average spend (worst overruns first).
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <BudgetBars rows={data.rows} />
        <DataTable<BudgetStatusRow>
          data={data.rows}
          columns={budgetColumns}
          height={Math.min(320, Math.max(160, 80 + data.rows.length * 40))}
          emptyMessage="No budget targets set."
          getRowId={(row) => row.category}
        />
        <div className="flex flex-wrap gap-4 text-sm">
          <span className="text-muted-foreground">
            Total target:{" "}
            <span className="font-medium text-foreground">
              {formatMoney(data.total_target)}
            </span>
          </span>
          <span className="text-muted-foreground">
            Total actual:{" "}
            <span className="font-medium text-foreground">
              {formatMoney(data.total_actual)}
            </span>
          </span>
          {data.rows.some((row) => row.over) && (
            <Badge variant="warning">{budgetOverBadge(true)}</Badge>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

/**
 * §12.7zl: the budget-vs-actual bars — one bar per category, the target
 * and the trailing-month actual side by side. A single stacked bar per
 * category (the two bars read as one comparison unit); the over-budget
 * signal stays in the grid's Status column.
 */
function BudgetBars({ rows }: { rows: BudgetStatusRow[] }) {
  if (rows.length === 0) return null;
  return (
    <div className="space-y-1">
      <StackedBarChart
        months={rows.map((row) => row.category)}
        series={[
          {
            key: "target",
            label: "Target",
            values: rows.map((row) => row.target),
          },
          {
            key: "actual",
            label: "Actual (avg/mo)",
            values: rows.map((row) => row.actual),
          },
        ]}
        ariaLabel="Budget target versus actual spend per category"
      />
      <p className="text-xs text-muted-foreground">
        Target vs the trailing-month average spend per category — a bar
        taller than its neighbour is over budget.
      </p>
    </div>
  );
}
