/**
 * §12.2 imports hub — pure client-side queue helpers.
 *
 * The inbox is browser state: a folder scan produces a {@link ScanPlan},
 * merged into the queue by {@link itemKey}, and each item is previewed and
 * committed explicitly (never auto-commit). All helpers here are pure and
 * deterministic so they are unit-testable without a DOM.
 */

import { bankRows } from "@/lib/documents";
import { buildCommitRows, fallbackRows, invalidRows } from "@/lib/imports";
import type { AccountDraft } from "@/components/forms/AccountCreateForm";
import type {
  Account,
  Category,
  DocumentCommitResult,
  DocumentDuplicateInfo,
  DocumentKind,
  DocumentPreview,
  ImportCommitResult,
  ImportPreview,
  ImportProcessResult,
} from "@/types";

/** Maximum files queued per folder scan; the rest count as truncated. */
export const MAX_SCAN_FILES = 50;

/** Largest accepted CSV size in characters (about 2 MB of text). */
export const MAX_CSV_CHARS = 2_000_000;

/** The two ingestion pipelines a queued file can take. */
export type ImportPipeline = "document" | "csv";

/** One scanned file before classification (mirrors the File fields we use). */
export interface ScanFileLike {
  path: string;
  size: number;
  lastModified: number;
}

/** A scanned file classified into its ingestion pipeline. */
export interface ScanEntry extends ScanFileLike {
  pipeline: ImportPipeline;
}

/** A scanned file that did not make the queue, with why. */
export interface SkippedScanFile {
  path: string;
  reason: "hidden" | "unsupported";
}

/** The result of classifying a folder scan. */
export interface ScanPlan {
  entries: ScanEntry[];
  skipped: SkippedScanFile[];
  /** Files beyond MAX_SCAN_FILES (already sorted, so always the tail). */
  truncated: number;
}

/* -------------------------------------------------------------------------- */
/* Queue item state                                                            */
/* -------------------------------------------------------------------------- */

/**
 * Item lifecycle (contract decision 3):
 * ``queued`` → ``checking`` → ``previewing`` → ``review`` | ``error``;
 * ``committing`` → ``committed``. §12.7zxc: ``checking`` is the
 * fingerprint-only duplicate check that runs BEFORE the preview — a
 * duplicate document asks "extract anyway?" while the extraction is still
 * unspent; "keep" re-runs the preview.
 */
export type QueueItemStatus =
  | "queued"
  | "checking"
  | "previewing"
  | "review"
  | "processing"
  | "processed"
  | "error"
  | "committing"
  | "committed";

/** Shared identity fields for every queue item (the scan-merge key parts). */
interface QueueItemBase {
  /** Stable merge key: ``itemKey({path, size, lastModified})``. */
  key: string;
  path: string;
  size: number;
  lastModified: number;
  status: QueueItemStatus;
  /** Server message when the last preview/commit failed; else null. */
  error: string | null;
}

/**
 * One queued document. ``kind`` is null until the preview sniffs it (or the
 * user overrides it); ``preview``/``editedFields``/``commitResult`` fill in
 * as the item moves through the lifecycle.
 */
export interface DocumentQueueItem extends QueueItemBase {
  pipeline: "document";
  /** Detected or user-overridden kind; null until previewed. */
  kind: DocumentKind | null;
  preview: DocumentPreview | null;
  /** Editable fields form state (raw strings, one per editable key). */
  editedFields: Record<string, string>;
  /** S1: bank-statement account binding — label → chosen account id
   *  (null = leave unbound). Only populated for bank statements. */
  accountSelections: Record<string, number | null>;
  /** The statement preview's create-new flow: per-label account drafts.
   *  ``{ draft, open: true }`` = the form is showing (the entry holds the
   *  form's live state); ``{ draft, open: false }`` = a SAVED draft (the
   *  form hides behind an Edit button and the draft creates an account at
   *  commit). An absent entry = the label is untouched. */
  accountDrafts: Record<string, { draft: AccountDraft; open: boolean }>;
  /** §12.7v: per-row category choices for bank statements — row key
   *  (``date|description``) → category name ("" = clear back to the
   *  suggested category). Rides the commit's fields.rows through the
   *  imports bridge. */
  rowCategoryOverrides: Record<string, string>;
  /** §12.7zo: per-row income-source choices for bank statements — row key
   *  (``date|description``) → source id (null/absent = unassigned). Rides
   *  the commit's fields.rows through the imports bridge. Optional so local
   *  test fixtures stay valid; the queue always initializes it. */
  rowSourceOverrides?: Record<string, number | null>;
  /** §12.7zp: per-row account re-links from the Edit Selected dialog
   *  (row key ``date|description`` → accounts row id; null = the group's
   *  binding applies). Optional so local test fixtures stay valid; the
   *  queue always initializes it. */
  rowAccountOverrides?: Record<string, number | null>;
  /** §12.7zr: per-row transfer-leg overrides from the Edit Selected dialog
   *  (row key ``date|description`` → the row's leg; absent or null = the
   *  plan's auto-pair derivation applies). Optional so local test fixtures
   *  stay valid; the queue always initializes it. */
  rowLegOverrides?: Record<string, "outflow" | "inflow" | "transfer" | null>;
  /** §12.7zzz16: per-row bucket overrides from the edit dialogs (row key
   *  ``date|description`` → the bucket; absent or null = the derive stage's
   *  sign/kind derivation applies). Optional so local test fixtures stay
   *  valid; the queue always initializes it. */
  rowBucketOverrides?: Record<string, "deposit" | "payment" | "loan" | null>;
  /** §12.7zp: the processed plan (the POST /api/imports/process result) —
   *  the per-row bucket/account/leg derivations the commit will apply.
   *  null until the user sends the item to processing; the processed grid
   *  renders from it and the Edit Selected dialog patches it. */
  processed: ImportProcessResult | null;
  /** §12.7zxc: the duplicate check's answer while the item is ``checking``
   *  (the "extract anyway?" ask's data: ``duplicate_of`` names the prior
   *  import). null until the check returns / after it is answered. */
  duplicateInfo: DocumentDuplicateInfo | null;
  /** §11.5b: whether this item's TIN/EIN row is revealed. */
  tinRevealed: boolean;
  commitResult: DocumentCommitResult | null;
  /** §12.7f follow-up: whether the mortgage schedule-seed POST is in flight. */
  seedBusy: boolean;
  /** §12.7zzz22 (slice 22): the bank-statement label-edit re-resolution —
   *  label → the account ``POST /api/documents/match-label`` resolved the
   *  EDITED label to (``null`` = the label matches nothing; absent = never
   *  re-resolved, the preview's own ``account_matches`` answer applies).
   *  Drives the Matched badge; the pre-selection follows it unless the
   *  user hand-chose a binding. */
  matchSuggestions?: Record<string, Account | null>;
}

/**
 * One queued CSV. ``account`` feeds ``import_hash``, so it is chosen (and
 * editable) before previewing; ``overrides`` holds the per-line category
 * decisions from the mapping panel / needs-review selects.
 */
export interface CsvQueueItem extends QueueItemBase {
  pipeline: "csv";
  account: string;
  /** The CSV text as read from the queue's File — the AI-suggest endpoint
   *  re-parses the same rows the preview did (§12.7y-next). */
  csvText: string;
  /** S2: the accounts row the committed rows bind to (null = leave
   *  unbound; the Banking-settings backfill binds it later). */
  accountId: number | null;
  preview: ImportPreview | null;
  /** Per-line category overrides keyed by the preview row's line number. */
  overrides: Record<number, string>;
  /** §12.7zo: per-line income-source overrides keyed by the preview row's
   *  line number (null = unassigned). Optional so local test fixtures stay
   *  valid; the queue always initializes it. */
  sourceOverrides?: Record<number, number | null>;
  /** §12.7zp: per-line account re-links from the Edit Selected dialog
   *  (line → accounts row id; null = the request-level bind applies).
   *  Optional so local test fixtures stay valid; the queue always
   *  initializes it. */
  accountOverrides?: Record<number, number | null>;
  /** §12.7zr: per-line transfer-leg overrides from the Edit Selected
   *  dialog (line → the row's leg; absent or null = the plan's auto-pair
   *  derivation applies). Optional so local test fixtures stay valid; the
   *  queue always initializes it. */
  legOverrides?: Record<number, "outflow" | "inflow" | "transfer" | null>;
  /** §12.7zzz16: per-line bucket overrides from the edit dialogs (line →
   *  the bucket; absent or null = the derive stage's sign/kind derivation
   *  applies). Optional so local test fixtures stay valid; the queue always
   *  initializes it. */
  bucketOverrides?: Record<number, "deposit" | "payment" | "loan" | null>;
  /** §12.7zp: the processed plan (the POST /api/imports/process result) —
   *  the per-row bucket/account/leg derivations the commit will apply.
   *  null until the user sends the item to processing; the processed grid
   *  renders from it and the Edit Selected dialog patches it. */
  processed: ImportProcessResult | null;
  commitResult: ImportCommitResult | null;
}

/** The queue's discriminated union. */
export type QueueItem = DocumentQueueItem | CsvQueueItem;

/* -------------------------------------------------------------------------- */
/* Classification + scan planning                                             */
/* -------------------------------------------------------------------------- */

/** System junk files ignored in every path segment / name. */
const IGNORED_FILE_NAMES = new Set(["thumbs.db", "desktop.ini"]);

/**
 * True for hidden / AppleDouble / system paths: any segment starting with
 * ``.`` (``.DS_Store``, hidden dirs), any ``__MACOSX`` segment, ``._*``
 * names, ``Thumbs.db`` or ``desktop.ini``.
 */
export function isIgnoredScanPath(path: string): boolean {
  const segments = path.split("/");
  for (const segment of segments) {
    if (segment.startsWith(".")) return true;
    if (segment === "__MACOSX") return true;
  }
  const name = segments[segments.length - 1] ?? "";
  if (name.startsWith("._")) return true;
  return IGNORED_FILE_NAMES.has(name.toLowerCase());
}

/**
 * Deterministic pipeline classification: ``.pdf``/``.txt`` → document,
 * ``.csv`` → csv, anything else → null (skipped as unsupported).
 * Extensions are matched case-insensitively.
 */
export function classifyScanPath(path: string): ImportPipeline | null {
  const lower = path.toLowerCase();
  if (lower.endsWith(".pdf") || lower.endsWith(".txt")) return "document";
  if (lower.endsWith(".csv")) return "csv";
  return null;
}

/** Plain string ascending comparator (code-point order, not locale order). */
function byPathAscending(left: string, right: string): number {
  if (left < right) return -1;
  if (left > right) return 1;
  return 0;
}

/**
 * Classify a folder scan: ignored paths are dropped, everything else is
 * classified into a pipeline (unsupported extensions land in ``skipped``),
 * sorted by recursive relative path (plain string ascending), and capped at
 * {@link MAX_SCAN_FILES} with the tail counted as ``truncated``.
 */
export function planScan(files: ReadonlyArray<ScanFileLike>): ScanPlan {
  const entries: ScanEntry[] = [];
  const skipped: SkippedScanFile[] = [];
  for (const file of files) {
    if (isIgnoredScanPath(file.path)) {
      skipped.push({ path: file.path, reason: "hidden" });
      continue;
    }
    const pipeline = classifyScanPath(file.path);
    if (pipeline === null) {
      skipped.push({ path: file.path, reason: "unsupported" });
      continue;
    }
    entries.push({ ...file, pipeline });
  }
  entries.sort((left, right) => byPathAscending(left.path, right.path));
  skipped.sort((left, right) => byPathAscending(left.path, right.path));
  const truncated = Math.max(0, entries.length - MAX_SCAN_FILES);
  return {
    entries: entries.slice(0, MAX_SCAN_FILES),
    skipped,
    truncated,
  };
}

/* -------------------------------------------------------------------------- */
/* Queue merge + CSV defaults                                                  */
/* -------------------------------------------------------------------------- */

/**
 * Stable merge key for append-don't-replace re-scans: an existing item with
 * the same path, size and mtime is left untouched.
 */
export function itemKey(file: ScanFileLike): string {
  return `${file.path}|${file.size}|${file.lastModified}`;
}

/** Plan entries whose key is not already in the queue (new files only). */
export function missingFromQueue(
  existingKeys: ReadonlySet<string>,
  plan: ScanPlan,
): ScanEntry[] {
  return plan.entries.filter((entry) => !existingKeys.has(itemKey(entry)));
}

/**
 * Default account label for a CSV: the filename stem (last path segment,
 * extension stripped). Cross-statement dedupe requires the user to give
 * every export of one account the same label — the hint copy says so.
 */
export function defaultCsvAccount(path: string): string {
  const segments = path.split("/");
  const name = segments[segments.length - 1] ?? "";
  return name.replace(/\.[^.]+$/, "");
}

/* -------------------------------------------------------------------------- */
/* Clean-vs-needs-review (governs "Commit all clean")                          */
/* -------------------------------------------------------------------------- */

/**
 * A document preview is clean when it is not a duplicate, carries no
 * warnings, and either was not OCR'd or OCR'd with confidence ≥ 60. Bank
 * statements additionally need at least one row with no ``rows_status``
 * errors (row-level duplicates are fine — the commit dedupes them).
 */
export function documentIsClean(preview: DocumentPreview): boolean {
  if (preview.duplicate) return false;
  if (preview.warnings.length > 0) return false;
  if (preview.ocr_confidence !== null && preview.ocr_confidence < 60) {
    return false;
  }
  if (preview.kind === "bank_statement") {
    return bankRows(preview.fields).some((row) => row.errors.length === 0);
  }
  return true;
}

/**
 * A CSV preview is clean when no row failed to parse, no row fell back to
 * the sign-guessed category, and at least one row is actually committable
 * (``buildCommitRows`` with no overrides: non-duplicate, error-free and
 * with a resolved category).
 */
export function csvIsClean(preview: ImportPreview): boolean {
  if (invalidRows(preview).length > 0) return false;
  if (fallbackRows(preview).length > 0) return false;
  return buildCommitRows(preview, {}).length > 0;
}

/* -------------------------------------------------------------------------- */
/* Copy helpers                                                                */
/* -------------------------------------------------------------------------- */

/**
 * Scan summary line for the inbox: queued vs skipped vs truncated counts.
 * Zero-count clauses are omitted so a clean scan reads tersely.
 */
export function scanSummary(plan: ScanPlan, added: number): string {
  const count = (value: number, noun: string): string =>
    `${value} ${noun}${value === 1 ? "" : "s"}`;
  const parts: string[] = [`${count(added, "file")} queued`];
  if (plan.skipped.length > 0) {
    parts.push(`${count(plan.skipped.length, "file")} skipped`);
  }
  if (plan.truncated > 0) {
    parts.push(
      `${count(plan.truncated, "file")} over the ${MAX_SCAN_FILES}-file limit`,
    );
  }
  return `Scan complete — ${parts.join(", ")}.`;
}

/**
 * Hint shown when a scan/classification pass produced NOTHING importable
 * (an empty plan — e.g. only an unsupported ``.png`` was dropped): the
 * generic summary would read "0 files queued", so point at the accepted
 * extensions instead.
 */
export function emptyScanHint(): string {
  return "No importable files found — statement PDFs, .txt and .csv only.";
}

/* -------------------------------------------------------------------------- */
/* Category usage copy (rules tab — the Categories card)                       */
/* -------------------------------------------------------------------------- */

/**
 * Usage line for one category: "Unused" when nothing references it, the
 * singular "1 row", else "{n} rows". Callers pass the category's usage
 * count — the backend's ``usage_count`` already sums transactions,
 * merchant rules and recurring entries by exact name.
 */
export function categoryUsageLine(usageCount: number): string {
  if (usageCount === 0) return "Unused";
  if (usageCount === 1) return "1 row";
  return `${usageCount} rows`;
}

/**
 * Default replacement target when deleting a category: "Uncategorized"
 * when it exists in the list, else the deleted category itself — the
 * backend creates "Uncategorized" on demand when the target is missing.
 */
export function defaultReplacementName(
  categories: Category[],
  deleted: Category,
): string {
  const uncategorized = categories.find(
    (category) => category.name === "Uncategorized",
  );
  return uncategorized?.name ?? deleted.name;
}

const QUEUE_STATUS_LABELS: Record<QueueItemStatus, string> = {
  queued: "Queued",
  checking: "Checking duplicate…",
  previewing: "Extracting…",
  review: "Review",
  processing: "Processing…",
  processed: "Processed",
  error: "Error",
  committing: "Committing…",
  committed: "Committed",
};

/** Human-readable badge label for a queue item's status. */
export function queueStatusLabel(status: QueueItemStatus): string {
  return QUEUE_STATUS_LABELS[status];
}

/* -------------------------------------------------------------------------- */
/* DOM-structural folder walk (drop handler)                                   */
/* -------------------------------------------------------------------------- */

/**
 * `FileSystemEntry`-shaped object (structural typing — the real DOM type
 * satisfies it, and tests can pass fakes).
 */
export interface EntryLike {
  isFile: boolean;
  isDirectory: boolean;
  name: string;
  file?(success: (file: File) => void, error: (err: unknown) => void): void;
  createReader?(): {
    readEntries(
      cb: (entries: EntryLike[]) => void,
      err: (e: unknown) => void,
    ): void;
  };
}

/** One walked file with its recursive relative path. */
export interface WalkedFile {
  path: string;
  file: File;
}

/** Resolve one entry's File via its ``file(success, error)`` accessor. */
function entryFile(entry: EntryLike): Promise<File | null> {
  const access = entry.file;
  if (entry.isFile && access === undefined) return Promise.resolve(null);
  if (access === undefined) return Promise.resolve(null);
  return new Promise<File | null>((resolve) => {
    access(
      (file) => resolve(file),
      () => resolve(null),
    );
  });
}

/**
 * Read every directory child. The real `DirectoryReader.readEntries` only
 * returns the first chunk of a large directory, so keep reading until an
 * empty chunk arrives (the standard pattern).
 */
function readAllChildren(reader: {
  readEntries(
    cb: (entries: EntryLike[]) => void,
    err: (e: unknown) => void,
  ): void;
}): Promise<EntryLike[]> {
  return new Promise<EntryLike[]>((resolve, reject) => {
    const all: EntryLike[] = [];
    const readChunk = (): void => {
      reader.readEntries(
        (chunk) => {
          if (chunk.length === 0) {
            resolve(all);
            return;
          }
          all.push(...chunk);
          readChunk();
        },
        (err: unknown) => reject(err),
      );
    };
    readChunk();
  });
}

/**
 * Recursively walk a dropped `FileSystemEntry`, returning every file with
 * its recursive relative path (``prefix`` joined with ``/``; an empty prefix
 * yields the bare name). Unreadable files (no accessor or a failed read)
 * are skipped; directory reads reject with the reader's error.
 */
export async function walkDroppedEntries(
  entry: EntryLike,
  prefix: string,
): Promise<WalkedFile[]> {
  const path = prefix === "" ? entry.name : `${prefix}/${entry.name}`;
  if (entry.isFile) {
    const file = await entryFile(entry);
    return file === null ? [] : [{ path, file }];
  }
  if (!entry.isDirectory || entry.createReader === undefined) return [];
  const children = await readAllChildren(entry.createReader());
  const walked: WalkedFile[] = [];
  for (const child of children) {
    walked.push(...(await walkDroppedEntries(child, path)));
  }
  return walked;
}