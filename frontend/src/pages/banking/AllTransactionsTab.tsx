import { useMemo, useState } from "react";
import { toast } from "sonner";

import {
  TransactionEditDialog,
  type EditableTransactionRow,
} from "@/components/common/TransactionEditDialog";
import { ErrorState, LoadingState } from "@/components/common/States";
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { accountDisplayName } from "@/lib/accounts";
import { formatDate, formatMoney, safeErrorMessage, toIsoDateTime } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type {
  AccountsResponse,
  Category,
  IncomeSourcesResponse,
  Transaction,
  TransactionUpdate,
} from "@/types";

/**
 * §12.7zxk: the ALL-transactions TAB of the Banking section (next to
 * Report / Forecast / Settings) — every ledger transaction as one row,
 * whatever the Incomes/Payments cards hide. The user's 2026-12-25 ask:
 * "I want to see ALL the transactions … and where each one ends up" —
 * and (2026-12-26) its OWN tab so the table gets the full page: a tall
 * grid (up to 1000 px) and 100/250/500-rows-per-page options instead of
 * a card's 520 px + 10/25/50.
 *
 * - View tabs (All / Incomes / Payments / Loans / Mortgages / Transfers)
 *   filter the rows by their DERIVED destination — the same rule as the
 *   Destination column, so a row's tab membership and its destination
 *   never disagree.
 * - §12.7zxm: the Payments chip gains Regular / Loans / Mortgages
 *   sub-chips (the user's 2026-12-26 ask: the counts come from the SAME
 *   destination tally, and clicking a sub-chip jumps to that slice).
 * - The Destination column answers "where does this row end up": the
 *   ``loan`` bucket → Loans; a transfer category → Transfers; a bound
 *   mortgage account OR the ``Mortgage`` category → Mortgages; otherwise
 *   ``amount > 0`` → Incomes, ``amount < 0`` → Payments. (§12.7zxm:
 *   the loan bucket now wins FIRST — prod's loan-bucket row carries a
 *   Transfers category and used to file under Transfers, which left the
 *   Loans chip at 0; the Mortgage-category signal replaces the old
 *   bucket-second rule.)
 * - Two source axes (§12.7zxm, user-confirmed): the **Source** column
 *   is the import label ("CSV Import"/"Statement Import"); the new
 *   **Income source** column is the ``source_id`` binding (its name,
 *   editable via a dropdown — ``— none —`` clears it).
 * - Editable like the report grids: Category/Subcategory/Source/Income
 *   source/Bucket are in-place dropdown cells, the bulk bar applies one
 *   value to every selected row, and the row-end Edit opens the shared
 *   full-row dialog. Every PUT is the full-row ``TransactionUpdate``
 *   (the bucket rides it, so bulk edits never null an imported tag).
 *
 * Data: ``GET /api/tracker/transactions`` (the whole ledger, newest
 * first), ``/api/tracker/categories`` (is_transfer flags + the category
 * dropdown), ``/api/accounts`` (the account column + the mortgage
 * derivation) and ``/api/incomes/sources`` (the Income source dropdown).
 * The destination derivation is ``deriveDestination`` below (exported
 * for the unit tests); this component only wires it up.
 */

/** One view tab of the grid. The value EQUALS the derived destination
 *  it filters on (capitalized) — the tab membership and the "Goes to"
 *  column come from the same string, so they can never disagree. */
type ViewTab =
  | "All"
  | "Incomes"
  | "Payments"
  | "Loans"
  | "Mortgages"
  | "Refunds"
  | "Transfers";

const VIEW_TABS: { value: ViewTab; label: string }[] = [
  { value: "All", label: "All" },
  { value: "Incomes", label: "Incomes" },
  { value: "Payments", label: "Payments" },
  { value: "Loans", label: "Loans" },
  { value: "Mortgages", label: "Mortgages" },
  { value: "Refunds", label: "Refunds" },
  { value: "Transfers", label: "Transfers" },
];

/** §12.7zxm: the Payments chip's sub-views (the user's 2026-12-26 ask).
 *  Each chip JUMPS to that slice: Regular keeps the Payments view (the
 *  plain negative rows — under the v2 derivation every Payments row is
 *  Regular, the loan/mortgage rows file under their own tabs), and
 *  Loans/Mortgages switch to the corresponding tab. The counts come from
 *  the SAME destination tally the tabs use, so the chips can never
 *  disagree with them. */
const PAYMENTS_SUBVIEWS: { value: ViewTab; label: string }[] = [
  { value: "Payments", label: "Regular" },
  { value: "Loans", label: "Loans" },
  { value: "Mortgages", label: "Mortgages" },
];

const BUCKET_OPTIONS: { value: string; label: string }[] = [
  { value: "deposit", label: "Deposit" },
  { value: "payment", label: "Payment" },
  { value: "loan", label: "Loan" },
  { value: "", label: "— none — (untagged)" },
];

/** The row the grid renders: the transaction + its derived view fields. */
interface GridRow extends Transaction {
  /** The display name of the bound account ("Unbound" when null). */
  account_label: string;
  /** The derived destination ("Incomes"/"Payments"/"Loans"/"Mortgages"/
   *  "Transfers") — the tab the row belongs to. */
  destination: string;
  /** Whether the row's category is a transfer category (is_transfer). */
  is_transfer_category: boolean;
}

export function AllTransactionsTab() {
  const transactions = useAsyncData<Transaction[]>(
    () => api.get<Transaction[]>("/api/tracker/transactions"),
    [],
  );
  const categories = useAsyncData<Category[]>(
    () => api.get<Category[]>("/api/tracker/categories"),
    [],
  );
  const accounts = useAsyncData<AccountsResponse>(
    () => api.get<AccountsResponse>("/api/accounts"),
    [],
  );
  // §12.7zxm: the income sources for the Income-source column's edit
  // dropdown (a missing/failed list leaves it uneditable — the cell shows
  // the bound name either way).
  const incomeSources = useAsyncData<IncomeSourcesResponse>(
    () => api.get<IncomeSourcesResponse>("/api/incomes/sources"),
    [],
  );

  const [view, setView] = useState<ViewTab>("All");
  /** The row currently open in the shared edit dialog (null = closed). */
  const [editRow, setEditRow] = useState<EditableTransactionRow | null>(null);

  /** Enriched rows — the destination + account labels derived once. */
  const rows: GridRow[] = useMemo(() => {
    const txs = transactions.data ?? [];
    const categoryRows = categories.data ?? [];
    const accountRows = accounts.data?.accounts ?? [];
    const accountById = new Map(accountRows.map((row) => [row.id, row]));
    const transferNames = new Set(
      categoryRows.filter((row) => row.is_transfer).map((row) => row.name),
    );
    return txs.map((tx) => {
      const account = tx.account_id != null ? accountById.get(tx.account_id) : undefined;
      return {
        ...tx,
        account_label: account !== undefined ? accountDisplayName(account) : "Unbound",
        // §12.7zxo: the transfer-category rule is PAIRED-only — an
        // unpaired transfer row files by its description/category
        // signals instead (the deterministic sorting the user asked for).
        destination: deriveDestination(
          tx,
          transferNames,
          account?.kind,
          tx.transfer_pair_id != null,
        ),
        is_transfer_category: transferNames.has(tx.category),
      };
    });
  }, [transactions.data, categories.data, accounts.data]);

  const visible = useMemo(
    () => (view === "All" ? rows : rows.filter((row) => row.destination === view)),
    [rows, view],
  );

  /** The tab counts (every row is counted once; the tabs partition). */
  const counts = useMemo(() => {
    const tally: Record<ViewTab, number> = {
      All: rows.length,
      Incomes: 0,
      Payments: 0,
      Loans: 0,
      Mortgages: 0,
      Refunds: 0,
      Transfers: 0,
    };
    for (const row of rows) {
      if (row.destination in tally) {
        tally[row.destination as ViewTab] += 1;
      }
    }
    return tally;
  }, [rows]);

  /** The income-source name for a bound row ("—" when unbound). */
  function incomeSourceName(row: GridRow): string {
    if (row.source_id == null) return "—";
    const source = (incomeSources.data?.sources ?? []).find(
      (candidate) => candidate.id === row.source_id,
    );
    return source !== undefined ? source.name : "—";
  }

  /** The income-source options for the dropdown (+ the clearing one). */
  function incomeSourceOptions(): { value: string; label: string }[] {
    return [
      { value: "", label: "— none —" },
      ...(incomeSources.data?.sources ?? []).map((source) => ({
        value: String(source.id),
        label: source.name,
      })),
    ];
  }

  /** The category names present in the loaded data, for the bulk dropdown. */
  function categoryOptions(): { value: string; label: string }[] {
    const names = new Set<string>();
    for (const row of rows) {
      if (row.category !== "") names.add(row.category);
    }
    for (const category of categories.data ?? []) names.add(category.name);
    return [...names]
      .sort((left, right) => left.localeCompare(right))
      .map((name) => ({ value: name, label: name }));
  }

  /** The subcategory options present in the loaded data (+ the empty one). */
  function subcategoryOptions(): { value: string; label: string }[] {
    return [
      { value: "", label: "— none —" },
      ...[...new Set(rows.map((row) => row.subcategory).filter((value) => value !== ""))]
        .sort((left, right) => left.localeCompare(right))
        .map((value) => ({ value, label: value })),
    ];
  }

  /** The source options present in the loaded data (+ the empty one). */
  function sourceOptions(): { value: string; label: string }[] {
    return [
      { value: "", label: "— none —" },
      ...[...new Set(rows.map((row) => row.source).filter((value) => value !== ""))]
        .sort((left, right) => left.localeCompare(right))
        .map((value) => ({ value, label: value })),
    ];
  }

  /** §12.7zxo: the account options for the editable Account cell —
   *  every account by display name (+ the clearing "— unbound —"). */
  function accountOptions(): { value: string; label: string }[] {
    return [
      { value: "", label: "— unbound —" },
      ...(accounts.data?.accounts ?? []).map((account) => ({
        value: String(account.id),
        label: accountDisplayName(account),
      })),
    ];
  }

  /** One row, one field — the in-cell dropdown commit path. */
  async function updateTransactionField(
    row: Transaction,
    columnId: string,
    value: string,
  ): Promise<void> {
    const payload: TransactionUpdate = {
      date: toIsoDateTime(row.date),
      description: row.description,
      amount: row.amount,
      category: row.category,
      subcategory: row.subcategory,
      is_child_support: row.is_child_support,
      source: row.source,
      notes: row.notes,
      account_id: row.account_id ?? null,
      source_id: row.source_id ?? null,
      bucket: row.bucket ?? null,
    };
    switch (columnId) {
      case "category":
        payload.category = value;
        break;
      case "subcategory":
        payload.subcategory = value;
        break;
      case "source":
        payload.source = value;
        break;
      case "income_source":
        // §12.7zxm: the source_id binding — "" clears it.
        payload.source_id = value === "" ? null : Number(value);
        break;
      case "account":
        // §12.7zxo: the account binding — "" clears it (unbound).
        payload.account_id = value === "" ? null : Number(value);
        break;
      case "bucket":
        payload.bucket = value === "" ? null : (value as TransactionUpdate["bucket"]);
        break;
      default:
        return;
    }
    try {
      await api.put(`/api/tracker/transactions/${row.id}`, payload);
      toast.success("Transaction updated");
      transactions.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    }
  }

  /** Bulk apply: the selected rows × one committed value. */
  async function applyBulk(
    selected: Transaction[],
    columnId: string,
    value: string,
  ): Promise<void> {
    const results = await Promise.allSettled(
      selected.map((row) => updateTransactionField(row, columnId, value)),
    );
    const failed = results.filter(
      (result) => result.status === "rejected",
    ).length;
    if (failed > 0) {
      toast.error(
        `Applied to ${selected.length - failed} of ${selected.length} rows; ${failed} failed.`,
      );
    }
  }

  const columns: DataTableColumn<GridRow>[] = [
    {
      id: "date",
      header: "Date",
      accessor: (row) => row.date,
      cell: (row) => formatDate(row.date),
      width: "sm",
    },
    { id: "description", header: "Description", accessor: (row) => row.description },
    {
      id: "amount",
      header: "Amount (signed)",
      accessor: (row) => row.amount,
      cell: (row) => formatMoney(row.amount),
      width: "sm",
    },
    {
      // §12.7zxo: the binding-correction column — the Account cell is an
      // in-place dropdown over every account ("— unbound —" clears the
      // binding); the choice writes account_id through the full-row PUT.
      // The accessor is the RAW id (the controlled Select's value must
      // match an option value — the income_source pattern); the cell
      // renders the display label.
      id: "account_label",
      header: "Account",
      accessor: (row) => (row.account_id == null ? "" : String(row.account_id)),
      cell: (row) => row.account_label,
      width: "sm",
      edit: { kind: "select" as const, options: accountOptions() },
    },
    {
      id: "category",
      header: "Category",
      accessor: (row) => row.category,
      edit: { kind: "select" as const, options: categoryOptions() },
    },
    {
      id: "subcategory",
      header: "Subcategory",
      accessor: (row) => row.subcategory,
      cell: (row) => (row.subcategory === "" ? "—" : row.subcategory),
      edit: { kind: "select" as const, options: subcategoryOptions() },
      width: "sm",
    },
    {
      id: "source",
      header: "Source",
      accessor: (row) => row.source,
      cell: (row) => (row.source === "" ? "—" : row.source),
      width: "sm",
      edit: { kind: "select" as const, options: sourceOptions() },
    },
    {
      id: "income_source",
      header: "Income source",
      accessor: (row) => (row.source_id == null ? "" : String(row.source_id)),
      cell: (row) => incomeSourceName(row),
      width: "sm",
      edit: { kind: "select" as const, options: incomeSourceOptions() },
    },
    {
      id: "bucket",
      header: "Bucket",
      accessor: (row) => row.bucket ?? "",
      cell: (row) => (row.bucket == null ? "—" : row.bucket),
      width: "sm",
      edit: { kind: "select" as const, options: BUCKET_OPTIONS },
    },
    {
      id: "destination",
      header: "Goes to",
      accessor: (row) => row.destination,
      width: "sm",
    },
    {
      id: "edit",
      header: "",
      width: "sm",
      cell: (row) => (
        <Button
          type="button"
          size="sm"
          variant="destructive"
          onClick={() => setEditRow(row as unknown as EditableTransactionRow)}
        >
          Edit
        </Button>
      ),
    },
  ];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {VIEW_TABS.map((tab) => (
          <Button
            key={tab.value}
            type="button"
            variant={view === tab.value ? "default" : "outline"}
            size="sm"
            aria-pressed={view === tab.value}
            onClick={() => setView(tab.value)}
          >
            {tab.label} ({counts[tab.value]})
          </Button>
        ))}
      </div>

      {/* §12.7zxm: the Payments sub-view chips — Regular / Loans /
        Mortgages (the user's 2026-12-26 ask). Each chip JUMPS to its
        slice (Loans/Mortgages switch tabs; Regular stays on Payments —
        under the v2 derivation every Payments row is Regular, the
        loan/mortgage rows file under their own tabs); the counts ride the
        SAME destination tally, so the chips never disagree with the tabs. */}
      {view === "Payments" && (
        <div className="flex flex-wrap items-center gap-2" data-testid="payments-subviews">
          {PAYMENTS_SUBVIEWS.map((sub) => (
            <Button
              key={sub.value}
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setView(sub.value)}
            >
              {sub.label} ({counts[sub.value]})
            </Button>
          ))}
        </div>
      )}

      {transactions.loading && transactions.data === null && (
        <LoadingState label="Loading transactions…" />
      )}
      {transactions.error !== null && transactions.data === null && (
        <ErrorState message={transactions.error} onRetry={transactions.reload} />
      )}
      {transactions.data !== null && (
        <DataTable<GridRow>
          data={visible}
          columns={columns}
          height={1000}
          emptyMessage="No transactions in this view."
          pageSizes={[100, 250, 500]}
          editable
          onCellEdit={updateTransactionField}
          onBulkApply={applyBulk}
          getRowId={(row) => String(row.id)}
        />
      )}

      {editRow !== null && (
        <TransactionEditDialog
          row={editRow}
          categories={categories.data ?? []}
          categoriesLoading={categories.loading && categories.data === null}
          categoriesError={categories.error}
          onRetryCategories={categories.reload}
          onCancel={() => setEditRow(null)}
          onSaved={() => {
            setEditRow(null);
            toast.success("Transaction updated");
            transactions.reload();
          }}
        />
      )}
    </div>
  );
}

/**
 * The destination derivation — the tab membership AND the "Goes to"
 * column's single source of truth (exported for the unit tests):
 *
 * 1. the ``loan`` bucket → **Loans** (debt servicing, whatever the
 *    category says — §12.7zxm: the loan bucket wins FIRST; prod's
 *    loan-bucket row carries a Transfers category and used to file
 *    under Transfers, which left the Loans chip at 0);
 * 2. a transfer category (``is_transfer``) → **Transfers** ONLY when
 *    the row is PAIRED (§12.7zxo, the user's 2026-12-27 ask: "all
 *    transfers that are unpaired should be unbound and then there
 *    should be a column for this" — the unpaired transfer rows are the
 *    card-payment family the pairing never linked; they file by their
 *    DESCRIPTION + CATEGORY instead, see step 3);
 * 3. §12.7zxo — an UNPAIRED row (or any non-transfer row on a plain
 *    checking/credit account) files by its category signals, the
 *    deterministic sorting the user asked for: the ``Mortgage``
 *    category OR a bound mortgage account → **Mortgages**; the
 *    ``Debt Payments`` category → **Loans**; the ``Refund`` category →
 *    **Refunds** (its own tab — money back into the account, the
 *    seed's "Refund" income source family);
 * 4. ``amount > 0`` → **Incomes**, ``amount < 0`` → **Payments**.
 *
 * ``accountKind`` is the bound account's kind (undefined when unbound);
 * ``transferNames`` the ``is_transfer`` category names; ``paired``
 * whether the row's transfer leg is paired (``transfer_pair_id`` —
 * false for every non-transfer row, so the transfer-category rule
 * stays a PAIRED-only rule).
 */
export function deriveDestination(
  tx: Pick<Transaction, "amount" | "category" | "bucket">,
  transferNames: ReadonlySet<string>,
  accountKind?: string,
  paired = false,
): string {
  if (tx.bucket === "loan") return "Loans";
  if (transferNames.has(tx.category) && paired) return "Transfers";
  if (accountKind === "mortgage") return "Mortgages";
  if (tx.category === "Mortgage") return "Mortgages";
  if (tx.category === "Debt Payments") return "Loans";
  if (tx.category === "Refund") return "Refunds";
  const amount = Number(tx.amount);
  if (Number.isFinite(amount) && amount > 0) return "Incomes";
  return "Payments";
}