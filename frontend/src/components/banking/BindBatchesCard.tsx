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
import {
  deriveAccountNumberLabel,
  deriveAccountTypeLabel,
  deriveDirectionLabel,
  deriveInstitutionLabel,
  deriveTransferTypeLabel,
  counterpartAccount,
} from "@/lib/transactions";
import type {
  Account,
  Category,
  FinancialInstitutionsResponse,
  ImportBatch,
  MatchLabelResponse,
  TransfersResponse,
  Transaction,
} from "@/types";

/** The Account cell's "leave the row unbound" option value. */
const UNBOUND_ACCOUNT_VALUE = "";

/**
 * One row of a batch — the grid's row shape: the transaction plus its
 * derived display labels. The derived labels come from the SAME
 * derivation module the All-transactions grid reads
 * (`lib/transactions.ts`), so the two surfaces can never disagree —
 * the shared-derivation guarantee the bind slice's S7 scenario proves.
 */
interface BindRow extends Transaction {
  account_label: string;
  account_type_label: string;
  direction_label: string;
  transfer_type_label: string;
  institution_label: string;
  account_number_label: string;
}

/**
 * The bind card (user request 2026-12-21; per-row binding 2026-12-31;
 * the decision columns + the pre-selected suggestion 2026-12-31):
 * every import batch that still has unbound rows renders a grid of its
 * unbound transactions — the decision columns (date, description,
 * amount, category, account type, direction, transfer type,
 * institution, account #) that inform the bind, and the row's Account
 * cell the app's own editable-select contract (the All-transactions
 * grid's Account column): the double-click opens a Select over every
 * account, the choice writes ``account_id`` through the full-row
 * ``PUT /api/tracker/transactions/{id}``, and the server re-stamps the
 * row's institution FK so the two surfaces can never disagree.
 *
 * The SUGGESTION: each batch's statement-level account label resolves
 * through the identity chain (the same chain the preview's label
 * resolution runs — ``POST /api/documents/match-label``) and its match
 * is PRE-SELECTED in every unbound row's Account cell. The suggestion
 * is a default selection, never a binding — the row's ``account_id``
 * stays null until the user picks (or the bulk-apply runs); a row
 * already bound shows its OWN account (the binding wins over the
 * suggestion); an unresolvable label starts the dropdown at
 * "— unassigned —". The whole-batch bind survives as the grid's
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
  // §12.7zvv: the financial-institution list — the Financial-institution
  // column joins a row's ``financial_institution_id`` to the entity's
  // canonical name (the same fetch the All-transactions grid makes; a
  // missing/failed list degrades the column to the account's cache).
  const institutions = useAsyncData<FinancialInstitutionsResponse>(
    () => api.get<FinancialInstitutionsResponse>("/api/accounts/institutions"),
    [],
  );
  // The transfer-name set — the Transfer-type column's vocabulary
  // (a transfer row's PURPOSE is derived from the category's
  // ``is_transfer`` flag; the same fetch the All-transactions grid
  // makes).
  const categories = useAsyncData<Category[]>(
    () => api.get<Category[]>("/api/tracker/categories"),
    [],
  );
  // The transfers ledger — the Transfer-type column's counterpart
  // derivation (a transfer row's purpose reads the COUNTERPART
  // account's kind; the same fetch the All-transactions grid makes —
  // ``transfer_pair_id`` is the Transfer's id, not an account id).
  const transfers = useAsyncData<TransfersResponse>(
    () => api.get<TransfersResponse>("/api/accounts/transfers"),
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

  /** The visible batches' DISTINCT statement-level labels — the
   *  suggestion's inputs (one resolution per label, not per row). */
  const batchLabels = useMemo(
    () => [
      ...new Set(
        visibleBatches.map((batch) => batch.account).filter((label) => label !== ""),
      ),
    ],
    [visibleBatches],
  );

  /** The suggestion map: label → the account the identity chain
   *  resolves it to (null when nothing matches). ONE fetch resolves
   *  every visible label through the EXISTING match-label endpoint —
   *  the same chain the preview's label resolution runs — so the
   *  suggestion and the preview can never disagree. A failed fetch
   *  leaves the map empty (the cells start unbound, never an error
   *  state). */
  const suggestions = useAsyncData<Map<string, Account | null>>(
    async () => {
      const results = await Promise.allSettled(
        batchLabels.map(async (label) => {
          const match = await api.post<MatchLabelResponse>(
            "/api/documents/match-label",
            { label },
          );
          return [label, match.account ?? null] as const;
        }),
      );
      const map = new Map<string, Account | null>();
      for (const result of results) {
        if (result.status === "fulfilled") map.set(result.value[0], result.value[1]);
      }
      return map;
    },
    [batchLabels],
  );

  /** The card's rows, grouped by their batch: one grid per batch. Each
   *  row's derived labels come from the shared derivation module —
   *  the same functions the All-transactions grid reads, so the two
   *  surfaces agree cell-for-cell. */
  const rowsByBatch = useMemo(() => {
    const grouped = new Map<number, BindRow[]>();
    const institutionById = new Map(
      (institutions.data?.institutions ?? []).map((institution) => [
        institution.id,
        institution.canonical_name,
      ]),
    );
    const transferNames = new Set(
      (categories.data ?? []).filter((category) => category.is_transfer).map((category) => category.name),
    );
    const transferById = new Map(
      (transfers.data?.transfers ?? []).map((transfer) => [transfer.id, transfer]),
    );
    for (const tx of transactions.data ?? []) {
      const batchId = tx.import_batch_id;
      if (batchId === null || batchId === undefined) continue;
      if (!visibleBatchIds.has(batchId)) continue;
      const account =
        tx.account_id !== null && tx.account_id !== undefined
          ? accountById.get(tx.account_id)
          : undefined;
      // The transfer counterpart — the SAME derivation the
      // All-transactions grid runs: the pair link resolves through the
      // transfers ledger, and the leg's ``direction`` stamp picks the
      // side (a plain row's counterpart is undefined).
      const transfer =
        tx.transfer_pair_id !== null && tx.transfer_pair_id !== undefined
          ? transferById.get(tx.transfer_pair_id)
          : undefined;
      const counterpart = counterpartAccount(tx, transfer, accountById);
      const row: BindRow = {
        ...tx,
        account_label:
          account !== undefined ? accountDisplayName(account) : "— unassigned —",
        account_type_label: deriveAccountTypeLabel(account),
        direction_label: deriveDirectionLabel(tx, account?.kind),
        transfer_type_label: deriveTransferTypeLabel(
          tx,
          transferNames,
          account?.kind,
          counterpart?.kind,
        ),
        institution_label: deriveInstitutionLabel(
          tx.financial_institution_id,
          institutionById,
          account?.institution,
        ),
        account_number_label: deriveAccountNumberLabel(account),
      };
      const existing = grouped.get(batchId);
      if (existing === undefined) grouped.set(batchId, [row]);
      else existing.push(row);
    }
    return grouped;
  }, [
    transactions.data,
    visibleBatchIds,
    accountById,
    institutions.data,
    categories.data,
    transfers.data,
  ]);

  /** The Account column's options — every account by display name,
   *  plus the clearing "— unassigned —" (the grid's edit-select contract:
   *  the accessor is the RAW id, the option values are the raw id
   *  strings). */
  function accountOptions(): { value: string; label: string }[] {
    return [
      { value: UNBOUND_ACCOUNT_VALUE, label: "— unassigned —" },
      ...accountList.map((account) => ({
        value: String(account.id),
        label: accountDisplayName(account),
      })),
    ];
  }

  /** The row's Account cell value — the BINDING when the row carries
   *  one (the committed account wins over the suggestion), else the
   *  batch's RESOLVED suggestion when the identity chain matched the
   *  batch's label, else the unbound default. The accessor returns the
   *  value the edit-Select opens on; the cell renders the display
   *  label. */
  function accountCell(row: BindRow): string {
    if (row.account_id !== null && row.account_id !== undefined) {
      return String(row.account_id);
    }
    const batch = visibleBatches.find(
      (candidate) => candidate.id === row.import_batch_id,
    );
    const suggestion =
      batch !== undefined ? suggestions.data?.get(batch.account) : undefined;
    return suggestion !== undefined && suggestion !== null
      ? String(suggestion.id)
      : UNBOUND_ACCOUNT_VALUE;
  }

  /** The row's Account cell's display label — the binding's name when
   *  bound, the suggestion's name when the chain resolved the batch's
   *  label, "— unassigned —" otherwise. */
  function accountCellLabel(row: BindRow): string {
    if (row.account_id !== null && row.account_id !== undefined) {
      return row.account_label;
    }
    const batch = visibleBatches.find(
      (candidate) => candidate.id === row.import_batch_id,
    );
    const suggestion =
      batch !== undefined ? suggestions.data?.get(batch.account) : undefined;
    return suggestion !== undefined && suggestion !== null
      ? accountDisplayName(suggestion)
      : "— unassigned —";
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

  /** Reload the lists after any binding change (the batch's unbound
   *  count, the account counts, the rows themselves — and the
   *  suggestions re-resolve, since the batch list changed). */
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
        // The decision columns — the All-transactions grid's derived
        // display columns, read through the SAME derivation module
        // (lib/transactions.ts) so the two surfaces can never disagree.
        // Display-only: they inform the bind decision; the Account
        // column is the action.
        id: "account_type",
        header: "Account type",
        accessor: (row) => row.account_type_label,
        width: "sm",
      },
      {
        id: "direction",
        header: "Direction",
        accessor: (row) => row.direction_label,
        width: "sm",
      },
      {
        id: "transfer_type",
        header: "Transfer type",
        accessor: (row) => row.transfer_type_label,
        width: "sm",
      },
      {
        id: "institution",
        header: "Financial institution",
        accessor: (row) => row.institution_label,
        cell: (row) =>
          row.institution_label === "—" ? (
            <span className="text-muted-foreground">—</span>
          ) : (
            row.institution_label
          ),
        width: "sm",
      },
      {
        id: "account_number",
        header: "Account #",
        accessor: (row) => row.account_number_label,
        cell: (row) =>
          row.account_number_label === "" ? (
            <span className="text-muted-foreground">—</span>
          ) : (
            row.account_number_label
          ),
        width: "sm",
      },
      {
        // The binding column — the All-transactions grid's Account
        // contract: the accessor is the RAW id (the controlled Select's
        // value must match an option value); the cell renders the
        // display label. The choice writes account_id through the
        // full-row PUT; the server re-stamps the institution FK. An
        // UNBOUND row opens on the batch's resolved suggestion (the
        // identity chain's match); a bound row opens on its OWN
        // account.
        id: "account",
        header: "Account",
        accessor: (row) => accountCell(row),
        cell: (row) => accountCellLabel(row),
        width: "sm",
        edit: { kind: "select" as const, options: accountOptions() },
      },
    ],
    // The options ride the account list; the suggestion map rides its
    // fetch; the batch list keys the cell lookups.
    [accountList, suggestions.data, visibleBatches],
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
          transaction, with the decision columns (account type,
          direction, transfer type, institution, account #). The app
          suggests the account its statement label resolves to —
          confirm or override it; select rows and apply one account to
          bind the whole batch. This is the BIND step of the flow:
          import a statement → bind the imported rows to their account
          here → assign a payment schedule to its account in Payments
          settings → reconcile the schedule against the account's
          transactions in the Loans section.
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