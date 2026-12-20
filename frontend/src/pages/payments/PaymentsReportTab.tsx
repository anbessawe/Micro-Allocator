import { useState } from "react";
import type { ColDef } from "ag-grid-community";
import { CreditCard, Download, RefreshCw } from "lucide-react";
import { toast } from "sonner";

import { CategoryBreakdownCard } from "@/components/common/CategoryBreakdown";
import { PeriodSelect } from "@/components/common/PeriodSelect";
import { StatCard } from "@/components/common/StatCard";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { DataGrid } from "@/components/grid/DataGrid";
import {
  DeleteActionCell,
  dateFormatter,
  moneyFormatter,
  textFormatter,
  type GridActionContext,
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
import { formatDate, formatMoney, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  PaymentMonthPoint,
  PaymentReport,
  Transaction,
} from "@/types";

const monthColumns: ColDef<PaymentMonthPoint>[] = [
  { field: "month", headerName: "Month", maxWidth: 140 },
  { field: "payments", headerName: "Payments", valueFormatter: moneyFormatter },
];
export function PaymentsReportTab() {
  const [days, setDays] = useState(90);
  const report = useAsyncData(
    () => api.get<PaymentReport>(`/api/payments/report?days=${days}`),
    [days],
  );

  const [busyIds, setBusyIds] = useState<number[]>([]);
  const [exportBusy, setExportBusy] = useState(false);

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

  const data = report.data;
  const transactionColumns: ColDef<Transaction>[] = [
    { field: "date", headerName: "Date", valueFormatter: dateFormatter },
    { field: "description", headerName: "Description", minWidth: 180 },
    { field: "category", headerName: "Category" },
    { field: "subcategory", headerName: "Subcategory", valueFormatter: textFormatter },
    {
      field: "amount",
      headerName: "Amount (signed)",
      valueFormatter: moneyFormatter,
    },
    { field: "source", headerName: "Source", maxWidth: 130, valueFormatter: textFormatter },
    { field: "notes", headerName: "Notes", valueFormatter: textFormatter },
    {
      colId: "actions",
      headerName: "",
      maxWidth: 110,
      sortable: false,
      filter: false,
      resizable: false,
      cellRenderer: DeleteActionCell,
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <PeriodSelect value={days} onChange={setDays} />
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
              label="Payment transactions"
              value={String(data.transactions.length)}
              hint="Recorded outflow entries"
            />
          </div>

          <CategoryBreakdownCard
            title="Payments by category"
            description="Share of total outflows in the selected period."
            amounts={data.payments_by_category}
            percentages={data.payment_percentages}
            emptyMessage="No payments recorded in this period."
          />

          <Card>
            <CardHeader>
              <CardTitle>Monthly payments</CardTitle>
              <CardDescription>
                Recorded outflows by calendar month in the selected period.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {data.monthly.length > 0 ? (
                <DataGrid<PaymentMonthPoint>
                  rowData={data.monthly}
                  columnDefs={monthColumns}
                  height={Math.min(320, Math.max(180, 92 + data.monthly.length * 40))}
                  getRowId={({ data: row }) => row.month}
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
              </CardDescription>
            </CardHeader>
            <CardContent>
              <DataGrid<Transaction>
                rowData={data.transactions}
                columnDefs={transactionColumns}
                height={380}
                emptyMessage="No payment transactions in this period."
                context={{ onDelete: (id: number) => void deletePayment(id), busyIds } satisfies GridActionContext}
                getRowId={({ data: row }) => String(row.id)}
              />
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}
