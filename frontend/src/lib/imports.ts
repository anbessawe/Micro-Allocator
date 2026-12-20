import type {
  ImportBatch,
  ImportCommitRow,
  ImportPreview,
  ImportPreviewRow,
} from "@/types";

/**
 * Build the commit payload rows from a preview.
 *
 * Only rows with no errors and not duplicates are included. The category is
 * resolved as the per-line override, else the preview's suggested category,
 * else ""; a row with no resolved category is skipped entirely. Amounts stay
 * decimal strings — never converted to JS floats.
 */
export function buildCommitRows(
  preview: ImportPreview,
  overrides: Record<number, string>,
): ImportCommitRow[] {
  const rows: ImportCommitRow[] = [];
  for (const row of preview.rows) {
    if (row.errors.length > 0 || row.duplicate) continue;
    const category = overrides[row.line] ?? row.category ?? "";
    if (category === "") continue;
    rows.push({
      line: row.line,
      date: row.date,
      description: row.description,
      amount: row.amount,
      category,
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

/** Rows the backend rejected with at least one parse error. */
export function invalidRows(preview: ImportPreview): ImportPreviewRow[] {
  return preview.rows.filter((row) => row.errors.length > 0);
}

export interface ImportSummary {
  ready: number;
  duplicates: number;
  invalid: number;
  fallback: number;
}

/** Aggregate counts for the preview summary badges. */
export function importSummary(preview: ImportPreview): ImportSummary {
  return {
    ready: preview.valid_rows,
    duplicates: preview.duplicate_rows,
    invalid: preview.invalid_rows,
    fallback: fallbackRows(preview).length,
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