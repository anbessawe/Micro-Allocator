import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
} from "react";
import {
  FileText,
  FolderOpen,
  RefreshCw,
  Trash2,
  TriangleAlert,
  Upload,
} from "lucide-react";
import { toast } from "sonner";

import { CsvImportItem } from "@/components/imports/CsvImportItem";
import { DocumentImportItem } from "@/components/imports/DocumentImportItem";
import { EmptyState } from "@/components/common/States";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { api } from "@/lib/api";
import { defaultBankSelections } from "@/lib/accounts";
import type { AccountDraft } from "@/components/forms/AccountCreateForm";
import { bumpImportsRevision } from "@/pages/imports/importsRevision";
import {
  commitFieldsFor,
  describeCommit,
  editableFieldsFor,
  fileToBase64,
  MAX_DOCUMENT_TEXT_CHARS,
  MAX_UPLOAD_BYTES,
  mortgageScheduleSeed,
} from "@/lib/documents";
import { safeErrorMessage } from "@/lib/format";
import { buildCommitRows, buildProcessRows } from "@/lib/imports";
import {
  csvIsClean,
  defaultCsvAccount,
  documentIsClean,
  emptyScanHint,
  itemKey,
  MAX_CSV_CHARS,
  missingFromQueue,
  planScan,
  scanSummary,
  walkDroppedEntries,
} from "@/lib/importQueue";
import type {
  CsvQueueItem,
  DocumentQueueItem,
  EntryLike,
  QueueItem,
  ScanFileLike,
  ScanPlan,
} from "@/lib/importQueue";
import { useAsyncData } from "@/lib/hooks";
import type {
  AccountsResponse,
  AccountSpec,
  AiCategorySuggestion,
  Category,
  CategorySuggestionAcceptResult,
  DocumentCommitResult,
  DocumentDuplicateInfo,
  DocumentKind,
  DocumentPreview,
  ImportCommitResult,
  ImportPreview,
  ImportProcessResult,
  IncomeSourcesResponse,
  MatchLabelResponse,
  MortgageSuggestion,
  RecurringEntry,
} from "@/types";

/** A scanned file held until its pipeline runs: scan metadata + the File.
 *  `kind` is set when the user overrides the sniffed kind — the re-preview
 *  then sends it explicitly (spec decision 4). */
interface QueuedFile {
  scan: ScanFileLike;
  file: File;
  kind: DocumentKind | null;
}

/** One preview body (the shared shape of both preview endpoints). */
interface FilePayload {
  filename: string;
  content_type: string;
  text: string | null;
  raw_base64: string | null;
}

/** §12.7zk: how long a committed item's Committed card lingers in the
 *  queue before the item leaves (the confirmation panel + the mortgage
 *  schedule-seed button stay reachable during that window). */
const COMMITTED_LINGER_MS = 1500;

/**
 * Read one queued file into its pipeline payload. Mirrors the caps the old
 * upload cards enforced client-side: documents 10 MB raw / 400,000
 * characters, CSVs 2,000,000 characters. Money stays decimal strings.
 */
async function readPayload(file: File): Promise<FilePayload> {
  const isPdf =
    file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
  if (isPdf) {
    if (file.size > MAX_UPLOAD_BYTES) {
      throw new Error(
        `File is too large (${(file.size / (1024 * 1024)).toFixed(1)} MB; limit ${MAX_UPLOAD_BYTES / (1024 * 1024)} MB).`,
      );
    }
    return {
      filename: file.name,
      content_type: "application/pdf",
      text: null,
      raw_base64: await fileToBase64(file),
    };
  }
  const text = await file.text();
  const isCsv = file.name.toLowerCase().endsWith(".csv");
  const cap = isCsv ? MAX_CSV_CHARS : MAX_DOCUMENT_TEXT_CHARS;
  if (text.length > cap) {
    throw new Error(
      `File is too large (${text.length.toLocaleString("en-US")} characters; limit ${cap.toLocaleString("en-US")}).`,
    );
  }
  return {
    filename: file.name,
    content_type: isCsv ? file.type || "text/csv" : file.type || "text/plain",
    text,
    raw_base64: null,
  };
}

/** `webkitGetAsEntry()` result guard — structural, test fakes included. */
function isEntryLike(value: unknown): value is EntryLike {
  if (typeof value !== "object" || value === null) return false;
  const record = value as Partial<EntryLike>;
  return (
    typeof record.isFile === "boolean" &&
    typeof record.isDirectory === "boolean" &&
    typeof record.name === "string"
  );
}

/** The merge/queue predicate: only `.csv` files take the CSV pipeline. */
function isCsvPath(path: string): boolean {
  return path.toLowerCase().endsWith(".csv");
}

/**
 * §12.2 Imports hub — the queue owner. A folder scan classifies every file
 * (`planScan`), merges into the existing queue keyed by
 * `path|size|lastModified` (append, don't replace), then runs ONE preview at
 * a time: documents auto-preview with the kind omitted (the backend sniffs
 * it), CSVs wait for an account label + explicit Preview. Every commit is
 * explicit — "Commit all clean" walks only the clean items with their
 * UNEDITED preview fields/rows. The queue is browser state: reloading loses
 * it, re-scanning the folder is safe.
 */
export function ImportsInbox() {
  const fileInputRef = useRef<HTMLInputElement>(null);
  /** Second hidden input: a flat multi-file pick (no ``webkitdirectory``)
   *  for users who want individual files instead of a whole folder. */
  const filePickerRef = useRef<HTMLInputElement>(null);
  /** Keyed File references — queue items carry metadata; retries and the
   *  bulk commit re-read the original File from here. */
  const fileRefs = useRef<Map<string, File>>(new Map());
  const [queue, setQueue] = useState<QueueItem[]>([]);
  /** Files awaiting their turn in the sequential preview runner. */
  const pendingRef = useRef<QueuedFile[]>([]);
  /** The runner's re-entry guard. A ref, NOT the `running` state: the guard
   *  reads synchronously from event handlers whose closures may predate the
   *  `setRunning(false)` re-render — a stale `running === true` would strand
   *  files pushed to `pendingRef` by a second scan (the CI flake in
   *  ImportsInbox.test.tsx "keeps existing items untouched"). The state
   *  remains for the UI's "N of M processed" line only. */
  const runningRef = useRef(false);
  const [running, setRunning] = useState(false);
  const [processedCount, setProcessedCount] = useState(0);
  const [scanNote, setScanNote] = useState<string | null>(null);
  /** The committed-item linger timers, keyed by item: a committed item
   *  shows its confirmation panel briefly, then leaves the queue. */
  const clearTimersRef = useRef<Map<string, ReturnType<typeof setTimeout>>>(
    new Map(),
  );
  /** §12.7zzz22 (slice 22): the label-edit re-resolution guards — the
   *  per-item POST sequence (a stale answer must never overwrite a newer
   *  one) + the debounce timer, keyed by ``key::label``. */
  const matchSeqRef = useRef<Map<string, number>>(new Map());
  const matchTimersRef = useRef<Map<string, ReturnType<typeof setTimeout>>>(
    new Map(),
  );
  const [commitAllBusy, setCommitAllBusy] = useState(false);
  const [commitAllProgress, setCommitAllProgress] = useState<{
    done: number;
    total: number;
  } | null>(null);

  // `webkitdirectory` is not in React's input typings — set the DOM
  // attributes in an effect (spec: no cast / @ts-expect-error).
  useEffect(() => {
    const input = fileInputRef.current;
    if (input === null) return;
    input.setAttribute("webkitdirectory", "");
    input.setAttribute("directory", "");
  }, []);

  // The committed-item linger timers must not fire after unmount.
  useEffect(() => {
    const timers = clearTimersRef.current;
    return () => {
      for (const timer of timers.values()) clearTimeout(timer);
      timers.clear();
    };
  }, []);

  // §12.7zzz22 (slice 22): the label-edit re-resolution debounce timers.
  useEffect(() => {
    const timers = matchTimersRef.current;
    return () => {
      for (const timer of timers.values()) clearTimeout(timer);
      timers.clear();
    };
  }, []);

  /**
   * §12.7zk: a committed item leaves the queue — the user's ask ("the
   * committed ones should clear from the queue once committed"). The item
   * keeps its Committed card for {@link COMMITTED_LINGER_MS} first so the
   * confirmation panel and the mortgage schedule-seed button stay reachable,
   * then it exits. The History tab refetches via the imports revision store
   * (``bumpImportsRevision``).
   */
  function markCommitted(key: string): void {
    // §12.7zk: the History tab refetches when the revision changes (it is
    // unmounted while the Inbox is active, so a store is the only channel).
    bumpImportsRevision();
    const existing = clearTimersRef.current.get(key);
    if (existing !== undefined) clearTimeout(existing);
    const timer = setTimeout(() => {
      clearTimersRef.current.delete(key);
      setQueue((prev) => prev.filter((item) => item.key !== key));
      queueRef.current = queueRef.current.filter((item) => item.key !== key);
    }, COMMITTED_LINGER_MS);
    clearTimersRef.current.set(key, timer);
  }

  const categories = useAsyncData(
    () => api.get<Category[]>("/api/tracker/categories"),
    [],
  );

  const accounts = useAsyncData(
    () => api.get<AccountsResponse>("/api/accounts"),
    [],
  );

  /** §12.7zo: the income sources for the review grids' Source bulk-select
   *  (the user picks where a deposit came from during the import review). */
  const sources = useAsyncData(
    () => api.get<IncomeSourcesResponse>("/api/incomes/sources"),
    [],
  );

  /* ------------------------------ queue patching ----------------------------- */

  const patchItem = useCallback(
    (key: string, patch: (item: QueueItem) => QueueItem): void => {
      setQueue((prev) =>
        prev.map((item) => (item.key === key ? patch(item) : item)),
      );
    },
    [],
  );

  /** Pipeline-narrowed patches: the union's `preview`/`commitResult` types
   *  differ per variant, so each mutation guards on the pipeline first. */
  const patchDocumentItem = useCallback(
    (key: string, patch: (item: DocumentQueueItem) => DocumentQueueItem): void => {
      setQueue((prev) =>
        prev.map((item) =>
          item.key === key && item.pipeline === "document"
            ? patch(item)
            : item,
        ),
      );
    },
    [],
  );

  const patchCsvItem = useCallback(
    (key: string, patch: (item: CsvQueueItem) => CsvQueueItem): void => {
      setQueue((prev) =>
        prev.map((item) =>
          item.key === key && item.pipeline === "csv" ? patch(item) : item,
        ),
      );
      // Mirror into the synchronous snapshot so a handler that runs right
      // after a patch (the Edit-Selected re-process flow) reads the patched
      // item instead of the pre-patch closure.
      queueRef.current = queueRef.current.map((item) =>
        item.key === key && item.pipeline === "csv" ? patch(item) : item,
      );
    },
    [],
  );

  /** Snapshot the queue for synchronous runner logic (stale closures are the
   *  trap in the sequential loops below). */
  const queueRef = useRef<QueueItem[]>([]);
  useEffect(() => {
    queueRef.current = queue;
  }, [queue]);

  function itemByKey(key: string): QueueItem | undefined {
    return queueRef.current.find((item) => item.key === key);
  }

  function fileFor(item: QueueItem): File | undefined {
    return fileRefs.current.get(item.key);
  }

  /* ------------------------------ scan + merge ------------------------------- */

  function queueItemsFor(entries: ScanPlan["entries"]): QueueItem[] {
    const items: QueueItem[] = [];
    for (const entry of entries) {
      const key = itemKey(entry);
      const base = {
        key,
        path: entry.path,
        size: entry.size,
        lastModified: entry.lastModified,
        status: "previewing" as const,
        error: null,
      };
      if (entry.pipeline === "csv") {
        items.push({
          ...base,
          status: "queued" as const,
          pipeline: "csv",
          account: defaultCsvAccount(entry.path),
          csvText: "",
          accountId: null,
          preview: null,
          overrides: {},
          sourceOverrides: {},
          accountOverrides: {},
          legOverrides: {},
          bucketOverrides: {},
          processed: null,
          commitResult: null,
        });
      } else {
        items.push({
          ...base,
          pipeline: "document",
          // §12.7zxc: a document starts in ``checking`` — the sequential
          // runner fires the fingerprint-only duplicate check first; the
          // preview (extraction) only runs when the item is not a
          // duplicate or the user answered "keep".
          status: "checking" as const,
          kind: null,
          preview: null,
          editedFields: {},
          accountSelections: {},
          accountDrafts: {},
          rowCategoryOverrides: {},
          rowSourceOverrides: {},
          rowAccountOverrides: {},
          rowLegOverrides: {},
          rowBucketOverrides: {},
          processed: null,
          duplicateInfo: null,
          tinRevealed: false,
          commitResult: null,
          seedBusy: false,
        });
      }
    }
    return items;
  }

  /**
   * Merge a scan into the queue: append the new files only (existing items
   * in ANY state keep their state), remember their File references, and hand
   * the document files to the sequential preview runner.
   */
  function ingestScan(
    scanned: ReadonlyArray<ScanFileLike>,
    fileByPath: ReadonlyMap<string, File>,
  ): void {
    const plan = planScan(scanned);
    const existingKeys = new Set(queueRef.current.map((item) => item.key));
    const fresh = missingFromQueue(existingKeys, plan);
    const queued: QueuedFile[] = [];
    for (const entry of fresh) {
      const file = fileByPath.get(entry.path);
      if (file !== undefined) queued.push({ scan: entry, file, kind: null });
    }
    const newItems = queueItemsFor(
      fresh.filter((entry) => fileByPath.has(entry.path)),
    );
    for (const item of newItems) {
      const entry = fresh.find((scan) => itemKey(scan) === item.key);
      if (entry === undefined) continue;
      const file = fileByPath.get(entry.path);
      if (file !== undefined) fileRefs.current.set(item.key, file);
    }
    setQueue((prev) => [...prev, ...newItems]);
    queueRef.current = [...queueRef.current, ...newItems];
    setProcessedCount(0);
    // An entirely empty plan (nothing classifiable) reads better as a hint
    // than the generic "0 files queued" summary.
    if (fresh.length === 0 && plan.entries.length === 0) {
      setScanNote(emptyScanHint());
    } else {
      setScanNote(scanSummary(plan, newItems.length));
    }
    const documentQueue: QueuedFile[] = [];
    for (const item of queued) {
      if (!isCsvPath(item.scan.path)) documentQueue.push(item);
    }
    pendingRef.current.push(...documentQueue);
    void runPreviewRunner();
  }

  function handleFolderChange(event: ChangeEvent<HTMLInputElement>): void {
    const files = event.target.files;
    if (files === null || files.length === 0) return;
    const scanned: ScanFileLike[] = [];
    const fileByPath = new Map<string, File>();
    for (let index = 0; index < files.length; index += 1) {
      const file = files[index];
      if (file === undefined) continue;
      // Directory picks expose webkitRelativePath; a flat multi-pick has ""
      // there, so fall back to the bare name.
      const path =
        file.webkitRelativePath === "" ? file.name : file.webkitRelativePath;
      scanned.push({
        path,
        size: file.size,
        lastModified: file.lastModified,
      });
      fileByPath.set(path, file);
    }
    ingestScan(scanned, fileByPath);
    // Both inputs share this handler; reset whichever one fired so picking
    // the same file/folder again re-triggers ``change``.
    if (fileInputRef.current) fileInputRef.current.value = "";
    if (filePickerRef.current) filePickerRef.current.value = "";
  }

  async function handleDrop(event: DragEvent<HTMLDivElement>): Promise<void> {
    event.preventDefault();
    const dataTransfer = event.dataTransfer;
    // Synthetic events (and some synthetic drops) carry no dataTransfer.
    if (dataTransfer === null || dataTransfer === undefined) return;
    const scanned: ScanFileLike[] = [];
    const fileByPath = new Map<string, File>();

    // Preferred path: walk the dropped entries (folders resolve recursively).
    const items = dataTransfer.items ?? [];
    const entries: EntryLike[] = [];
    for (let index = 0; index < items.length; index += 1) {
      const item = items[index];
      if (item === null || item === undefined) continue;
      let entry: unknown = null;
      try {
        entry = (
          item as { webkitGetAsEntry: () => unknown }
        ).webkitGetAsEntry();
      } catch {
        // A throwing item is skipped — the files fallback covers it.
        entry = null;
      }
      if (isEntryLike(entry)) entries.push(entry);
    }
    for (const entry of entries) {
      const walked = await walkDroppedEntries(entry, "");
      for (const file of walked) {
        scanned.push({
          path: file.path,
          size: file.file.size,
          lastModified: file.file.lastModified,
        });
        fileByPath.set(file.path, file.file);
      }
    }
    if (scanned.length === 0) {
      // Fallback: no entries resolved (or the walk yielded nothing) — plain
      // files drop, or a browser without entry support.
      for (let index = 0; index < dataTransfer.files.length; index += 1) {
        const file = dataTransfer.files[index];
        if (file === undefined) continue;
        const path =
          file.webkitRelativePath === "" ? file.name : file.webkitRelativePath;
        scanned.push({
          path,
          size: file.size,
          lastModified: file.lastModified,
        });
        fileByPath.set(path, file);
      }
    }
    ingestScan(scanned, fileByPath);
  }

  /* --------------------------- sequential preview runner --------------------- */

  /**
   * §12.7zxc: the sequential runner's first leg — the fingerprint-only
   * duplicate check (NO extraction). A duplicate parks the item in the
   * ``checking`` state with the ask (the extraction stays unspent until
   * "Keep & extract"); a clean document flows straight into the preview.
   */
  async function checkDocumentDuplicate(
    queued: QueuedFile,
  ): Promise<"duplicate" | "clean" | "failed"> {
    const key = itemKey(queued.scan);
    try {
      const payload = await readPayload(queued.file);
      const body: Record<string, unknown> = {
        filename: payload.filename,
        content_type: payload.content_type,
      };
      if (payload.text !== null) body["text"] = payload.text;
      if (payload.raw_base64 !== null) {
        body["raw_base64"] = payload.raw_base64;
      }
      // The check sniffs the kind (a user override rides along so the
      // response's kind matches what the preview will use).
      if (queued.kind !== null) body["kind"] = queued.kind;
      const info = await api.post<DocumentDuplicateInfo>(
        "/api/documents/duplicate-check",
        body,
      );
      patchDocumentItem(key, (item) => ({
        ...item,
        duplicateInfo: info,
        // The sniffed kind seeds the item so the card shows it while the
        // ask renders (a "keep" answer re-previews with it).
        kind: item.kind ?? (info.kind === "" ? null : (info.kind as DocumentKind)),
        error: null,
      }));
      return info.duplicate ? "duplicate" : "clean";
    } catch (err) {
      patchItem(key, (item) => ({
        ...item,
        status: "error",
        error: safeErrorMessage(err),
      }));
      return "failed";
    }
  }

  /** §12.7zxc: the ask's "Keep & extract" — the extraction starts now
   *  (the preview re-runs with the item's kind; the ask clears with it). */
  async function keepDuplicate(key: string): Promise<void> {
    const item = itemByKey(key);
    if (item === undefined || item.pipeline !== "document") return;
    const file = fileFor(item);
    if (file === undefined) return;
    patchDocumentItem(key, (entry) => ({
      ...entry,
      status: "previewing",
      duplicateInfo: null,
      error: null,
    }));
    await previewDocument({
      scan: {
        path: item.path,
        size: item.size,
        lastModified: item.lastModified,
      },
      file,
      kind: item.kind,
    });
  }

  /** §12.7zxc: the ask's "Discard" — the item leaves the queue without
   *  ever paying for the extraction. */
  function discardDuplicate(key: string): void {
    handleRemove(key);
  }

  async function previewDocument(queued: QueuedFile): Promise<void> {
    const key = itemKey(queued.scan);
    try {
      const payload = await readPayload(queued.file);
      const body: Record<string, unknown> = {
        filename: payload.filename,
        content_type: payload.content_type,
      };
      if (payload.text !== null) body["text"] = payload.text;
      if (payload.raw_base64 !== null) {
        body["raw_base64"] = payload.raw_base64;
      }
      // Preview without a kind: the backend sniffs it; with one (a user
      // override) the explicit kind is sent (spec decision 4).
      if (queued.kind !== null) body["kind"] = queued.kind;
      const result = await api.post<DocumentPreview>(
        "/api/documents/preview",
        body,
      );
      patchDocumentItem(key, (item) => ({
        ...item,
        status: "review",
        kind: result.kind,
        preview: result,
        duplicateInfo: null,
        editedFields: editableFieldsFor(result.kind, result.fields),
        // S1: pre-select every label the preview matched to an existing
        // account; unmatched labels start unbound (the commit's silent
        // auto-create binds them, or the user picks one in the review UI).
        accountSelections: defaultBankSelections(
          result.account_labels ?? [],
          result.account_matches ?? [],
        ),
        // The create-new flow starts empty — a draft exists only once the
        // user opens the per-label create form in the review UI.
        accountDrafts: {},
        // §12.7v: a re-preview resets the per-row category choices.
        rowCategoryOverrides: {},
        // §12.7zo: a re-preview resets the per-row source choices.
        rowSourceOverrides: {},
        // §12.7zp: a re-preview resets the processed plan + the Edit
        // Selected dialog's re-links (the plan derives from the fresh
        // preview). §12.7zr: the per-row leg overrides reset too.
        rowAccountOverrides: {},
        rowLegOverrides: {},
        rowBucketOverrides: {},
        processed: null,
        commitResult: null,
        seedBusy: false,
        error: null,
      }));
    } catch (err) {
      patchItem(key, (item) => ({
        ...item,
        status: "error",
        error: safeErrorMessage(err),
      }));
    }
  }

  async function runPreviewRunner(): Promise<void> {
    if (runningRef.current) return;
    runningRef.current = true;
    setRunning(true);
    try {
      while (pendingRef.current.length > 0) {
        const next = pendingRef.current.shift();
        if (next === undefined) break;
        // §12.7zxc: the duplicate check runs FIRST — a duplicate parks in
        // ``checking`` (the ask renders, the extraction stays unspent);
        // a clean document flows straight into the preview.
        const outcome = await checkDocumentDuplicate(next);
        if (outcome === "clean") {
          await previewDocument(next);
        }
        setProcessedCount((value) => value + 1);
      }
    } finally {
      runningRef.current = false;
      setRunning(false);
    }
  }

  /* ------------------------------ per-item actions ---------------------------- */

  function handleRemove(key: string): void {
    setQueue((prev) => prev.filter((item) => item.key !== key));
    queueRef.current = queueRef.current.filter((item) => item.key !== key);
    fileRefs.current.delete(key);
    pendingRef.current = pendingRef.current.filter(
      (pending) => itemKey(pending.scan) !== key,
    );
  }

  function handleClearQueue(): void {
    setQueue([]);
    queueRef.current = [];
    pendingRef.current = [];
    fileRefs.current.clear();
    setProcessedCount(0);
    setScanNote(null);
  }

  /** Re-preview a document with the explicit user-chosen kind. */
  function handleChangeKind(key: string, kind: DocumentKind): void {
    const item = itemByKey(key);
    if (item === undefined || item.pipeline !== "document") return;
    const file = fileFor(item);
    if (file === undefined) return;
    // §12.7zxc: a kind change re-checks duplicates too (the fingerprint
    // is kind-independent, but the re-preview chain starts clean).
    patchDocumentItem(key, (entry) => ({
      ...entry,
      status: "checking",
      kind,
      preview: null,
      editedFields: {},
      tinRevealed: false,
      // §12.7zp: a kind change resets the processed plan + re-links too.
      rowAccountOverrides: {},
      rowLegOverrides: {},
      rowBucketOverrides: {},
      processed: null,
      commitResult: null,
      seedBusy: false,
      duplicateInfo: null,
      error: null,
    }));
    pendingRef.current.push({
      scan: { path: item.path, size: item.size, lastModified: item.lastModified },
      file,
      kind,
    });
    void runPreviewRunner();
  }

  /** Re-run a failed preview (document: sniff again; CSV: re-parse). */
  function handleRetry(key: string): void {
    const item = itemByKey(key);
    if (item === undefined) return;
    const file = fileFor(item);
    if (file === undefined) return;
    if (item.pipeline === "csv") {
      patchCsvItem(key, (entry) => ({ ...entry, status: "previewing", error: null }));
      void previewCsv(item as CsvQueueItem);
      return;
    }
    // §12.7zxc: a retry re-runs the duplicate check first — the check is
    // the gate every document preview passes through.
    patchDocumentItem(key, (entry) => ({
      ...entry,
      status: "checking",
      duplicateInfo: null,
      error: null,
    }));
    pendingRef.current.push({
      scan: { path: item.path, size: item.size, lastModified: item.lastModified },
      file,
      // A retry keeps the user's kind override when there is one.
      kind: item.kind,
    });
    void runPreviewRunner();
  }

  /**
   * Preview (or re-preview) one CSV with the item's current account label —
   * the account feeds `import_hash`, so every re-preview resets the overrides.
   */
  async function previewCsv(item: CsvQueueItem): Promise<void> {
    const file = fileRefs.current.get(item.key);
    if (file === undefined) {
      patchCsvItem(item.key, (entry) => ({
        ...entry,
        status: "error",
        error: "The file reference was lost — remove this item and re-scan it.",
      }));
      return;
    }
    patchCsvItem(item.key, (entry) => ({ ...entry, status: "previewing", error: null }));
    try {
      const payload = await readPayload(file);
      const result = await api.post<ImportPreview>("/api/imports/preview", {
        csv_text: payload.text ?? "",
        account: item.account.trim(),
      });
      patchCsvItem(item.key, (entry) => ({
        ...entry,
        status: "review",
        preview: result,
        csvText: payload.text ?? "",
        overrides: {},
        sourceOverrides: {},
        // §12.7zp: a re-preview resets the processed plan + the Edit
        // Selected dialog's re-links (the plan derives from the fresh
        // preview). §12.7zr: the per-line leg overrides reset too.
        accountOverrides: {},
        legOverrides: {},
        bucketOverrides: {},
        processed: null,
        error: null,
      }));
    } catch (err) {
      patchCsvItem(item.key, (entry) => ({
        ...entry,
        status: "error",
        preview: null,
        overrides: {},
        sourceOverrides: {},
        accountOverrides: {},
        legOverrides: {},
        bucketOverrides: {},
        processed: null,
        error: safeErrorMessage(err),
      }));
    }
  }

  function handleCsvAccountChange(key: string, account: string): void {
    patchCsvItem(key, (item) => ({ ...item, account }));
  }

  /** S2: bind the CSV's committed rows to one Banking account (null = unbound). */
  function handleCsvAccountSelectionChange(
    key: string,
    accountId: number | null,
  ): void {
    patchCsvItem(key, (item) => ({ ...item, accountId }));
  }

  function handleCsvOverride(key: string, line: number, category: string): void {
    patchCsvItem(key, (item) => ({
      ...item,
      overrides: { ...item.overrides, [line]: category },
    }));
  }

  /** §12.7zo: a CSV's per-line income-source override (null = unassigned —
   *  the entry stays so a re-override works, matching the category rules). */
  function handleCsvSourceOverride(
    key: string,
    line: number,
    sourceId: number | null,
  ): void {
    patchCsvItem(key, (item) => ({
      ...item,
      sourceOverrides: { ...item.sourceOverrides, [line]: sourceId },
    }));
  }

  /** §12.7zp: a CSV's per-line account re-link (Edit Selected dialog;
   *  null = the request-level bind applies). */
  function handleCsvAccountOverride(
    key: string,
    line: number,
    accountId: number | null,
  ): void {
    patchCsvItem(key, (item) => ({
      ...item,
      accountOverrides: { ...item.accountOverrides, [line]: accountId },
    }));
  }

  /** §12.7zr: a CSV's per-line transfer-leg override (Edit Selected
   *  dialog; null = the plan's auto-pair derivation applies). */
  function handleCsvLegOverride(
    key: string,
    line: number,
    leg: "outflow" | "inflow" | "transfer" | null,
  ): void {
    patchCsvItem(key, (item) => ({
      ...item,
      legOverrides: { ...(item.legOverrides ?? {}), [line]: leg },
    }));
  }

  /** §12.7zzz16: a CSV row's per-line bucket override (null = the derive
   *  stage's sign/kind derivation applies — the commit stamps the derived
   *  bucket). */
  function handleCsvBucketOverride(
    key: string,
    line: number,
    bucket: "deposit" | "payment" | "loan" | null,
  ): void {
    patchCsvItem(key, (item) => ({
      ...item,
      bucketOverrides: { ...(item.bucketOverrides ?? {}), [line]: bucket },
    }));
  }

  function handleEditedFieldChange(key: string, field: string, value: string): void {
    patchDocumentItem(key, (item) => ({
      ...item,
      editedFields: { ...item.editedFields, [field]: value },
    }));
  }

  /** §12.7zzz22 (slice 22): the account-label edit — the re-resolution
   *  fires from ``handleDocumentLabelEdit`` (below); the plain field edit
   *  covers every other editable field. ``label`` is the preview's OWN
   *  account label the edit replaces (a single-label statement's label is
   *  its first group; the combined statement's per-row section headings
   *  are not the edit's target) — the answer lands on ``matchSuggestions``
   *  under that label so the bind panel's badge + pre-selection read it. */
  function handleDocumentFieldEdit(
    key: string,
    field: string,
    value: string,
    label: string,
  ): void {
    if (field === "account") {
      handleDocumentLabelEdit(key, label, value);
      return;
    }
    handleEditedFieldChange(key, field, value);
  }

  /** §12.7v: a bank statement's per-row category override ("" clears back
   *  to the suggested category — the entry stays so a re-override works). */
  function handleRowCategoryOverride(
    key: string,
    rowKey: string,
    category: string,
  ): void {
    patchDocumentItem(key, (item) => ({
      ...item,
      rowCategoryOverrides: { ...item.rowCategoryOverrides, [rowKey]: category },
    }));
  }

  /** §12.7zo: a bank statement's per-row income-source override (null
   *  clears back to unassigned — the entry stays so a re-override works). */
  function handleRowSourceOverride(
    key: string,
    rowKey: string,
    sourceId: number | null,
  ): void {
    patchDocumentItem(key, (item) => ({
      ...item,
      rowSourceOverrides: { ...item.rowSourceOverrides, [rowKey]: sourceId },
    }));
  }

  /** §12.7zp: a bank statement's per-row account re-link (Edit Selected
   *  dialog; null = the group's binding applies). */
  function handleRowAccountOverride(
    key: string,
    rowKey: string,
    accountId: number | null,
  ): void {
    patchDocumentItem(key, (item) => ({
      ...item,
      rowAccountOverrides: {
        ...item.rowAccountOverrides,
        [rowKey]: accountId,
      },
    }));
  }

  /** §12.7zr: a bank statement's per-row transfer-leg override (Edit
   *  Selected dialog; null = the plan's auto-pair derivation applies). */
  function handleRowLegOverride(
    key: string,
    rowKey: string,
    leg: "outflow" | "inflow" | "transfer" | null,
  ): void {
    patchDocumentItem(key, (item) => ({
      ...item,
      rowLegOverrides: {
        ...(item.rowLegOverrides ?? {}),
        [rowKey]: leg,
      },
    }));
  }

  /** §12.7zzz16: a bank statement's per-row bucket override (null = the
   *  derive stage's sign/kind derivation applies — the commit stamps the
   *  derived bucket). */
  function handleRowBucketOverride(
    key: string,
    rowKey: string,
    bucket: "deposit" | "payment" | "loan" | null,
  ): void {
    patchDocumentItem(key, (item) => ({
      ...item,
      rowBucketOverrides: {
        ...(item.rowBucketOverrides ?? {}),
        [rowKey]: bucket,
      },
    }));
  }

  /**
   * §12.7zv: the bank statement's AI-suggest POSTs retired — the process
   * response carries the proposals (the last group's gate call) and the
   * hub's ``acceptProcessedSuggestion`` seeds one + re-processes.
   */

  function handleToggleTin(key: string): void {
    patchDocumentItem(key, (item) => ({ ...item, tinRevealed: !item.tinRevealed }));
  }

  /** S1: bank-statement account binding update (label → account id or null). */
  function handleDocumentAccountSelection(
    key: string,
    label: string,
    accountId: number | null,
  ): void {
    patchDocumentItem(key, (item) => ({
      ...item,
      accountSelections: { ...item.accountSelections, [label]: accountId },
    }));
  }

  /** §12.7zzz22 (slice 22): the account-label edit — re-resolve the match
   *  through ``POST /api/documents/match-label`` (debounced; the D11 chain
   *  has ONE home, backend-side). The answer lands on the item's
   *  ``matchSuggestions``; the review card's Matched badge surfaces it and
   *  the pre-selection follows it UNLESS the user hand-chose a binding
   *  (``accountSelections``' own entry — the explicit choice survives, the
   *  badge still shows the suggestion). */
  function handleDocumentLabelEdit(
    key: string,
    label: string,
    value: string,
  ): void {
    handleEditedFieldChange(key, "account", value);
    const existing = matchTimersRef.current.get(key);
    if (existing !== undefined) clearTimeout(existing);
    const trimmed = value.trim();
    if (trimmed === "") {
      // Blank: nothing to resolve — the badge falls back to the preview's
      // own match and the pre-selection stays untouched.
      const timer = setTimeout(() => {
        matchTimersRef.current.delete(key);
      }, 0);
      matchTimersRef.current.set(key, timer);
      return;
    }
    const timer = setTimeout(() => {
      matchTimersRef.current.delete(key);
      const seq = (matchSeqRef.current.get(key) ?? 0) + 1;
      matchSeqRef.current.set(key, seq);
      void api
        .post<MatchLabelResponse>("/api/documents/match-label", {
          label: trimmed,
        })
        .then((result) => {
          if (matchSeqRef.current.get(key) !== seq) return;
          patchDocumentItem(key, (item) => ({
            ...item,
            matchSuggestions: {
              ...(item.matchSuggestions ?? {}),
              [label]: result.account,
            },
          }));
        })
        .catch(() => {
          // Fail-safe: the re-resolution is decorative — the badge keeps
          // the preview's match; the commit never depends on it.
          if (matchSeqRef.current.get(key) !== seq) return;
          patchDocumentItem(key, (item) => ({
            ...item,
            matchSuggestions: {
              ...(item.matchSuggestions ?? {}),
              [label]: null,
            },
          }));
        });
    }, 250);
    matchTimersRef.current.set(key, timer);
  }

  /* -------------------------------- commits ---------------------------------- */

  /** S1: the account ids to send on a bank-statement commit — the user's
   *  selections over the preview's label order, with §12.7zzz22's
   *  re-resolution answer layered in: an explicitly hand-chosen binding
   *  wins; otherwise the re-resolved ``matchSuggestions`` answer pre-selects
   *  (the edited label's new match follows — the user just typed it); the
   *  preview's own extraction match is the last resort. Empty for non-bank
   *  kinds (the backend ignores it there). */
  function commitAccountIdsFor(item: DocumentQueueItem): number[] | undefined {
    if (item.kind !== "bank_statement" || item.preview === null) return undefined;
    const preview = item.preview;
    const labels = preview.account_labels ?? [];
    const ids: number[] = [];
    labels.forEach((label, index) => {
      if (label in item.accountSelections) {
        const chosen = item.accountSelections[label];
        if (chosen !== null) ids.push(chosen);
        return;
      }
      const suggestion = item.matchSuggestions?.[label];
      if (suggestion !== undefined && suggestion !== null) {
        ids.push(suggestion.id);
        return;
      }
      const match = preview.account_matches?.[index];
      if (match !== undefined && match !== null) {
        ids.push(match.id);
      }
    });
    return ids.length > 0 ? ids : undefined;
  }

  /** The create-new flow: the per-label account specs to send on a
   *  bank-statement commit — one entry per label in the preview's order
   *  (null = that label binds to its account_ids entry / auto-creates).
   *  Only labels with an open draft carry a spec. */
  function commitAccountSpecsFor(
    item: DocumentQueueItem,
  ): (AccountSpec | null)[] | undefined {
    if (item.kind !== "bank_statement" || item.preview === null) return undefined;
    const labels = item.preview.account_labels ?? [];
    const drafts = item.accountDrafts ?? {};
    const specs = labels.map((label) => {
      const entry = drafts[label];
      // Only SAVED drafts (``open: false``) create an account at commit.
      if (entry === undefined || entry.open) return null;
      const draft = entry.draft;
      return {
        institution: draft.institution.trim(),
        kind: draft.kind,
        account_number: draft.account_number.trim(),
        label: draft.label.trim(),
        display_name: draft.display_name.trim(),
      };
    });
    return specs.some((spec) => spec !== null) ? specs : undefined;
  }

  /** The draft update for one statement label: ``entry`` replaces the
   *  label's draft entry wholesale (``undefined`` removes it — the label
   *  returns to the binding buttons). The entry carries the form's live
   *  state while open and the saved draft after "Save draft". */
  function handleAccountDraftChange(
    key: string,
    label: string,
    entry: { draft: AccountDraft; open: boolean } | undefined,
  ): void {
    patchDocumentItem(key, (item) => {
      const drafts = { ...(item.accountDrafts ?? {}) };
      if (entry === undefined) {
        delete drafts[label];
      } else {
        drafts[label] = entry;
      }
      return { ...item, accountDrafts: drafts };
    });
  }

  /**
   * §12.7f follow-up: seed the mortgage schedule from a committed
   * statement's suggestion (the confirmation panel's one-step action).
   * Posts the suggestion straight to POST /api/tracker/recurring — the
   * same shape the MortgageSummaryCard's seed button uses.
   */
  async function seedMortgageSchedule(
    item: DocumentQueueItem,
    suggestion: MortgageSuggestion,
  ): Promise<void> {
    patchDocumentItem(item.key, (entry) => ({ ...entry, seedBusy: true }));
    try {
      await api.post<RecurringEntry>("/api/tracker/recurring", {
        kind: suggestion.kind,
        ...mortgageScheduleSeed(suggestion),
      });
      toast.success("Mortgage schedule seeded — edit it in Recurring schedules.");
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      patchDocumentItem(item.key, (entry) => ({ ...entry, seedBusy: false }));
    }
  }

  /** Commit a document item with its EDITED fields (its own Commit button). */
  async function commitDocument(item: DocumentQueueItem): Promise<void> {
    const kind = item.kind;
    if (kind === null || item.preview === null) return;
    const file = fileRefs.current.get(item.key);
    if (file === undefined) return;
    const fields = commitFieldsFor(
      kind,
      item.editedFields,
      item.preview.fields,
      item.rowCategoryOverrides,
      item.rowSourceOverrides,
      item.rowAccountOverrides ?? {},
      item.rowLegOverrides ?? {},
      item.rowBucketOverrides ?? {},
    );
    if (fields === null) {
      patchDocumentItem(item.key, (entry) => ({
        ...entry,
        error:
          "Fix the highlighted fields before committing — every value " +
          "must be a number, a decimal, or empty.",
      }));
      return;
    }
    patchDocumentItem(item.key, (entry) => ({ ...entry, status: "committing", error: null }));
    try {
      const payload = await readPayload(file);
      const accountIds = commitAccountIdsFor(item);
      const accountSpecs = commitAccountSpecsFor(item);
      const result = await api.post<DocumentCommitResult>(
        "/api/documents/commit",
        {
          filename: payload.filename,
          content_type: payload.content_type,
          text: payload.text,
          raw_base64: payload.raw_base64,
          kind,
          fields,
          ...(accountIds !== undefined ? { account_ids: accountIds } : {}),
          ...(accountSpecs !== undefined ? { account_specs: accountSpecs } : {}),
        },
      );
      toast.success(describeCommit(kind, result));
      patchDocumentItem(item.key, (entry) => ({
        ...entry,
        status: "committed",
        commitResult: result,
        error: null,
      }));
      // The commit may have auto-created accounts — refresh the account
      // lists so every select and the confirmation panel see them.
      accounts.reload();
      // §12.7zk: the item leaves the queue once committed.
      markCommitted(item.key);
    } catch (err) {
      patchDocumentItem(item.key, (entry) => ({
        ...entry,
        status: "error",
        error: safeErrorMessage(err),
      }));
    }
  }

  /**
   * §12.7zp: send one CSV item to processing — the reviewed rows (with
   * the per-line overrides) go through the dry-run plan POST; the plan
   * lands on the item and the processed grid renders from it. The commit
   * that follows consumes the same derivations.
   */
  async function processCsv(item: CsvQueueItem): Promise<void> {
    if (item.preview === null) return;
    const file = fileRefs.current.get(item.key);
    if (file === undefined) return;
    // The Edit-Selected flow patches the overrides and re-runs this handler
    // in the SAME tick; the captured `item` may predate the patch, so read
    // the current item from the synchronously-mirrored queue snapshot.
    const current = itemByKey(item.key) as CsvQueueItem | undefined;
    const entry = current ?? item;
    if (entry.preview === null) return;
    patchCsvItem(item.key, (existing) => ({ ...existing, status: "processing", error: null }));
    try {
      const rows = buildProcessRows(
        entry.preview,
        entry.overrides,
        entry.sourceOverrides ?? {},
        entry.accountOverrides ?? {},
        entry.legOverrides ?? {},
        entry.bucketOverrides ?? {},
      );
      const result = await api.post<ImportProcessResult>(
        "/api/imports/process",
        {
          account: entry.account.trim(),
          account_id: entry.accountId,
          rows,
        },
      );
      patchCsvItem(item.key, (existing) => ({
        ...existing,
        status: "processed",
        processed: result,
        error: null,
      }));
    } catch (err) {
      patchCsvItem(item.key, (entry) => ({
        ...entry,
        status: "error",
        error: safeErrorMessage(err),
      }));
    }
  }

  /**
   * §12.7zv: seed one accepted AI proposal from the processed stage — the
   * accept endpoint creates the category (when new), seeds the rule and
   * re-runs the engine; then the item re-processes so the plan reflects the
   * new rule (the seeded rows resolve at it). The hub refetches the category
   * list when the accept created one so it shows up in every Select.
   */
  async function acceptProcessedSuggestion(
    key: string,
    suggestion: AiCategorySuggestion,
  ): Promise<void> {
    const result = await api.post<CategorySuggestionAcceptResult>(
      "/api/imports/rules/suggestions/accept",
      {
        patterns: [suggestion.pattern],
        category: suggestion.category,
        create_category: suggestion.create_category,
        is_income: suggestion.is_income,
      },
    );
    const seeded =
      result.rule !== null ? `"${result.rule.pattern}"` : "(already seeded)";
    toast.success(
      `Rule seeded: ${seeded} → ${result.category} · ${result.rerun_updated} row(s) re-categorized`,
    );
    if (result.category_created) {
      categories.reload();
    }
    // Re-process so the plan reflects the newly seeded rule.
    const current = itemByKey(key);
    if (current === undefined) return;
    if (current.pipeline === "csv") {
      await processCsv(current as CsvQueueItem);
    } else {
      await processDocument(current as DocumentQueueItem);
    }
  }

  /**
   * §12.7zp: send one bank statement to processing — the same dry-run plan
   * as ``/api/imports/process`` via the statement endpoint (the edited
   * fields + the per-row choices + the S1 binds + the saved account
   * drafts). The plan lands on the item and the processed grid renders
   * from it.
   */
  async function processDocument(item: DocumentQueueItem): Promise<void> {
    const kind = item.kind;
    if (kind === null || item.preview === null) return;
    const file = fileRefs.current.get(item.key);
    if (file === undefined) return;
    const fields = commitFieldsFor(
      kind,
      item.editedFields,
      item.preview.fields,
      item.rowCategoryOverrides,
      item.rowSourceOverrides,
      item.rowAccountOverrides ?? {},
      item.rowLegOverrides ?? {},
      item.rowBucketOverrides ?? {},
    );
    if (fields === null) {
      patchDocumentItem(item.key, (entry) => ({
        ...entry,
        error:
          "Fix the highlighted fields before processing — every value " +
          "must be a number, a decimal, or empty.",
      }));
      return;
    }
    patchDocumentItem(item.key, (entry) => ({ ...entry, status: "processing", error: null }));
    try {
      const payload = await readPayload(file);
      const accountIds = commitAccountIdsFor(item);
      const accountSpecs = commitAccountSpecsFor(item);
      const result = await api.post<ImportProcessResult>(
        "/api/documents/process",
        {
          filename: payload.filename,
          content_type: payload.content_type,
          text: payload.text,
          raw_base64: payload.raw_base64,
          kind,
          fields,
          ...(accountIds !== undefined ? { account_ids: accountIds } : {}),
          ...(accountSpecs !== undefined ? { account_specs: accountSpecs } : {}),
        },
      );
      patchDocumentItem(item.key, (entry) => ({
        ...entry,
        status: "processed",
        processed: result,
        error: null,
      }));
    } catch (err) {
      patchDocumentItem(item.key, (entry) => ({
        ...entry,
        status: "error",
        error: safeErrorMessage(err),
      }));
    }
  }

  /** Commit a CSV item with the current overrides (its own Import button). */
  async function commitCsv(item: CsvQueueItem): Promise<void> {
    if (item.preview === null) return;
    const file = fileRefs.current.get(item.key);
    if (file === undefined) return;
    patchCsvItem(item.key, (entry) => ({ ...entry, status: "committing", error: null }));
    try {
      const payload = await readPayload(file);
      const rows = buildCommitRows(
        item.preview,
        item.overrides,
        item.sourceOverrides ?? {},
        item.legOverrides ?? {},
        item.bucketOverrides ?? {},
      );
      const result = await api.post<ImportCommitResult>("/api/imports/commit", {
        account: item.account.trim(),
        account_id: item.accountId,
        filename: payload.filename,
        rows,
      });
      toast.success(csvCommitToast(result));
      patchCsvItem(item.key, (entry) => ({
        ...entry,
        status: "committed",
        commitResult: result,
        error: null,
      }));
      // §12.7zk: the item leaves the queue once committed.
      markCommitted(item.key);
    } catch (err) {
      patchCsvItem(item.key, (entry) => ({
        ...entry,
        status: "error",
        error: safeErrorMessage(err),
      }));
    }
  }

  /* ------------------------------ commit all clean --------------------------- */

  const cleanItems = queue.filter((item) => {
    if (item.status !== "review") return false;
    if (item.pipeline === "document") {
      return item.preview !== null && documentIsClean(item.preview);
    }
    return item.preview !== null && csvIsClean(item.preview);
  });

  async function commitAllClean(): Promise<void> {
    if (commitAllBusy) return;
    const targets = cleanItems;
    if (targets.length === 0) return;
    setCommitAllBusy(true);
    setCommitAllProgress({ done: 0, total: targets.length });
    try {
      for (const [index, item] of targets.entries()) {
        setCommitAllProgress({ done: index, total: targets.length });
        // Sequential: one commit in flight at a time.
        if (item.pipeline === "document") {
          await commitDocumentClean(item as DocumentQueueItem);
        } else {
          await commitCsvClean(item as CsvQueueItem);
        }
      }
      setCommitAllProgress({ done: targets.length, total: targets.length });
    } finally {
      setCommitAllBusy(false);
    }
  }

  /**
   * Commit one clean document with its UNEDITED preview fields — the item's
   * own Commit button posts the edited ones (spec decision 4).
   */
  async function commitDocumentClean(item: DocumentQueueItem): Promise<void> {
    if (item.preview === null || item.kind === null) return;
    const file = fileRefs.current.get(item.key);
    if (file === undefined) return;
    const kind = item.kind;
    patchDocumentItem(item.key, (entry) => ({ ...entry, status: "committing", error: null }));
    try {
      const payload = await readPayload(file);
      const fields = commitFieldsFor(
        kind,
        editableFieldsFor(kind, item.preview.fields),
        item.preview.fields,
        item.rowCategoryOverrides,
        item.rowSourceOverrides,
        item.rowAccountOverrides ?? {},
        item.rowLegOverrides ?? {},
      );
      if (fields === null) {
        patchDocumentItem(item.key, (entry) => ({
          ...entry,
          status: "error",
          error: "Preview fields could not be rebuilt for the bulk commit.",
        }));
        return;
      }
      const result = await api.post<DocumentCommitResult>(
        "/api/documents/commit",
        {
          filename: payload.filename,
          content_type: payload.content_type,
          text: payload.text,
          raw_base64: payload.raw_base64,
          kind,
          fields,
          ...(commitAccountIdsFor(item) !== undefined
            ? { account_ids: commitAccountIdsFor(item) }
            : {}),
          ...(commitAccountSpecsFor(item) !== undefined
            ? { account_specs: commitAccountSpecsFor(item) }
            : {}),
        },
      );
      toast.success(describeCommit(kind, result));
      patchDocumentItem(item.key, (entry) => ({
        ...entry,
        status: "committed",
        commitResult: result,
        error: null,
      }));
      // The commit may have auto-created accounts — refresh the account
      // lists so every select and the confirmation panel see them.
      accounts.reload();
      // §12.7zk: the item leaves the queue once committed.
      markCommitted(item.key);
    } catch (err) {
      patchDocumentItem(item.key, (entry) => ({
        ...entry,
        status: "error",
        error: safeErrorMessage(err),
      }));
    }
  }

  /** Commit one clean CSV with the UNEDITED preview rows (no overrides). */
  async function commitCsvClean(item: CsvQueueItem): Promise<void> {
    if (item.preview === null) return;
    const file = fileRefs.current.get(item.key);
    if (file === undefined) return;
    patchCsvItem(item.key, (entry) => ({ ...entry, status: "committing", error: null }));
    try {
      const payload = await readPayload(file);
      // The bulk path commits the UNEDITED rows — the source overrides
      // stay out (a clean item has no review choices to carry).
      const rows = buildCommitRows(item.preview, {});
      const result = await api.post<ImportCommitResult>("/api/imports/commit", {
        account: item.account.trim(),
        account_id: item.accountId,
        filename: payload.filename,
        rows,
      });
      toast.success(csvCommitToast(result));
      patchCsvItem(item.key, (entry) => ({
        ...entry,
        status: "committed",
        commitResult: result,
        error: null,
      }));
      // §12.7zk: the item leaves the queue once committed.
      markCommitted(item.key);
    } catch (err) {
      patchCsvItem(item.key, (entry) => ({
        ...entry,
        status: "error",
        error: safeErrorMessage(err),
      }));
    }
  }

  /* -------------------------------- rendering -------------------------------- */

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Upload className="size-4" />
            Import inbox
          </CardTitle>
          <CardDescription>
            Select a folder (or drop files/folders) to queue every importable
            statement — statement PDFs, text files and CSVs. Documents are
            extracted and auto-previewed; CSVs wait for an account label and an
            explicit preview. Review each item, then commit it — or run "Commit
            all clean" for the items with no flags. Nothing lands in the ledger
            until you commit.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div
            className="flex flex-col items-center justify-center gap-3 rounded-lg border-2 border-dashed p-6 text-center"
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => void handleDrop(event)}
          >
            <p className="text-sm text-muted-foreground">
              Drop statement PDFs, text files or CSVs here, or pick a folder.
            </p>
            <div className="flex flex-wrap items-center justify-center gap-2">
              <Button
                type="button"
                variant="outline"
                onClick={() => fileInputRef.current?.click()}
              >
                <FolderOpen className="size-3.5" />
                Select folder
              </Button>
              <Button
                type="button"
                variant="outline"
                onClick={() => filePickerRef.current?.click()}
              >
                <FileText className="size-3.5" />
                Select files
              </Button>
              {queue.length > 0 && (
                <Button
                  type="button"
                  variant="ghost"
                  onClick={handleClearQueue}
                >
                  <Trash2 className="size-3.5" />
                  Clear queue
                </Button>
              )}
              <Button
                type="button"
                onClick={() => void commitAllClean()}
                disabled={commitAllBusy || cleanItems.length === 0}
              >
                {commitAllBusy ? (
                  <RefreshCw className="size-3.5 animate-spin" />
                ) : (
                  <Upload className="size-3.5" />
                )}
                {commitAllBusy && commitAllProgress !== null
                  ? `${commitAllProgress.done} of ${commitAllProgress.total} processed`
                  : `Commit all clean${cleanItems.length > 0 ? ` (${cleanItems.length})` : ""}`}
              </Button>
            </div>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              className="sr-only"
              aria-label="Folder or files to import"
              onChange={handleFolderChange}
            />
            {/* Flat multi-file picker: no webkitdirectory, so picks carry
                their bare names (handleFolderChange falls back to file.name). */}
            <input
              ref={filePickerRef}
              type="file"
              multiple
              className="sr-only"
              aria-label="Files to import"
              onChange={handleFolderChange}
            />
          </div>

          {categories.error !== null && categories.data === null && (
            <Alert variant="destructive">
              <TriangleAlert className="size-4" />
              <AlertTitle>Could not load categories</AlertTitle>
              <AlertDescription>
                <p>
                  CSV rows need the category list for their mapping selects —
                  document items are unaffected.
                </p>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="mt-3"
                  onClick={categories.reload}
                >
                  <RefreshCw className="size-3.5" />
                  Retry
                </Button>
              </AlertDescription>
            </Alert>
          )}

          {scanNote !== null && (
            <p className="text-sm text-muted-foreground" role="status">
              {scanNote}
            </p>
          )}

          {running && queue.length > 0 && (
            <p className="text-sm text-muted-foreground" role="status">
              {processedCount} of {queue.length} processed
            </p>
          )}
        </CardContent>
      </Card>

      {queue.length === 0 ? (
        <EmptyState
          title="No files queued"
          description="Select a folder or drop statement PDFs, text files or CSVs here."
        />
      ) : (
        <div className="space-y-6">
          {queue.map((item) => {
            const inBulkCommit =
              commitAllBusy &&
              cleanItems.some((clean) => clean.key === item.key);
            if (item.pipeline === "csv") {
              const csvItem = item as CsvQueueItem;
              return (
                <CsvImportItem
                  key={item.key}
                  item={csvItem}
                  categories={categories.data ?? []}
                  accounts={accounts.data?.accounts ?? []}
                  sources={sources.data?.sources ?? []}
                  busy={inBulkCommit}
                  onAccountChange={(account) =>
                    handleCsvAccountChange(item.key, account)
                  }
                  onAccountSelectionChange={(accountId) =>
                    handleCsvAccountSelectionChange(item.key, accountId)
                  }
                  onPreview={() => void previewCsv(csvItem)}
                  onOverride={(line, category) =>
                    handleCsvOverride(item.key, line, category)
                  }
                  onSourceOverride={(line, sourceId) =>
                    handleCsvSourceOverride(item.key, line, sourceId)
                  }
                  onCategoryCreated={() => categories.reload()}
                  onAccountCreated={() => accounts.reload()}
                  onAccountOverride={(line, accountId) =>
                    handleCsvAccountOverride(item.key, line, accountId)
                  }
                  onLegOverride={(line, leg) =>
                    handleCsvLegOverride(item.key, line, leg)
                  }
                  onBucketOverride={(line, bucket) =>
                    handleCsvBucketOverride(item.key, line, bucket)
                  }
                  onCommit={() => void commitCsv(csvItem)}
                  onProcess={() => void processCsv(csvItem)}
                  onAcceptSuggestion={(suggestion) =>
                    void acceptProcessedSuggestion(item.key, suggestion)
                  }
                  onRemove={() => handleRemove(item.key)}
                  onRetry={() => handleRetry(item.key)}
                />
              );
            }
            const documentItem = item as DocumentQueueItem;
            return (
              <DocumentImportItem
                key={item.key}
                item={documentItem}
                busy={inBulkCommit}
                accounts={accounts.data?.accounts ?? []}
                categories={categories.data ?? []}
                sources={sources.data?.sources ?? []}
                onAccountSelectionChange={(label, accountId) =>
                  handleDocumentAccountSelection(item.key, label, accountId)
                }
                onAccountDraftChange={(label, entry) =>
                  handleAccountDraftChange(item.key, label, entry)
                }
                onRowCategoryOverride={(rowKey, category) =>
                  handleRowCategoryOverride(item.key, rowKey, category)
                }
                onRowSourceOverride={(rowKey, sourceId) =>
                  handleRowSourceOverride(item.key, rowKey, sourceId)
                }
                onRowAccountOverride={(rowKey, accountId) =>
                  handleRowAccountOverride(item.key, rowKey, accountId)
                }
                onRowLegOverride={(rowKey, leg) =>
                  handleRowLegOverride(item.key, rowKey, leg)
                }
                onRowBucketOverride={(rowKey, bucket) =>
                  handleRowBucketOverride(item.key, rowKey, bucket)
                }
                onAcceptSuggestion={
                  documentItem.kind === "bank_statement"
                    ? (suggestion) =>
                        void acceptProcessedSuggestion(item.key, suggestion)
                    : undefined
                }
                createBusy={documentItem.status === "committing"}
                onChangeKind={(kind) => handleChangeKind(item.key, kind)}
                onRetry={() => handleRetry(item.key)}
                onRemove={() => handleRemove(item.key)}
                onEditedFieldChange={(field, value) =>
                  handleDocumentFieldEdit(
                    item.key,
                    field,
                    value,
                    documentItem.preview?.account_labels?.[0] ?? "account",
                  )
                }
                onToggleTin={() => handleToggleTin(item.key)}
                onCommit={() => void commitDocument(documentItem)}
                onProcess={() => void processDocument(documentItem)}
                onKeepDuplicate={() => void keepDuplicate(item.key)}
                onDiscardDuplicate={() => discardDuplicate(item.key)}
                onSeedSchedule={(suggestion) =>
                  void seedMortgageSchedule(documentItem, suggestion)
                }
              />
            );
          })}
        </div>
      )}
    </div>
  );
}

/** Toast copy for a committed CSV (the old BankImportCard's wording). */
function csvCommitToast(result: ImportCommitResult): string {
  const parts = [`Imported ${result.imported} transaction(s).`];
  if (result.skipped_duplicates > 0) {
    parts.push(`Skipped ${result.skipped_duplicates} duplicate(s).`);
  }
  return parts.join(" ");
}