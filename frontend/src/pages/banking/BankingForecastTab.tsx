import { useMemo } from "react";
import { TrendingUp } from "lucide-react";

import { MultiLineChart } from "@/components/charts/MultiLineChart";
import { MortgagePlannerCard } from "@/components/mortgage/MortgagePlannerCard";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { DataGrid } from "@/components/grid/DataGrid";
import { moneyFormatter } from "@/components/grid/renderers";
import type { ColDef } from "ag-grid-community";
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
import { accountKindLabel } from "@/lib/accounts";
import { DebtSummaryCard } from "@/components/banking/DebtSummaryCard";
import {
  balanceCurveSeries,
  combinedMonthAxis,
  paddedSeriesValues,
} from "@/lib/banking";
import { useAsyncData } from "@/lib/hooks";
import type {
  Account,
  BankingForecastResponse,
  BankingForecastCurve,
} from "@/types";

/**
 * The S5 Banking forecast tab (§5.5/R6): per-account balance curves —
 * each account's historical cumulative net plus a trailing-average
 * projection — the D13 combined debt summary, and the per-loan payoff
 * planner (the planner itself stays per loan; the debt summary covers the
 * combined view). Read-only; accounts bind in the Settings tab.
 */
export function BankingForecastTab() {
  const forecast = useAsyncData<BankingForecastResponse>(
    () => api.get<BankingForecastResponse>("/api/accounts/forecast"),
    [],
  );

  return (
    <div className="space-y-6">
      <Alert>
        <TrendingUp className="size-4" />
        <AlertTitle>How this forecast works</AlertTitle>
        <AlertDescription>
          Historical curves are the cumulative net of each account's bound
          transactions. The projection extends the trailing-12-month average
          monthly net forward from the latest balance — a naive cash-flow
          extrapolation, not a budget model. Bind accounts and transactions in
          the Settings tab to make the curves meaningful.
        </AlertDescription>
      </Alert>

      {forecast.loading && !forecast.data && (
        <LoadingState label="Loading banking forecast…" />
      )}
      {forecast.error && !forecast.data && (
        <ErrorState message={forecast.error} onRetry={forecast.reload} />
      )}

      {forecast.data && forecast.data.curves.length === 0 && (
        <EmptyState
          title="No bound transactions yet"
          description="Bind transactions to accounts in the Banking settings tab, or commit statement imports with accounts, and the balance curves will appear here."
        />
      )}

      {forecast.data && forecast.data.curves.length > 0 && (
        <>
          <BalanceCurvesCard data={forecast.data} reload={forecast.reload} />
          <DebtSummaryCard />
          <MortgagePlannerCard />
        </>
      )}
    </div>
  );
}

const curveRowColumns: ColDef<BankingForecastCurve>[] = [
  {
    field: "account",
    headerName: "Account",
    minWidth: 200,
    valueGetter: (params) => {
      const account = params.data?.account as Account | undefined;
      return account ? account.label : "";
    },
  },
  {
    colId: "kind",
    headerName: "Kind",
    maxWidth: 140,
    valueGetter: (params) => {
      const account = params.data?.account as Account | undefined;
      return account ? accountKindLabel(account.kind) : "";
    },
  },
  {
    field: "latest_balance",
    headerName: "Latest balance",
    valueFormatter: moneyFormatter,
  },
  {
    field: "average_monthly_net",
    headerName: "Avg monthly net",
    valueFormatter: moneyFormatter,
  },
];

function BalanceCurvesCard({
  data,
  reload,
}: {
  data: BankingForecastResponse;
  reload: () => void;
}) {
  const series = useMemo(
    () => balanceCurveSeries(data.curves),
    [data.curves],
  );
  const axis = useMemo(() => combinedMonthAxis(series), [series]);
  const rows = useMemo(
    () => paddedSeriesValues(series, axis),
    [series, axis],
  );

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <TrendingUp className="size-4" />
            Balance curves by account
          </CardTitle>
          <CardDescription>
            Historical cumulative net (solid) and the trailing-average
            projection beyond the history window. One curve per account with
            bound transactions.
          </CardDescription>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="outline">
            {data.months} mo history · {data.projection_months} mo projection
          </Badge>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={reload}
          >
            Refresh
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <MultiLineChart
          series={rows}
          horizonMonths={axis.months.length}
          ariaLabel="Per-account balance history and projection chart"
        />
        <DataGrid<BankingForecastCurve>
          rowData={data.curves}
          columnDefs={curveRowColumns}
          height={Math.min(320, Math.max(140, 92 + data.curves.length * 40))}
          getRowId={({ data: row }) => `curve-${row.account.id}`}
        />
      </CardContent>
    </Card>
  );
}

