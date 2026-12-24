import { useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  FileText,
  History,
  Trash2,
  Undo2,
} from "lucide-react";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { api } from "@/lib/api";
import { kindLabel } from "@/lib/documents";
import {
  batchDisplayName,
  batchSourceLabel,
  purgeToastMessage,
  revertConfirmMessage,
  revertToastMessage,
} from "@/lib/imports";
import { formatDateTime, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type {
  DocumentImport,
  DocumentKind,
  ImportBatch,
  ImportBatchPurgeResult,
  ImportBatchRevertResult,
} from "@/types";

/**
 * §12.7zh: the CONSOLIDATED import history — every commit in ONE table,
 * replacing the old stacked Import + Document-import cards.
 *
 * Document commits carry a ``document_import_id`` linking each batch to
 * its audit row (kind, commit-time warnings); the batch carries the
 * revertable row counts. Standalone CSV commits (no audit row) render as
 * plain batch rows. Per-document actions: Revert deletes a batch's
 * transactions so the file can be re-imported; Delete removes an audit
 * entry only (the committed records stay). "Clear history" removes the
 * reverted ghost batches whose transactions are already gone.
 */

interface HistoryRow {
  batch: ImportBatch | null;
  document: DocumentImport | null;
}

/** Sort key: the row's newest signal (commit time), descending. */
function rowTimestamp(row: HistoryRow): string {
  return row.batch?.created_at ?? row.document?.created_at ?? "";
}

/** The row's display filename — the batch's, else the audit's. */
function rowFilename(row: HistoryRow): string {
  return row.batch ? batchDisplayName(row.batch) : row.document?.filename ?? "";
}

/**
 * The row's fill status (§12.7zk): a batch-backed row is FILLED while its
 * transactions live (a reverted batch is "Filled · reverted"); an audit-only
 * row (its batches were deleted or the doc never made a batch — tax docs,
 * mortgage statements) is SAVED. The user asked for the filled files to be
 * visible as filled in the history.
 */
export function rowStatusLabel(row: HistoryRow): string {
  if (row.batch !== null) {
    return row.batch.reverted_at !== null ? "Filled · reverted" : "Filled";
  }
  return row.document !== null ? "Saved" : "";
}

/**
 * The row's sort keys — one comparator per column. Every column returns a
 * plain string/number so the shared comparator below can order them; the
 * Status column sorts by its label. Rows without a value sort last ("" is
 * the empty string).
 */
export type SortColumn =
  | "date"
  | "file"
  | "source"
  | "account"
  | "rows"
  | "status";

export function rowSortKey(row: HistoryRow, column: SortColumn): string | number {
  switch (column) {
    case "date":
      return rowTimestamp(row);
    case "file":
      return rowFilename(row);
    case "source":
      return row.batch !== null
        ? row.batch.source_label
        : row.document !== null
          ? row.document.kind
          : "";
    case "account":
      return row.batch !== null ? row.batch.account : "";
    case "rows":
      return row.batch !== null ? row.batch.transaction_count : -1;
    case "status":
      return rowStatusLabel(row);
  }
}

/** Ascending comparator on a column's sort key (numbers first-class). */
function compareRows(left: HistoryRow, right: HistoryRow, column: SortColumn): number {
  const leftKey = rowSortKey(left, column);
  const rightKey = rowSortKey(right, column);
  if (typeof leftKey === "number" && typeof rightKey === "number") {
    return leftKey - rightKey;
  }
  return String(leftKey).localeCompare(String(rightKey));
}

/**
 * §12.7zh: join the two feeds into ONE table's rows — one row per
 * document-linked batch, then any audit row whose batch is gone (deleted
 * doc / reverted batch), then the CSV-only batches — newest-first.
 * Pure so the join order is unit-testable without rendering.
 */
export function joinHistoryRows(
  batchList: ImportBatch[],
  docList: DocumentImport[],
): HistoryRow[] {
  const batchesByDocument = new Map<number, ImportBatch[]>();
  for (const batch of batchList) {
    if (batch.document_import_id !== null) {
      const existing = batchesByDocument.get(batch.document_import_id) ?? [];
      existing.push(batch);
      batchesByDocument.set(batch.document_import_id, existing);
    }
  }
  const linkedBatchIds = new Set(
    batchList
      .filter((batch) => batch.document_import_id !== null)
      .map((batch) => batch.id),
  );
  const result: HistoryRow[] = [];
  for (const document of docList) {
    const linked = batchesByDocument.get(document.id) ?? [];
    if (linked.length === 0) {
      result.push({ batch: null, document });
      continue;
    }
    for (const batch of linked) {
      result.push({ batch, document });
    }
  }
  for (const batch of batchList) {
    if (!linkedBatchIds.has(batch.id)) {
      result.push({ batch, document: null });
    }
  }
  result.sort((left, right) =>
    rowTimestamp(right).localeCompare(rowTimestamp(left)),
  );
  return result;
}

export function ImportsHistoryCard() {
  const batches = useAsyncData(() => api.get<ImportBatch[]>("/api/imports/batches"), []);
  const documents = useAsyncData(() => api.get<DocumentImport[]>("/api/documents"), []);
  /** §12.7zk: column sorting — default newest-first (the date column,
   *  descending); clicking a header toggles that column's direction. */
  const [sortColumn, setSortColumn] = useState<SortColumn>("date");
  const [sortAsc, setSortAsc] = useState(false);
  const [revertingId, setRevertingId] = useState<number | null>(null);
  const [confirmingId, setConfirmingId] = useState<number | null>(null);
  const [revertError, setRevertError] = useState<string | null>(null);
  const [purging, setPurging] = useState(false);
  const [confirmPurge, setConfirmPurge] = useState(false);
  const [purgeError, setPurgeError] = useState<string | null>(null);
  const [deleteBusyId, setDeleteBusyId] = useState<number | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  /** The joined newest-first rows — memoized so the sort below only
   *  recomputes when a feed changes (the array is a fresh reference every
   *  render otherwise). */
  const baseRows = useMemo(
    () => joinHistoryRows(batches.data ?? [], documents.data ?? []),
    [batches.data, documents.data],
  );

  /** §12.7zk: the ordered rows — the joined table, re-sorted by the active
   *  column. The default (date, newest-first) skips the sort entirely. */
  const rows = useMemo(() => {
    if (sortColumn === "date" && !sortAsc) return baseRows;
    const ordered = [...baseRows].sort((left, right) =>
      compareRows(left, right, sortColumn),
    );
    if (sortAsc) return ordered;
    // Descending on a non-date column: the plain reverse of the ascending
    // order — ties then keep their newest-first relative order inverted.
    return ordered.reverse();
  }, [baseRows, sortColumn, sortAsc]);

  function toggleSort(column: SortColumn): void {
    if (column === sortColumn) {
      setSortAsc((asc) => !asc);
    } else {
      // First click: the Date column sorts newest-first (descending);
      // every other column sorts ascending (A→Z / fewest→most rows).
      setSortColumn(column);
      setSortAsc(column !== "date");
    }
  }

  const loading =
    (batches.loading && !batches.data) ||
    (documents.loading && !documents.data);
  const error = batches.error ?? documents.error;
  const isEmpty =
    batches.data !== null && documents.data !== null && rows.length === 0;

  const revertedCount = (batches.data ?? []).filter(
    (batch) => batch.reverted_at !== null,
  ).length;

  function reloadAll() {
    batches.reload();
    documents.reload();
  }

  async function handleRevert(batch: ImportBatch) {
    setRevertingId(batch.id);
    setRevertError(null);
    try {
      const result = await api.post<ImportBatchRevertResult>(
        `/api/imports/batches/${batch.id}/revert`,
      );
      toast.success(revertToastMessage(batch, result.reverted));
      setConfirmingId(null);
      reloadAll();
    } catch (err) {
      setRevertError(safeErrorMessage(err));
    } finally {
      setRevertingId(null);
    }
  }

  async function handlePurge() {
    setPurging(true);
    setPurgeError(null);
    try {
      const result = await api.post<ImportBatchPurgeResult>(
        "/api/imports/batches/purge",
      );
      toast.success(purgeToastMessage(result.purged));
      setConfirmPurge(false);
      reloadAll();
    } catch (err) {
      setPurgeError(safeErrorMessage(err));
    } finally {
      setPurging(false);
    }
  }

  async function handleDeleteDocument(document: DocumentImport) {
    setDeleteBusyId(document.id);
    setDeleteError(null);
    try {
      await api.delete<{ deleted: boolean }>(`/api/documents/${document.id}`);
      toast.success("Document import deleted from history");
      reloadAll();
    } catch (err) {
      setDeleteError(safeErrorMessage(err));
    } finally {
      setDeleteBusyId(null);
    }
  }

  /** Audit rows carry the raw kind string; label unknown kinds defensively. */
  function kindBadgeLabel(kind: string): string {
    const known: DocumentKind[] = ["w2", "tax_1099", "mortgage", "bank_statement"];
    return known.includes(kind as DocumentKind)
      ? kindLabel(kind as DocumentKind)
      : kind;
  }

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <History className="size-4" />
            Import history
          </CardTitle>
          <CardDescription>
            Every committed import — CSV and documents — in one table. Revert
            deletes a batch&apos;s transactions so the file can be re-imported;
            deleting a document removes its audit entry only, the committed
            records stay.
          </CardDescription>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={reloadAll}
          disabled={loading}
        >
          <FileText className="size-3.5" />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        {revertError && (
          <Alert variant="destructive">
            <AlertTitle>Revert failed</AlertTitle>
            <AlertDescription>{revertError}</AlertDescription>
          </Alert>
        )}
        {purgeError && (
          <Alert variant="destructive">
            <AlertTitle>Clear history failed</AlertTitle>
            <AlertDescription>{purgeError}</AlertDescription>
          </Alert>
        )}
        {deleteError && (
          <Alert variant="destructive">
            <AlertTitle>Could not delete import</AlertTitle>
            <AlertDescription>{deleteError}</AlertDescription>
          </Alert>
        )}

        {loading && <LoadingState label="Loading import history…" />}
        {error !== null && !loading && (
          <ErrorState message={error} onRetry={reloadAll} />
        )}

        {isEmpty && (
          <EmptyState
            title="No imports yet."
            description="Commit a CSV or document import and it will appear here with revert and delete options."
          />
        )}

        {!loading && rows.length > 0 && (
          <>
            {revertedCount > 0 && (
              <div className="flex justify-end">
                {confirmPurge ? (
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      variant="destructive"
                      size="sm"
                      disabled={purging}
                      aria-label={`Remove ${revertedCount} reverted ${
                        revertedCount === 1 ? "batch" : "batches"
                      } from history`}
                      onClick={() => void handlePurge()}
                    >
                      <Trash2 className="size-3.5" />
                      {purging ? "Removing…" : "Confirm"}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={purging}
                      onClick={() => setConfirmPurge(false)}
                    >
                      Cancel
                    </Button>
                  </div>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    aria-label={`Clear history of ${revertedCount} reverted ${
                      revertedCount === 1 ? "batch" : "batches"
                    }`}
                    onClick={() => setConfirmPurge(true)}
                  >
                    <Trash2 className="size-3.5" />
                    Clear history
                  </Button>
                )}
              </div>
            )}
            <div className="overflow-x-auto rounded-md border">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b bg-muted/40 text-left text-xs text-muted-foreground">
                    <SortableHeader
                      label="Date"
                      column="date"
                      sortColumn={sortColumn}
                      sortAsc={sortAsc}
                      onToggle={toggleSort}
                    />
                    <SortableHeader
                      label="File"
                      column="file"
                      sortColumn={sortColumn}
                      sortAsc={sortAsc}
                      onToggle={toggleSort}
                    />
                    <SortableHeader
                      label="Source"
                      column="source"
                      sortColumn={sortColumn}
                      sortAsc={sortAsc}
                      onToggle={toggleSort}
                    />
                    <SortableHeader
                      label="Account"
                      column="account"
                      sortColumn={sortColumn}
                      sortAsc={sortAsc}
                      onToggle={toggleSort}
                    />
                    <SortableHeader
                      label="Rows"
                      column="rows"
                      sortColumn={sortColumn}
                      sortAsc={sortAsc}
                      onToggle={toggleSort}
                    />
                    <SortableHeader
                      label="Status"
                      column="status"
                      sortColumn={sortColumn}
                      sortAsc={sortAsc}
                      onToggle={toggleSort}
                    />
                    <th className="px-3 py-2 font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row, index) => (
                    <tr
                      key={
                        row.batch !== null
                          ? `batch-${row.batch.id}`
                          : `doc-${row.document?.id ?? index}`
                      }
                      className="border-b last:border-0"
                    >
                      <td className="whitespace-nowrap px-3 py-2">
                        {formatDateTime(rowTimestamp(row))}
                      </td>
                      <td className="px-3 py-2 font-medium">
                        {rowFilename(row)}
                        {row.document !== null &&
                          row.document.warnings.length > 0 && (
                            <Badge variant="warning" className="ml-2">
                              {row.document.warnings.length} warning
                              {row.document.warnings.length === 1 ? "" : "s"}
                            </Badge>
                          )}
                      </td>
                      <td className="px-3 py-2">
                        {row.batch !== null ? (
                          <>
                            <Badge variant="outline">
                              {batchSourceLabel(row.batch)}
                            </Badge>
                            <span className="ml-2 text-muted-foreground">
                              {row.batch.source_label}
                            </span>
                          </>
                        ) : row.document !== null ? (
                          <Badge variant="outline">
                            {kindBadgeLabel(row.document.kind)}
                          </Badge>
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                      </td>
                      <td className="px-3 py-2">
                        {row.batch !== null && row.batch.account !== "" ? (
                          row.batch.account
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                      </td>
                      <td className="px-3 py-2">
                        {row.batch !== null ? row.batch.transaction_count : "—"}
                      </td>
                      <td className="px-3 py-2">
                        {row.batch !== null && row.batch.reverted_at !== null ? (
                          <Badge variant="secondary">Filled · reverted</Badge>
                        ) : row.batch !== null ? (
                          <Badge>Filled</Badge>
                        ) : row.document !== null ? (
                          <span className="text-muted-foreground">
                            {rowStatusLabel(row)}
                          </span>
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex items-center gap-2">
                          {row.batch !== null &&
                            row.batch.reverted_at === null &&
                            confirmingId === row.batch.id && (
                              <>
                                <Button
                                  type="button"
                                  variant="destructive"
                                  size="sm"
                                  disabled={revertingId === row.batch.id}
                                  aria-label={revertConfirmMessage(row.batch)}
                                  onClick={() => void handleRevert(row.batch!)}
                                >
                                  <Undo2 className="size-3.5" />
                                  {revertingId === row.batch.id
                                    ? "Reverting…"
                                    : "Confirm revert"}
                                </Button>
                                <Button
                                  type="button"
                                  variant="ghost"
                                  size="sm"
                                  disabled={revertingId === row.batch.id}
                                  aria-label={`Cancel revert of ${rowFilename(row)}`}
                                  onClick={() => setConfirmingId(null)}
                                >
                                  Cancel
                                </Button>
                              </>
                            )}
                          {row.batch !== null &&
                            row.batch.reverted_at === null &&
                            confirmingId !== row.batch.id && (
                              <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                aria-label={`Revert import ${rowFilename(row)}`}
                                onClick={() => setConfirmingId(row.batch!.id)}
                              >
                                <Undo2 className="size-3.5" />
                                Revert
                              </Button>
                            )}
                          {row.document !== null && (
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              className="text-destructive hover:text-destructive"
                              onClick={() => void handleDeleteDocument(row.document!)}
                              disabled={deleteBusyId === row.document.id}
                            >
                              <Trash2 className="size-3.5" />
                              {deleteBusyId === row.document.id
                                ? "Deleting…"
                                : "Delete"}
                            </Button>
                          )}
                        </div>
                        {/* The commit-time warnings, spelled out: the badge
                            above only counts them, so without this list the
                            warnings were unreadable. */}
                        {row.document !== null &&
                          row.document.warnings.length > 0 && (
                            <ul className="mt-1 list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">
                              {row.document.warnings.map(
                                (warning, warningIndex) => (
                                  <li
                                    key={`${row.document!.id}-warning-${warningIndex}`}
                                  >
                                    {warning}
                                  </li>
                                ),
                              )}
                            </ul>
                          )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}

/**
 * One sortable column header (§12.7zk): a button with the column label,
 * an aria-sort state, and the direction icon (↑/↓ when active, ⇅ when
 * not). Clicking toggles the direction; the first click on a new column
 * sorts it ascending (the caller decides the default via ``toggleSort``).
 */
function SortableHeader({
  label,
  column,
  sortColumn,
  sortAsc,
  onToggle,
}: {
  label: string;
  column: SortColumn;
  sortColumn: SortColumn;
  sortAsc: boolean;
  onToggle: (column: SortColumn) => void;
}) {
  const active = column === sortColumn;
  const ariaSort = active ? (sortAsc ? "ascending" : "descending") : "none";
  return (
    <th className="px-3 py-2 font-medium" aria-sort={ariaSort}>
      <button
        type="button"
        className="group inline-flex items-center gap-1 rounded-sm uppercase tracking-wide transition-colors hover:text-foreground"
        aria-label={
          active
            ? `Sort by ${label} (${sortAsc ? "ascending" : "descending"}) — click to flip`
            : `Sort by ${label}`
        }
        onClick={() => onToggle(column)}
      >
        {label}
        {active ? (
          sortAsc ? (
            <ArrowUp className="size-3.5" aria-hidden="true" />
          ) : (
            <ArrowDown className="size-3.5" aria-hidden="true" />
          )
        ) : (
          <ArrowUpDown className="size-3.5 opacity-40 group-hover:opacity-70" aria-hidden="true" />
        )}
      </button>
    </th>
  );
}