import type {
  Category,
  ImportBatch,
  ImportCategorySource,
  ImportCommitRow,
  ImportPreview,
  ImportPreviewRow,
  ProcessedInputRow,
} from "@/types";

/**
 * Build the commit payload rows from a preview.
 *
 * Only rows with no errors and not duplicates are included. A row whose
 * category is an unresolved *new* proposal (`category_source === "new"`) is
 * skipped unless a per-line override exists — the proposed name does not
 * exist as a category yet, so committing it would 400. The category is
 * resolved as the per-line override, else the preview's suggested category,
 * else ""; a row with no resolved category is skipped entirely. Amounts stay
 * decimal strings — never converted to JS floats.
 *
 * §12.7zo: ``sourceOverrides`` carries the review-selected income sources
 * (line number → source id; null/absent = unassigned). The id rides the
 * commit row; the backend validates it against the sources table.
 */
export function buildCommitRows(
  preview: ImportPreview,
  overrides: Record<number, string>,
  sourceOverrides: Record<number, number | null> = {},
  legOverrides: Record<number, "outflow" | "inflow" | "transfer" | null> = {},
  bucketOverrides: Record<number, "deposit" | "payment" | "loan" | null> = {},
): ImportCommitRow[] {
  const rows: ImportCommitRow[] = [];
  for (const row of preview.rows) {
    if (row.errors.length > 0 || row.duplicate) continue;
    const override = overrides[row.line];
    if (row.category_source === "new" && override === undefined) continue;
    const category = override ?? row.category ?? "";
    if (category === "") continue;
    const sourceId = sourceOverrides[row.line] ?? null;
    const leg = legOverrides[row.line] ?? null;
    const bucket = bucketOverrides[row.line] ?? null;
    rows.push({
      line: row.line,
      date: row.date,
      description: row.description,
      amount: row.amount,
      category,
      ...(sourceId !== null ? { source_id: sourceId } : {}),
      ...(leg !== null ? { leg } : {}),
      // §12.7zzz16: the bucket override rides the commit row only when set
      // (absent = the commit derives the bucket as before).
      ...(bucket !== null ? { bucket } : {}),
    });
  }
  return rows;
}

/** Rows that parsed cleanly but whose category was guessed by sign (fallback). */
export function fallbackRows(preview: ImportPreview): ImportPreviewRow[] {
  return preview.rows.filter(
    (row) =>
      row.errors.length === 0 &&
      !row.duplicate &&
      row.category_source === "fallback",
  );
}

/**
 * §12.7zp: build the PROCESSING-stage input rows from a preview.
 *
 * Same row filters as :func:`buildCommitRows` (skip error/duplicate rows,
 * skip unresolved "new" proposals, skip empty categories) but the input
 * rows carry the review state the backend's dry run needs: the category
 * source, the review-selected ``source_id`` and the Edit-Selected dialog's
 * per-row ``account_id`` re-link. The rows go straight into
 * ``POST /api/imports/process``; the returned plan's line numbers align
 * with the preview's.
 */
export function buildProcessRows(
  preview: ImportPreview,
  overrides: Record<number, string>,
  sourceOverrides: Record<number, number | null> = {},
  accountOverrides: Record<number, number | null> = {},
  legOverrides: Record<number, "outflow" | "inflow" | "transfer" | null> = {},
  bucketOverrides: Record<number, "deposit" | "payment" | "loan" | null> = {},
): ProcessedInputRow[] {
  const rows: ProcessedInputRow[] = [];
  for (const row of preview.rows) {
    if (row.errors.length > 0 || row.duplicate) continue;
    const override = overrides[row.line];
    if (row.category_source === "new" && override === undefined) continue;
    const category = override ?? row.category ?? "";
    if (category === "") continue;
    const sourceId = sourceOverrides[row.line] ?? null;
    const accountId = accountOverrides[row.line] ?? null;
    const leg = legOverrides[row.line] ?? null;
    const bucket = bucketOverrides[row.line] ?? null;
    rows.push({
      line: row.line,
      date: row.date,
      description: row.description,
      amount: row.amount,
      category,
      category_source: row.category_source,
      source_id: sourceId,
      account_id: accountId,
      leg,
      bucket,
    });
  }
  return rows;
}

/** Rows the backend rejected with at least one parse error. */
export function invalidRows(preview: ImportPreview): ImportPreviewRow[] {
  return preview.rows.filter((row) => row.errors.length > 0);
}

/**
 * Clean (non-error, non-duplicate) rows whose category is a proposed NEW
 * bank category — they need a create-or-map decision before importing.
 */
export function newCategoryRows(preview: ImportPreview): ImportPreviewRow[] {
  return preview.rows.filter(
    (row) =>
      row.errors.length === 0 &&
      !row.duplicate &&
      row.category_source === "new" &&
      row.category !== null,
  );
}

/** One proposed-new-category group: rows sharing a proposed name and sign. */
export interface NewCategoryGroup {
  name: string;
  bankCategory: string | null;
  isIncome: boolean;
  rows: ImportPreviewRow[];
}

/**
 * Group the proposed-new rows by (proposed name, sign of the amount), for
 * the mapping panel's "New bank categories" section. A label seen with both
 * signs yields two groups with the same proposed name (income-first order);
 * groups sort by name, then income before payment, deterministically.
 */
export function newCategoryGroups(preview: ImportPreview): NewCategoryGroup[] {
  const grouped = new Map<string, NewCategoryGroup>();
  for (const row of newCategoryRows(preview)) {
    const name = row.category ?? "";
    const isIncome = isIncomeAmount(row.amount);
    const key = `${name}\u0000${isIncome ? "income" : "payment"}`;
    let group = grouped.get(key);
    if (group === undefined) {
      group = {
        name,
        bankCategory: row.bank_category,
        isIncome,
        rows: [],
      };
      grouped.set(key, group);
    }
    group.rows.push(row);
  }
  return Array.from(grouped.values()).sort(
    (left, right) =>
      left.name.localeCompare(right.name) ||
      Number(right.isIncome) - Number(left.isIncome) ||
      (left.bankCategory ?? "").localeCompare(right.bankCategory ?? ""),
  );
}

export type RowStatus = "ready" | "duplicate" | "invalid" | "needs_category";

/**
 * Review status of a preview row: parse failure first, then duplicate, then
 * a proposed-new category without an override ("needs category"), else ready.
 */
export function rowStatus(row: ImportPreviewRow): RowStatus {
  if (row.errors.length > 0) return "invalid";
  if (row.duplicate) return "duplicate";
  // §12.7zzz15: the ``overridden`` branch LEFT with the staged grid's
  // Category column — a ``new`` category source is always a needs-category
  // row now (the category fix lives in the mapping panel / the dialog).
  if (row.category_source === "new") return "needs_category";
  return "ready";
}

/** Display label for a row's category source. */
export function categorySourceLabel(source: ImportCategorySource): string {
  if (source === "bank") return "Bank";
  if (source === "mapped") return "Mapped";
  if (source === "new") return "New";
  if (source === "rule") return "Rule";
  return "Fallback";
}

/** Badge variant for a row's category source (New/Fallback flag for review). */
export function categorySourceBadgeVariant(
  source: ImportCategorySource,
): "secondary" | "outline" | "warning" {
  if (source === "bank" || source === "mapped") return "secondary";
  if (source === "new" || source === "fallback") return "warning";
  return "outline";
}

/** Badge variant for a row's review status. */
export function rowStatusBadgeVariant(
  status: RowStatus,
): "outline" | "secondary" | "destructive" | "warning" {
  if (status === "invalid") return "destructive";
  if (status === "duplicate") return "secondary";
  if (status === "needs_category") return "warning";
  return "outline";
}

/** Human-readable label for a review status badge. */
export function rowStatusLabel(status: RowStatus): string {
  if (status === "needs_category") return "Needs category";
  return status;
}

/** §12.7zzz16: the bucket vocabulary the edit dialogs' Bucket selects offer
 *  — the ONE source for the import dialogs (the transaction editor keeps
 *  its own copy). The "none" option (untagged) is the dialogs' explicit
 *  clear; KEEP_VALUE (the per-row dialogs) means "the derivation applies". */
export const BUCKET_OPTIONS: ReadonlyArray<{
  value: "deposit" | "payment" | "loan";
  label: string;
}> = [
  { value: "deposit", label: "Deposit" },
  { value: "payment", label: "Payment" },
  { value: "loan", label: "Loan" },
];

/** The leg column's display rule: a row is Paired when its EFFECTIVE leg is
 *  one half of a completed transfer pair — outflow or inflow (the backend
 *  only sets ``leg_partner_line`` for paired rows); everything else (a null
 *  leg or the legacy neutral ``"transfer"`` stamp) is Unpaired. Shared by
 *  the two preview grids (override > derived) and the processed grid. */
export function isPairedLeg(leg: "outflow" | "inflow" | "transfer" | null): boolean {
  return leg === "outflow" || leg === "inflow";
}

/**
 * Trim → collapse internal whitespace → lowercase, mirroring the server's
 * `create_category` duplicate rule (the 409 backstop).
 */
export function categoryNameKey(name: string): string {
  return name.trim().split(/\s+/).join(" ").toLowerCase();
}

/**
 * True when any existing category already uses this name under the server's
 * duplicate equality — the mapping panel disables "Create" for these groups.
 */
export function categoryNameExists(
  categories: Category[],
  name: string,
): boolean {
  const key = categoryNameKey(name);
  return categories.some((category) => categoryNameKey(category.name) === key);
}

/**
 * The sign of an amount — a row is income when its amount does not start
 * with a minus sign (the server derives `row_is_income = amount > 0` the
 * same way; the backend trims/parses before comparing).
 */
export function isIncomeAmount(amount: string): boolean {
  return !amount.trim().startsWith("-");
}

/** Sign-compatible category names, alphabetical (a commit 400s cross-sign).
 *  S2: transfer categories (``is_transfer``) are sign-agnostic — they are
 *  compatible with BOTH signs and join either list. §12.7c: sign-agnostic
 *  categories (``sign_agnostic``, e.g. the seeded Refund) join either list
 *  too. */
export function signCompatibleNames(
  categories: Category[],
  isIncome: boolean,
): string[] {
  return categories
    .filter(
      (category) =>
        category.is_transfer ||
        category.sign_agnostic ||
        category.is_income === isIncome,
    )
    .map((category) => category.name)
    .sort((left, right) => left.localeCompare(right));
}

export interface ImportSummary {
  ready: number;
  duplicates: number;
  invalid: number;
  fallback: number;
  newCategories: number;
}

/** Aggregate counts for the preview summary badges. */
export function importSummary(preview: ImportPreview): ImportSummary {
  return {
    ready: preview.valid_rows,
    duplicates: preview.duplicate_rows,
    invalid: preview.invalid_rows,
    fallback: fallbackRows(preview).length,
    newCategories: newCategoryRows(preview).length,
  };
}

/** Display name for a batch: its filename, or a fallback when blank. */
export function batchDisplayName(batch: ImportBatch): string {
  return batch.filename.trim() === "" ? "(unnamed import)" : batch.filename;
}

/** Short badge label for a batch's source kind. */
export function batchSourceLabel(batch: ImportBatch): string {
  return batch.source_kind === "statement" ? "Statement" : "CSV";
}

/** Confirmation copy shown before a batch revert deletes its rows. */
export function revertConfirmMessage(batch: ImportBatch): string {
  const noun = batch.transaction_count === 1 ? "transaction" : "transactions";
  return `Delete ${batch.transaction_count} ${noun} from "${batchDisplayName(batch)}"? This cannot be undone — the file can be re-imported afterwards.`;
}

/** Toast copy after a successful revert. */
export function revertToastMessage(
  batch: ImportBatch,
  reverted: number,
): string {
  const noun = reverted === 1 ? "transaction" : "transactions";
  return `Reverted ${batchDisplayName(batch)} — deleted ${reverted} ${noun}.`;
}

/** Toast copy after the history purge removed the reverted ghosts. */
export function purgeToastMessage(purged: number): string {
  const noun = purged === 1 ? "batch" : "batches";
  return `Removed ${purged} reverted ${noun} from history.`;
}