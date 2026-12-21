import { useState } from "react";
import type { ColDef } from "ag-grid-community";
import { Landmark, RefreshCw } from "lucide-react";

import { StatCard } from "@/components/common/StatCard";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { DataGrid } from "@/components/grid/DataGrid";
import {
  dateFormatter,
  moneyFormatter,
  signedMoneyFormatter,
} from "@/components/grid/renderers";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { api } from "@/lib/api";
import {
  accountDisplayName,
  accountKindLabel,
  groupAccountsByKind,
} from "@/lib/accounts";
import { formatMoney } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  Account,
  AccountActivityPoint,
  AccountActivityResponse,
  AccountsResponse,
  TransferRow,
  TransfersResponse,
} from "@/types";

const activityColumns: ColDef<AccountActivityPoint>[] = [
  { field: "month", headerName: "Month", maxWidth: 140 },
  { field: "inflow", headerName: "Money in", valueFormatter: moneyFormatter },
  { field: "outflow", headerName: "Money out", valueFormatter: moneyFormatter },
  { field: "net", headerName: "Net", valueFormatter: signedMoneyFormatter },
  { field: "transaction_count", headerName: "Transactions", maxWidth: 130 },
];

const transferColumns: ColDef<TransferRow>[] = [
  { field: "transfer_date", headerName: "Date", maxWidth: 150, valueFormatter: dateFormatter },
  { field: "from_label", headerName: "From", minWidth: 170 },
  { field: "to_label", headerName: "To", minWidth: 170 },
  { field: "amount", headerName: "Amount", valueFormatter: moneyFormatter },
  { field: "note", headerName: "Note", minWidth: 200 },
];

const accountColumns: ColDef<Account>[] = [
  {
    field: "label",
    headerName: "Account",
    minWidth: 200,
    valueGetter: (params) =>
      params.data === undefined ? "" : accountDisplayName(params.data),
  },
  {
    field: "kind",
    headerName: "Type",
    maxWidth: 140,
    valueGetter: (params) =>
      params.data === undefined ? "" : accountKindLabel(params.data.kind),
  },
  { field: "account_number", headerName: "Number", maxWidth: 170 },
  { field: "transaction_count", headerName: "Transactions", maxWidth: 130 },
];

function ActivityCard({ account }: { account: Account }) {
  const activity = useAsyncData<AccountActivityResponse>(
    () => api.get<AccountActivityResponse>(`/api/accounts/activity/${account.id}`),
    [account.id],
  );
  const data = activity.data;
  return (
    <Card>
      <CardHeader>
        <CardTitle>{accountDisplayName(account)}</CardTitle>
        <CardDescription>
          {accountKindLabel(account.kind)}
          {account.account_number !== ""
            ? ` · ${account.account_number}`
            : ""}{" "}
          — monthly money in/out from bound transactions.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {activity.loading && !data && (
          <LoadingState label="Loading account activity…" />
        )}
        {activity.error && (
          <ErrorState message={activity.error} onRetry={activity.reload} />
        )}
        {data && (
          <>
            <div className="grid gap-4 sm:grid-cols-3">
              <StatCard
                label="Total in"
                value={formatMoney(data.total_inflow)}
                icon={<Landmark className="size-4" />}
              />
              <StatCard
                label="Total out"
                value={formatMoney(data.total_outflow)}
              />
              <StatCard
                label="Net"
                value={formatMoney(data.total_net)}
                tone={
                  data.total_net.startsWith("-")
                    ? "negative"
                    : data.total_net === "0.00"
                      ? "neutral"
                      : "positive"
                }
              />
            </div>
            {data.months.length > 0 ? (
              <DataGrid<AccountActivityPoint>
                rowData={data.months}
                columnDefs={activityColumns}
                height={Math.min(
                  320,
                  Math.max(180, 92 + data.months.length * 40),
                )}
                getRowId={({ data: row }) => row.month}
              />
            ) : (
              <EmptyState
                title="No bound transactions yet"
                description="Bind transactions to this account in Banking settings (or import with the account selected) to build its series."
              />
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}

function TransfersCard() {
  const transfers = useAsyncData<TransfersResponse>(
    () => api.get<TransfersResponse>("/api/accounts/transfers"),
    [],
  );
  const data = transfers.data;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Transfers</CardTitle>
        <CardDescription>
          Money moved between your own accounts — card payments and internal
          transfers. Counted once in net worth; never income or a payment.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {transfers.loading && !data && (
          <LoadingState label="Loading the transfer ledger…" />
        )}
        {transfers.error && (
          <ErrorState message={transfers.error} onRetry={transfers.reload} />
        )}
        {data && (
          <>
            <div className="grid gap-4 sm:grid-cols-2">
              <StatCard
                label="Transfers"
                value={String(data.transfer_count)}
                icon={<Landmark className="size-4" />}
                hint="One row per inter-account move"
              />
              <StatCard
                label="Total moved"
                value={formatMoney(data.total_transfers)}
              />
            </div>
            {data.transfers.length > 0 ? (
              <DataGrid<TransferRow>
                rowData={data.transfers}
                columnDefs={transferColumns}
                height={Math.min(
                  320,
                  Math.max(140, 92 + data.transfers.length * 40),
                )}
                getRowId={({ data: row }) => String(row.id)}
              />
            ) : (
              <EmptyState
                title="No transfers yet"
                description="Import a card payment (Payment/Credit rows) or a combined statement with internal transfer legs to build the ledger."
              />
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}

export function BankingReportTab() {
  const accountsState = useAsyncData<AccountsResponse>(
    () => api.get<AccountsResponse>("/api/accounts"),
    [],
  );
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const data = accountsState.data;
  const accounts = data?.accounts ?? [];
  const groups = groupAccountsByKind(accounts);

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <p className="text-sm text-muted-foreground">
          Every bank, card and lender account, grouped by type. Select an
          account to expand its monthly in/out report.
        </p>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={accountsState.reload}
          disabled={accountsState.loading}
        >
          <RefreshCw
            className={cn(
              "size-3.5",
              accountsState.loading && "animate-spin",
            )}
          />
          Refresh
        </Button>
      </div>

      {accountsState.loading && !data && (
        <LoadingState label="Loading accounts…" />
      )}
      {accountsState.error && (
        <ErrorState message={accountsState.error} onRetry={accountsState.reload} />
      )}

      {data && accounts.length === 0 && (
        <EmptyState
          title="No accounts yet"
          description="Create accounts in Banking settings, or import a statement/CSV from the Imports inbox and bind it to an account."
        />
      )}

      {data && accounts.length > 0 && (
        <>
          <div className="grid gap-4 sm:grid-cols-3">
            <StatCard
              label="Accounts"
              value={String(accounts.length)}
              icon={<Landmark className="size-4" />}
              hint="Banking accounts, cards and loans"
            />
            <StatCard
              label="Bound transactions"
              value={String(
                accounts.reduce(
                  (total, account) => total + account.transaction_count,
                  0,
                ),
              )}
              hint="Transactions linked to an account"
            />
          </div>

          <TransfersCard />

          <Card>
            <CardHeader>
              <CardTitle>Accounts by type</CardTitle>
              <CardDescription>
                Checking, savings, credit cards, mortgages, investments and
                payroll sources.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-6">
              {groups.map((group) => (
                <div key={group.kind} className="space-y-2">
                  <div className="flex items-center gap-2">
                    <h3 className="text-sm font-semibold">{group.label}</h3>
                    <Badge variant="secondary">{group.accounts.length}</Badge>
                  </div>
                  <DataGrid<Account>
                    rowData={group.accounts}
                    columnDefs={accountColumns}
                    height={Math.min(
                      320,
                      Math.max(140, 92 + group.accounts.length * 40),
                    )}
                    getRowId={({ data: row }) => String(row.id)}
                    onRowClicked={(params) =>
                      setExpandedId((current) =>
                        current === params.data.id ? null : params.data.id,
                      )
                    }
                  />
                  {group.accounts
                    .filter((account) => account.id === expandedId)
                    .map((account) => (
                      <ActivityCard key={account.id} account={account} />
                    ))}
                </div>
              ))}
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}