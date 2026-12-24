import { useState } from "react";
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
import { MultiLineChart } from "@/components/charts/MultiLineChart";
import { StackedBarChart } from "@/components/charts/StackedBarChart";
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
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
import type {
  CategoryMonthlyResponse,
  MonthlyCashFlowPoint,
  OverallReport,
} from "@/types";

const cashFlowColumns: DataTableColumn<MonthlyCashFlowPoint>[] = [
  { id: "month", header: "Month", accessor: (row) => row.month, width: "sm" },
  { id: "income", header: "Income", accessor: (row) => row.income, cell: (row) => formatMoney(row.income), width: "sm" },
  { id: "payments", header: "Payments", accessor: (row) => row.payments, cell: (row) => formatMoney(row.payments), width: "sm" },
  { id: "net", header: "Net", accessor: (row) => row.net, cell: (row) => formatMoney(row.net), width: "sm" },
];

export function OverallReportTab() {
  const [period, setPeriod] = useState<PeriodRange>(thisMonthRange);
  const report = useAsyncData(
    () => api.get<OverallReport>(`/api/overall/report${rangeQuery(period)}`),
    [period],
  );
  /** §12.7zl: the per-category monthly spend series (the stacked chart). */
  const categoryMonthly = useAsyncData<CategoryMonthlyResponse>(
    () =>
      api.get<CategoryMonthlyResponse>(
        `/api/overall/category-monthly${rangeQuery(period)}`,
      ),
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

      <CashFlowCurveCard report={report} />

      <CategorySpendChartCard state={categoryMonthly} />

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
            <DataTable<MonthlyCashFlowPoint>
              data={data.monthly_cash_flow}
              columns={cashFlowColumns}
              height={Math.min(360, Math.max(200, 92 + data.monthly_cash_flow.length * 40))}
              getRowId={(row) => row.month}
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

/**
 * §12.7zl: the income-vs-payments curves — the trend view of the report's
 * own ``monthly_cash_flow`` data (no new endpoint): where the money comes
 * from vs where it goes, month by month, plus the net cash-flow line.
 */
function CashFlowCurveCard({
  report,
}: {
  report: ReturnType<typeof useAsyncData<OverallReport>>;
}) {
  const data = report.data;
  if (data === null || data.monthly_cash_flow.length === 0) {
    return null;
  }
  const months = data.monthly_cash_flow.map((point) => point.month);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Income vs payments over time</CardTitle>
        <CardDescription>
          Recorded income and payments by month with the net cash-flow line —
          the trend behind the monthly table.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <MultiLineChart
          series={[
            {
              key: "income",
              label: "Income",
              values: data.monthly_cash_flow.map((point) => point.income),
            },
            {
              key: "payments",
              label: "Payments",
              values: data.monthly_cash_flow.map((point) => point.payments),
            },
            {
              key: "net",
              label: "Net cash flow",
              values: data.monthly_cash_flow.map((point) => point.net),
              note: "income − payments",
            },
          ]}
          horizonMonths={months.length}
          xLabels={months.map((month) => month.slice(2))}
          ariaLabel="Income versus payments by month"
        />
      </CardContent>
    </Card>
  );
}

/**
 * §12.7zl: the stacked spending composition — per-category monthly spend
 * as stacked bars. The backend keeps the top 6 categories individual and
 * folds the tail into "Other"; every month appears (zeros included) so the
 * x-axis is continuous.
 */
function CategorySpendChartCard({
  state,
}: {
  state: ReturnType<typeof useAsyncData<CategoryMonthlyResponse>>;
}) {
  if (state.loading && state.data === null) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Spending composition over time</CardTitle>
        </CardHeader>
        <CardContent>
          <LoadingState label="Loading the spending composition…" />
        </CardContent>
      </Card>
    );
  }
  if (state.error !== null && state.data === null) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Spending composition over time</CardTitle>
        </CardHeader>
        <CardContent>
          <ErrorState message={state.error} onRetry={state.reload} />
        </CardContent>
      </Card>
    );
  }
  const data = state.data;
  if (data === null || data.categories.length === 0) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Spending composition over time</CardTitle>
          <CardDescription>
            Where the money goes each month — one stacked bar per month,
            split by category.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <EmptyState
            title="No spending in this period"
            description="Record payments (or import statements) to build the composition."
          />
        </CardContent>
      </Card>
    );
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle>Spending composition over time</CardTitle>
        <CardDescription>
          One stacked bar per month, split by spending category — the
          composition of where the money goes. The top 6 categories stay
          individual; the rest fold into "Other".
        </CardDescription>
      </CardHeader>
      <CardContent>
        <StackedBarChart
          months={data.months}
          series={data.categories.map((row) => ({
            key: row.category,
            label: row.category,
            values: row.months.map((point) => point.amount),
          }))}
          ariaLabel="Spending by category over time"
        />
      </CardContent>
    </Card>
  );
}