# §12.2 — Imports hub: folder-scan inbox (spec)

Design-first draft for approval. A dedicated top-level **Imports** section
where the user selects a folder (or drops files/folders) and every importable
statement inside it is detected, previewed and queued for review — then
committed explicitly. Replaces the per-section upload cards (CSV importer,
bank statement / mortgage / W-2 / 1099 document upload cards, import history,
merchant rules) as the single upload entry point.

## Decisions taken with the user (2026-12-20)

1. **Input is a browser folder selection.** The user clicks **Select folder**
   (`webkitdirectory`) or drops files/a folder onto the page; the app walks
   the whole folder recursively and queues every supported file. The queue
   lives in the browser — it is not a background folder watcher: browsers
   cannot watch a local folder without an open tab + a user permission
   prompt, so a scan is an explicit action (pick the folder again later to
   pick up new files; already-imported files are flagged as duplicates by
   their fingerprints). A server-side watched folder (`./imports` volume +
   watcher process) stays a **deferred follow-up** (§12.3, not in this
   slice).
2. **Review queue only — never auto-commit.** Every file is previewed and
   waits for an explicit commit; **Commit all clean** commits only the
   items with no flags. Matches the AI fail-safe contract (extraction
   failure = no commit).
3. **Section-only IA.** New top-level **Imports** section is the only place
   to upload / review / see import history / edit merchant rules. The upload
   cards + import history are removed from Incomes/Payments Settings; the
   domain cards stay where they are (`RecurringSchedulesCard`,
   `MortgageSummaryCard`, `MortgagePlannerCard`, settings forms, the Tax
   tab's document grid).
4. **Auto-assignment = kind + account suggestion.**
   - Kind: the hub calls `POST /api/documents/preview` **without `kind`** —
     the backend already resolves `sniff_pdf` (w2 / tax_1099 / mortgage /
     bank_statement fallback) and returns the resolved kind. The item shows
     the detected kind; a type selector lets the user override it (re-runs
     the preview with the explicit kind).
   - Account label: bank statements keep the LLM-extracted
     `fields.account`; when it is blank the backend fills a **deterministic
     fallback** from the statement text — an account-number line
     (`Account number:` / `Account#` / `Account #` / `Account Number:`),
     else the first line mentioning checking / savings / credit card, else
     the filename stem. Always editable in the review form before commit.
     (Real BOA eStmt evidence: the keyword-only scan would grab legal
     boilerplate such as "credit cards stored within a digital wallet" or
     "an eligible U.S. checking or savings", so the account-number pattern
     must be tried first.)
   - Row categories: unchanged — bank category → merchant rules → sign
     fallback (CSV path), with the existing "Needs review" override picker.

## Contract decisions

1. **No new tables, no migration, no new API routes, no scheduler writes.**
   The queue is client-side state; previews use the existing stateless
   `POST /api/documents/preview` and `POST /api/imports/preview`; commits use
   the existing `POST /api/documents/commit` (always with `fields`, so the
   LLM is skipped) and `POST /api/imports/commit`. Reloading the page loses
   the queue; re-scanning the folder is safe (document duplicates are caught
   by `source_sha256` fingerprint at preview, CSV rows by `import_hash`
   dedupe at preview/commit).
2. **File classification (client, deterministic).**
   - `.pdf`, `.txt` → **document** pipeline (kind sniffed server-side).
   - `.csv` → **CSV** pipeline (`/api/imports/*`).
   - Everything else → skipped, reported in the scan summary.
   - Ignored silently: any path segment starting with `.` (`.DS_Store`,
     hidden dirs), `__MACOSX/` segments, AppleDouble `._*` names,
     `Thumbs.db`, `desktop.ini`.
   - Order: recursive relative path, plain string ascending.
   - Caps: `MAX_SCAN_FILES = 40` queued per scan (the rest are counted as
     truncated in the summary); per-file caps stay as today (documents
     10 MB raw / 400,000 chars; CSV 2,000,000 chars) and surface as an
     item `error` with the existing message when exceeded.
3. **Queue semantics.**
   - Item state: `queued` → `previewing` → `review` | `error`;
     `committing` → `committed`.
   - **Append, don't replace**: re-scanning merges into the existing queue
     keyed by `path|size|lastModified` — existing items (any state) are
     untouched, only new files are queued. "Clear queue" empties it.
   - **Sequential processing**: one preview in flight at a time (local LLM
     extraction is slow/serial); the item shows "Extracting…" and the inbox
     shows "N of M processed".
   - Documents auto-preview on scan (kind omitted). **CSV items wait** with
     an editable **Account** field (pre-filled with the filename stem, e.g.
     `navy-checking-2026-11`) and a **Preview** button — the account feeds
     `import_hash`, so it must be chosen before previewing; changing it
     re-runs the preview.
   - `error` items show the server message + **Retry** (e.g. LLM down →
     "Extraction failed: …"; scanned PDF without OCR text; >25 pages).
4. **Clean vs needs-review** (governs "Commit all clean"; manual Commit
   stays available on flagged items after review):
   - Document clean: `preview.duplicate === false`, `warnings.length === 0`,
     `ocr_confidence === null || ocr_confidence >= 60`, and for
     `bank_statement`: at least one row with no `rows_status` errors
     (row-level duplicates are fine — commit dedupes them).
   - CSV clean: `invalid_rows === 0`, zero fallback ("Needs review") rows,
     and at least one non-duplicate row.
   - "Commit all clean" runs sequentially, using the unedited preview
     fields (`commitFieldsFor(kind, editableFieldsFor(kind, preview.fields))`)
     for documents and `buildCommitRows(preview, overrides)` for CSVs.
     Items the user edited are committed via their own **Commit** button
     (which posts the edited fields).

## Backend

### `api/services/documents.py`

- New pure deterministic helper:

  ```python
  _ACCOUNT_KEYWORDS = ("checking", "savings", "credit card", "money market")
  _ACCOUNT_LINE_PATTERNS = (re.compile(r"account\s*(?:number|#)\s*:?\s*", re.I),)

  def suggest_account_label(filename: str, text: str) -> str:
      """Fallback account label when the extraction left ``account`` blank.

      1. First non-empty line matching an account-number label
         (``Account number:`` / ``Account#`` / ``Account #`` /
         ``Account Number:``), whitespace-collapsed, truncated to 80 chars.
      2. Else the first non-empty line containing an account keyword from
         ``_ACCOUNT_KEYWORDS`` (case-insensitive), whitespace-collapsed,
         truncated to 80 chars.
      3. Else the filename stem (last path segment, extension stripped)
         truncated to 80 chars; "" when both are empty.
      """
  ```

- In `_build_preview`, after `_extract_fields` (LLM path) returns:
  when `resolved_kind == "bank_statement"` and the coerced
  `BankStatementFields.account` is blank, fill it with
  `suggest_account_label(filename, joined)` via `model_copy(update=...)`
  **before** `_fields_payload`, so the bridge/duplicate status uses the
  same account the commit will. (The §11.5 `fields` commit path keeps the
  client's account verbatim — never override an explicit user edit.)
- `bank_prompt()` guidance for credit-card statements (real-folder
  evidence — see "Dry run on the real folder" below): purchases/charges are
  **negative** amounts (money spent) and payments/credits are **positive**,
  exactly like the imports CSV convention (`negative = debit`); the
  statement's own "Purchases and Adjustments" / "Payments and Other
  Credits" totals show its raw sign convention. No test asserts the prompt
  text; LLM behavior is not unit-tested (existing policy).
- No schema, router, or migration changes. `DocumentPreviewRequest.kind`
  is already optional; `sniff_pdf` already runs on the joined text for both
  PDF and text uploads.

## Dry run on the real folder (`~/Downloads/Financial Statements`, 2026-12-20)

Thirty files, all readable text-layer PDFs (no OCR needed; largest 336 KB,
max 10 pages — inside the 25-page / 10 MB / 400,000-char caps) plus two
CSVs, so one folder selection queues all 30 (cap 40):

| series | files | pipeline | notes |
|---|---|---|---|
| Bank of America eStmt — Adv Plus Banking checking `3340 2895 5110` | 12 PDFs (`eStmt_2026-01-06` … `2026-12-07`) | document → `bank_statement` | monthly cycles Dec 6 2025 → Dec 7 2026 |
| Bank of America eStmt — Visa Signature credit card `4400 6600 2720 2802` | 11 PDFs (`eStmt_2026-01-23` … `2026-11-23`) | document → `bank_statement` | closing cycles Jan 23 → Nov 23 2026; raw statement signs: purchases positive, payments negative |
| Navy Federal `*_STMSSCM.pdf` — **two accounts per PDF**: EveryDay Checking `7077096985` + Membership Savings `3097190072` | 4 PDFs (`2026-01-11` … `2026-04-11`) | document → `bank_statement` | periods 12/12/25–04/11/26 only; internal transfers listed on both sides (`Transfer From Shares` / `Transfer To Checking`: 6,087.02, 112.64, 2,629.90) |
| Newrez mortgage statement (`Monthly Statement.pdf`) | 1 PDF | document → `mortgage` | stmt date 12/05/2026, loan 0580112914, P&I 607.09 / 384.91, escrow 729.52, total 1,721.52, balance 123,169.96, rate 3.75% |
| Capital One CSV exports `2026-12-20_transaction_download.csv` / ` (1).csv` | 2 CSV | csv | header `Transaction Date,Posted Date,Card No.,Description,Category,Debit,Credit`; 415 rows 2025-01-01→2025-12-30 (cards 2981, 6132) and 308 rows 2026-01-02→2026-12-18 (cards 0693, 3683, 6132); no W-2/1099 in the folder |

What already resolves cleanly (verified from the extracted text, not by
calling the LLM): `sniff_pdf` → 27 `bank_statement` + 1 `mortgage` (BOA /
Navy text has no `escrow` / `loan number` / `lender`; the Newrez statement
has `escrow`); CSV auto-mapping → date `Transaction Date`, description
`Description`, debit `Debit`, credit `Credit`, category `Category`, no
amount column → split path (debit negative, credit positive); CSV category
resolution is the §12.1 bank-category spec (15–16 bank labels →
`Entertainment`/`Insurance` exact, `Dining`→`Food & Dining`,
`Health Care`→`Healthcare`, `Other` sign-mapped, the rest proposed as new
categories).

Known gaps / decisions recorded for this slice:

1. **Credit-card statement signs** — the Visa eStmt lists purchases
   unsigned/positive and payments negative; the CSV bridge and
   `commit_import` expect money-out negative. `bank_prompt()` gains the
   explicit convention (see Backend); the preview `bankRows` status column
   and a manual check against the statement's "Purchases and Adjustments"
   total remain the safety net. If a real preview still returns positive
   purchases, they land in `Other Income` (sign fallback) — the reviewer
   must fix the extraction before committing; no auto-flip heuristic in this
   slice.
2. **Combined multi-account statements** (Navy Federal) — **SHIPPED (`279b53b`, see note.md §12.2b)**: `BankRow.account` carries a per-row account label (the LLM labels each row with its section heading via the rewritten `bank_prompt()`); `_bank_account_groups` / `_effective_row_account` group rows by effective account and `_commit_bank` creates **one import batch per account** (`DocumentCommitResult.batch_ids`, `batch_id` = first); `_fields_payload` computes a per-account-group `rows_status`; the preview grid gains an **Account** column; `commitFieldsFor` carries the preview's `rows` verbatim so the commit no longer imports nothing. This slice's limitation (one label, double-counted transfer pairs) is superseded by that fix.
3. **Account-label stability** — `import_hash` = account|date|amount|description,
   so every statement of one account must use the same `account` string for
   cross-statement dedupe. The LLM-extracted `fields.account` is primary;
   the deterministic fallback must prefer the account-number line (above)
   so blank extractions still get a stable label; keep the label across the
   12 checking / 11 Visa / 4 Navy / 2 Capital One files (for the two CSV
   exports use one label such as `Capital One` — the per-file stem default
   would break cross-file dedupe; CsvImportItem hint copy says so).
4. **Volume**: 28 LLM extractions at preview (sequentially, one at a time);
   commits post `fields` so they skip the LLM. `MAX_SCAN_FILES = 40` fits
   the 30 files; re-scanning the folder merges by `path|size|lastModified`.

## Frontend

### Navigation + page

- `components/layout/AppShell.tsx`: add
  `{ section: "imports", label: "Imports", description: "Upload, review & history", icon: Inbox, defaultTab: "inbox" }`
  to `NAV_ITEMS`; give every item a `defaultTab` (default `"report"`) and use
  `to={\`/${section}/${defaultTab}\`}` in **both** nav renderings (desktop
  sidebar + mobile row, lines ~107 and ~200).
- `App.tsx`: `const ImportsPage = lazy(...)`; add
  `<Route path="imports/:tab" element={<ImportsPage />} />`.
- `components/section/SectionTabs.tsx`: active fallback becomes
  `tabs[0].value` instead of hard-coded `"report"` (existing sections keep
  Report as their first tab, so no behaviour change).
- `pages/ImportsPage.tsx` (new): mirrors `IncomesPage` (header, "Section"
  eyebrow, `<h1>Imports</h1>`, per-tab description). `TABS = ["inbox",
  "history", "rules"]`, default `"inbox"`; `<SectionTabs section="imports"
  tab={active} tabs={[{value:"inbox",label:"Inbox"},{value:"history",label:"History"},{value:"rules",label:"Rules"}]} />`.
- `pages/imports/ImportsInboxTab.tsx`, `ImportsHistoryTab.tsx`,
  `ImportsRulesTab.tsx` (new).

### `frontend/src/lib/importQueue.ts` (new, pure, + `importQueue.test.ts`)

```ts
export const MAX_SCAN_FILES = 40;
export const MAX_CSV_CHARS = 2_000_000;

export type ImportPipeline = "document" | "csv";

export interface ScanFileLike { path: string; size: number; lastModified: number }
export interface ScanEntry extends ScanFileLike { pipeline: ImportPipeline }
export interface SkippedScanFile { path: string; reason: "hidden" | "unsupported" }
export interface ScanPlan {
  entries: ScanEntry[];
  skipped: SkippedScanFile[];
  truncated: number; // files beyond MAX_SCAN_FILES
}

export function isIgnoredScanPath(path: string): boolean;      // hidden/AppleDouble/system
export function classifyScanPath(path: string): ImportPipeline | null; // .pdf/.txt → document; .csv → csv; else null
export function planScan(files: ReadonlyArray<ScanFileLike>): ScanPlan;  // classify, drop ignored silently, sort by path, cap at MAX_SCAN_FILES
export function itemKey(file: ScanFileLike): string;          // `${path}|${size}|${lastModified}`
export function missingFromQueue(existingKeys: ReadonlySet<string>, plan: ScanPlan): ScanEntry[];
export function defaultCsvAccount(path: string): string;      // filename stem (last segment, extension stripped)
export function documentIsClean(preview: DocumentPreview): boolean;
export function csvIsClean(preview: ImportPreview): boolean;   // uses invalidRows/fallbackRows/buildCommitRows from lib/imports
export function scanSummary(plan: ScanPlan, added: number): string;
export function queueStatusLabel(status: QueueItemStatus): string;
```

Also (DOM-structural, still unit-testable with fake entries) a folder-walk
helper typed against `FileSystemEntry`-shaped objects:

```ts
export interface EntryLike {
  isFile: boolean; isDirectory: boolean; name: string;
  file?(success: (file: File) => void, error: (err: unknown) => void): void;
  createReader?(): { readEntries(cb: (entries: EntryLike[]) => void, err: (e: unknown) => void): void };
}
export async function walkDroppedEntries(entry: EntryLike, prefix: string): Promise<Array<{ path: string; file: File }>>;
```

### `frontend/src/components/imports/` (new/refactored)

- **`ImportsInbox.tsx`** — owns the queue (discriminated union
  `DocumentQueueItem | CsvQueueItem`, status per contract decision 3),
  the sequential preview runner, merge-on-scan, and the bulk actions.
  - Top card: title "Import inbox", description explaining folder selection
    + review-before-commit; **Select folder** button (hidden
    `<input type="file" multiple>` whose ref gets
    `setAttribute("webkitdirectory", "")` + `setAttribute("directory", "")`
    in an effect — `webkitdirectory` is not in React's input typings, do
    not use a cast/`@ts-expect-error`); **Clear queue**; **Commit all
    clean** (disabled when no clean items, shows spinner + progress while
    running); drag-and-drop zone (`onDragOver` preventDefault, `onDrop`
    walks `dataTransfer.items` via `webkitGetAsEntry()` /
    `walkDroppedEntries`, falling back to `dataTransfer.files`) with
    keyboard-accessible equivalent (the Select folder button) and visible
    labels.
  - Scan summary line: folder/file count, queued vs skipped vs truncated,
    "N of M processed" progress, per-item error/success toasts via sonner
    (`describeCommit` copy for documents; the CSV copy from the old
    `BankImportCard`).
  - Queue rendering: one card per item, in scan order:
    header = mono relative path (truncated, title attr), pipeline/kind
    badge (via `kindLabel`), status badge, **Remove** (pre-commit only).
    Body per pipeline: `DocumentImportItem` / `CsvImportItem`.
  - Loading/empty/error states: empty queue → `EmptyState` ("No files
    queued", "Select a folder or drop statement PDFs, text files or CSVs
    here."); categories fetch failure (for CSV rows) → inline error alert
    with retry, document items unaffected.
  - Needs `categories` (`GET /api/tracker/categories`) for CSV category
    selects.
- **`DocumentImportItem.tsx`** (new; absorbs the review UI of the deleted
  `DocumentUploadCard`) — controlled by the parent item:
  - Props: `{ item, categories?: never, onChangeKind(kind), onRetry(),
    onRemove(), onEditedFieldChange(key, value), onToggleTin(),
    onCommit() }` plus commit-busy state from the parent.
  - Renders: kind `Select` (four `DOCUMENT_KINDS` labels via `kindLabel`)
    — changing it calls `onChangeKind` (parent re-previews with the
    explicit kind, item returns to `previewing`); duplicate badge +
    `duplicate_of` hint; warnings `Alert` list (incl. OCR notes);
    `ocr_confidence` line when non-null; editable field rows exactly as
    `DocumentUploadCard` does today (`editableKeysFor(kind)`,
    `w2FieldRows` / `tax1099FieldRows` / `mortgageFieldRows` /
    `mortgageSummaryRows`, `MaskedTin` with eye toggle for TIN/EIN keys);
    for `bank_statement` the `bankRows` `DataGrid` with the Status column
    (Ready / Duplicate / error, from `rows_status`); **Commit** (disabled
    when `commitFieldsFor(kind, editedFields)` is null, shows
    "Saving…"), **Retry** on `error` (shows the error alert);
    `commitResult` summary (`describeCommit`, imported/skipped/duplicate
    counts, `document_id`/`batch_id` note) after success.
  - Error/empty: `previewing` → spinner `LoadingState` ("Extracting…");
    `error` → destructive alert + Retry; `review` with no rows for a bank
    statement → the grid's built-in "No rows extracted" empty message.
- **`CsvImportItem.tsx`** (new; absorbs the preview/commit UI of the
  deleted `BankImportCard`, minus its own file input and minus
  `MerchantRulesCard`) — controlled: `{ item, categories, onAccountChange,
  onPreview(), onOverride(line, category), onCommit(), onRemove(),
  onRetry() }`.
  - Account `Input` (label "Account", hint "Used to fingerprint rows for
    duplicate detection — use the same label for every export of the same
    account") + **Preview** button; after a preview exists the
    account changes route through "Preview again" (re-preview, overrides
    reset).
  - Preview body: summary badges (`importSummary`: Total / Ready /
    Duplicates / Invalid / Needs review), `preview.warnings` alert, rows
    `DataGrid` (same column defs as the old `makePreviewColumnDefs`:
    Line, Date, Description, Amount, Category, Source badge, Status
    badge), "Needs review" fallback rows with per-line category `Select`
    overrides, **Commit** (disabled when `buildCommitRows(preview,
    overrides).length === 0`, "Saving…"), result summary after success.
  - Loading/empty/error states mirrored from the old card (`EmptyState`
    "No rows parsed from this file.", preview error alert with Retry,
    commit error alert).
- **`MerchantRulesCard.tsx`** — extract the internal `MerchantRulesCard`
  from `BankImportCard.tsx` verbatim into its own file (exported); used by
  `ImportsRulesTab`.
- **`DocumentImportsHistoryCard.tsx`** — generalize the old
  `TaxDocumentsHistoryCard` from `DocumentUploadCard.tsx`: list every
  `GET /api/documents` audit row (kind badge via `kindLabel`, filename,
  created, status, warning count, per-row Delete with busy state + error
  alert; delete removes the audit entry only). Used by
  `ImportsHistoryTab` next to `ImportHistoryCard`.
- **Delete** `BankImportCard.tsx` and `DocumentUploadCard.tsx`.
  `MortgageSummaryCard` (currently exported from `DocumentUploadCard.tsx`)
  moves verbatim to **`components/mortgage/MortgageSummaryCard.tsx`** (next
  to `MortgagePlannerCard.tsx`), exported for `PaymentsSettingsTab`.
- **`components/imports/DocumentUploadCard.test.tsx`** → port to
  **`DocumentImportItem.test.tsx`** (same coverage: TIN masking, editable
  fields, warnings, commit posts edited `fields`; plus error + retry).
  Add **`ImportsInbox.test.tsx`** (mocked `api` + fake files: scanning
  queues documents and auto-previews sequentially; CSV waits for Preview;
  flagged items are not in "Commit all clean"; commit-all calls the right
  endpoints; merge-on-rescan skips existing keys).

### Removals from section Settings

- `pages/payments/PaymentsSettingsTab.tsx`: remove `BankImportCard`,
  `ImportHistoryCard` and both `DocumentUploadCard`s (bank + mortgage) and
  their nonces/state; keep `MortgageSummaryCard` (now imported from
  `components/mortgage/MortgageSummaryCard`), `MortgagePlannerCard`,
  `RecurringSchedulesCard`, `PaymentsSettingsForm` (budget editor intact).
- `pages/incomes/IncomesSettingsTab.tsx`: remove `BankImportCard`,
  `ImportHistoryCard`, the three `DocumentUploadCard`s and
  `TaxDocumentsHistoryCard`; keep recurring schedules + settings form.
- Both pages' descriptions/tab text lose upload wording (point at the
  Imports section only in prose, no link cards: section-only decision).

### `ImportsHistoryTab` / `ImportsRulesTab`

- History: `<ImportHistoryCard />` + `<DocumentImportsHistoryCard />`
  (stacked, loading/empty/error states come from the cards).
- Rules: `<MerchantRulesCard categories={categories} />` with the same
  `GET /api/tracker/categories` fetch + loading/error handling.

## Tests

- **Backend** (`tests/test_api_documents.py`): `suggest_account_label`
  unit cases (account-number line preferred over keyword/boilerplate lines,
  keyword line found + whitespace collapse, filename stem fallback,
  empty → ""); preview-level (monkeypatched `extract_structured`
  returning a blank bank account → `preview.fields["account"]` filled from
  the text account-number line / keyword / filename; non-blank extracted
  account kept).
- **Frontend**: `lib/importQueue.test.ts` (classification, ignored paths,
  sort, 40-cap + truncation, merge keys, CSV default account,
  `documentIsClean` / `csvIsClean` matrix, summary copy);
  `DocumentImportItem.test.tsx` (ported §11.5a/b coverage + error/retry);
  `CsvImportItem.test.tsx` (preview badges, needs-review overrides, commit
  payload via `buildCommitRows`, empty/error states);
  `ImportsInbox.test.tsx` (sequential auto-preview with size/kind omission,
  CSV waits for account + Preview, commit-all-clean skips flagged items,
  merge-on-rescan, remove/clear).
- Existing `lib/imports.test.ts` and `lib/documents.test.ts` stay green.

## README / note.md

- README: IA section — uploads happen in the **Imports** section (inbox /
  history / rules); update the old "upload cards in Incomes/Payments
  Settings" wording; route list gains `/imports/inbox`, `/imports/history`,
  `/imports/rules` (no new API routes).
- note.md: **§12** section — §12.1 (bank-category spec), §12.2 (this
  spec), §12.3 (deferred server watched folder); shipped record, slice
  index + baselines after implementation.

## Deferred (not this slice)

- **§12.3 Server watched folder** — compose volume (`./imports:/app/imports`)
  + watcher (cron alongside the scheduler or a web-container loop) reusing
  the preview/commit services, processed/failed/quarantine moves, and an
  auto-commit policy decision.
- ~~**Combined multi-account statement splitting**~~ — **SHIPPED `279b53b`** (note.md §12.2b): per-row account labels, one import batch per account, preview Account column, per-account duplicate status; no row-editing UI was added — the reviewer picks the account label and the per-row labels come from the extraction.
- **Credit-card sign auto-correction** — if the LLM still returns raw
  statement signs for credit-card statements after the prompt guidance, a
  deterministic per-statement sign flip + reconciliation against the
  statement's "Purchases and Adjustments" / "Payments and Other Credits"
  totals (needs a statement-summary field first).
- Auto-commit of clean files; persisted queue across reloads; remembered
  folder handle (File System Access API — Chromium-only).

**STATUS: approved (2026-12-20) — SHIPPED.** Backend prep `4e5e08c` (`suggest_account_label` + blank-account fill in `_build_preview` + `bank_prompt()` credit-card sign guidance); frontend part A `6a25c10` (`lib/importQueue.ts` + queue item components + `MerchantRulesCard` extraction + `DocumentImportsHistoryCard`); part B `495bc12` + README `21a302c` (Imports section nav + `pages/ImportsPage.tsx` + `ImportsInbox.tsx` queue owner, inbox/history/rules tabs, Settings upload-card removal, `BankImportCard`/`DocumentUploadCard` deleted, `MortgageSummaryCard` moved to `components/mortgage/`). 240 backend / 320 frontend (24 files), tsc clean, build green; no migration. User answers folded
in: folder selection in the browser, review queue only (never auto-commit),
section-only IA (cards removed from Incomes/Payments Settings), kind sniff +
account-label suggestion. Dry run against the real
`~/Downloads/Financial Statements` folder (30 files) folded in: account
fallback prefers account-number lines, credit-card prompt guidance, CSV
account-label stability hint, combined-statement limitation recorded.

**Post-ship fix (`279b53b`, 2026-12-21):** combined multi-account splitting
shipped (gap #2 above) together with the commit-rows / null-cell /
voucher-header bug fixes — see note.md §12.2b. 271 backend / 355 frontend
(26 files), tsc clean, build green.
