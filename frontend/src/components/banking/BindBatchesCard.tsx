import { useMemo } from "react";
import { Link2 } from "lucide-react";
import { toast } from "sonner";

import { ErrorState, LoadingState } from "@/components/common/States";
import {
  DataTable,
  type DataTableColumn,
} from "@/components/grid/DataTable";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { api } from "@/lib/api";
import { accountDisplayName } from "@/lib/accounts";
import { batchDisplayName } from "@/lib/imports";
import {
  formatDate,
  formatMoney,
  safeErrorMessage,
  toIsoDateTime,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type { Account, ImportBatch, Transaction } from "@/types";

/** The Account cell's "leave the row unbound" option value. */
const UNBOUND_ACCOUNT_VALUE = "";

/**
 * One unbound row of a batch — the grid's row shape: the transaction
 * plus its derived account display name ("— unbound —" when the row
 * carries no binding).
 */
interface BindRow extends Transaction {
  account_label: string;
}

/**
 * The bind card (user request 2026-12-21; per-row binding 2026-12-31):
 * every import batch that still has unbound rows renders a grid of its
 * unbound transactions — date, description, amount, category — and the
 * row's Account cell is the app's own editable-select contract (the
 * All-transactions grid's Account column): the double-click opens a
 * Select over every account, the choice writes ``account_id`` through
 * the full-row ``PUT /api/tracker/transactions/{id}``, and the
 * server re-stamps the row's institution FK so the two surfaces can
 * never disagree. The whole-batch bind survives as the grid's
 * select-all + "Apply account…" bulk-apply. Batches with 0 unbound
 * rows (fully bound or reverted) are hidden; an empty list renders the
 * "nothing to bind" state.
 */
export function BindBatchesCard() {
  const batches = useAsyncData(() => api.get<ImportBatch[]>("/api/imports/batches"), []);
  const accounts = useAsyncData(
    () => api.get<{ accounts: Account[] }>("/api/accounts"),
    [],
  );
  // §12.7zxs: the transactions the card renders — the same fetch the
  // All-transactions grid makes; the card narrows to the rows whose
  // ``import_batch_id`` points at a visible (unreverted, unbound) batch.
  const transactions = useAsyncData(
    () => api.get<Transaction[]>("/api/tracker/transactions"),
    [],
  );

  const accountList = accounts.data?.accounts ?? [];
  const accountById = useMemo(
    () => new Map(accountList.map((account) => [account.id, account])),
    [accountList],
  );

  const visibleBatches = useMemo(
    () =>
      (batches.data ?? []).filter(
        (batch) => batch.reverted_at === null && batch.unbound_count > 0,
      ),
    [batches.data],
  );

  /** The visible batch ids as a set — the row filter keys off it. */
  const visibleBatchIds = useMemo(
    () => new Set(visibleBatches.map((batch) => batch.id)),
    [visibleBatches],
  );

  /** The card's rows, grouped by their batch: one grid per batch. */
  const rowsByBatch = useMemo(() => {
    const grouped = new Map<number, BindRow[]>();
    for (const tx of transactions.data ?? []) {
      const batchId = tx.import_batch_id;
      if (batchId === null || batchId === undefined) continue;
      if (!visibleBatchIds.has(batchId)) continue;
      const account =
        tx.account_id !== null && tx.account_id !== undefined
          ? accountById.get(tx.account_id)
          : undefined;
      const row: BindRow = {
        ...tx,
        account_label:
          account !== undefined ? accountDisplayName(account) : "— unbound —",
      };
      const existing = grouped.get(batchId);
      if (existing === undefined) grouped.set(batchId, [row]);
      else existing.push(row);
    }
    return grouped;
  }, [transactions.data, visibleBatchIds, accountById]);

  /** The Account column's options — every account by display name,
   *  plus the clearing "— unbound —" (the grid's edit-select contract:
   *  the accessor is the RAW id, the option values are the raw id
   *  strings). */
  function accountOptions(): { value: string; label: string }[] {
    return [
      { value: UNBOUND_ACCOUNT_VALUE, label: "— unbound —" },
      ...accountList.map((account) => ({
        value: String(account.id),
        label: accountDisplayName(account),
      })),
    ];
  }

  /** One row's binding: the full-row PUT the All-transactions grid
   *  uses — every field pre-filled from the row, ``account_id`` the
   *  only changed value. Throws on failure (the callers toast). */
  async function putRow(row: BindRow, accountId: number | null) {
    await api.put(`/api/tracker/transactions/${row.id}`, {
      date: toIsoDateTime(row.date),
      description: row.description,
      amount: row.amount,
      category: row.category,
      subcategory: row.subcategory,
      is_child_support: row.is_child_support,
      source: row.source,
      notes: row.notes,
      account_id: accountId,
      source_id: row.source_id ?? null,
      bucket: row.bucket ?? null,
    });
  }

  /** Reload the three lists after any binding change (the batch's
   *  unbound count, the account counts, the rows themselves). */
  function reloadAll() {
    batches.reload();
    accounts.reload();
    transactions.reload();
  }

  const columns = useMemo<DataTableColumn<BindRow>[]>(
    () => [
      {
        id: "date",
        header: "Date",
        accessor: (row) => row.date,
        cell: (row) => formatDate(row.date),
        width: "sm",
      },
      {
        id: "description",
        header: "Description",
        accessor: (row) => row.description,
      },
      {
        id: "amount",
        header: "Amount",
        accessor: (row) => row.amount,
        cell: (row) => formatMoney(row.amount),
        width: "sm",
      },
      {
        id: "category",
        header: "Category",
        accessor: (row) => row.category,
        width: "sm",
      },
      {
        // The binding column — the All-transactions grid's Account
        // contract: the accessor is the RAW id (the controlled Select's
        // value must match an option value); the cell renders the
        // display label. The choice writes account_id through the
        // full-row PUT; the server re-stamps the institution FK.
        id: "account",
        header: "Account",
        accessor: (row) =>
          row.account_id === null || row.account_id === undefined
            ? UNBOUND_ACCOUNT_VALUE
            : String(row.account_id),
        cell: (row) => row.account_label,
        width: "sm",
        edit: { kind: "select" as const, options: accountOptions() },
      },
    ],
    // The options ride the account list; the accessors are stable.
    [accountList],
  );

  /** The single-cell commit — a "" value clears the binding, else the
   *  chosen account id. */
  async function commitAccount(row: BindRow, value: string) {
    const accountId = value === UNBOUND_ACCOUNT_VALUE ? null : Number(value);
    try {
      await putRow(row, accountId);
      toast.success(
        accountId === null
          ? "Row unbound."
          : `Bound to ${accountDisplayName(accountById.get(accountId) as Account)}.`,
      );
      reloadAll();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    }
  }

  /** The bulk-apply: the selected rows × one committed account —
   *  every row's full-row PUT in one action (the grid's bulk-apply
   *  contract: a "" value clears the whole selection's bindings). */
  async function applyAccount(rows: BindRow[], _columnId: string, value: string) {
    const accountId = value === UNBOUND_ACCOUNT_VALUE ? null : Number(value);
    const results = await Promise.allSettled(
      rows.map((row) => putRow(row, accountId)),
    );
    const failed = results.filter(
      (result) => result.status === "rejected",
    ).length;
    if (failed > 0) {
      toast.error(
        `Applied to ${rows.length - failed} of ${rows.length} rows; ${failed} failed.`,
      );
    } else if (accountId === null) {
      toast.success(`Unbound ${rows.length} transactions.`);
    } else {
      toast.success(
        `Bound ${rows.length} transactions to ${accountDisplayName(
          accountById.get(accountId) as Account,
        )}.`,
      );
    }
    reloadAll();
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Link2 className="size-4" />
          Bind imported transactions
        </CardTitle>
        <CardDescription>
          The unbound transactions of every import batch, one row per
          transaction. Set a row's Account to bind it; select rows and
          apply one account to bind the whole batch.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {batches.loading && !batches.data && (
          <LoadingState label="Loading import batches…" />
        )}
        {batches.error && (
          <ErrorState message={batches.error} onRetry={batches.reload} />
        )}
        {batches.data && visibleBatches.length === 0 && (
          <p className="text-sm text-muted-foreground">
            Nothing to bind — every imported batch is fully bound or reverted.
          </p>
        )}
        {accounts.data && accountList.length === 0 && visibleBatches.length > 0 && (
          <p className="text-sm text-muted-foreground">
            No accounts yet — add one above (or import a statement) before
            binding batches.
          </p>
        )}
        {transactions.loading && transactions.data === null && (
          <LoadingState label="Loading transactions…" />
        )}
        {transactions.error && (
          <ErrorState message={transactions.error} onRetry={transactions.reload} />
        )}
        {transactions.data !== null &&
          visibleBatches.map((batch) => {
            const rows = rowsByBatch.get(batch.id) ?? [];
            return (
              <div key={batch.id} className="space-y-1.5">
                <p className="text-sm font-medium">
                  {batchDisplayName(batch)}
                  <span className="ml-2 text-xs font-normal text-muted-foreground">
                    {batch.source_kind === "statement" ? "Statement" : "CSV"} ·{" "}
                    {batch.unbound_count} unbound transaction
                    {batch.unbound_count === 1 ? "" : "s"}
                  </span>
                </p>
                <DataTable<BindRow>
                  data={rows}
                  columns={columns}
                  height={320}
                  emptyMessage="No unbound rows in this batch."
                  editable
                  onCellEdit={async (row, columnId, value) => {
                    if (columnId === "account") await commitAccount(row, value);
                  }}
                  onBulkApply={applyAccount}
                  getRowId={(row) => String(row.id)}
                />
              </div>
            );
          })}
      </CardContent>
    </Card>
  );
}