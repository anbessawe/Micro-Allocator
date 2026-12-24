import { useState } from "react";
import type { ColDef } from "ag-grid-community";
import { Landmark, RefreshCw } from "lucide-react";

import { StatCard } from "@/components/common/StatCard";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { TransferEditDialog } from "@/components/banking/TransferEditDialog";
import { DataGrid } from "@/components/grid/DataGrid";
import {
  dateFormatter,
  moneyFormatter,
  signedMoneyFormatter,
  EditTransferActionCell,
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
import { Badge } from "@/components/ui/badge";
import { DebtSummaryCard } from "@/components/banking/DebtSummaryCard";
import { CashPositionCard } from "@/components/banking/CashPositionCard";
import { StackedBarChart } from "@/components/charts/StackedBarChart";
import { api } from "@/lib/api";
import {
  accountDisplayName,
  accountKindLabel,
  groupAccountsByKind,
} from "@/lib/accounts";
import { formatMoney } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import { toast } from "sonner";
import type {
  Account,
  AccountActivityPoint,
  AccountActivityResponse,
  AccountsResponse,
  DepositReconciliationRow,
  LoanReconciliationRow,
  ReconciliationResponse,
  TransferRow,
  TransferReconciliationRow,
  TransfersMonthlyResponse,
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
  {
    colId: "edit",
    headerName: "",
    maxWidth: 120,
    sortable: false,
    filter: false,
    resizable: false,
    cellRenderer: EditTransferActionCell,
  },
];

const depositColumns: ColDef<DepositReconciliationRow>[] = [
  { field: "month", headerName: "Month", maxWidth: 140 },
  { field: "account_label", headerName: "Account", minWidth: 170 },
  { field: "expected", headerName: "Expected", valueFormatter: moneyFormatter },
  { field: "actual", headerName: "Actual", valueFormatter: moneyFormatter },
  { field: "variance", headerName: "Variance", valueFormatter: signedMoneyFormatter },
];

const loanColumns: ColDef<LoanReconciliationRow>[] = [
  { field: "description", headerName: "Schedule", minWidth: 170 },
  { field: "account_label", headerName: "Account", minWidth: 170 },
  { field: "expected_monthly", headerName: "Expected/mo", valueFormatter: moneyFormatter },
  { field: "matched", headerName: "Matched", maxWidth: 120 },
  { field: "mismatched", headerName: "Mismatched", maxWidth: 130 },
  { field: "unscheduled", headerName: "Unscheduled", maxWidth: 130 },
];

const transferReconciliationColumns: ColDef<TransferReconciliationRow>[] = [
  {
    field: "transfer",
    headerName: "Transfer",
    minWidth: 200,
    valueGetter: (params) => {
      const row = params.data;
      if (!row) return "";
      return `${row.transfer.from_label} → ${row.transfer.to_label} · ${formatMoney(row.transfer.amount)}`;
    },
  },
  { field: "transfer", headerName: "Date", maxWidth: 150, valueFormatter: dateFormatter },
  {
    field: "paired",
    headerName: "Status",
    maxWidth: 130,
    cellRenderer: (params: { value: boolean }) =>
      params.value ? "Paired" : "Flagged",
  },
  { field: "flag", headerName: "Flag", minWidth: 160 },
  {
    colId: "edit",
    headerName: "",
    maxWidth: 120,
    sortable: false,
    filter: false,
    resizable: false,
    cellRenderer: EditTransferActionCell,
  },
];

function ReconcileCards() {
  const reconciliation = useAsyncData<ReconciliationResponse>(
    () => api.get<ReconciliationResponse>("/api/accounts/reconciliation"),
    [],
  );
  const accounts = useAsyncData<AccountsResponse>(
    () => api.get<AccountsResponse>("/api/accounts"),
    [],
  );
  /** The transfer row currently open in the edit dialog (null = closed). */
  const [editRow, setEditRow] = useState<TransferRow | null>(null);
  const data = reconciliation.data;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          Reconciliation
          {data && (
            <Badge variant={data.status === "ok" ? "secondary" : "outline"}>
              {data.status === "ok" ? "All reconciled" : "Needs review"}
            </Badge>
          )}
        </CardTitle>
        <CardDescription>
          Deposit, transfer and loan reconciliation over the last 24 months —
          expected schedule amounts vs the bound transactions, deterministically
          (no LLM).
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        {reconciliation.loading && !data && (
          <LoadingState label="Loading reconciliation…" />
        )}
        {reconciliation.error && (
          <ErrorState message={reconciliation.error} onRetry={reconciliation.reload} />
        )}
        {data && (
          <>
            <div className="grid gap-4 sm:grid-cols-3">
              <StatCard
                label="Deposit gaps"
                value={String(
                  data.deposits.filter((row) => row.variance !== "0.00")
                    .length + data.missing_deposit_count,
                )}
                icon={<Landmark className="size-4" />}
                hint={
                  data.missing_deposit_count > 0
                    ? "Months where deposits differ from the schedule — including months with no deposit at all"
                    : "Months where deposits differ from the schedule"
                }
              />
              <StatCard
                label="Flagged transfers"
                value={String(data.flagged_transfer_count)}
                hint="Transfers missing a leg or an account side"
              />
              <StatCard
                label="Loans in review"
                value={String(data.loans.filter((row) => row.status === "review").length)}
                hint="Schedules whose outflows do not match"
              />
            </div>

            <div className="space-y-2">
              <h3 className="text-sm font-semibold">Deposits vs income schedules</h3>
              {data.deposits.length > 0 ? (
                <DataGrid<DepositReconciliationRow>
                  rowData={data.deposits}
                  columnDefs={depositColumns}
                  height={Math.min(
                    280,
                    Math.max(140, 92 + data.deposits.length * 40),
                  )}
                  getRowId={({ data: row }) => `${row.month}-${row.account_label}`}
                />
              ) : (
                <EmptyState
                  title="No deposit rows yet"
                  description="Bind an income schedule to an account (Incomes settings) and import deposits to see the variance."
                />
              )}
            </div>

            <div className="space-y-2">
              <h3 className="text-sm font-semibold">
                Transfer leg accounting
                {data.flagged_transfer_count > 0 && (
                  <Badge variant="outline" className="ml-2">
                    {data.flagged_transfer_count} flagged
                  </Badge>
                )}
              </h3>
              {data.transfers.length > 0 ? (
                <DataGrid<TransferReconciliationRow>
                  rowData={data.transfers}
                  columnDefs={transferReconciliationColumns}
                  height={Math.min(
                    280,
                    Math.max(140, 92 + data.transfers.length * 40),
                  )}
                  context={
                    {
                      onEditTransfer: (row: Record<string, unknown>) =>
                        setEditRow(
                          (row as unknown as TransferReconciliationRow).transfer,
                        ),
                    } satisfies GridActionContext
                  }
                  getRowId={({ data: row }) => String(row.transfer.id)}
                />
              ) : (
                <EmptyState
                  title="No transfers yet"
                  description="Card payments and internal transfers land here with their leg-accounting status."
                />
              )}
            </div>

            <div className="space-y-2">
              <h3 className="text-sm font-semibold">Loans vs bound outflows</h3>
              {data.loans.length > 0 ? (
                <DataGrid<LoanReconciliationRow>
                  rowData={data.loans}
                  columnDefs={loanColumns}
                  height={Math.min(
                    280,
                    Math.max(140, 92 + data.loans.length * 40),
                  )}
                  getRowId={({ data: row }) => `${row.account_label}-${row.description}`}
                />
              ) : (
                <EmptyState
                  title="No bound payment schedules yet"
                  description="Bind a payment schedule to an account (Payments settings) to reconcile its months."
                />
              )}
            </div>

            {editRow !== null && (
              <TransferEditDialog
                row={editRow}
                accounts={accounts.data?.accounts ?? []}
                accountsLoading={accounts.loading && accounts.data === null}
                accountsError={accounts.error}
                onRetryAccounts={accounts.reload}
                onCancel={() => setEditRow(null)}
                onSaved={() => {
                  setEditRow(null);
                  toast.success("Transfer updated");
                  reconciliation.reload();
                  accounts.reload();
                }}
                onDeleted={() => {
                  setEditRow(null);
                  toast.success("Transfer deleted");
                  reconciliation.reload();
                }}
              />
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}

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
  /** §12.7zl: the monthly transfer totals — the internal-flow chart. */
  const transfersMonthly = useAsyncData<TransfersMonthlyResponse>(
    () => api.get<TransfersMonthlyResponse>("/api/accounts/transfers/monthly"),
    [],
  );
  const data = transfers.data;
  const accounts = useAsyncData<AccountsResponse>(
    () => api.get<AccountsResponse>("/api/accounts"),
    [],
  );
  /** The transfer row currently open in the edit dialog (null = closed). */
  const [editRow, setEditRow] = useState<TransferRow | null>(null);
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
            <TransfersMonthlyChart state={transfersMonthly} />
            {data.transfers.length > 0 ? (
              <DataGrid<TransferRow>
                rowData={data.transfers}
                columnDefs={transferColumns}
                height={Math.min(
                  320,
                  Math.max(140, 92 + data.transfers.length * 40),
                )}
                context={
                  {
                    onEditTransfer: (row: Record<string, unknown>) =>
                      setEditRow(row as unknown as TransferRow),
                  } satisfies GridActionContext
                }
                getRowId={({ data: row }) => String(row.id)}
              />
            ) : (
              <EmptyState
                title="No transfers yet"
                description="Import a card payment (Payment/Credit rows) or a combined statement with internal transfer legs to build the ledger."
              />
            )}
            {editRow !== null && (
              <TransferEditDialog
                row={editRow}
                accounts={accounts.data?.accounts ?? []}
                accountsLoading={accounts.loading && accounts.data === null}
                accountsError={accounts.error}
                onRetryAccounts={accounts.reload}
                onCancel={() => setEditRow(null)}
                onSaved={() => {
                  setEditRow(null);
                  toast.success("Transfer updated");
                  transfers.reload();
                  accounts.reload();
                }}
                onDeleted={() => {
                  setEditRow(null);
                  toast.success("Transfer deleted");
                  transfers.reload();
                }}
              />
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}

/**
 * §12.7zl: the internal-flow chart — monthly transfer totals as bars.
 * Full history (every month from the first to the last transfer, zeros
 * included), so the x-axis is continuous and a quiet month reads as zero.
 */
function TransfersMonthlyChart({
  state,
}: {
  state: ReturnType<typeof useAsyncData<TransfersMonthlyResponse>>;
}) {
  if (state.loading && state.data === null) {
    return <LoadingState label="Loading the transfer trend…" />;
  }
  if (state.error !== null && state.data === null) {
    return (
      <ErrorState message={state.error} onRetry={state.reload} />
    );
  }
  const data = state.data;
  if (data === null || data.months.length === 0) return null;
  return (
    <div className="space-y-2">
      <h3 className="text-sm font-semibold">Transfer flow over time</h3>
      <StackedBarChart
        months={data.months.map((point) => point.month)}
        series={[
          {
            key: "transfers",
            label: "Transfers moved",
            values: data.months.map((point) => point.amount),
          },
        ]}
        ariaLabel="Monthly transfer totals"
      />
    </div>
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

          <CashPositionCard />

          <TransfersCard />

          <ReconcileCards />

          <DebtSummaryCard />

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