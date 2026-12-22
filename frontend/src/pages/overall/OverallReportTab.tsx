import { useState } from "react";
import type { ColDef } from "ag-grid-community";
import {
  ArrowRightLeft,
  CreditCard,
  Landmark,
  PiggyBank,
  RefreshCw,
  ShieldAlert,
  TrendingUp,
  Wallet,
} from "lucide-react";
import { Link } from "react-router-dom";

import { CategoryBreakdownCard } from "@/components/common/CategoryBreakdown";
import { PeriodPicker, rangeQuery, thisMonthRange, type PeriodRange } from "@/components/common/PeriodPicker";
import { StatCard } from "@/components/common/StatCard";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { AlertsFeedCard } from "@/components/alerts/AlertsFeedCard";
import { DataGrid } from "@/components/grid/DataGrid";
import {
  dateTimeFormatter,
  moneyFormatter,
  textFormatter,
} from "@/components/grid/renderers";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { api } from "@/lib/api";
import { formatMoney, formatPercent, isNegativeMoneyString } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type { LedgerEntry, MonthlyCashFlowPoint, OverallReport } from "@/types";

const cashFlowColumns: ColDef<MonthlyCashFlowPoint>[] = [
  { field: "month", headerName: "Month", maxWidth: 130 },
  { field: "income", headerName: "Income", valueFormatter: moneyFormatter },
  { field: "payments", headerName: "Payments", valueFormatter: moneyFormatter },
  { field: "net", headerName: "Net", valueFormatter: moneyFormatter },
];

const ledgerColumns: ColDef<LedgerEntry>[] = [
  { field: "ts", headerName: "Timestamp", valueFormatter: dateTimeFormatter },
  { field: "kind", headerName: "Kind", maxWidth: 140 },
  { field: "ticker", headerName: "Ticker", maxWidth: 100, valueFormatter: textFormatter },
  { field: "engine", headerName: "Engine", maxWidth: 100, valueFormatter: textFormatter },
  { field: "usd", headerName: "USD", valueFormatter: moneyFormatter },
  { field: "shares", headerName: "Shares" },
  { field: "pnl", headerName: "P&L", valueFormatter: moneyFormatter },
];

export function OverallReportTab() {
  const [period, setPeriod] = useState<PeriodRange>(thisMonthRange);
  const report = useAsyncData(
    () => api.get<OverallReport>(`/api/overall/report${rangeQuery(period)}`),
    [period],
  );
  const data = report.data;

  if (report.loading && !data) {
    return <LoadingState label="Loading overall financial report…" />;
  }
  if (report.error && !data) {
    return <ErrorState message={report.error} onRetry={report.reload} />;
  }
  if (!data) return null;

  const belowTarget = isNegativeMoneyString(data.savings_rate);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <Badge
            variant={data.mode === "live" ? "warning" : data.mode === "off" ? "outline" : "secondary"}
          >
            {data.mode === "live"
              ? "Live mode"
              : data.mode === "off"
                ? "Engine off"
                : "Paper mode"}
          </Badge>
          <Badge variant="outline">Health score: {data.health_score}</Badge>
          <Badge variant={data.paused ? "warning" : "outline"}>
            {data.paused ? "Investing paused" : "Investing active"}
          </Badge>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <PeriodPicker value={period} onChange={setPeriod} />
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

      {report.error && <ErrorState message={report.error} onRetry={report.reload} />}

      <AlertsFeedCard />

      {data.price_warnings.length > 0 && (
        <Alert variant="warning">
          <ShieldAlert className="size-4" />
          <AlertTitle>Price data warnings</AlertTitle>
          <AlertDescription>
            {data.price_warnings.map((warning) => (
              <span key={warning} className="block">
                {warning}
              </span>
            ))}
          </AlertDescription>
        </Alert>
      )}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Net financial position"
          value={formatMoney(data.net_worth)}
          hint="Investment value + free cash flow"
          icon={<Landmark className="size-4" />}
          tone={isNegativeMoneyString(data.net_worth) ? "negative" : "neutral"}
        />
        <StatCard
          label="Investment value"
          value={formatMoney(data.investment_value)}
          hint={`Principal ${formatMoney(data.investment_principal)} · Safe to pocket ${formatMoney(data.safe_to_pocket)}`}
          icon={<TrendingUp className="size-4" />}
        />
        <StatCard
          label="Total resources in"
          value={formatMoney(data.total_resources)}
          hint={`Income ${formatMoney(data.total_income)} + payouts ${formatMoney(data.investment_payouts)}`}
          icon={<ArrowRightLeft className="size-4" />}
        />
        <StatCard
          label="Free cash flow"
          value={formatMoney(data.free_cash_flow)}
          hint={`Resources − payments ${formatMoney(data.total_payments)} − contributions ${formatMoney(data.investment_contributions)}`}
          icon={<PiggyBank className="size-4" />}
          tone={isNegativeMoneyString(data.free_cash_flow) ? "negative" : "positive"}
        />
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="From income"
          value={formatMoney(data.total_income)}
          hint={`${Object.keys(data.income_by_category).length} income categories`}
          icon={<Wallet className="size-4" />}
        />
        <StatCard
          label="From investment payouts"
          value={formatMoney(data.investment_payouts)}
          hint="Payouts taken from the ledger in this period"
        />
        <StatCard
          label="Into investments"
          value={formatMoney(data.investment_contributions)}
          hint="Deposits contributed in this period"
        />
        <StatCard
          label="Out as payments"
          value={formatMoney(data.total_payments)}
          hint={`Child support ${formatMoney(data.child_support_paid)} · Mortgage ${formatMoney(data.mortgage_paid)}`}
          icon={<CreditCard className="size-4" />}
        />
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Savings rate"
          value={formatPercent(data.savings_rate)}
          hint={`Target ${formatPercent(data.savings_target_percent)} · ${belowTarget ? "negative cash flow" : "positive cash flow"}`}
          tone={belowTarget ? "negative" : "positive"}
        />
        <StatCard
          label="Tax escrow"
          value={formatMoney(data.investment_tax_escrow)}
          hint="Reserved for federal + Georgia tax"
        />
        <StatCard
          label="Safe to pocket"
          value={formatMoney(data.safe_to_pocket)}
          hint="Available payout capacity"
        />
        <StatCard
          label="Unrealized P&L"
          value={formatMoney(data.investment_unrealized)}
          hint="Market value minus cost basis"
          tone={isNegativeMoneyString(data.investment_unrealized) ? "negative" : "neutral"}
        />
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <CategoryBreakdownCard
          title="Income by category"
          description="Positive-amount transactions grouped by category for the selected period."
          amounts={data.income_by_category}
          percentages={data.income_percentages}
          emptyMessage="No income recorded in this period."
        />
        <CategoryBreakdownCard
          title="Payments by category"
          description="Outflows grouped by category, including child support and mortgage."
          amounts={data.payments_by_category}
          percentages={data.payment_percentages}
          emptyMessage="No payments recorded in this period."
        />
      </div>

      <Card>
        <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
          <div>
            <CardTitle>Monthly cash flow</CardTitle>
            <CardDescription>
              Recorded income and payments by calendar month in the selected
              period.
            </CardDescription>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" asChild>
              <Link to="/investments/report">Investments</Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link to="/incomes/report">Incomes</Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link to="/payments/report">Payments</Link>
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          {data.monthly_cash_flow.length > 0 ? (
            <DataGrid<MonthlyCashFlowPoint>
              rowData={data.monthly_cash_flow}
              columnDefs={cashFlowColumns}
              height={Math.min(360, Math.max(200, 92 + data.monthly_cash_flow.length * 40))}
              getRowId={({ data: row }) => row.month}
            />
          ) : (
            <EmptyState
              title="No cash flow in this period"
              description="Add income or payment transactions to populate monthly cash flow."
            />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Recent investment ledger</CardTitle>
          <CardDescription>
            Latest ledger entries recorded by the deterministic investing engine.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <DataGrid<LedgerEntry>
            rowData={data.recent_ledger}
            columnDefs={ledgerColumns}
            height={340}
            emptyMessage="No ledger entries yet."
          />
        </CardContent>
      </Card>
    </div>
  );
}