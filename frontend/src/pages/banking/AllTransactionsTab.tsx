import { useMemo, useState } from "react";
import { toast } from "sonner";

import {
  TransactionEditDialog,
  type EditableTransactionRow,
} from "@/components/common/TransactionEditDialog";
import { ErrorState, LoadingState } from "@/components/common/States";
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { accountDisplayName, accountKindLabel } from "@/lib/accounts";
import { batchDisplayName } from "@/lib/imports";
import {
  formatDate,
  formatDateTime,
  formatMoney,
  safeErrorMessage,
  toIsoDateTime,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type {
  Account,
  AccountsResponse,
  Category,
  FinancialInstitutionsResponse,
  ImportBatch,
  IncomeSourcesResponse,
  Transaction,
  TransactionUpdate,
  TransferRow,
  TransfersResponse,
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
 *
 * §12.7zou — the TWO account meanings, the user's 2026-12-27 ask: the
 * **Account** column holds the account the statement was PULLED INTO
 * (always a bank account — the ``account_id`` binding); the **Bound**
 * column (§12.7zvu: renamed from "Where to" — the same rule) holds where
 * an OUTFLOW was recorded (the paired transfer's other side — a
 * different account, a loan or a mortgage), derived from the same
 * ``transfers`` ledger the Banking report reads
 * (``/api/accounts/transfers``): the leg's direction picks the side
 * (``outflow`` → ``to_account``, ``inflow`` → ``from_account``), and a
 * transfer-category row WITHOUT a pair link degrades to "Unpaired".
 *
 * §12.7zvu — the account-type column + the Bound rename, the user's
 * 2026-12-27 asks: the **Account type** column (``deriveAccountTypeLabel``
 * — the bound account's KIND in human words: "Checking" / "Savings" /
 * "Credit card" / "Mortgage" …) REPLACES the old "Bound" column (the
 * account name + kind-group — redundant with the Account column now that
 * the kind has its own column); "Bound" itself is RENAMED ONTO the
 * counterpart column (the old "Where to") — the leg's destination
 * account for a transfer row.
 *
 * §12.7zvv — the financial-institution tier, the user's 2026-12-27 asks:
 * the **Account #** column (the account number the import identified),
 * the **Financial institution** column (``deriveInstitutionLabel`` — the
 * row's stamped institution FK, the entity tier above the accounts), the
 * **Imported from** column (the §12.7zxs "Batch" column renamed — the
 * batch's filename) and the **Audit** column (the §12.7zxs "Recorded"
 * column renamed — "Imported … · edited …").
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
  /** §12.7zxs: the import batch's filename ("" when unbound/no batch) —
   *  the Imported-from column's display label (§12.7zvv: the Batch
   *  column renamed). */
  batch_label: string;
  /** §12.7zxs: the Leg column's display label — "Paired" (a completed
   *  transfer half), "Unpaired" (a transfer row without a pair link),
   *  "—" (not a transfer row). */
  leg_label: string;
  /** §12.7zvu: the Bound column's display label (renamed from §12.7zou's
   *  "Where to" — the SAME rule) — where a PAIRED transfer leg's money
   *  ended up: the transfer's counterpart side (a different account, a
   *  loan or a mortgage) — the leg's ``direction`` stamp picks the side
   *  (outflow → ``to_account``, inflow → ``from_account``), "Unpaired"
   *  for a transfer row without a pair link, "—" for every non-transfer
   *  row. */
  bound_label: string;
  /** §12.7zou: the Transfer-type column's display label — "Transfer"
   *  (an ``is_transfer`` category row), "Refund" (the ``Refund``
   *  category) or "Payment" (every other row). */
  transfer_type_label: string;
  /** §12.7zou: the Direction column's display label — "Inflow" (a
   *  positive amount) or "Outflow" (a negative one); the same sign
   *  split the Incomes/Payments reports use. */
  direction_label: string;
  /** §12.7zvu: the Account-type column's display label — the bound
   *  account's kind in human words ("Checking" / "Savings" /
   *  "Credit card" / "Mortgage" …), "Unbound" when the row carries no
   *  account binding. */
  account_type_label: string;
  /** §12.7zvv: the Financial-institution column's display label — the
   *  row's stamped institution ("Capital One" / "NFCU" …), "—" when the
   *  row carries no institution (manual rows until bound). */
  institution_label: string;
  /** §12.7zvv: the Account-number column's display label — the account
   *  number the import IDENTIFIED for the row (the bound account's
   *  number), "—" when unbound. */
  account_number_label: string;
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
  // §12.7zvv: the financial-institution list — the Financial-institution
  // column joins a row's ``financial_institution_id`` to the entity's
  // canonical name (the FK is the source of truth; the account's
  // denormalized ``institution`` cache is the fallback). A missing/failed
  // list degrades the column to the account's cache, never an error.
  const institutions = useAsyncData<FinancialInstitutionsResponse>(
    () => api.get<FinancialInstitutionsResponse>("/api/accounts/institutions"),
    [],
  );
  // §12.7zxm: the income sources for the Income-source column's edit
  // dropdown (a missing/failed list leaves it uneditable — the cell shows
  // the bound name either way).
  const incomeSources = useAsyncData<IncomeSourcesResponse>(
    () => api.get<IncomeSourcesResponse>("/api/incomes/sources"),
    [],
  );
  // §12.7zxs: the import batches — the Batch column joins a row's
  // ``import_batch_id`` to its filename ("— manual —" when unbound). A
  // missing/failed list degrades the column to the batch id, never an
  // error state.
  const batches = useAsyncData<ImportBatch[]>(
    () => api.get<ImportBatch[]>("/api/imports/batches"),
    [],
  );
  // §12.7zou: the transfers ledger — the Bound column joins a paired
  // leg's ``transfer_pair_id`` to the Transfer row and picks the
  // counterpart side (the ``direction`` stamp decides which side the
  // leg is: outflow → ``to_account``, inflow → ``from_account``). A
  // missing/failed ledger degrades the column to "—", never an error.
  const transfers = useAsyncData<TransfersResponse>(
    () => api.get<TransfersResponse>("/api/accounts/transfers"),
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
    // §12.7zvv: the institution-name lookup for the Financial-institution
    // column (id → canonical name).
    const institutionById = new Map(
      (institutions.data?.institutions ?? []).map((institution) => [
        institution.id,
        institution.canonical_name,
      ]),
    );
    const transferNames = new Set(
      categoryRows.filter((row) => row.is_transfer).map((row) => row.name),
    );
    // §12.7zxs: the batch filename lookup for the Batch column.
    const batchById = new Map(
      (batches.data ?? []).map((batch) => [batch.id, batch]),
    );
    // §12.7zou: the transfer lookup for the Bound column — one row
    // per inter-account move, keyed by the ledger Transfer id.
    const transferById = new Map(
      (transfers.data?.transfers ?? []).map((transfer) => [transfer.id, transfer]),
    );
    return txs.map((tx) => {
      const account = tx.account_id != null ? accountById.get(tx.account_id) : undefined;
      const batch =
        tx.import_batch_id != null ? batchById.get(tx.import_batch_id) : undefined;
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
        batch_label:
          tx.import_batch_id == null
            ? ""
            : batch !== undefined
              ? batchDisplayName(batch)
              : `batch ${tx.import_batch_id}`,
        leg_label: deriveLegLabel(tx, transferNames),
        bound_label: deriveBoundLabel(
          tx,
          transferNames,
          tx.transfer_pair_id != null ? transferById.get(tx.transfer_pair_id) : undefined,
          accountById,
        ),
        transfer_type_label: deriveTransferTypeLabel(tx, transferNames),
        direction_label: deriveDirectionLabel(tx),
        account_type_label: deriveAccountTypeLabel(account),
        // §12.7zvv: the Financial-institution column — the row's stamped
        // FK resolves through the institution list; an unlisted id falls
        // back to the bound account's denormalized institution cache.
        institution_label: deriveInstitutionLabel(
          tx.financial_institution_id,
          institutionById,
          account?.institution,
        ),
        // §12.7zvv: the Account-number column — the number the import
        // identified (the bound account's account_number).
        account_number_label:
          account !== undefined ? account.account_number : "",
      };
    });
  }, [
    transactions.data,
    categories.data,
    accounts.data,
    batches.data,
    transfers.data,
    institutions.data,
  ]);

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
      // §12.7zxs: the row's database id — the user's 2026-12-27 ask
      // ("show ALL available columns from all available data"): the grid
      // carries every column the imported data holds, id included.
      id: "id",
      header: "ID",
      accessor: (row) => row.id,
      width: "sm",
    },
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
      // §12.7zvu: the account-type column — the user's 2026-12-27 ask:
      // the bound account's KIND (checking / savings / credit card /
      // mortgage / investment / employer / other) shown in its own
      // column. A pure derivation over the SAME account the Bound column
      // reads (the accounts list the grid already fetches), so the two
      // can never disagree; "Unbound" when the row carries no binding.
      id: "account_type",
      header: "Account type",
      accessor: (row) => row.account_type_label,
      width: "sm",
    },
    {
      // §12.7zvv: the account-number column — the account NUMBER the
      // import identified for the row (the bound account's number — the
      // statement's account/card number the D11 parser read). "—" when
      // the row is unbound.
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
      // §12.7zvv: the financial-institution column — the user's 2026-12-27
      // ask: every transaction carries the FINANCIAL INSTITUTION it
      // belongs to (the entity tier above the accounts — Capital One,
      // NFCU, BOA). The row's stamped ``financial_institution_id``
      // resolves through the institutions list; an unlisted id falls back
      // to the bound account's denormalized institution cache. "—" when
      // the row carries no institution (manual rows until bound).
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
      // §12.7zxs: the Child-support flag — a badge when set (the column
      // the import's "Child support" detection stamps).
      id: "child_support",
      header: "Child support",
      accessor: (row) => (row.is_child_support ? "Yes" : ""),
      cell: (row) =>
        row.is_child_support ? (
          <Badge variant="outline">Yes</Badge>
        ) : (
          <span className="text-muted-foreground">—</span>
        ),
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
      // §12.7zxs: the Leg column — the transfer row's pairing state
      // (the committed ledger's counterpart of the preview grid's Leg
      // column): Paired (a completed pair half), Unpaired (a transfer
      // row without a pair link) or "—" (not a transfer row).
      id: "leg",
      header: "Leg",
      accessor: (row) => row.leg_label,
      width: "sm",
    },
    {
      // §12.7zvu: the Bound column (renamed from §12.7zou's "Where to" —
      // the same rule): the LEG BOUND — where a paired transfer's money
      // ended up, the paired transfer's counterpart side (a different
      // account, a loan or a mortgage). Derived from the transfers
      // ledger: the leg's ``direction`` stamp picks the side (outflow →
      // ``to_account``, inflow → ``from_account``). "Unpaired" for a
      // transfer row without a pair link; "—" for every other row.
      id: "bound",
      header: "Bound",
      accessor: (row) => row.bound_label,
      cell: (row) =>
        row.bound_label === "—" ? (
          <span className="text-muted-foreground">—</span>
        ) : (
          row.bound_label
        ),
      width: "sm",
    },
    {
      // §12.7zou: the Transfer-type column — the deterministic
      // three-value vocabulary: Transfer (an ``is_transfer`` category),
      // Refund (the ``Refund`` category) or Payment (every other row).
      id: "transfer_type",
      header: "Transfer type",
      accessor: (row) => row.transfer_type_label,
      width: "sm",
    },
    {
      // §12.7zou: the Direction column — the row's money direction:
      // Inflow (a positive amount) / Outflow (a negative one) — the
      // same sign split the Incomes/Payments reports use.
      id: "direction",
      header: "Direction",
      accessor: (row) => row.direction_label,
      width: "sm",
    },
    {
      // §12.7zvv: the imported-from column (the §12.7zxs "Batch" column
      // renamed) — the import batch's FILENAME (the row's
      // ``import_batch_id`` joined against ``/api/imports/batches``;
      // "— manual —" when the row carries no batch).
      id: "batch",
      header: "Imported from",
      accessor: (row) => row.batch_label,
      cell: (row) =>
        row.batch_label === "" ? (
          <span className="text-muted-foreground">— manual —</span>
        ) : (
          row.batch_label
        ),
      width: "sm",
    },
    {
      // §12.7zxs: the notes column (the import's "Imported from <file>"
      // text and the manual corrections live here).
      id: "notes",
      header: "Notes",
      accessor: (row) => row.notes,
      cell: (row) => (row.notes === "" ? "—" : row.notes),
      width: "lg",
    },
    {
      // §12.7zvv: the audit column (the §12.7zxs "Recorded" column
      // renamed) — when the row entered the ledger AND when it was last
      // edited: "Imported <created_at>" for a fresh row, "Imported … ·
      // edited <updated_at>" once the row was edited.
      id: "audit",
      header: "Audit",
      accessor: (row) => row.created_at ?? "",
      cell: (row) => {
        if (row.created_at == null) return "—";
        const imported = `Imported ${formatDateTime(row.created_at)}`;
        return row.updated_at != null
          ? `${imported} · edited ${formatDateTime(row.updated_at)}`
          : imported;
      },
      width: "sm",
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

/**
 * §12.7zxs: the Leg column's display rule — the committed ledger's
 * counterpart of the preview grid's Paired/Unpaired badge (the user's
 * 2026-12-27 ask: the grid shows ALL available columns):
 *
 * - **Paired** — a transfer-category row whose ``transfer_pair_id`` is
 *   set (a completed pair half; the leg itself belongs to a Transfer);
 * - **Unpaired** — a transfer-category row WITHOUT a pair link (the
 *   card-payment family the pairing never linked — the §12.7zxo signal);
 * - **"—"** — every other row (not a transfer row at all).
 *
 * ``transferNames`` is the ``is_transfer`` category-name set (same input
 * as ``deriveDestination``). Exported for the unit tests.
 */
export function deriveLegLabel(
  tx: Pick<Transaction, "category" | "transfer_pair_id">,
  transferNames: ReadonlySet<string>,
): string {
  if (!transferNames.has(tx.category)) return "—";
  return tx.transfer_pair_id != null ? "Paired" : "Unpaired";
}

/**
 * §12.7zou/zvu: the Bound column's display rule — the LEG BOUND: where
 * the transfer leg's money ended. The §12.7zvu rename ("Where to" →
 * "Bound" — the same rule): the **Account** column holds the account the
 * statement was pulled INTO (always a bank account), and this column
 * holds where an OUTFLOW was recorded — the paired transfer's other
 * side. The rule:
 *
 * - **"—"** — a row that is not a transfer row at all;
 * - **"Unpaired"** — a transfer-category row WITHOUT a pair link (the
 *   card-payment family the pairing never linked — the §12.7zxo signal;
 *   the destination is unknown until a Transfer forms);
 * - the counterpart account's display name — a PAIRED transfer row: the
 *   leg's ``direction`` stamp picks the side (``outflow`` → the
 *   transfer's ``to_account`` — where the money went; ``inflow`` →
 *   ``from_account`` — where it came from; a neutral/unknown direction
 *   falls back to whichever side is NOT the row's own bound account, so
 *   a same-account pair degrades sensibly). A side that is unbound or
 *   missing from the accounts list reads "— unbound —".
 *
 * ``transferNames`` is the ``is_transfer`` category-name set (same
 * input as ``deriveDestination``); ``transfer`` the ledger row the pair
 * link points at (undefined when the transfers ledger failed);
 * ``accountById`` the accounts lookup for the display names. Exported
 * for the unit tests.
 */
export function deriveBoundLabel(
  tx: Pick<Transaction, "category" | "transfer_pair_id" | "account_id" | "direction">,
  transferNames: ReadonlySet<string>,
  transfer: TransferRow | undefined,
  accountById: ReadonlyMap<number, Account>,
): string {
  if (!transferNames.has(tx.category)) return "—";
  if (transfer === undefined) return "Unpaired";
  const counterpartId =
    tx.direction === "outflow"
      ? transfer.to_account_id
      : tx.direction === "inflow"
        ? transfer.from_account_id
        : transfer.from_account_id === tx.account_id
          ? transfer.to_account_id
          : transfer.from_account_id;
  if (counterpartId == null) return "— unbound —";
  const counterpart = accountById.get(counterpartId);
  return counterpart !== undefined
    ? accountDisplayName(counterpart)
    : "— unbound —";
}

/**
 * §12.7zou: the Transfer-type column's display rule — the deterministic
 * three-value vocabulary the user asked for: every transaction is either
 * a Transfer, a Refund or a Payment.
 *
 * - **"Transfer"** — the row's category is an ``is_transfer`` name (the
 *   same set the destination/Leg/Bound derivations read);
 * - **"Refund"** — the ``Refund`` category (the §12.7c sign-agnostic
 *   refund family — its own Refunds tab);
 * - **"Payment"** — every other row.
 *
 * Exported for the unit tests.
 */
export function deriveTransferTypeLabel(
  tx: Pick<Transaction, "category">,
  transferNames: ReadonlySet<string>,
): string {
  if (transferNames.has(tx.category)) return "Transfer";
  if (tx.category === "Refund") return "Refund";
  return "Payment";
}

/**
 * §12.7zou: the Direction column's display rule — the row's money
 * direction: a POSITIVE amount is an **Inflow** (money into the bound
 * account), a NEGATIVE one an **Outflow**. The same sign split the
 * Incomes/Payments reports use, so a row's direction never disagrees
 * with the tab it files under. A zero/unparseable amount reads "—".
 *
 * Exported for the unit tests.
 */
export function deriveDirectionLabel(
  tx: Pick<Transaction, "amount">,
): string {
  const amount = Number(tx.amount);
  if (!Number.isFinite(amount)) return "—";
  if (amount > 0) return "Inflow";
  if (amount < 0) return "Outflow";
  return "—";
}

/**
 * §12.7zvu: the Account-type column's display rule — the user's
 * 2026-12-27 ask ("the transaction table doesn't have account type, we
 * should track that too"): the bound account's KIND in human words, from
 * the SAME account the Bound column reads — "Checking" / "Savings" /
 * "Credit card" / "Mortgage" / "Investment" / "Employer / payroll" /
 * "Other" (the ``accountKindLabel`` vocabulary — an unknown kind falls
 * back to its capitalized raw value, same contract as the accounts
 * grids), or **"Unbound"** when ``account_id`` is null or the account is
 * missing from the list. A deterministic derivation over the accounts
 * list the grid already fetches — it can never disagree with Bound.
 *
 * ``account`` is the row's bound account (undefined when unbound).
 * Exported for the unit tests.
 */
export function deriveAccountTypeLabel(account: Account | undefined): string {
  if (account === undefined) return "Unbound";
  return accountKindLabel(account.kind);
}

/**
 * §12.7zvv: the Financial-institution column's display rule — the user's
 * 2026-12-27 ask: every transaction carries the FINANCIAL INSTITUTION it
 * belongs to (the entity tier above the accounts — Capital One, NFCU,
 * BOA). The row's stamped ``financial_institution_id`` resolves through
 * the institutions list (the FK is the source of truth — the alias
 * families mean "NFCU" and "Navy Federal Credit Union" read as ONE
 * entity); an id missing from the list falls back to the bound account's
 * denormalized ``institution`` cache (never a crash), and a row with no
 * stamped id reads **"—"** (manual rows until bound).
 *
 * ``institutionId`` is the row's stamped FK (null when unstamped);
 * ``institutionById`` the id → canonical-name lookup; ``accountInstitution``
 * the bound account's cached institution name (undefined when unbound).
 * Exported for the unit tests.
 */
export function deriveInstitutionLabel(
  institutionId: number | null | undefined,
  institutionById: ReadonlyMap<number, string>,
  accountInstitution?: string,
): string {
  if (institutionId != null) {
    const name = institutionById.get(institutionId);
    if (name !== undefined && name !== "") return name;
  }
  return accountInstitution !== undefined && accountInstitution !== ""
    ? accountInstitution
    : "—";
}