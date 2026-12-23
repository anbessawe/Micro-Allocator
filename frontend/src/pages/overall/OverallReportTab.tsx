import { useState } from "react";
import type { ColDef } from "ag-grid-community";
import {
  Landmark,
  PiggyBank,
  RefreshCw,
  ShieldAlert,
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
  moneyFormatter,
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
import type { MonthlyCashFlowPoint, OverallReport } from "@/types";

const cashFlowColumns: ColDef<MonthlyCashFlowPoint>[] = [
  { field: "month", headerName: "Month", maxWidth: 130 },
  { field: "income", headerName: "Income", valueFormatter: moneyFormatter },
  { field: "payments", headerName: "Payments", valueFormatter: moneyFormatter },
  { field: "net", headerName: "Net", valueFormatter: moneyFormatter },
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
          label="Net worth incl. cash"
          value={formatMoney(data.net_worth_incl_cash)}
          hint={`Investments + free cash flow ${formatMoney(data.net_worth)} + bank cash ${formatMoney(data.cash_balance)}`}
          icon={<Landmark className="size-4" />}
          tone={isNegativeMoneyString(data.net_worth_incl_cash) ? "negative" : "positive"}
        />
        <StatCard
          label="Cash on hand"
          value={formatMoney(data.cash_balance)}
          hint="Recorded balances across your bank accounts"
          icon={<Wallet className="size-4" />}
        />
        <StatCard
          label="Free cash flow"
          value={formatMoney(data.free_cash_flow)}
          hint={`Income ${formatMoney(data.total_income)} + payouts − payments ${formatMoney(data.total_payments)}`}
          icon={<PiggyBank className="size-4" />}
          tone={isNegativeMoneyString(data.free_cash_flow) ? "negative" : "positive"}
        />
        <StatCard
          label="Savings rate"
          value={formatPercent(data.savings_rate)}
          hint={`Target ${formatPercent(data.savings_target_percent)}`}
          tone={belowTarget ? "negative" : "positive"}
        />
      </div>

      <ActionList data={data} />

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
    </div>
  );
}

/**
 * §12.7zh: the judgement layer — the things that need the user's attention
 * this period, derived from the report itself (no new endpoint). Empty
 * state when everything is settled, so a quiet month reads as quiet.
 */
function ActionList({ data }: { data: OverallReport }) {
  const items: { label: string; detail: string; to: string }[] = [];
  const investmentFlows =
    !isZeroMoney(data.investment_contributions) ||
    !isZeroMoney(data.investment_payouts);
  if (investmentFlows) {
    items.push({
      label: "Investment activity this period",
      detail: `Contributions ${formatMoney(data.investment_contributions)} · payouts ${formatMoney(data.investment_payouts)} — review in Investments`,
      to: "/investments/report",
    });
  }
  if (isZeroMoney(data.investment_value) && !isZeroMoney(data.cash_balance)) {
    items.push({
      label: "No investments yet",
      detail: `${formatMoney(data.cash_balance)} of cash is idle — the portfolio needs deposit/payout records to project`,
      to: "/investments/settings",
    });
  }
  if (!isZeroMoney(data.investment_unrealized) && isNegativeMoneyString(data.investment_unrealized)) {
    items.push({
      label: "Unrealized loss",
      detail: `${formatMoney(data.investment_unrealized)} below cost basis — check the scorecard before adding`,
      to: "/investments/report",
    });
  }
  if (isNegativeMoneyString(data.savings_rate)) {
    items.push({
      label: "Negative cash flow",
      detail: "Payments exceeded income this period — trim a category",
      to: "/payments/report",
    });
  }
  if (data.price_warnings.length === 0 && items.length === 0) {
    return (
      <div className="rounded-lg border bg-muted/30 p-3 text-sm text-muted-foreground">
        Everything is settled — no action needed this period.
      </div>
    );
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle>Needs your attention</CardTitle>
        <CardDescription>
          Derived from this period's report — the gaps worth a decision.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-2">
        {items.map((item) => (
          <div
            key={item.label}
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3"
          >
            <div className="min-w-0">
              <p className="text-sm font-medium">{item.label}</p>
              <p className="text-xs text-muted-foreground">{item.detail}</p>
            </div>
            <Button variant="outline" size="sm" asChild>
              <Link to={item.to}>Open</Link>
            </Button>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

/** True when a decimal money string is exactly zero ("0", "0.00", "-0.0"). */
function isZeroMoney(value: string): boolean {
  return /^[+-]?0+(?:\.0+)?$/.test(value.trim());
}