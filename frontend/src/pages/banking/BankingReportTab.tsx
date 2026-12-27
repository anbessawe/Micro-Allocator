import { useState } from "react";
import { Landmark, RefreshCw } from "lucide-react";

import { StatCard } from "@/components/common/StatCard";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { TransferEditDialog } from "@/components/banking/TransferEditDialog";
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import { EditTransferActionCell } from "@/components/grid/renderers";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { CashPositionCard } from "@/components/banking/CashPositionCard";
import { AllTransactionsCard } from "@/pages/banking/AllTransactionsCard";
import { StackedBarChart } from "@/components/charts/StackedBarChart";
import { api } from "@/lib/api";
import {
  accountDisplayName,
  accountKindLabel,
  groupAccountsByKind,
} from "@/lib/accounts";
import { formatDate, formatMoney, formatSignedMoney } from "@/lib/format";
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

const activityColumns: DataTableColumn<AccountActivityPoint>[] = [
  { id: "month", header: "Month", accessor: (row) => row.month, width: "sm" },
  { id: "inflow", header: "Money in", accessor: (row) => row.inflow, cell: (row) => formatMoney(row.inflow), width: "sm" },
  { id: "outflow", header: "Money out", accessor: (row) => row.outflow, cell: (row) => formatMoney(row.outflow), width: "sm" },
  { id: "net", header: "Net", accessor: (row) => row.net, cell: (row) => formatSignedMoney(row.net), width: "sm" },
  { id: "transaction_count", header: "Transactions", accessor: (row) => row.transaction_count, width: "sm" },
];

const transferColumnsFor = (
  onEditTransfer: (row: TransferRow) => void,
): DataTableColumn<TransferRow>[] => [
  { id: "transfer_date", header: "Date", accessor: (row) => row.transfer_date, cell: (row) => formatDate(row.transfer_date), width: "sm" },
  { id: "from_label", header: "From", accessor: (row) => row.from_label },
  { id: "to_label", header: "To", accessor: (row) => row.to_label },
  { id: "amount", header: "Amount", accessor: (row) => row.amount, cell: (row) => formatMoney(row.amount), width: "sm" },
  { id: "note", header: "Note", accessor: (row) => row.note },
  {
    id: "edit",
    header: "",
    width: "sm",
    cell: (row) => (
      <EditTransferActionCell
        row={row as unknown as Record<string, unknown>}
        onEditTransfer={(raw) => onEditTransfer(raw as unknown as TransferRow)}
      />
    ),
  },
];

const depositColumns: DataTableColumn<DepositReconciliationRow>[] = [
  { id: "month", header: "Month", accessor: (row) => row.month, width: "sm" },
  { id: "account_label", header: "Account", accessor: (row) => row.account_label },
  { id: "expected", header: "Expected", accessor: (row) => row.expected, cell: (row) => formatMoney(row.expected), width: "sm" },
  { id: "actual", header: "Actual", accessor: (row) => row.actual, cell: (row) => formatMoney(row.actual), width: "sm" },
  { id: "variance", header: "Variance", accessor: (row) => row.variance, cell: (row) => formatSignedMoney(row.variance), width: "sm" },
];

const loanColumns: DataTableColumn<LoanReconciliationRow>[] = [
  { id: "description", header: "Schedule", accessor: (row) => row.description },
  { id: "account_label", header: "Account", accessor: (row) => row.account_label },
  { id: "expected_monthly", header: "Expected/mo", accessor: (row) => row.expected_monthly, cell: (row) => formatMoney(row.expected_monthly), width: "sm" },
  { id: "matched", header: "Matched", accessor: (row) => row.matched, width: "sm" },
  { id: "mismatched", header: "Mismatched", accessor: (row) => row.mismatched, width: "sm" },
  { id: "unscheduled", header: "Unscheduled", accessor: (row) => row.unscheduled, width: "sm" },
];

const transferReconciliationColumnsFor = (
  onEditTransfer: (row: TransferRow) => void,
): DataTableColumn<TransferReconciliationRow>[] => [
  {
    id: "transfer",
    header: "Transfer",
    accessor: (row) =>
      `${row.transfer.from_label} → ${row.transfer.to_label} · ${formatMoney(row.transfer.amount)}`,
  },
  { id: "transfer_date", header: "Date", accessor: (row) => row.transfer.transfer_date, cell: (row) => formatDate(row.transfer.transfer_date), width: "sm" },
  {
    id: "paired",
    header: "Status",
    accessor: (row) => (row.paired ? "Paired" : "Flagged"),
    cell: (row) => (row.paired ? "Paired" : "Flagged"),
    width: "sm",
  },
  { id: "flag", header: "Flag", accessor: (row) => row.flag },
  {
    id: "edit",
    header: "",
    width: "sm",
    cell: (row) => (
      <EditTransferActionCell
        row={row.transfer as unknown as Record<string, unknown>}
        onEditTransfer={(raw) => onEditTransfer(raw as unknown as TransferRow)}
      />
    ),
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
                <DataTable<DepositReconciliationRow>
                  data={data.deposits}
                  columns={depositColumns}
                  height={Math.min(
                    280,
                    Math.max(140, 92 + data.deposits.length * 40),
                  )}
                  getRowId={(row) => `${row.month}-${row.account_label}`}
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
                <DataTable<TransferReconciliationRow>
                  data={data.transfers}
                  columns={transferReconciliationColumnsFor((row) => setEditRow(row))}
                  height={Math.min(
                    280,
                    Math.max(140, 92 + data.transfers.length * 40),
                  )}
                  getRowId={(row) => String(row.transfer.id)}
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
                <DataTable<LoanReconciliationRow>
                  data={data.loans}
                  columns={loanColumns}
                  height={Math.min(
                    280,
                    Math.max(140, 92 + data.loans.length * 40),
                  )}
                  getRowId={(row) => `${row.account_label}-${row.description}`}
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

const accountColumns: DataTableColumn<Account>[] = [
  {
    id: "label",
    header: "Account",
    accessor: (row) => accountDisplayName(row),
  },
  {
    id: "kind",
    header: "Type",
    accessor: (row) => accountKindLabel(row.kind),
    width: "sm",
  },
  { id: "account_number", header: "Number", accessor: (row) => row.account_number, width: "sm" },
  {
    id: "transaction_count",
    header: "Transactions",
    accessor: (row) => row.transaction_count,
    width: "sm",
  },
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
              <DataTable<AccountActivityPoint>
                data={data.months}
                columns={activityColumns}
                height={Math.min(
                  320,
                  Math.max(180, 92 + data.months.length * 40),
                )}
                getRowId={(row) => row.month}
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
              <DataTable<TransferRow>
                data={data.transfers}
                columns={transferColumnsFor((row) => setEditRow(row))}
                height={Math.min(
                  320,
                  Math.max(140, 92 + data.transfers.length * 40),
                )}
                getRowId={(row) => String(row.id)}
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

          {/* §12.7zxk: the all-transactions grid — every ledger row with
              its derived destination, view tabs and bulk edits. */}
          <AllTransactionsCard />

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
                  <DataTable<Account>
                    data={group.accounts}
                    columns={accountColumns}
                    height={Math.min(
                      320,
                      Math.max(140, 92 + group.accounts.length * 40),
                    )}
                    getRowId={(row) => String(row.id)}
                    onRowClicked={(account) =>
                      setExpandedId((current) =>
                        current === account.id ? null : account.id,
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