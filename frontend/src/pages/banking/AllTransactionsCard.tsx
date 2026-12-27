import { useMemo, useState } from "react";
import { ListOrdered } from "lucide-react";
import { toast } from "sonner";

import {
  TransactionEditDialog,
  type EditableTransactionRow,
} from "@/components/common/TransactionEditDialog";
import { ErrorState, LoadingState } from "@/components/common/States";
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { api } from "@/lib/api";
import { accountDisplayName } from "@/lib/accounts";
import { formatDate, formatMoney, safeErrorMessage, toIsoDateTime } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type {
  AccountsResponse,
  Category,
  Transaction,
  TransactionUpdate,
} from "@/types";

/**
 * §12.7zxk: the ALL-transactions grid on the Banking report — every ledger
 * transaction as one row, whatever the Incomes/Payments cards hide. The
 * user's 2026-12-25 ask: "I want to see ALL the transactions … and where
 * each one ends up."
 *
 * - View tabs (All / Incomes / Payments / Loans / Mortgages / Transfers)
 *   filter the rows by their DERIVED destination — the same rule as the
 *   Destination column, so a row's tab membership and its destination
 *   never disagree.
 * - The Destination column answers "where does this row end up": the
 *   transfer category → Transfers (the Banking Transfers card); a bound
 *   mortgage account or the ``loan`` bucket → Mortgages (else Loans);
 *   otherwise ``amount > 0`` → Incomes, ``amount < 0`` → Payments.
 * - Editable like the report grids: Category/Subcategory/Source/Bucket
 *   are in-place dropdown cells, the bulk bar applies one value to every
 *   selected row, and the row-end Edit opens the shared full-row dialog.
 *   Every PUT is the full-row ``TransactionUpdate`` (the bucket rides it,
 *   so bulk edits never null an imported tag).
 *
 * Data: ``GET /api/tracker/transactions`` (the whole ledger, newest
 * first), ``/api/tracker/categories`` (is_transfer flags + the category
 * dropdown) and ``/api/accounts`` (the account column + the mortgage
 * derivation). The destination derivation lives in ``lib/destination.ts``
 * (shared with its unit tests); this component only wires it up.
 */

/** One view tab of the grid. The value EQUALS the derived destination
 *  it filters on (capitalized) — the tab membership and the "Goes to"
 *  column come from the same string, so they can never disagree. */
type ViewTab = "All" | "Incomes" | "Payments" | "Loans" | "Mortgages" | "Transfers";

const VIEW_TABS: { value: ViewTab; label: string }[] = [
  { value: "All", label: "All" },
  { value: "Incomes", label: "Incomes" },
  { value: "Payments", label: "Payments" },
  { value: "Loans", label: "Loans" },
  { value: "Mortgages", label: "Mortgages" },
  { value: "Transfers", label: "Transfers" },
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

export function AllTransactionsCard() {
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
        destination: deriveDestination(tx, transferNames, account?.kind),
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
      Transfers: 0,
    };
    for (const row of rows) {
      if (row.destination in tally) {
        tally[row.destination as ViewTab] += 1;
      }
    }
    return tally;
  }, [rows]);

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
    { id: "account_label", header: "Account", accessor: (row) => row.account_label, width: "sm" },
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
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <ListOrdered className="size-4" />
          All transactions
        </CardTitle>
        <CardDescription>
          Every ledger transaction as one row — the "Goes to" column shows
          where each one ends up (Incomes, Payments, Loans, Mortgages or
          Transfers). Switch views, double-click a cell to re-file it, or
          select rows and apply a value to all of them at once.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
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
            height={520}
            emptyMessage="No transactions in this view."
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
      </CardContent>
    </Card>
  );
}

/**
 * The destination derivation — the tab membership AND the "Goes to"
 * column's single source of truth (exported for the unit tests):
 *
 * 1. a transfer category (``is_transfer``) → **Transfers** (the money
 *    moved between own accounts; the Banking Transfers card pairs it);
 * 2. a bound mortgage account, or the explicit ``loan`` bucket →
 *    **Mortgages** (a bound mortgage account) / **Loans** (the bucket
 *    alone — a loan payment off any account);
 * 3. ``amount > 0`` → **Incomes**, ``amount < 0`` → **Payments**.
 *
 * ``accountKind`` is the bound account's kind (undefined when unbound);
 * ``transferNames`` the ``is_transfer`` category names.
 */
export function deriveDestination(
  tx: Pick<Transaction, "amount" | "category" | "bucket">,
  transferNames: ReadonlySet<string>,
  accountKind?: string,
): string {
  if (transferNames.has(tx.category)) return "Transfers";
  if (accountKind === "mortgage") return "Mortgages";
  if (tx.bucket === "loan") return "Loans";
  const amount = Number(tx.amount);
  if (Number.isFinite(amount) && amount > 0) return "Incomes";
  return "Payments";
}