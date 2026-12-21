# Handoff Note — micro-allocator

**Snapshot:** 2026-12-20 · code HEAD = `dff0e1b` (§12.2 Imports hub + the omlx-on-m4-max LLM ops fix); **§12.2 Imports hub SHIPPED — backend prep `4e5e08c`, frontend part A `6a25c10`, part B `495bc12` (+ README `21a302c`)**; prod LLM is **omlx on m4-max** (`100.92.57.68:11434`, `dff0e1b` — see the LLM-ops fix record); §12.1 bank-category mapping shipped (`e4c2aaa`/`e79e0d1`); §11.1–§11.9 shipped as `0eff160`, §11.10 skipped; prod DB at `0007_tax_documents_form_type`; repo head migration is `0008_import_batches` (§12.2 needs no migration — the queue is browser state); **everything through `dff0e1b` is pushed**
**For:** whoever picks up next (another agent or qwen4), especially if the previous model's free quota runs out.
Read this file top-to-bottom before editing anything, then read `AGENTS.md`, `.opencode/rules/*.md`, and `README.md`.

---

## 0. TL;DR

- **Just shipped (committed `c1dcae6` + `8b9aac0`, pushed):** codebase audit + fixes. (1) **OCR pipeline replaced**: `api/services/documents.py::ocr_pdf_pages` no longer tries `ocrmypdf` with a fictional TSV sidecar (real ocrmypdf `--sidecar` writes plain text with form feeds, so `ocr_confidence` was always null in prod). It now rasterizes with **Ghostscript** (`gs -sDEVICE=pnggray -r300`, `-dLastPage=MAX_PDF_PAGES+1` bound) and OCRs each page with the **Tesseract CLI** (`txt` + `tsv`); new `_parse_tesseract_tsv_confidence` averages real level-5 word `conf` values (Decimal mean, non-empty text, `conf >= 0` finite) → per-page `Optional[float]`, fail-safe `None`, whole pipeline fail-safe `([], [])`. Removed `ocrmypdf` from `requirements.txt` and `qpdf` from the `Dockerfile`; README updated. (2) **25-page cap**: `MAX_PDF_PAGES = 25` enforced in `prepare_document_text` (→ 400) and in the rasterizer (defense in depth). (3) **LLM config/context**: `_extract_fields` now passes `api/config.py` `llm_model`/`llm_timeout` to `ai.extract.extract_structured`; `ai/extract.py` adds `NUM_CTX = 8192` and `MAX_CONTEXT_CHARS = 24_000` (payload uses `NUM_CTX`, context truncated deterministically), unused `ValidationError` import dropped. (4) **Imports N+1**: `imports_service._suggest_category` takes an optional pre-loaded `rules: Optional[Sequence[MerchantRule]]`; `preview_import` loads merchant rules once per preview (query-count regression test asserts exactly 1 query for 30 rows). (5) **Rate math**: `sections._monthly_rate_from_annual` docstring corrected (effective = `(1+r)^(1/12) − 1` quantized to 12 dp) and guards `base < 0` with `ValueError` instead of raw `InvalidOperation`; unit tests added. (6) **Cleanup (`8b9aac0`)**: unparseable mortgage `statement_date` now prepends a warning instead of silently clearing; `bank_warnings` warns when rows exceed `MAX_BANK_ROWS`; `api/schemas.py::_strict_decimal` narrows to `(InvalidOperation, ValueError, TypeError)`; `DocumentUploadCard` warning keys are index-qualified. **Counts: 148 backend tests, 149 frontend tests green** (tsc clean, build green).
- **Just shipped (committed `13ebf9a`, CI green, prod live):** §8 polish follow-ups per `specs/polish_followups_spec.md` — (a) bank-preview **Status column**: `_fields_payload` now runs the same `imports_service.preview_import` bridge `_commit_bank` uses (without committing) and emits `fields.rows_status` (`{duplicate, errors}` per row, aligned 1:1 with `fields.rows`; degrades to empty status when lengths differ); frontend `bankRows()` returns `duplicate`/`errors` (defaults false/[] when absent, backward compatible, aligned by raw payload index) and `DocumentUploadCard`'s bank grid gains a Status column (TriangleAlert + truncated error text for errors, warning "Duplicate" badge, outline "Ready" badge). (b) **OCR confidence**: `ocr_pdf_pages` runs ocrmypdf with `sidecar=<dst>.tsv` and parses ocrmypdf's own TSV (`page_num`/`confidence`/`text` header, per-symbol rows) into per-page mean confidences via `_parse_ocr_tsv_confidences` (fail-safe: missing file/bad rows → `None`); `ocr_pdf_pages`/`prepare_document_text` now return `Tuple[List[str], ...]`/`Tuple[List[str], str, List[Optional[float]]]`; `DocumentPreview.ocr_confidence` = minimum per-page mean (null when not OCR'd/TSV absent); per-page "Low OCR confidence (page N: X%)" warnings below 60.0, capped at 3; frontend badge "OCR confidence {n}%" (`formatPercent` widened to accept numbers, toFixed(1)). (c) **Statement source label**: `ImportCommitRequest.source` (default "CSV Import", max 40, stripped), `commit_import` uses `payload.source.strip() or IMPORT_SOURCE`, `_commit_bank` passes `STATEMENT_IMPORT_SOURCE = "Statement Import"`; Incomes + Payments report transaction grids gain a **Source** column (maxWidth 130, textFormatter). Backend `csv`/`InvalidOperation` imports added to `documents.py` (the sidecar parser needs them). **Counts: 139 backend tests, 149 frontend tests green** (tsc clean, build green).
- **Just shipped (committed `791117c`, CI green, prod live):** §8.2 1099-INT/DIV ingestion (the last §8 item) — new document kind `tax_1099` with `Tax1099Fields` (`form: "1099-INT" | "1099-DIV"`, payer/tin/tax_year, money boxes) landing in the same `tax_documents` store flagged by `form_type`; money reuses the W-2 box columns (INT interest → `box1_wages`, withheld → `box2_federal_withheld`; DIV ordinary/qualified dividends → `box1_wages`/`box3_ss_wages`). Alembic `0007_tax_documents_form_type` extends the unique constraint to `(tax_year, issuer, form_type)` (batch mode, SQLite-safe) so a W-2 and a 1099 from the same issuer/year coexist. Commit-time cross-check: a 1099-DIV whose ordinary dividends differ from the ledger's `DIVIDEND` total for that tax year by more than a cent appends a warning (fail-safe: ledger-query error → no warning; a year with no DIVIDEND entries sums to zero). Frontend: `tax1099FieldRows` (+2 vitest), "Import 1099-INT / 1099-DIV" upload card in Incomes Settings, `TaxDocumentsHistoryCard` now lists W-2 + 1099 audit rows ("No tax documents yet" empty state), and the Tax tab grid gains a **Form** column with generic Box 1/Box 2 headers + 1099 rows withholding = federal box only. **Counts: 129 backend tests, 145 frontend tests green.**
- **Just shipped (committed `4063830`, CI green, prod live):** §8.2 bank-statement PDF placement — `<DocumentUploadCard kind="bank_statement">` rendered in both Incomes Settings and Payments Settings (between `BankImportCard` and the W-2/mortgage cards, wired to the existing `documentsNonce` refresh), and the bank preview upgraded from a plain `<ul>` to the shared `DataGrid` (Date/Description/Amount columns via the existing `dateFormatter`/`textFormatter`/`signedMoneyFormatter`, height 320, `emptyMessage` "No transaction rows were found in this statement.", row id by index). Per `specs/bank_pdf_placement_spec.md`: no status column (the backend preview rows carry no per-row duplicate/error flags — commit toast + warnings list are the status surface; a duplicate/errors flag on the backend `BankRow` would be needed for one). `DataGrid`'s `getRowId` prop widened to AG Grid's two-arg signature `(params, rowIndex?)`. **Counts: 121 backend tests, 142 frontend tests green.**
- **Just shipped (committed `3c90bd6`, CI green, prod live):** §8.5 step 4 OCR + §8.4 local-only LLM guard — `ocr_pdf_pages` (lazy `ocrmypdf`, `skip_text=True`, fail-safe `[]` on any error, temp files cleaned in `finally`) wired into `prepare_document_text` so image-only PDFs return the new `"pdf-ocr"` source (added to the `DocumentPreview.source` Literal + frontend `types.ts`) with an "OCR'd from a scanned PDF" review warning; OCR failure degrades to the existing 400 ("No text layer found and OCR produced no text — ..."); `llm_host_is_local()` + warn-only remote-`LLM_HOST` preview warning; `ocrmypdf>=16.0` in requirements.txt and `tesseract-ocr tesseract-ocr-eng ghostscript qpdf` added to the Dockerfile apt line. Confidence flags deferred to an ocrmypdf-TSV follow-up. **Counts: 121 backend tests, 142 frontend tests green.**
- **Just shipped (committed `4aced7e`, CI green, prod live):** §8.5 step 3 mortgage auto-filled recurring schedule — `GET /api/documents/mortgage-statements/{id}/schedule-suggestion` (`MortgageSuggestionResponse`; 404 unknown id, 422 no total payment; due day clamped into the statement month) + deterministic `mortgage_schedule_suggestion` service helper, and the "Seed monthly schedule" button on `MortgageSummaryCard` (pure `mortgageScheduleSeed` helper, posts straight to `POST /api/tracker/recurring`, toast + `onScheduleSeeded` nonce refresh). **Counts: 116 backend tests, 142 frontend tests green.**
- **Just shipped (committed `629bf37`, CI green, prod live):** **Tax as its own section** — `frontend/src/pages/TaxPage.tsx` + `frontend/src/pages/tax/TaxTab.tsx` (moved from `investments/InvestmentsTaxTab.tsx`, renamed `InvestmentsTaxTab` → `TaxTab`); `/tax/report` route in `App.tsx`; a fifth nav item (FileText icon) in `AppShell.tsx`; Investments lost its `tax` tab. Plus review improvements: `mortgageSummaryRows` helper in `lib/documents.ts` (replaces the fragile label-filter in `MortgageSummaryCard`, +2 vitest), CSV-quoting fix in `_commit_bank` (descriptions with commas no longer split the bridge CSV, +1 test), dead `MAX_BANK_ROWS` truncation warning removed from `bank_warnings`, README route drift fixed (`/api/tax-documents` → `/api/documents/tax-documents`) + IA table updated for the Tax section. **Counts: 111 backend tests, 140 frontend tests green.**
- **Just shipped (committed `b90e05d`):** §8.2 document extraction — **frontend slice**. `DocumentUploadCard` (generic W-2/mortgage/bank upload card mirroring BankImportCard's preview → warnings/duplicate badge → commit flow, PDFs read client-side as base64, 10 MB / 400k-char caps) + `TaxDocumentsHistoryCard` + `MortgageSummaryCard` in `frontend/src/components/imports/DocumentUploadCard.tsx`; pure helpers in `frontend/src/lib/documents.ts` (`fileToBase64`, `kindLabel`, `w2FieldRows`, `mortgageFieldRows`, `bankRows`, `describeCommit`, `totalWithholding`) with vitest coverage; W-2 upload card + history card in Incomes Settings, mortgage summary + upload card in Payments Settings; read-only "Employment income & withholding" grid fed by `GET /api/documents/tax-documents` (`TaxDocumentResponse`, newest tax year first, decimal strings) plus `GET /api/documents/mortgage-statements` (`MortgageStatementResponse`) so the mortgage summary shows the real extracted split. Backend contract landed earlier in `58d112a`. **Counts: 110 backend tests, 138 frontend tests green.**
- **Just shipped (live in prod):** Forecast Phase A #3 — **surplus sweep**. `OverallSettings.sweep_surplus` (persisted settings JSON, default `false`); `investment_forecast` accepts `sweep_amounts` (per-month non-negative income−payments surplus invested at the expected return; `swept_surplus` per point, `swept_surplus_total` on responses); overall forecast/scenario exclude the swept total from cash and the cash side of net worth (no double count) and honour the switch on the what-if curve; settings `Switch` + swept-total stat card + Investments grid column. Prod #2 verified: CI green, deployed, bundle `index-BEXQmoFC.js`, DB at `0004_schedule_cadence`.
- **Just coded (committed `f59b99e`…`bc83025`):** Forecast Phase A #4 — **consistent baseline basis** (committed `f59b99e`, CI green), Phase A #5 — **investment return/tax fidelity** (committed `d60a26f`, CI green), Phase B #6 — **goal solver** (committed `c5713c2`, CI green), Phase B #7 — **sensitivity ranking** (committed `3e10090`, CI green), Phase B #8 — **today's-dollars toggle** (committed `0b35e14`, CI green), Phase B #12 — **forecast export/provenance** (committed `f4534e4`, CI green), Phase C #10 — **saved-scenario overlays** (committed `72f26c8`, CI green), Phase C #11 — **confidence bands** (committed `bc83025`, CI green), and Phase C #9 — **forecast-vs-actual calibration**: `forecast_snapshots` table (migration `0005_calibration_snapshots`) + capture on settings save and the daily runner cycle + `GET /api/calibration` / `POST /api/calibration/capture` / `GET /api/calibration/snapshots` + the CalibrationCard in the Overall forecast tab. 90 backend tests, 124 frontend tests green. **The full 12-item forecast roadmap (#1–#12) is now complete.**
- **Earlier (live in prod):** Forecast Phase A #1 — **schedule cadence & one-offs** (`recurring_entries.cadence`, migration `0004_schedule_cadence`, occurrence math in `api/services/sections.py::_occurrence_offsets`, cadence selects in all four editors, legacy scenarios default to `monthly`). CSV bank importer — `/api/imports` preview/commit + `merchant_rules` CRUD, migration `0003_bank_imports`, multiset dedupe via `transactions.import_hash`, `BankImportCard` + `MerchantRulesCard` in Incomes/Payments Settings (design in `specs/csv_bank_import_design.md`, contract in §5.4). Investments Tax Center, robust category baselines (mean/median + outlier exclusion), named forecast scenarios with URL restore and save-diff confirmation.
- **Next work:** §12.1 (bank-category mapping) and §12.2 (Imports hub) are **shipped** — see §12.1a/§12.2a below. §12.3–§12.5 are deferred (server watched folder, multi-account statement splitting, credit-card sign auto-correction). §11.1–§11.9 are shipped — see §11.1a/…/§11.9a; §8 is COMPLETE and the audit pass is committed/pushed; **skipped for now per user (2026-12-20): OCR degradation path / vision-LLM fallback, bulk import workflows, multi-user/household, PWA/mobile polish — see §11.10.**

### 12.1a §12.1 shipped — implementation record (bank-category mapping)

- **Spec:** `specs/bank_category_mapping_spec.md` (lead-approved 2026-12-20). Why: a CSV's bank-provided category is used only on an **exact** name match, so Capital One's labels (`Dining`, `Merchandise`, `Payment/Credit`, …) fell through to `Other Expenses`/`Other Income` and whole statements landed in one bucket. New policy: take the bank's category, map it to the closest existing app category when one is close, otherwise **propose creating** a category named after the label.
- **Backend (`e4c2aaa`):** `api/services/imports.py` — pure `normalize_category_label` / `squash_label` / `category_alias_key`; the KVState `bank_category_aliases` store (`ALIASES_KEY`, `list_category_aliases` / `get_category_aliases` / `set_category_alias` / `delete_category_alias`, fail-safe reads on malformed JSON); sign-aware `resolve_bank_category(bank_category, categories, aliases, row_is_income)` (step 1 alias → 1b ignore incompatible/dangling alias → 2 normalized equality `bank` / squashed equality `mapped` → 3 sign-compatible token-subset close match, fewest extra tokens then alphabetical → 5 propose a **new** category, whitespace-collapsed, 80-char cap); `_suggest_category` extended with `aliases` (step 4 merchant rule stays between close-match and the new proposal; an empty bank label keeps the old rule→fallback behaviour); `preview_import` sets `bank_category` per row, loads aliases once per preview, counts `new_category_rows` and appends the warning. `api/services/tracker.py` — `CategoryConflictError` + `create_category` (trim/collapse-whitespace/lowercase duplicate check). Routes: `POST /api/tracker/categories` (201/400/409), `GET`/`POST /api/imports/aliases` + `DELETE /api/imports/aliases/{key}` (404). Schemas: `category_source` gains `mapped`/`new`, `ImportPreviewRow.bank_category`, `ImportPreviewResponse.new_category_rows`, `CategoryCreate`, `BankCategoryAlias(Create)`, `ImportAliasesResponse`. **No migration** (kv_state).
- **Frontend (`e79e0d1`):** `types.ts` extended; `lib/imports.ts` — `buildCommitRows` skips unresolved `new` rows unless overridden, `newCategoryRows`, `newCategoryGroups` (name asc, income-first), 4-state `rowStatus` + label/variant helpers, shared `categoryNameKey`/`categoryNameExists` mirroring the server's duplicate rule, `importSummary.newCategories`; new `components/imports/CategoryMappingPanel.tsx` (per-group blocks: heading + ≤3 examples, **Create category** disabled with a hint on an existing name, sign-filtered **Map to existing…** Select + separate **Map** button, per-row overrides, plus the moved "Needs review" fallback section) and `components/imports/BankCategoryAliasesCard.tsx` (persisted mappings, per-row Delete, loading/empty/error, `reloadNonce`); `BankImportCard` renders the panel, create/map handlers re-preview, `New category: {n}` badge, decision-needed info line; both Settings tabs render the aliases card under the CSV importer.
- **Tests:** +14 backend (`tests/test_api_imports.py`, `tests/test_api_tracker.py` — normalization units, exact/close/sign-aware resolution, rule-beats-new, alias round trip + incompatible + dangling alias, `new_category_rows` + warning text, category-create 201/400/409, commit 400-then-create-then-`bank`-then-commit, alias route auth/400/404) and +30 frontend (`lib/imports.test.ts` +6 describes, new `CategoryMappingPanel.test.tsx` 14 tests, new `BankCategoryAliasesCard.test.tsx` 6 tests).
- **Verification:** **228 backend / 239 frontend (20 files)**, tsc clean, build green (entry 52 kB). No migration; head stays `0008_import_batches`.
- **Deviations (all accepted):** squashed equality returns `mapped` (the spec's own dry-run table); `create_category` commits like every other mutator (flush-only would vanish); a blank alias side is a 400 (Pydantic strips after `min_length`); the panel needs an explicit **Map** button next to the Select because `onMapAlias(bankCategory, category)` takes the row's raw label; two batch-test fixtures renamed (`Groceries`/`Dining Out` → `Food & Dining`) because those unmapped labels now propose `new` and the batch helper posts the preview category.
- **Gotchas found while building:** (1) every mapping candidate must be **sign-compatible** — `commit_import` 400s on a payment category with a positive amount, so Capital One's `Other` splits by sign (`Other Expenses` / `Other Income`) and a sign-blind token match would fail the commit; (2) `categorySourceLabel`/badge maps belong in `lib/imports.ts`, not the component, so the hub reuses them; (3) jsdom Radix Select interactions need `fireEvent.click(trigger)` then `fireEvent.click(itemText)`, and `getAllByText` where row text splits across nodes; (4) `vi.mocked(api.x).mockReset()` in `beforeEach` wipes the mock-factory impls — prefer per-test `mockResolvedValue`, and StrictMode double-mounts inflate `api.get` call counts (assert `>=`).

### 12.2a §12.2 shipped — implementation record (Imports hub)

- **Spec:** `specs/imports_hub_spec.md` (lead-approved 2026-12-20; STATUS now SHIPPED). Why: seven upload entry points (CSV importer + bank/W-2/1099/mortgage document cards + history + aliases across both Settings tabs) scattered the ingestion flow; the hub makes folder selection the single entry point with one review queue.
- **Backend prep (`4e5e08c`):** `api/services/documents.py` — `suggest_account_label` (account-number line > keyword line > filename stem, `_ACCOUNT_LINE_RE`, 80-char cap, whitespace collapsed **then** truncated) + blank-account fill in `_build_preview` before `_fields_payload` (the edited-fields commit path keeps the client account verbatim) + `bank_prompt()` credit-card sign guidance. +12 tests → 240 backend. No migration.
- **Frontend part A (`6a25c10`):** `lib/importQueue.ts` (pure queue contract: `MAX_SCAN_FILES=40`, `MAX_CSV_CHARS=2_000_000`, `planScan` ignore→classify→sort→cap+`truncated`, `itemKey`/`missingFromQueue` merge, `defaultCsvAccount`, `documentIsClean`/`csvIsClean`, `scanSummary`, `queueStatusLabel`, `walkDroppedEntries` with chunked `readEntries`; `QueueItemStatus`/`DocumentQueueItem`/`CsvQueueItem`/`QueueItem` types) + 32 tests; `DocumentImportItem`/`CsvImportItem` controlled review UIs (CsvImportItem reuses `CategoryMappingPanel` and POSTs create/alias itself, then re-previews); `MerchantRulesCard` extracted from `BankImportCard`; `DocumentImportsHistoryCard` (all-kinds audit); `lib/documents.ts` gains `DOCUMENT_KINDS` + `EDITABLE_FIELD_LABELS`.
- **Frontend part B (`495bc12`):** `AppShell` `NAV_ITEMS` gains `defaultTab` (both nav renderings link `/${section}/${defaultTab}`) + the Imports item (Inbox icon); `SectionTabs` fallback `tabs[0].value`; `App.tsx` lazy `ImportsPage` + `imports/:tab`; `pages/ImportsPage.tsx` + `pages/imports/{ImportsInboxTab,ImportsHistoryTab,ImportsRulesTab}.tsx`; **`ImportsInbox.tsx`** owns the queue (hidden `webkitdirectory` input via `setAttribute`, drag-and-drop with `webkitGetAsEntry`/`files` fallback, merge-on-scan, sequential preview runner — documents auto-preview without kind, kind override re-previews with the explicit kind, CSVs wait for account + Preview; per-item commit with edited fields; "Commit all clean" with unedited preview fields; Clear queue; scan summary; empty/categories-error states) + 13 tests; `MortgageSummaryCard` moved to `components/mortgage/`; Settings removal (both tabs lose the upload/history/aliases cards + nonces; Payments keeps `documentsNonce` seeded only by `onScheduleSeeded`); `BankImportCard`/`DocumentUploadCard`(+test) deleted — coverage ported. README `21a302c`: Imports IA row + hub wording.
- **Tests:** **240 backend / 320 frontend (24 files)**, tsc clean, build green (lazy `ImportsPage` chunk 45 kB; ag-grid >500 kB warning expected). No migration; head stays `0008_import_batches`.
- **Deviations (all accepted):** truncation applied after whitespace collapse (backend prep); the account-number scan returns the whole line including the `Account Number:` prefix; `QueueItemStatus`/item types defined in `importQueue.ts` (the spec referenced them without defining them); CsvImportItem create/map POSTs itself (the spec's prop shape had no create/map callbacks); one `busy` prop covers preview+commit (spec: "commit-busy state"); invalid whole-number fields disable Commit with a persistent hint instead of click-blocks-with-transient-error; bank statements with zero extracted rows are not clean; `MortgageSummaryCard` empty-state copy says "in the Imports section" (the referenced card is gone); the document commit body sends `text`/`raw_base64` as null (backend treats null as absent).
- **Gotchas found while building:** (1) the lead review caught that the kind override re-previews must send the explicit `kind` (spec decision 4) — `QueuedFile` now carries `kind`, omitted on first scan, set on override and kept on retry; (2) the sequential preview runner needs a `queueRef` snapshot — stale closures over `queue` state break the pending loop; (3) `runPreviewRunner` guards on `running` state, so concurrent scans queue into `pendingRef` safely; (4) jsdom `File` lacks `.text()`/`webkitRelativePath` (define both in test helpers); Radix Select needs `fireEvent.click(trigger)` then `click(itemText)`; StrictMode inflates `api.get` counts (assert `>=`); `vi.mocked(api.x).mockReset()` in `beforeEach` wipes factory impls.
- **Deferred (§12.3–§12.5):** server watched folder (`./imports` volume + watcher), multi-account statement splitting, credit-card sign auto-correction. Also deferred: auto-commit/persisted queue, module split of oversized modules, SMTP/ntfy alerts, lot-level cost basis.
- **Working tree:** clean; HEAD is the note/spec bookkeeping commit on top of `495bc12` (§12.2 part B); **10 unpushed commits** since `6c98ff8` (`9068562`, `e4c2aaa`, `e79e0d1`, `86ae827`, `4e5e08c`, `09bb43e`, `6a25c10`, `21a302c`, `495bc12`, + the bookkeeping commit) — push waits for the user; CI auto-deploys on push.

### 12.6a §12.6 shipped — implementation record (category delete + inbox UX fix)

- **User decisions (2026-12-21):** "Uncategorized" is seeded permanently in `api/seed.py DEFAULT_CATEGORIES` (payment side); the delete UI is a Rules-tab card with an INLINE confirm (no Dialog dependency); the browser is Chrome and the inbox drop zone "does nothing" on drop AND misbehaved on file selection — fix = hardened drop handler + a second "Select files" input (multiple) alongside the existing "Select folder" (`webkitdirectory`) input, plus an empty-scan hint.
- **Backend:** `api/seed.py` — permanent "Uncategorized" seed entry. `api/services/tracker.py` — `UNCATEGORIZED_NAME`, `count_category_usages` (exact-name rows summed across Transaction + MerchantRule + RecurringEntry), `category_usage_counts` (list ordering + per-name counts), `delete_category` (moves exact-name rows to a sign-compatible replacement; creates "Uncategorized" on demand inheriting the DELETED category's `is_income`; 400 when the replacement is the deleted category itself or collides with another existing category under the trimmed/collapsed/lowercased rule; returns `(deleted, moved, replacement)`). `api/routers/tracker.py` — categories GET carries `usage_count` (`_category_response`); `DELETE /api/tracker/categories/{id}` with optional body `{"replacement"}` (mirrors `api.post`'s body handling), 404 unknown id, returns `{"deleted": true, "moved": N, "replacement": name}`. `api/schemas.py` — `CategoryResponse.usage_count` (default 0), `CategoryDeleteRequest`. **No migration; +12 backend tests → 255 backend green.**
- **Frontend (in progress):** `types.ts` `Category.usage_count`; `lib/api.ts` `api.delete<T>(path, body?)`; `lib/importQueue.ts` — `emptyScanHint()`, `categoryUsageLine`, `defaultReplacementName`; `lib/imports.ts` gains `isIncomeAmount`/`signCompatibleNames` (moved out of `CategoryMappingPanel`); new `CategoriesCard.tsx` (list with sign + usage lines, two-step inline delete with a replacement Select pre-filled "Uncategorized", destructive alert on failure, `onDeleted` refresh); `ImportsRulesTab` renders it above `MerchantRulesCard`; `ImportsInbox` drop hardening + second file input + empty-scan hint. **Lead-review catch:** the backend `usage_count` ALREADY sums merchant rules, so the card must NOT add client-side rule counts (double-count) — the rules fetch was dropped from the card (usage = `category.usage_count` only; the page owns loading/error states).
- **Verification:** **255 backend / 347 frontend (25 files)** green; tsc clean; build green (lazy `ImportsPage` chunk 49.7 kB; ag-grid >500 kB warning expected). Worker deviations accepted: DELETE body is `Optional[CategoryDeleteRequest] = None` (a required body 422'd the body-less delete case); the button→input click test asserts the two inputs' aria-label/webkitdirectory attributes then fires `change` on input #1 (jsdom does not propagate a button's click to the hidden input).

### 11.1a §11.1 shipped — implementation record

- **Backend:** `api/services/tracker.py` adds `suggest_recurring_entries` (anchor = latest transaction date; window `months` back; group key = normalized description + category + sign; requires `min_occurrences` consecutive distinct months, exactly one row per month; amount tolerance `max(10% of median, $1.00)`; median absolute amount quantized to cents ROUND_HALF_UP; `existing` flag matches any `RecurringEntry` with same kind/normalized description/equal amount; cap 20; sort `(-occurrence_count, description)`). Constants `RECURRING_SUGGESTION_DEFAULT_MONTHS/MIN_OCCURRENCES/MAX_SUGGESTIONS`. Schemas `RecurringSuggestion` / `RecurringSuggestionsResponse` in `api/schemas.py`. Route `GET /api/tracker/recurring/suggestions` (`months` 1..24, `min_occurrences` 2..12, `kind` filter, `require_user`) in `api/routers/tracker.py`. No migration.
- **Frontend:** `frontend/src/lib/recurring.ts` (`suggestionToCreatePayload`, `recurringSuggestionEvidence`) + `recurring.test.ts` (4 tests); `types.ts` adds `RecurringSuggestion` / `RecurringSuggestionsResponse`; `RecurringSchedulesCard.tsx` gains a "Suggested {income|payment} schedules" section (loading/error/empty states, "Already scheduled" badge for `existing` or just-added rows, "Add schedule" button POSTing the helper payload, accessible labels).
- **Tests:** new `tests/test_api_tracker.py` — 14 tests (auth, empty history, monthly detection, tolerance boundary, gap/ambiguous-month drops, income + kind filter, existing flag, child-support exclusion, window/min-occurrences filters, deterministic ordering, 20-cap, description normalization, start_date = latest occurrence).
- **README:** route list + recurring-detection notes under Incomes and Payments.
- **Gotchas found while building:** (1) `Transaction.date` is a naive-datetime column — call `.date.date()` for the suggestion's `start_date` (Pydantic rejects tz-aware/non-zero-time datetimes for `date` fields); (2) description normalization collapses *internal* whitespace runs but keeps a single internal space, so `"netflix .com"` ≠ `"netflix.com"` — two different raw descriptions can form separate groups; the display description is the most-common raw string (ties alphabetical); (3) `max()` over a generator of attribute accesses needs `key=` on the objects, not on `.date` values; (4) test fixtures must use contiguous months inside the window — `_anchor(months_back)` with day 15 avoids window-edge drops; a row at `_anchor(6)` sits exactly on the window start of a 6-month window.
- **Also wanted by the user (design approved in principle):** AI document ingestion — bank statements (CSV/PDF), mortgage statements (PDF), W-2s (PDF) → extracted, validated, previewed, then committed to transactions / recurring schedules / tax records. Full design + OCR choice in §8; CSV foundation (§8.5 step 1) is done.
- **Working tree:** clean; HEAD `0eff160` (§11.1–§11.9 commit) on top of `4db8087`; prod DB at `0007_tax_documents_form_type`, repo head migration `0008_import_batches` (the web container runs `alembic upgrade head` on startup, so the next deploy applies `0008`). CI auto-deploys on push. The §8 track is complete; the audit pass is complete. Deferred product decisions from the audit: whether `commit_document` should block re-committing an already-seen fingerprint (currently warns at preview; mortgage commits insert a new `mortgage_statements` row each time — a 409/confirmation is the open choice), and a future logical split of the oversized modules (`documents.py`, `sections.py`, `schemas.py`). **New:** §11 (feature & improvement backlog with self-contained qwen4 briefs — recurring detection, cash-flow calendar, import batch undo, frontend splitting/component tests, then design-first candidates).

### 11.2a §11.2 shipped — implementation record

- **Backend:** `api/services/sections.py` adds `overall_cash_flow_calendar(db, months)` + `_month_day(last, day)` (day clamped to the label month's length). Occurrence math: labels from `_next_month_labels(months)` (starts NEXT month); offsets are whole-month index differences `(label_year*12+label_month-1) - (start.year*12+start.month-1)` — NOT `_occurrence_offsets` (its `_month_offset` compares day-of-month, which re-triggers a mid-month start in every label month); `one_time` only at offset 0; `duration_months` cut-off; due date always `date(label_year, label_month, 1)` with the schedule's day clamped (the label month IS the occurrence month for offset ≥ 0). Income `+amount`, payment `-amount` (stored positive); running balance from `OverallSettings.starting_cash`; sort `(date, income-before-payment, description, category, months_from_start, entry id)` (id for full determinism); low-water mark includes the starting point, `lowest_balance_date` null when never below starting; `months` validated 1..120 (ValueError → 400), default 6. Schemas `CashFlowCalendarEntry`/`CashFlowCalendarResponse` in `api/schemas.py` (money as Decimal strings, signed `amount` + `balance_after`). Route `GET /api/overall/cash-flow-calendar?months=N` in `api/routers/sections.py` (`require_user`). No migration.
- **Frontend:** `types.ts` adds `CashFlowCalendarEntry`/`CashFlowCalendarResponse`; new `lib/cashflow.ts` (`describeLowestBalance`, `lowestBalanceAlert`, `describeCalendarScope`) + `cashflow.test.ts` (7 tests); new `components/charts/CashFlowCalendarCard.tsx` (months input + Apply/Refresh, StatCards Starting cash / Lowest balance w/ date hint / Ending balance, `DataGrid` with Date/Description/Category/Kind badge/signed amount/balance after, warning Alert on negative low-water mark, loading/error/empty states, assumptions provenance line) rendered in `OverallForecastTab.tsx` above the Sensitivity card. `format.ts::formatDate` now parses bare `YYYY-MM-DD` strings as local dates (`T00:00:00`) to stop the UTC-midnight day shift in negative-offset timezones.
- **Tests:** 8 calendar tests appended to `tests/test_api_sections.py` (balance sequence with starting cash, negative dip, quarterly/annual cadences, one-time single occurrence, duration cut-off, day clamping, empty schedules, months bound validation) + `_future_day`/`_add_recurring_schedule` helpers (the former clamps days above the target month's length via `calendar.monthrange`).
- **README:** route list entry + Overall forecast narrative note (scheduled entries + starting cash; no baselines/sweep; may disagree with the monthly forecast by design).
- **Gotchas found while building:** (1) the `due` date must always derive from the LABEL month — a `start_index > first_index` conditional that falls back to the literal start date made every occurrence land on the start date; (2) `_occurrence_offsets`/`_month_offset` compare day-of-month, so whole-month index offsets are required for the calendar (documented in the function comment); (3) `formatDate` parsed `YYYY-MM-DD` as UTC midnight and rendered the previous day in negative-offset timezones — fixed at the source in `format.ts`; (4) the low-water mark includes the starting point, so a test expecting "first payment is the lowest" is wrong when every balance stays above starting cash.
- **Working tree:** committed as part of `0eff160` (§11.1–§11.9) on top of `4db8087` (worker does not push; lead reviews/commits/pushes).

### 11.3a §11.3 shipped — implementation record

- **Schema (migration `0008_import_batches`):** ORM `ImportBatch` (`import_batches`: id, created_at, `source_kind` csv|statement, filename, account, source_label, transaction_count, reverted_at) + `Transaction.import_batch_id` nullable FK with index. `alembic/versions/0008_import_batches.py` creates the table and uses `op.batch_alter_table` for the column/index/FK add (SQLite-safe); `tests/test_migrations.py` head assertion updated to `0008_import_batches` (parity green).
- **Backend:** `commit_import` now applies the dedupe multiset FIRST, then creates one `ImportBatch` (only when at least one row inserts; `source_kind` derived from `source == STATEMENT_IMPORT_SOURCE`) and links every inserted transaction; `ImportCommitResult.batch_id` added (null for fully-duplicate commits). `list_import_batches` (newest first, `created_at desc, id desc`) and `revert_import_batch` (ValueError "Import batch not found" → 404 / "already reverted" → 400; deletes only that batch's tracker transactions; stamps `reverted_at`) in `api/services/imports.py`. Router: `GET /api/imports/batches`, `POST /api/imports/batches/{id}/revert` → `{batch_id, reverted}`. `_commit_bank` → `commit_document` thread `batch_id` through to `DocumentCommitResult.batch_id` so bank-statement commits (source "Statement Import") also create batches.
- **Frontend:** `types.ts` adds `ImportBatch`, `ImportBatchRevertResult` + `batch_id` on `ImportCommitResult`/`DocumentCommitResult`; `ImportHistoryCard.tsx` (batch table: date, file, source badge, account, rows, Active/Reverted badge, two-step-confirm Revert with cancel; loading/empty/error states; `window`-free inline confirm matching the RecurringSchedulesCard pattern); `BankImportCard` gains an optional `onImported` callback; both Incomes/Payments Settings tabs bump an `importsNonce` (CSV commits, bank-statement commits, reverts) to remount the history card; helpers `batchDisplayName`/`batchSourceLabel`/`revertConfirmMessage`/`revertToastMessage` in `lib/imports.ts` + 6 vitest tests.
- **Tests:** 9 backend (auth on both routes; commit creates a linked batch with the right count; fully-duplicate commit creates no batch; revert deletes only that batch's rows and stamps `reverted_at`; revert twice → 400; unknown id → 404; reverted file re-imports cleanly; batch list newest first; bank-statement commit creates a `statement`-kind batch) + 6 frontend helper tests. All pre-existing import/document tests unchanged and green.
- **README:** route list entries + IA note (import history + undo under both import cards) + migration head reference `0008_import_batches`.
- **Gotchas found while building:** (1) the batch must be created AFTER the dedupe pass — creating it when `validated` is non-empty but everything duplicates leaves an empty batch and a non-null `batch_id`; (2) a fully-duplicate commit posts rows that all dedupe away (the request schema requires ≥1 row), so tests must post the preview's raw rows, not the filtered commit rows; (3) `DocumentCommitResult` gained a required field — `documents.test.ts` fixtures needed `batch_id: null`; (4) `_commit_bank`'s tuple return grew to 3 elements; every caller/destructure updated.

### 11.4a §11.4 shipped — implementation record

- **Route splitting (`frontend/src/App.tsx`):** the six page imports (`IncomesPage`, `InvestmentsPage`, `LoginPage`, `OverallPage`, `PaymentsPage`, `TaxPage`) became `lazy(() => import("@/pages/...").then((m) => ({ default: m.X })))` (named exports, no `any`). `<Suspense fallback={<LoadingState …/>}>` wraps both the logged-out `LoginPage` branch and the `<Routes>` tree; routes/auth guard/redirects unchanged. No test imports `App.tsx` directly, so vitest is unaffected.
- **Chunking (`frontend/vite.config.ts`):** added `build.rollupOptions.output.manualChunks` splitting node_modules into `ag-grid` (~1,065 kB raw / ~298 kB gzip — inherently large, the remaining >500 kB warning is expected) and `vendor` (react/react-dom/react-router/lucide-react/@radix-ui/sonner, ~427 kB raw / ~134 kB gzip). Result: entry chunk **361 kB → 52 kB** (gzip 16.8 kB); route chunks emitted lazily (LoginPage 3.7 kB, TaxPage 8.7 kB, IncomesPage 20.3 kB, PaymentsPage 20.3 kB, OverallPage 32.8 kB, InvestmentsPage 45.7 kB, plus shared scenarios 25 kB / RecurringSchedulesCard 42.9 kB / StatCard 4 kB / documents 4 kB chunks).
- **Component tests (+13 tests, 4 new files; no new deps — `@testing-library/react` was already installed):**
  - `components/grid/DataGrid.test.tsx` (2): custom + default empty-message overlays.
  - `components/common/CategoryBreakdown.test.tsx` (2): empty state; rows + share formatting (row assertions need `findByText` — AG Grid renders rows asynchronously).
  - `components/scenarios/ScenarioBar.test.tsx` (6): empty/loading states; chips render; apply fires; delete requires a second confirming click; error alert + Retry.
  - `components/imports/DocumentUploadCard.test.tsx` (3): every preview warning renders; repeated warning texts keep unique keys; no warnings → no alert. Mocks `@/lib/api` via `vi.mock`.
- **Gotchas found while building:** (1) jsdom's `File` has no `.text()` — tests stub it via `Object.defineProperty(file, "text", …)`; (2) the card reads the file asynchronously and enables Preview only when the "Loaded <name>" line appears — tests must `await waitFor(() => getByText("Loaded w2.txt"))` between `fireEvent.change` and the Preview click, otherwise the click lands on a disabled button; (3) `vi.mocked(api.post).mockReset()` in `beforeEach` clears the `vi.fn()` implementations from the mock factory in vitest 4 — drop it (per-test `mockResolvedValue` is enough); (4) AG Grid row text is async — use `findByText` for cell content; the empty overlay renders synchronously.
- **No backend changes; no README change needed** (build-output only). Verification: 179 backend / 179 frontend (14 files), tsc clean, build green.

### 11.5a §11.5 shipped — implementation record

- **Spec:** `specs/edited_fields_spec.md` (lead-approved 2026-12-20; split §11.5a editable fields / §11.5b TIN masking).
- **Contract:** `DocumentCommitRequest.fields: Optional[Dict[str, Any]]` — the full preview fields object, optionally edited. When provided, `commit_document` skips `_extract_fields` (the LLM) and validates via the new `_validate_edited_fields` (kind→`_KIND_FIELDS_MODELS` map; `model_validate` → same `_coerce_*`/`*_warnings` chain; missing key/bad value → `EditedFieldsError(DocumentPreviewError)` → **422** via the router's new catch). Everything else runs identically on both paths: `prepare_document_text` (page count, OCR warnings, fingerprint from raw/text), duplicate check, remote-LLM warning, `_tax1099_commit_warnings`, and `_commit_bank`'s dedupe/batch path (bank statements edit only `account` — rows grid stays read-only).
- **`commit_document` restructured:** it no longer calls `_build_preview`; the shared warning-building block (OCR/remote/duplicate) is inlined so both the LLM and edited paths use it. `DocumentPreviewError` stays 400; the new `EditedFieldsError` subclass maps to 422.
- **Frontend:** `lib/documents.ts` adds `editableKeysFor` (per-kind key lists; bank → `["account"]`), `editableFieldsFor` (flatten preview fields → raw strings), `commitFieldsFor` (trim; `""`→null; `tax_year`/`due_day` must be plain integers else null → client blocks commit; other values pass through as strings — the backend Decimal boundary is the final validator), and `maskTin` (last-4 reveal, ≤4 passthrough, empty → `—`). `DocumentUploadCard` renders the preview fields as an editable labelled form (one `Input` per key, `htmlFor`/`id`, form submit = commit); bank statements get an `account` input + read-only grid; the EIN/TIN row renders `MaskedTin` (Eye/EyeOff toggle, `aria-pressed`, resets with file state); invalid whole-number field shows an inline destructive hint and blocks the api call.
- **Tests:** 6 backend (edited commit persists + LLM skipped via a counting monkeypatch; warnings re-run on the edited path; missing key → 422; bank account-only edit + batch; edited 1099-DIV still cross-checks the ledger; `fields: null` regression re-extracts) + 8 frontend (2 `editableKeysFor`, 2 `editableFieldsFor`, 3 `commitFieldsFor`, 2 `maskTin`, 4 component tests: edit form renders / commit posts edited fields / invalid blocks commit / TIN mask-reveal toggle).
- **Gotchas found while building:** (1) the client-side validator intentionally only checks whole-number fields — a bad money string ("abc") passes the form and surfaces as a 422 from the backend Decimal boundary (component test asserts the whole-number path; the helper tests cover the money pass-through); (2) `vi.mock` call counts leak across tests in `DocumentUploadCard.test.tsx` (no `restoreMocks` config) — `previewedCard()` clears the mock after preview so per-test assertions are isolated; (3) the regression test for `fields: null` must patch `extract_structured` with `_fake_extract` — the counting wrapper's "original" is the real extractor, which fails with "LLM_HOST is not configured" in tests; (4) `maskTin("12-3456789")` → `"••••••6789"` (9 chars → 6 dots + last 4); the spec's `•••••789` example miscounted.
- **Verification:** 185 backend / 192 frontend (14 files), tsc clean, build green (entry 52 kB). README route list updated for the `fields` contract + editable form.

### 11.8a §11.8 shipped — implementation record

- **Schema:** `PaymentsSettings.budget_targets: Dict[str, Decimal] = {}` — validated by two field validators (before: trim keys, reject empty/duplicate keys, `_coerce_decimal` per value; after: reject negatives). Stored in the section settings JSON — **no migration**. New `BudgetStatusRow`/`BudgetStatusResponse` schemas.
- **Backend:** `sections.budget_status(db, months=3)` — trailing `months` calendar months (this month included, same window as `_category_baselines`), per-target-category actual = window total ÷ months (inactive months count zero, the mean-baseline convention), `delta = actual − target`, `over = delta > 0`, rows sorted by delta desc then category, totals quantized. Route `GET /api/payments/budget-status?months=3` (1..12, default 3; 400 on bad months; auth-gated).
- **Frontend:** `types.ts` — `budget_targets: Record<string, string>` + the two response shapes; `lib/budget.ts` (`budgetRowCopy` signed-delta copy, `budgetOverBadge`, `normalizeBudgetTargets`) + 5 vitest; `PaymentsSettingsTab` — a "Budget targets" card (category Select from the seeded payment categories + monthly-target Input + add/remove rows; validates non-negative ≤2-decimal targets; PUTs `budget_targets`; Reset clears rows); `PaymentsReportTab` — a "Budget vs actual" card (`BudgetStatusCard`: DataGrid Category/Target/Actual/Delta/Status with a signed-delta valueFormatter, totals row, over-budget warning badge; loading/empty "No budget targets set"/error states).
- **Tests:** 6 backend (auth; empty targets → no rows; settings round-trip + default `{}` + bad-payload 422s; target-vs-actual math with the mean convention; over-budget ordering; months bounds) + 5 frontend helper tests.
- **Gotchas found while building:** (1) the tracker validates transaction categories against the seeded list — test fixtures must use seeded categories (`Food & Dining`, `Housing`), not invented ones (`Groceries`, `Rent`); (2) an over-budget fixture must actually overrun after quantization (2000/3 = 666.67 is *under* a 1000 target — the fixture needed a 500 target to produce delta +166.67).
- **Verification:** 191 backend / 197 frontend (15 files), tsc clean, build green. README route list updated.

### 11.7a §11.7 shipped — implementation record

- **Backend:** new `api/services/alerts.py` — deterministic web-only feed, four fail-safe sources: `bill:{id}` (payment schedules due within `horizon_days`, default 14; `_next_occurrence_date` mirrors the calendar's whole-month offset/cadence/duration semantics using `sections_service._CADENCE_MONTHS` + `_month_day` so bills and the calendar never disagree), `dip:{month}` (overall cash-flow calendar entries with `balance_after < 0`, deduped per month), `drift:{section}` (`calibration_report` summary `mean_error_percent` over the 10% threshold, attribute access on the pydantic `CalibrationSummary`), `ocr:{id}` (committed `document_imports` whose `warnings` contain the low-OCR markers). Each source wrapped in try/except → `[]` on failure; feed sorted by severity order then key. Schemas `AlertSeverity`/`AlertItem`/`AlertsResponse`; route `GET /api/alerts?horizon_days=14` (1..90, auth-gated) on the sections router.
- **Frontend:** `types.ts` alert shapes; `lib/alerts.ts` (`severityBadge` copy+variant map, `formatAlertDueDate` em-dash fallback) + 3 vitest; `components/alerts/AlertsFeedCard.tsx` (severity badges, due-date column, refresh button, loading/empty "No alerts"/error states); rendered near the top of `OverallReportTab`.
- **Tests:** 8 backend (auth; empty feed; bill within horizon + far-future exclusion; horizon bounds 0/91 → 422; dip alert; drift >10% via capture+actual; OCR alert from a seeded `DocumentImport`; sorting + fail-safe with a monkeypatched raising calendar) + 3 frontend helper tests.
- **Gotchas found while building:** (1) the edit inserting the alert schemas matched a *second* `class CalibrationResponse`-adjacent spot and silently dropped `metric`/`entries`/`summary` from `CalibrationResponse` — caught by the existing calibration test (`KeyError: 'metric'`); always re-check the anchor class after a schemas.py insertion; (2) `calibration_report` returns the summary as a pydantic model, not a dict — attribute access, not `["mean_error_percent"]`; (3) test fixtures for schedules must use seeded categories (`Housing`, `Debt Payments`, `Salary`) — same trap as §11.8.
- **Verification:** 199 backend / 200 frontend (16 files), tsc clean, build green. README route list updated.

### 11.6a §11.6 shipped — implementation record

- **Backend (`api/services/tax.py`):** `safe_harbor(db, tax_rate, today)` — withheld = sum of `box2_federal_withheld` across the year's `tax_documents` (W-2 Box 2 and 1099-INT Box 4 / 1099-DIV Box 7 all persist into box 2 via `_TAX1099_BOX_MAP`); `paid_to_date` adds the withholding to every passed-due quarter's `estimated_tax` (reuses `investments_tax`); target = `0.90 × estimated_tax_total` (`SAFE_HARBOR_FRACTION`); `status` on_track/short + floored shortfall. `wash_sale_calendar(db, today)` — locks grouped into Monday-anchored weeks (`unlock - timedelta(days=weekday)`), weeks sorted ascending, expired locks kept with `days_remaining: 0`/`active: false` (same convention as `investments_tax`), `next_unlock` = earliest active lock. `tax_package_csv(db, tax_rate, today)` — tax-document rows (year/issuer/form + boxes 1/2/3) then one `ledger_totals` row per year (realized_pnl/dividends/estimated_tax); `_box_text` renders nullable boxes. Schemas `TaxSafeHarborResponse`, `TaxWashLockCalendarEntry`, `TaxWashCalendarWeek`, `TaxWashCalendarResponse`; routes `GET /api/tax/safe-harbor`, `/api/tax/wash-calendar`, `/api/tax/package.csv` (text/csv + Content-Disposition) on the sections router, all using `_investments_tax_rate(db)` so the rate matches the Tax tab.
- **Frontend:** `types.ts` — `TaxSafeHarbor`, `TaxWashLockCalendarEntry` (type alias of `TaxWashLockView`), `TaxWashCalendarWeek`, `TaxWashCalendar`; `lib/tax.ts` (`safeHarborStatusBadge`, `washCalendarWeeks`) + 4 vitest; `TaxTab.tsx` — a **Safe harbor** card (`SafeHarborCard`: status badge + shortfall line, 4 StatCards withheld/paid-to-date/target/estimated, loading/error/refresh), a **Wash-sale calendar** card replacing the flat wash-locks grid (per-week sections with lock-count badges + a next-unlock badge; the lock grid columns are shared with the flat view via the type alias), and a **Tax package** download button (`/api/tax/package.csv`).
- **Tests:** 7 backend (safe-harbor auth; on_track via withholding across W-2+1099 with decimal-string assertions; empty + short/passed-quarter math against the live quarters payload; wash-calendar auth; week grouping + Monday anchor + expired convention + next_unlock; empty calendar; package CSV header/row counts/box cells/ledger row) + 4 frontend helper tests.
- **Gotchas found while building:** (1) the frontend type names are `TaxSafeHarbor`/`TaxWashCalendar` (no `*Response` suffix — matching the `InvestmentsTax` convention), unlike the backend schema names; (2) reusing `ColDef<TaxWashLockView>` for the calendar grid needs the two lock types to be the same type — `TaxWashLockCalendarEntry` is now a type alias of `TaxWashLockView` (a plain double-cast was caught in review); (3) `Box 4/7` of the 1099s land in `box2_federal_withheld` by design (`_TAX1099_BOX_MAP`) — one sum covers every form.
- **Verification:** 206 backend / 204 frontend (17 files), tsc clean, build green. README route list + tax-center section updated.

### 11.9a §11.9 shipped — implementation record

- **Backend:** `documents.mortgage_payoff_plan(statement, *, extra_principal, months)` — month-by-month Decimal amortization: `monthly_rate = rate/100/12` quantized to 12 dp (the rate is not money), `interest = balance × monthly_rate`, `principal = payment + extra − interest` floored at 0 (interest-only months flagged once via a warning), final-month principal clamped to the remaining balance so payoff never overshoots; stops early on `balance ≤ 0` recording `payoff_month`. Anchor month = `statement_date` month else the current month (the schedule-suggestion convention); month labels = anchor + step index. ValueError on missing/non-positive balance or payment, missing/negative rate, negative extra, months outside 1..600; a truncated horizon appends a "not paid off within the horizon" warning. Constants `MORTGAGE_PLANNER_MAX_MONTHS = 600`, `MORTGAGE_PLANNER_DEFAULT_MONTHS = 360`. Schemas `MortgagePlannerPoint`/`MortgagePlannerResponse`; route `GET /api/documents/payments/mortgage-planner?statement_id=&extra_principal=&months=` (404 unknown statement, 400 bad inputs, 422 months bounds).
- **Frontend:** `types.ts` planner shapes; `lib/mortgage.ts` (`plannerSummaryCopy`, `plannerPointRows`, `isValidExtraPrincipal`) + 5 vitest; `components/mortgage/MortgagePlannerCard.tsx` — statement Select (lender · loan · balance-left labels), extra-principal + horizon inputs with client validation, result StatCards (payoff month, total interest/principal, scheduled payment), warning banners, schedule DataGrid, loading/empty ("No mortgage statements committed")/error states; rendered in Payments Settings under `MortgageSummaryCard`, remounted with the same `documentsNonce` so new statements refresh it.
- **Tests:** 8 backend (auth; 404 unknown; classic-loan amortization — $200k @ 6% / $1,199.10 pays off 2056-01 in 361 steps with first/last-point + totals reconciliation + decimal-string assertions; extra-principal shortens the payoff and cuts total interest; interest-only month warning; zero-rate pure-principal payoff; missing balance/payment/rate + negative/bad extra → 400; 12-month truncation + 601 → 422) + 5 frontend helper tests.
- **Gotchas found while building:** (1) a zero Decimal quantizes to `0E-12`, which serializes as `"0E-12"` — compare with `Decimal(...)` equality in tests, not the string; (2) `MortgageStatement.interest_rate_percent` is `DecimalText`, so the test seed helper must accept `Optional[str]` and skip `Decimal(None)`; (3) the route lives under `/api/documents/payments/mortgage-planner` (the documents router's prefix), not `/api/payments/...` — the spec's `/api/payments/mortgage-planner` was adjusted at implementation.
- **Verification:** 214 backend / 209 frontend (18 files), tsc clean, build green. README route list updated.

---

## 1. Non-negotiable engineering rules

From `AGENTS.md`, `README.md`, `.opencode/rules/*.md`:

1. **Money is exact.** All currency, share counts, prices, and tax math use `decimal.Decimal` with `ROUND_HALF_UP` (Python) and decimal strings / BigInt cents (frontend). Never `float` for money. API payloads carry money as **decimal strings**; Pydantic `_strict_decimal` rejects JSON floats; scenario payloads reject nested floats (`_reject_json_floats`, 422). On Postgres, money columns are `NUMERIC(18,2)`, shares `NUMERIC(28,9)`; SQLite tests store them as TEXT.
2. **`core/` air-gap (AST-tested).** `core/` must never import `ai`, `ollama`, `httpx`, `requests`, or `edgar`. Deterministic Python only.
3. **Paper vs live isolation.** `ALPACA_PAPER=true` uses `data/paper_ledger.db` + `virtual_cap`; `ALPACA_PAPER=false` uses `data/live_ledger.db`. The web app's Postgres store is separate; the scheduled runner (`runner.py --use-app-db`) operates on the same Postgres ledger and honors `kv_state.trading_mode` (`paper|live|off`).
4. **AI fail-safe.** omlx calls use Pydantic `model_json_schema()`, `temperature=0.0`, and default to `VETO` on timeout/connection/validation failure. The LLM is the **omlx server on m4-max** (Tailscale `100.92.57.68:11434`, model `Qwen4-35B-A3B-Uncensored-oQ4e-mtp`, key via `LLM_API_KEY`) — not Ollama; the `OLLAMA_HOST`/`host.docker.internal` fallbacks in compose/deploy are legacy.
5. **Tax/ledger formulas.** `tax_escrow = max(0, net_taxable × tax_rate)`; `safe_to_pocket = max(0, net_taxable − tax_escrow − payouts)`; a realized loss starts a 31-day IRS wash-sale lockout. Default `tax_rate = 0.27` (federal + Georgia).
6. **Schema changes = Alembic revision** for Postgres (`alembic/versions/`, `alembic revision --autogenerate -m "..."`), and `tests/test_migrations.py` must stay green (it asserts the head revision and ORM↔migration parity). SQLite/tests still use `create_all`. Legacy DBs are stamped at `0001_baseline` then upgraded to head (`0002_named_scenarios`).
7. **IA contract.** Report tabs are read-only summaries; Settings tabs own entry/edit forms; Forecast tabs are playgrounds (sliders/levers, saved-plan-vs-what-if in ONE chart + ONE timeline per section). All grids are AG Grid Community. Details in `specs/tab_separation_design.md` and README.
8. **Workflow.** Load the `fullstack-guardian` skill before coding; inspect before editing; keep edits surgical; verify with backend pytest + frontend `tsc`/vitest/`npm run build` until green before committing. Never silence type errors or leave TODOs.

---

## 2. Verification commands (what "green" means)

As of `dff0e1b` (§12.2 shipped + omlx-on-m4-max LLM ops fix):

| Check | Command | Result |
| --- | --- | --- |
| Backend tests | `python -m pytest tests/ -q` | **241 passed** |
| Frontend typecheck | `cd frontend && npx tsc --noEmit` | clean |
| Frontend tests | `cd frontend && npx vitest run` | **320 passed**, 24 files |
| Frontend prod build | `cd frontend && npm run build` | ok (Vite warns on >500 kB chunk; expected; lazy `ImportsPage` chunk 45 kB) |

Notes:
- A throwaway venv was used at `/private/var/folders/rb/phywhcrx2f3bgyzjpvf2p7h00000gn/T/opencode/ma-venv` (may be gone). Recreate with:
  ```sh
  python3 -m venv /tmp/ma-venv && /tmp/ma-venv/bin/pip install -r requirements.txt pytest
  /tmp/ma-venv/bin/python -m pytest tests/ -q
  ```
- `requirements.txt` does not include `pytest`; install it explicitly.
- `npm run build` already runs `tsc --noEmit` first.
- Backend API tests bootstrap env vars at module import (`DATABASE_URL=sqlite+pysqlite:///:memory:`, auth hash, session secret, `CONFIG_PATH`) **before** importing the app — copy the pattern from `tests/test_api_tax.py` / `tests/test_api_scenarios.py`.

---

## 3. How shipping works

1. Commit on `main`, `git push origin main`.
2. GitHub Actions (`.github/workflows/ci.yml`) runs: frontend build → backend pytest → frontend vitest → docker build; then on `main` publishes `ghcr.io/anbessawe/micro-allocator:<short-sha|sha|latest>`, then deploys over Tailscale SSH to `meeks@100.70.66.15` (`wsl -d Ubuntu`), which resets `~/micro-allocator` to `origin/main`, rewrites `.env`, and runs `docker compose -f docker-compose.prod.yml pull/up`. If the optional `GHCR_TOKEN` secret is absent, the host falls back to building.
3. Watch / confirm with `gh run watch <run-id> --exit-status`.
4. Production smoke check:
   ```sh
   curl -sS https://money.cascadeplanner.com/api/health          # {"status":"ok","mode":"paper"}
   # authenticated routes must return 401 unauthenticated:
   curl -sS -o /dev/null -w "%{http_code}\n" https://money.cascadeplanner.com/api/investments/tax
   curl -sS -o /dev/null -w "%{http_code}\n" https://money.cascadeplanner.com/api/scenarios
   ```
5. Containers: `micro-allocator-web-1`, `-scheduler-1`, `-postgres-1`. The web container runs `alembic upgrade head` on startup under a Postgres advisory lock. Migration history (head today = `0008_import_batches`): `0003_bank_imports` (`merchant_rules` + `transactions.import_hash`), `0004_schedule_cadence` (`recurring_entries.cadence`), `0005_calibration_snapshots` (`forecast_snapshots`), `0006_document_extraction` (`document_imports`, `tax_documents`, `mortgage_statements`), `0007_tax_documents_form_type` (unique `(tax_year, issuer, form_type)`), `0008_import_batches` (`import_batches` + `transactions.import_batch_id`; §11.3 shipped).

---

## 4. Code map

### Backend (`api/`)
- `api/main.py` — FastAPI app, routers (sections, scenarios, tracker, imports, documents, dashboard, auth), serves `frontend/dist`.
- `api/models.py` — ORM: `Transaction`, `FinancialCategory`, `MerchantRule`, `AppSetting`, `RecurringEntry`, `NamedScenario`, `ForecastSnapshot`, `TaxDocument`, `MortgageStatement`, `DocumentImport`, ledger/positions/wash locks/kv_state.
- `api/schemas.py` — Pydantic models; strict decimal coercion; `InvestmentsTaxResponse`, `CategoryBaselineResponse`, `NamedScenarioCreate/Update/Response` (+ scenario validation helpers at ~989–1028); settings models (`OverallSettings`, `InvestmentsSettings`, …).
- `api/routers/sections.py` — section report/forecast/settings routes, category baselines, tax endpoints, forecast preview routes.
- `api/routers/scenarios.py` — `/api/scenarios` CRUD.
- `api/routers/tracker.py`, `api/routers/dashboard.py` — tracker transactions/categories/recurring/child-support, dashboard/trading.
- `api/services/sections.py` — the forecast engine (all deterministic Decimal math):
  - settings: `get_section_settings` (87), `save_section_settings` (103), `_apply_overrides` (120), `effective_investment_config` (142)
  - reporting/baselines: `_median` (388), `_category_baselines` (399), `overall_report` (506), `income_report` (1098), `payment_report` (1138)
  - forecasting: `_forecast_series` (599), `_project_months` (627), `_month_offset` (641), `_schedule_values` (646), `_apply_growth` (665), `income_forecast` (679), `payment_forecast` (736), `investment_forecast` (793), `investment_forecast_scenarios` (876), `overall_forecast` (938), `overall_scenario` (995)
  - constants: `OUTLIER_MEDIAN_MULTIPLE = 2`, `CATEGORY_BASELINE_MONTHS = 3`, `_SCENARIO_SPREAD` (`-0.02`, `0.00`, `+0.02`)
- `api/services/tax.py` — tax aggregation (`investments_tax`) + `tax_summary_csv`.
- `api/services/scenarios.py` — named-scenario list/get/create/update/delete; `MAX_SCENARIOS_PER_SECTION = 25` (raises `ScenarioLimitError` → 400); duplicate name per section (case-insensitive) raises `ScenarioConflictError` → 409. Payload/name validation lives in `api/schemas.py`: `SCENARIO_NAME_MAX_LENGTH = 80`, `SCENARIO_PAYLOAD_MAX_BYTES = 8192`, `_validate_scenario_name`, `_validate_scenario_payload`, `_reject_json_floats`.
- `api/services/ledger.py`, `api/services/tracker.py`.
- `api/services/imports.py` — CSV bank import parser + commit/dedupe (`preview_import`, `commit_import`, `import_hash`), merchant rule CRUD, and the §12.1 bank-category resolution (`normalize_category_label` / `squash_label` / `category_alias_key`, `resolve_bank_category`, the kv_state `bank_category_aliases` store `list/get/set/delete_category_alias`); router `api/routers/imports.py` mounted at `/api/imports` (also `GET/POST /api/imports/aliases`, `DELETE /api/imports/aliases/{key}`). Design: `specs/csv_bank_import_design.md`; §12.1: `specs/bank_category_mapping_spec.md`.
- `api/services/documents.py` — §8.2 document pipeline: preview/commit (`preview_document`, `commit_document`), PDF text triage (`extract_pdf_text`), Ghostscript+Tesseract OCR (`ocr_pdf_pages`, `_parse_tesseract_tsv_confidence`, `MAX_PDF_PAGES = 25`), LLM extraction bridge (`_extract_fields`), deterministic coercion/warnings (`_coerce_*`, `*_warnings`), bank bridge (`_bank_bridge_csv`, `_commit_bank`), tax upserts, mortgage commit + `mortgage_schedule_suggestion`; router `api/routers/documents.py` mounted at `/api/documents`.
- `ai/extract.py` — OpenAI-compatible LLM structured extraction (`extract_structured(prompt, schema_model, context=..., model=..., timeout=...)`, stdlib `urllib`, `NUM_CTX = 8192`, `MAX_CONTEXT_CHARS = 24_000`, temperature 0.0, fail-safe error result). Never imported by `core/`.
- `api/migrations.py` — runs Alembic upgrade at startup (stamps legacy DBs at `0001_baseline`).
- `alembic/versions/0001_baseline_baseline_schema.py` … `0008_import_batches.py` (head; see §3 for what each adds; `0007`/`0008` need `op.batch_alter_table` for SQLite).
- `core/`, `engines/`, `ai/`, `ops/`, `runner.py` — deterministic engine + scanner/runner/security. `ai/gate.py` is the existing OpenAI-compatible LLM client pattern (stdlib `urllib` to `LLM_HOST`, Pydantic `model_json_schema()`, `temperature=0.0`, fail-safe) to copy for future `ai/extract.py`. `ops/config.py` defaults `llm_model` (`Qwen4-35B-A3B-Uncensored-oQ4e-mtp`); prod `LLM_HOST` is the **omlx server on m4-max** (`http://100.92.57.68:11434` over the tailnet, `LLM_API_KEY` from m4's `~/.omlx/settings.json` `auth.api_key`); the `host.docker.internal:11434` default in compose/deploy is a legacy fallback (no Ollama runs in prod). Tests: `tests/test_migrations.py`, `tests/test_core.py`, `tests/test_engines.py`, `tests/test_gate.py`, `tests/test_runner.py`, etc.

### Frontend (`frontend/src/`)
- `App.tsx` routes; `pages/InvestmentsPage.tsx` (+ `pages/investments/{InvestmentsReportTab,InvestmentsForecastTab,InvestmentsSettingsTab}.tsx`); same per-tab split for `incomes/`, `payments/`, `overall/`. Tax lives in `pages/TaxPage.tsx` + `pages/tax/TaxTab.tsx` (its own section at `/tax`).
- `components/charts/ForecastPlaygroundCard.tsx` — the unified playground: category sliders (seeded from baselines with Mean/Median + outlier toggle), `globalLevers`, `extraControls`, `overlays`, `scenarios`, `onSave`/`saveBusy`/`isDirty`/`onResetAll`, one `MultiLineChart` + `TimelineSlider`, collapsed table.
- `components/imports/` — §12.2 hub: `ImportsInbox.tsx` (the queue owner: folder scan + drag-drop, merge-on-scan, sequential preview runner, per-item commits, "Commit all clean" with unedited fields); `lib/importQueue.ts` (pure scan/queue contract + `QueueItem` types); `DocumentImportItem.tsx` / `CsvImportItem.tsx` (controlled review UIs; the CSV item reuses `CategoryMappingPanel` and POSTs create/alias itself); `MerchantRulesCard.tsx` (merchant rules, used by the hub's Rules tab); `DocumentImportsHistoryCard.tsx` (all-kinds document audit); `CategoryMappingPanel.tsx` — the §12.1 new-bank-category + needs-review resolution UI (reusable; the hub reuses it); `BankCategoryAliasesCard.tsx` — persisted bank-label → category mappings with per-row delete (`reloadNonce` refresh; the hub's Rules tab does NOT render it — aliases are edited from the CSV item's mapping panel); `ImportHistoryCard.tsx` (import batches + revert). `components/mortgage/MortgageSummaryCard.tsx` — the latest-mortgage-statement summary (moved out of the deleted `DocumentUploadCard`; seeds a recurring schedule). `pages/ImportsPage.tsx` + `pages/imports/{ImportsInboxTab,ImportsHistoryTab,ImportsRulesTab}.tsx`.
- `lib/documents.ts` — document display helpers (`fileToBase64`, `kindLabel`, `w2FieldRows`, `tax1099FieldRows`, `mortgageFieldRows`, `mortgageSummaryRows`, `bankRows`, `describeCommit`, `totalWithholding`, `editableKeysFor`, `editableFieldsFor`, `commitFieldsFor`, `maskTin`) + `lib/imports.ts` CSV helpers (`buildCommitRows`, `fallbackRows`, `invalidRows`, `newCategoryRows`, `newCategoryGroups`, `rowStatus`, `categorySourceLabel`, `categorySourceBadgeVariant`, `rowStatusBadgeVariant`, `rowStatusLabel`, `categoryNameKey`, `categoryNameExists`, `importSummary`, the batch-revert copy helpers) + `lib/imports.test.ts`.
- `components/charts/MultiLineChart.tsx` — generic SVG multi-line chart (converts decimal strings to JS Number for geometry/display only, never for money math).
- `components/scenarios/ScenarioBar.tsx` — Saved scenarios save/apply/delete UI.
- `components/recurring/{RecurringSchedulesCard,ScenarioScheduleEditor}.tsx` — saved + what-if schedule editors.
- `components/common/{StatCard,CategoryBreakdown,PeriodSelect,States}.tsx`, `components/grid/DataGrid.tsx`, `components/section/SectionTabs.tsx`.
- `lib/format.ts` — money formatting/parsing helpers (`formatMoney`, `formatSignedMoney`, `formatPercent`, `addMoneyStrings`, `decimalToScaled`, validators); BigInt cents.
- `lib/baselines.ts` — `categoryBaselinesUrl` (appends `method`/`exclude_outliers` only when non-default).
- `lib/scenarios.ts` — `SCENARIO_PAYLOAD_VERSION = 1`, `buildScenarioPayload`/`parseScenarioPayload`/`scenarioIdFromParam`/`scenarioString`/`useNamedScenarios`/`toScenarioControls`.
- `lib/api.ts`, `lib/hooks.ts` (`useAsyncData`), `types.ts`.
- Tests: `lib/{format,baselines,scenarios}.test.ts`, `components/forms/SliderField.test.tsx`; setup in `test/`.

---

## 5. Contracts shipped in `946e45e` (don't break)

### 5.1 Investments Tax Center
- `GET /api/investments/tax` → `InvestmentsTaxResponse`; `GET /api/investments/tax/export.csv` → CSV.
- Aggregates ledger `SELL`/`DIVIDEND`/`PAYOUT` by calendar year; uses the **persisted Investments `tax_rate`** (`_investments_tax_rate` in `api/routers/sections.py`) so the tab matches forecasts.
- `net_taxable = realized_pnl + dividends`; `estimated_tax = max(0, net_taxable × tax_rate)`.
- Quarterly estimates cover the current tax year with due dates Apr 15 / Jun 15 / Sep 15 / Jan 15 (next year).
- Wash locks expose remaining days; `days_remaining = 0` stays active through the unlock date.
- Tab at `/tax` (`TaxTab.tsx` in `frontend/src/pages/tax/`, wired via `TaxPage.tsx` — Tax became its own section with a nav item; it is no longer an Investments tab); custom `rateToPercentLabel` string-shift (does not use the buggy `formatPercent`).

### 5.2 Robust category baselines
- `GET /api/{incomes,payments,overall}/category-baselines` accept `method=mean|median` and `exclude_outliers=true|false`.
- Outlier rule: drop monthly category amounts above `2 ×` the category median when the category has ≥ 3 active months.
- Defaults (`method=mean`, `exclude_outliers=false`) produce a URL **identical** to the plain path (the helper omits default params).
- Playground card UI: Mean/Median segmented control + "Exclude one-off outliers" checkbox; toggling refetches, reseeds sliders, shows method hint.

### 5.3 Named scenarios
- Table `named_scenarios` (migration `0002_named_scenarios`), unique `(section, name)`, sections are exactly `investments|incomes|payments|overall`.
- `GET /api/scenarios[?section=]`, `POST /api/scenarios`, `PUT /api/scenarios/{id}`, `DELETE /api/scenarios/{id}`; 409 on duplicate name (case-insensitive per section), 404 unknown id, 422 validation errors, 400 for >25 per section / bad update body.
- Stored payload is versioned JSON: `{version: 1, section, scenario: {...}, levers: {category: amountString}}`; max 8192 bytes; no JSON floats anywhere nested; levers must be string→string.
- Per-page `applyScenario` owns validation (`validateScenario` / `validateIncomeScenario` / `validatePaymentScenario`, or months check for overall) and updates page state; the card receives lever overrides via `appliedToken`/`appliedLevers`.
- Applying sets `?scenario=<id>` in the URL; on load the hook restores it; section mismatch/malformed payload is rejected with a toast.
- "Save assumptions" in the playground opens an in-card baseline→what-if delta confirmation before persisting; category levers are **not** persisted by Save assumptions (use Save scenario).
- Scenario state field shapes (all values are strings):
  - investments: `months, expected_annual_return, monthly_deposit, tax_rate, contribution_months`
  - incomes: `months, history_months, monthly_growth_percent, recurring_monthly_income, schedules[]`
  - payments: `months, history_months, monthly_inflation_percent, recurring_monthly_payments, schedules[]`
  - overall: `months`
  - schedule rows: `{key, label, amount, start_date, duration_months}`
- Scenario wiring is present in all four forecast tabs: `InvestmentsForecastTab.tsx`, `IncomesForecastTab.tsx`, `PaymentsForecastTab.tsx`, `OverallForecastTab.tsx` (the latter passes `scenarios` through `OverallPlaygroundCard`).

---

### 5.4 CSV bank importer (foundation for document ingestion)

- `POST /api/imports/preview` — `{csv_text, account?, mapping?}` → parsed rows with
  `category`, `category_source` (`bank|rule|fallback`), `duplicate`, `errors`,
  resolved `mapping`, counts (`total_rows`, `valid_rows`, `duplicate_rows`,
  `invalid_rows`) and `warnings`. Read-only.
- `POST /api/imports/commit` — `{account?, filename?, rows[]}` → 201
  `{imported, skipped_duplicates, transaction_ids, skipped_lines, batch_id}`; validates
  category existence and sign rules, inserts in one transaction, sets
  `source="CSV Import"` and `notes="Imported from <filename>"` (unless row notes).
  Every commit that inserts rows also records an `ImportBatch` (migration
  `0008_import_batches`) and links the rows via `transactions.import_batch_id`;
  a fully-duplicate commit inserts nothing and creates no batch (`batch_id` null).
- `GET /api/imports/batches`, `POST /api/imports/batches/{id}/revert` —
  import history (newest first) and undo: revert deletes the batch's tracker
  transactions (never ledger rows), stamps `reverted_at`, returns
  `{batch_id, reverted}`; 404 unknown batch, 400 already reverted. After a
  revert the same file re-imports cleanly. Bank-statement document commits go
  through the same path (`source="Statement Import"`, `source_kind="statement"`)
  and surface `batch_id` on `DocumentCommitResult`.
- `GET/POST /api/imports/rules`, `PUT/DELETE /api/imports/rules/{id}` —
  `merchant_rules` (`pattern` normalized lowercase unique, `category`, `priority`);
  duplicate pattern → 409, unknown category → 400.
- Parsing: CSV ≤ 2,000,000 chars and ≤ 5,000 rows; header auto-detect for date
  / description / amount or debit+credit / optional category (US month-first
  dates, `$`/commas/parentheses handled); explicit `mapping` overrides.
- Dedupe: `import_hash = sha256(account|ISO date|amount 2dp|collapsed description)`
  stored on `transactions.import_hash` (non-unique index). Duplicate detection is
  multiset-based: a row is skipped when its occurrence index within the request
  is below the number of already-imported rows with the same hash, so identical
  same-day charges still import once and re-uploading a file skips all of them.
- Category suggestion order (§12.1): bank label via alias → normalized/squashed
  exact match → sign-compatible token-subset close match → merchant rule
  (priority desc, then longest pattern) → **propose a new category** named after
  the bank label (`category_source == "new"`, needs a create/map/override
  decision before commit) → `Other Income`/`Other Expenses` sign fallback
  (rows with no bank category). Aliases persist in `kv_state` under
  `bank_category_aliases`; `POST /api/tracker/categories` creates a category
  (409 on a trimmed/collapsed/lowercased duplicate). See §12.1a.
- Frontend: `components/imports/BankImportCard.tsx` (upload CSV → preview →
  summary/warnings → grid → `CategoryMappingPanel` (new bank categories +
  needs-review selects) → invalid rows → commit; includes merchant-rule
  management; optional `onImported` / `onAliasChanged` callbacks) wired into
  Incomes Settings and Payments Settings, with
  `components/imports/BankCategoryAliasesCard.tsx` (persisted bank-label
  mappings, per-row delete) under it; pure helpers in
  `lib/imports.ts` + `lib/imports.test.ts`. Import history:
  `components/imports/ImportHistoryCard.tsx` (batch table with two-step-confirm
  Revert, reverted badge, loading/empty/error states) rendered under the import
  cards in both Settings tabs and refreshed via an `importsNonce` remount
  (bumped by CSV commits, bank-statement commits and reverts); helpers
  `batchDisplayName`/`batchSourceLabel`/`revertConfirmMessage`/`revertToastMessage`
  in `lib/imports.ts` (+ vitest).
  `GET /api/imports/preview` 404s — the route is POST-only (a plain curl
  smoke check of that path will always show 404).

---

## 6. Gotchas / known quirks

- **`InvestmentsSettings.splits`** must include all four buckets (`core`, `radar`, `shield`, `income`) summing to 1; the default was fixed to include `"income": "0.00"` (a GET→PUT defaults round-trip used to 422). Don't drop it.
- **`formatPercent` has two behaviors.** Numbers → `toFixed(1)` (rounded, 1 decimal); decimal strings → integer string-shift truncation at 2 decimals (not rounding) — existing tests encode both. The Tax tab deliberately uses its own `rateToPercentLabel`. If you touch `formatPercent`, update tests and all call sites knowingly.
- **No JSON floats for money.** Pydantic schemas use strict decimal coercion; scenario payloads use `_reject_json_floats`. The frontend `MultiLineChart` converts decimal strings to JS `Number` for SVG geometry only — that's display, not money math.
- **Uploads are pure JSON, not multipart.** CSV imports send `{csv_text, ...}` (browser `File.text()`); document uploads send `{text}` or `{raw_base64}` (PDFs base64-encoded client-side). No `UploadFile` / `python-multipart` anywhere — keep it that way unless the lead approves adding multipart.
- **Commit payload `filename`.** `BankImportCard` sends `filename ?? ""` because the backend field defaults to `""`; the backend renders `"Imported from CSV"` when no filename is given.
- **Category levers vs assumptions.** Save assumptions persists the section settings; category lever overrides only persist via named scenarios.
- **Scenario apply path.** `useNamedScenarios` calls the page callback (`applyScenario`); on success it applies `appliedLevers` into the card (keyed by `appliedToken`). When adding scenario fields, update: page state, build/validate functions, and the defensive key checks in each `applyScenario`.
- **Recurring schedules now support cadence.** `recurring_entries.cadence` is one of `monthly` (default) | `quarterly` | `annual` | `one_time` (migration `0004_schedule_cadence`; `tests/test_migrations.py` asserts that head). Occurrence math lives in `api/services/sections.py::_occurrence_offsets`, which returns `(label_index, months_from_start)` pairs — `label_index` buckets into the forecast array, `months_from_start` is what `duration_months` must be compared against (a schedule starting mid-horizon still pays on its first month). Scenario rows carry `cadence` optionally (omitted = `monthly`, the backend default); legacy named scenarios saved before cadence existed default to `monthly` on apply in both forecast tabs.
- **`_forecast_series`** computes the saved income/payment base from the trailing `history_months` **mean**; item #4 shipped: forecast endpoints accept `baseline_method=mean|median` and `baseline_exclude_outliers`, and when the history-basis fallback is used (no schedules, no override) the base is recomputed from the same 3-month `_category_baselines` window the playground levers seed from.
- **Overall forecast** chains income/payments/investments with `projected_net_worth = investment value + cumulative net cash flow`. Items #2 and #3 shipped: `OverallSettings.starting_cash` adds `projected_cash_balance` / `lowest_cash_balance` / `lowest_cash_month`; `OverallSettings.sweep_surplus` feeds each month's non-negative surplus into `investment_forecast(sweep_amounts=...)` and removes the swept total from cash and the cash side of net worth (no double count).
- **Alembic test parity.** `tests/test_migrations.py` asserts head revision == `0008_import_batches` today (line ~63); every new migration must update that assertion and keep model↔migration parity. Migrations `0007`/`0008` needed `op.batch_alter_table` because SQLite cannot drop a named constraint (and for the column/FK add) — assume batch mode whenever altering existing constraints/columns.
- **Subagent/non-interactive shells** don't have the temp venv on PATH; always invoke the venv python explicitly or recreate it (see §2).
- **OCR is Ghostscript + Tesseract and degrade-safe by design.** `ocr_pdf_pages` writes the PDF into a tempdir, runs `gs -q -dSAFER -dBATCH -dNOPAUSE -sDEVICE=pnggray -r300 -dLastPage=26 -sOutputFile=page-%04d.png`, then per page runs `tesseract <png> <base> -l eng txt tsv`; `_parse_tesseract_tsv_confidence` averages Tesseract level-5 word `conf` values (0-100, Decimal mean; layout rows with `conf = -1` are ignored) to produce per-page `Optional[float]`. The whole step fails safe to `([], [])`; PDFs over `MAX_PDF_PAGES = 25` are rejected with a 400 in `prepare_document_text`. The prod image installs `ghostscript`, `tesseract-ocr`, `tesseract-ocr-eng`; a dev Mac has none, so real OCR degrades locally — tests monkeypatch `documents_service.subprocess.run` with a fake that writes `page-0001.png` + `.txt`/`.tsv` outputs (see `test_ocr_pdf_pages_rasterizes_and_parses_tesseract`). No `ocrmypdf` / `qpdf` remains in requirements, Dockerfile or code.
- **`LLM_HOST` guard is warn-only.** `llm_host_is_local()` treats an UNSET host as local (extraction fails safe to a VETO anyway) and matches substring markers (`localhost`, `127.0.0.1`, `0.0.0.0`, `::1`, `host.docker.internal`, `.internal`, `.lan`, `100.` — the Tailscale CGNAT range, because prod's omlx server runs on m4-max at `100.92.57.68:11434`). Prod's `LLM_HOST=http://100.92.57.68:11434` is on the local list. Tests monkeypatch `LLM_HOST` env + `ai_extract.extract_structured`; nothing in the suite calls the real OCR binary or LLM.

---

## 7. Immediate roadmap — forecast improvements ("all of them")

The user asked what would help forecasts; the list below was proposed and the user said **"all of them"**. Effort tags are rough (S/M/L). Progress: **#1 (cadence/one-offs) is done** — live in prod behind migration `0004_schedule_cadence`; the tree was at `7384f69` + the cadence slice when this was written.

### Tier 1 — Modeling realism

1. **One-off & non-monthly planned items (cadence on recurring schedules).** ✅ **Done.** Added `cadence` (`monthly | quarterly | annual | one_time`, default `monthly`) to `recurring_entries` + migration `0004_schedule_cadence`; tracker create/update/list round-trip it; `_occurrence_offsets`/`_schedule_values` apply it (occurrences at month-offsets 1/3/12 from `start_date`, one-time pays only on its start month, `duration_months` still cuts off occurrences measured from the schedule's own start month). Scenario rows accept optional `cadence`; both settings editors and both forecast scenario editors have cadence selects; legacy named scenarios default to `monthly` on apply. Touches: `api/models.py`, `api/schemas.py`, `api/services/tracker.py`, `api/routers/tracker.py`, `api/services/sections.py`, `RecurringSchedulesCard.tsx`, `ScenarioScheduleEditor.tsx`, both forecast tabs, `lib/format.ts` (`CADENCE_VALUES`/`CADENCE_LABELS`/`isCadenceValue`). **Effort: M.**
2. **Liquid-cash runway in Overall.** ✅ **Done.** `OverallSettings.starting_cash` (persisted in `section:overall` settings JSON — no migration needed; default `0.00`, any sign, strict decimal). `overall_forecast` adds `projected_cash_balance` per point (`starting_cash + cumulative_net_cash_flow`) plus response-level `starting_cash`, `lowest_cash_balance`, `lowest_cash_month` (`null` when never below starting cash); `overall_scenario` computes the same balance for the what-if curve and returns `starting_cash`. `OverallSettingsTab.tsx` gains a Starting cash field; `OverallForecastTab.tsx` adds a cash-balance grid column, Starting cash / Lowest projected cash stat cards and a negative-runway warning alert (`isNegativeMoneyString` helper in `lib/format.ts`). **Effort: M.**
3. **Sweep monthly surplus into investments.** ✅ **Done.** `OverallSettings.sweep_surplus` (persisted settings JSON, default `false` — no migration). `investment_forecast` gained a `sweep_amounts` parameter: each month's non-negative surplus is invested on top of the deposit at the same compounding rate; points carry `swept_surplus` and the response carries `swept_surplus_total`. `overall_forecast`/`overall_scenario` feed the per-month income−payments surplus when the switch is on and exclude the swept total from the cash balance and the cash side of net worth (it already lives in the investment value — no double count); the overall what-if curve honours the switch too. Frontend: sweep `Switch` in OverallSettingsTab, "Surplus swept to investments" stat card + `swept_surplus_total` type, Swept surplus column in the Investments forecast grid. **Effort: S–M.**
4. **Consistent baseline basis between saved plan and what-if.** ✅ **Done.** `income_forecast`/`payment_forecast` accept `baseline_method` (`mean`|`median`) + `baseline_exclude_outliers`; when the history-basis fallback kicks in (no schedules, no override) the monthly base is recomputed from `_category_baselines` over the SAME `CATEGORY_BASELINE_MONTHS` window the playground levers seed from. Both forecast responses expose `baseline_method`/`baseline_exclude_outliers`. GET forecast routes take the params as query args; preview bodies take them as fields; the playground card passes its chosen basis into `buildWhatIf` (and re-fetches on basis change) so the what-if and the lever seeds share one basis. Schedule-driven curves stay schedule-driven regardless of the basis (the params echo on the response). **Effort: S–M.**
5. **Return/tax fidelity in Investments.** ✅ **Done (a)+(b); (c) deferred as a possible follow-up.** (a) `return_convention` on `InvestmentsSettings` (`nominal` = APR/12 monthly, the historic default matching the ledger scorecard; `effective` = `(1+r)^(1/12)−1` monthly equivalent) with a helper `_monthly_rate_from_annual`; explicit nominal/effective choice in the Settings tab + a convention `Select` in the forecast playground's extra controls. (b) `dividend_yield` + `dividend_tax_rate` settings: monthly dividends (`value × yield/12`) reinvested and taxed at their own rate — `projected_tax_escrow = max(0, gain × tax_rate + dividend_tax)`, `projected_dividends` per point, `dividend_total` per response; dividend-yield/dividend-tax levers + a "Projected dividends" stat card; matches the Tax Center's dividends/escrow view. (c) annual contribution step-up left out (the sweep + duration levers cover the common cases) — open as a follow-up if wanted. **Effort: M.**

### Tier 2 — Decision support

6. **Goal solver.** ✅ **Done.** `POST /api/investments/goal` (`GoalSolveRequest` → `GoalSolveResponse`): deterministic binary search over the same Decimal compounding as `investment_forecast`. Exactly one unknown is solved — a value target finds the needed annual return (quantized to 1e-4 with a reachability guard and an up-nudge so the recomputed projection always meets the target); a deposit solve (`target_deposit` sentinel + companion `target_value`) finds the needed monthly deposit (cent quantization + up-nudge); a return solve (`target_return` sentinel + companion `target_value`) binary-searches the month count to the target (0 when already reached, capped at 120). Horizon from `horizon_months` or `target_date` (saved `forecast_months` fallback). Frontend: a compact Goal solver card in the Investments forecast tab with needed-return / needed-deposit / months-to-goal modes and result stat cards. **Effort: S.**
7. **Sensitivity ranking (tornado).** ✅ **Done.** `POST /api/overall/sensitivity` (`SensitivityRequest` → `SensitivityResponse`): each of five levers (expected annual return Δ pt, monthly deposit Δ $, income growth Δ pt, payment inflation Δ pt, all-categories payments Δ $) nudges exactly one saved assumption and measures the net-worth change at the horizon versus the saved plan; entries are ranked by absolute impact, largest first. `overall_forecast` now accepts an `overrides` mapping (picked per-section via `_pick`/`_pick_dict` helpers) so the nudged projections reuse the full chain. Frontend: a Sensitivity ranking card in the Overall forecast tab with five delta inputs and a ranked list. **Effort: M.**
8. **Today's-dollars toggle.** ✅ **Done.** `POST /api/deflate` (`DeflateRequest` → `DeflateResponse`): deflates a money curve to today's purchasing power by dividing value i by `(1 + rate)^i` (rate = `monthly_rate_percent`/100; the first value is always undiscounted) with Decimal cents math (ROUND_HALF_UP); rates at or below −100% are 400s. Frontend: `ForecastPlaygroundCard` gains an optional `deflate` prop rendering a "Show in today's dollars" checkbox that deflates every plotted curve (baseline, what-if, overlays) client-side while the monthly table keeps the nominal values; wired into the Overall playground (saved payment-inflation rate), the Payments playground (lever inflation rate) and the Investments playground (dividend-yield proxy), with a failure fallback to nominal. **Effort: S.**
9. **Forecast-vs-actual calibration.** ✅ **Done.** `forecast_snapshots` (migration `0005_calibration_snapshots`) stores one idempotent row per (section, month), captured at "Save assumptions" time and by the daily runner cycle; `GET /api/calibration` compares them against realized tracker/ledger actuals with per-month deltas, error percents and a verdict like "6-month income forecast averaged 8% high"; `POST /api/calibration/capture` + `GET /api/calibration/snapshots` manage them; the CalibrationCard renders the comparison in the Overall forecast tab. **Effort: M–L.**

### Tier 3 — Playground & comparison

10. **Saved scenarios as chart overlays in all four sections.** ✅ **Done.** `POST /api/scenario-overlays` (`ScenarioOverlayRequest` → `ScenarioOverlayResponse`): replays up to 10 saved scenarios for one section through the section's forecast machinery at the saved horizon (or a `months` override) and returns each curve plus `baseline_value`, `scenario_value` and `delta_at_horizon`. Investments replays the return/deposit/tax/dividend/contribution overrides; incomes/payments replay growth/inflation, recurring schedules and per-category levers; overall replays the income/payment amount levers through the full net-worth chain. Frontend: `useScenarioOverlays` + `overlayCurves` in `lib/scenarios.ts`; `ScenarioBar` gains a per-scenario overlay toggle (Layers icon) with a delta-at-horizon tooltip; all four forecast tabs wire the toggled scenarios into the chart as extra curves with `±$X` readouts. **Effort: M.**
11. **Deterministic confidence bands (low/base/high envelope).** ✅ **Done.** `POST /api/overall/confidence-bands` replays the full net-worth chain at min/base/max return/growth/inflation (clamped deltas, defaults ±2.00/±1.00/±1.00) and returns low/base/high money curves; `ConfidenceBandCard` renders the deltas, chart and terminal/spread badges. Preserves explainability — no stochastic math. **Effort: M.**
12. **Forecast export / assumption provenance.** ✅ **Done.** `GET /api/overall/forecast/export.csv` renders the saved combined forecast as a CSV download: row 1 is the provenance stamp (`# provenance,<stamp>`), then the monthly projection columns. `GET /api/overall/forecast/provenance?months=N` returns the one-line stamp built from the saved section settings: `saved plan · N mo · H-mo mean income · I income schedules · growth ±X%/mo · P payment schedules · inflation ±Y%/mo · return R%/yr · deposit $D/mo`. Frontend: the Overall forecast horizon card gains an Export CSV button (same `api.download` pattern as the Tax Center) and the provenance stamp renders under the badges. **Effort: S.**

### 7.3 Recommended build order

- **Phase A — modeling fixes (do first, highest leverage):** #1 cadence/one-offs ✅ · #2 cash runway ✅ · #3 surplus sweep ✅ · #4 consistent baseline basis ✅ · #5 investment return/tax fidelity ✅ → **Phase A complete → Phase B (#6 goal solver, #7 sensitivity, #8 today's-dollars, #12 export/provenance) next.**
  - #5 shipped (a)+(b): `return_convention` + `dividend_yield`/`dividend_tax_rate`; (c) contribution step-up deferred.
- **Phase B — decision support:** #6 goal solver ✅ · #7 sensitivity ranking ✅ · #8 today's-dollars toggle ✅ · #12 forecast export/provenance ✅ → **Phase B complete → Phase C next.**
  - #6 shipped: `POST /api/investments/goal` + GoalSolverCard in the Investments forecast tab.
  - #7 shipped: `POST /api/overall/sensitivity` + SensitivityCard in the Overall forecast tab; `overall_forecast` accepts overrides.
  - #8 shipped: `POST /api/deflate` + a `deflate` prop on ForecastPlaygroundCard wired into the Overall/Payments/Investments playgrounds.
  - #12 shipped: `GET /api/overall/forecast/export.csv` + `GET /api/overall/forecast/provenance`; Export CSV button + provenance stamp in the Overall forecast tab.
- **Phase C — comparison & calibration: COMPLETE.** #10 named-scenario overlays ✅ · #11 confidence bands ✅ · #9 calibration snapshots ✅ → **all 12 roadmap items done; §8 document ingestion next.**
  - #10 shipped: `POST /api/scenario-overlays` + `useScenarioOverlays`/`overlayCurves` + the ScenarioBar overlay toggle in all four forecast tabs.
  - #11 shipped: `POST /api/overall/confidence-bands` (low/base/high replay envelope; pessimistic nudges return/growth/inflation DOWN by clamped deltas — defaults ±2.00 return, ±1.00 growth/inflation — optimistic UP, base = saved plan; full net-worth chain incl. surplus sweep) + `ConfidenceBandCard` in the Overall forecast tab (three delta inputs, MultiLineChart, terminal + spread badges). Gotcha: per-month `low ≤ base ≤ high` only holds in month 1 — the 0%-interest cash component can invert curves late in the horizon; tests assert envelope widening via summed high−low spread area instead of terminal ordering.
  - #9 shipped: `forecast_snapshots` table (migration `0005_calibration_snapshots`, unique (section, month), DecimalText money) captured idempotently by `capture_forecast_snapshots` — on every `save_section_settings` for that section (fail-safe) and by the daily runner cycle (all three sections, fail-safe via `db.session`). `GET /api/calibration?section=` compares snapshots vs realized actuals (tracker transactions for incomes/payments; ledger bucket net worth for overall) with per-month delta/error percent (zero-projection guard → null) + aggregate verdict ("N-month X forecast averaged Y% high/low/on target"); `POST /api/calibration/capture` refreshes on demand; `GET /api/calibration/snapshots` lists rows. Frontend: `CalibrationCard` in the Overall forecast tab (section selector, month table, verdict alert, Capture now, loading/empty/error states) + BigInt ROUND_HALF_UP `calibrationErrorPercent`/`calibrationDirection` helpers in `lib/format.ts` with vitest coverage. **Prod verified: DB at `0005_calibration_snapshots`, bundle `index-X80gXE1B.js`.**

For each phase: backend tests in `tests/test_api_*.py`, frontend helper tests in `frontend/src/lib/*.test.ts`, update `README.md` (formulas + routes + notes), run the full verification loop (§2), commit, push, confirm CI + prod smoke check (§3).

---

## 8. Next tracks after the forecast work — CSV bank importer + AI document ingestion

The user wants the app to ingest real documents (bank statements, mortgage statements, W-2s) and populate data. Core principle for everything in this section: **parser/AI proposes → deterministic validation + human preview → explicit commit.** Nothing extracted is written to transactions, schedules or tax records until the user confirms. Money is always parsed to `Decimal` from strings (never JSON floats), and date/number formats are validated deterministically.

### 8.1 Foundation — CSV bank importer (deterministic, no AI)

**Implemented** in `api/services/imports.py` + `api/routers/imports.py` + migration
`0003_bank_imports` + `specs/csv_bank_import_design.md` (see §5.4 for the full
contract). The preview/commit, dedupe and merchant-rule plumbing is reused by
the document ingestion below.

Planned details for reference:

- **Preview-then-commit:** `POST .../imports/preview` parses a CSV into normalized candidate rows with per-row validation and duplicate flags; `POST .../imports/commit` inserts only approved rows in one transaction.
- **Merchant → category rules:** persisted table (+ Alembic migration) and CRUD; rules auto-suggest categories in the preview.
- **Dedupe by hash:** deterministic hash of date + amount + description + account (or similar) to prevent double imports and flag re-uploads.
- **Decimal-safe parsing:** no floats; strip currency symbols/thousands separators into `Decimal`; reject malformed rows with line numbers; signed amounts (payments negative, income positive); optional child-support flag.
- **Frontend:** upload/paste → column mapping → preview grid (AG Grid) → commit; rules management in Settings. Keep report tabs read-only.

All of the preview/commit, dedupe and merchant-rule plumbing is reused by the document ingestion below.

### 8.2 AI document ingestion — bank / mortgage / W-2 (1099s later)

**What gets extracted and where it lands:**

| Document | Extraction | Destination |
| --- | --- | --- |
| Bank/checking statement (CSV) | Deterministic CSV parser (no AI) | `transactions` (Incomes/Payments) via preview→commit + merchant rules |
| Bank statement (PDF) | PDF text extraction (see §8.3) → LLM structured JSON: date, description, amount (debit/credit, signed), running balance, account | Same preview→commit grid, suggested categories, dedupe by hash |
| Mortgage statement (PDF) | Lender, loan #, due date, total payment, principal / interest / escrow split, remaining balance, rate | Payments `recurring_entries` (kind=`payment`, category "Mortgage") + mortgage summary card; feeds Payments reports/forecast (relates to forecast item #1 cadence) |
| W-2 (PDF) | Employer/EIN, tax year, Box 1 wages, Box 2 federal withheld, Boxes 3–6 SS/Medicare wages & tax, Boxes 16–17 state wages & tax | New `tax_documents` table (Alembic migration) + read-only Tax Center section "Employment income & withholding" |
| 1099-INT / 1099-DIV | Form, payer, TIN, tax year, interest income / ordinary + qualified dividends / federal withheld (LLM structured JSON, one `Tax1099Fields` model for both forms) | **Done:** same `tax_documents` store flagged by `form_type` (money reuses the W-2 box columns; Alembic `0007` extends the unique constraint to `(tax_year, issuer, form_type)`); a committed 1099-DIV cross-checks the ledger's `DIVIDEND` total for its tax year (warn-only mismatch > 1 cent); Tax tab grid shows a Form column |

**Architecture (respecting the repo's rules):**

- `ai/extract.py` — LLM structured extraction, mirroring `ai/gate.py`: stdlib `urllib` to the OpenAI-compatible `LLM_HOST` (`/v1/chat/completions`), Pydantic model → `model_json_schema()` for structured output, `temperature=0.0`. Fail-safe: timeout, connection error, malformed JSON or schema mismatch returns an error for review — never partial data. Lives in `ai/`, **never imported by `core/`** (air-gap).
- `api/services/documents.py` — deterministic side: file sniffing, PDF text extraction/OCR triage (§8.3), decimal/date coercion, reconciliation checks, merge with `tracker` service writes. AI output is treated as untrusted input: every field is re-validated deterministically.
- **Endpoints** (all `require_user`): e.g. `POST /api/documents/preview` (multipart upload → parsed preview + warnings + duplicate flags), `POST /api/documents/commit` (writes approved rows in one transaction, optional `keep_file`), `GET /api/documents` / `DELETE /api/documents/{id}` for the small import/tax-document history. Add `python-multipart` to `requirements.txt` (no upload endpoint exists today).
- **Models/tables (new Alembic revision + update `tests/test_migrations.py` head assertion):**
  - `merchant_rules` (pattern → category, priority) for §8.1.
  - `tax_documents` — W-2/1099 records: `tax_year`, `form_type`, `issuer`, `state`, explicit money columns for the W-2 boxes (e.g. `box1_wages`, `box2_federal_withheld`, `box3_ss_wages`, `box4_ss_tax`, `box5_medicare_wages`, `box6_medicare_tax`, `box16_state_wages`, `box17_state_tax`), `source_sha256`, timestamps. Prefer explicit `MoneyColumn` fields over free-form JSON for money.
  - Optional `document_imports` (filename, sha256, kind, status, warnings, created_at) for audit/history; raw file bytes not kept by default.
- **Reconciliation checks** (flag, never auto-accept):
  - Bank: opening balance + Σ rows ≈ closing balance; row dates within statement period; consistent debit/credit sign convention; amount parse errors flagged per row.
  - Mortgage: principal + interest + escrow = total payment; balance plausibility; due date matches schedule start.
  - W-2: tax year present, decimal precision/range sanity, boxes consistent (e.g. SS/Medicare wages typically related to Box 1 but not identical), flag mismatches for manual correction.
- **Frontend:** upload + review card in **Settings** (per the IA — report tabs stay read-only; entry/edit lives in Settings):
  - Incomes Settings: import bank statement (CSV/PDF) → preview grid. **Done:** CSV importer + bank-statement PDF upload card (LLM rows → bridge CSV → the same preview→commit grid with suggested categories and dedupe by hash; the PDF preview shows extracted date/description/amount rows in an AG Grid — per-row duplicate/error status was deferred because the backend preview rows carry no such flags).
  - Payments Settings: import bank statement or mortgage statement → preview grid / suggested recurring schedule. **Done:** bank-statement PDF upload card + mortgage summary/auto-filled schedule (see step 3 below).
  - W-2 upload in Settings (Investments Settings or Incomes Settings — pick one; default: Incomes Settings "Tax documents" card) and results shown read-only in the Tax section (`/tax`) under "Employment income & withholding".
  - Preview uses AG Grid with editable cells, validation warnings, duplicate badges, loading/empty/error states, and a confirm step.

### 8.3 OCR decision — OCRmyPDF + Tesseract 5 (text layer first)

Chosen approach for scanned/image PDFs, applied after deterministic text-layer triage:

- **Step 1 — text-layer triage:** per page, detect existing text (e.g. `pypdf`/`pdfplumber`). Most bank/mortgage PDFs and W-2s are digital and need no OCR; extract directly.
- **Step 2 — OCR only pages without text:** run **OCRmyPDF** (which drives **Tesseract 5** + Ghostscript + qpdf) with `--skip-text` so existing text pages are untouched; it handles rotation, deskew and cleanup and outputs a searchable PDF. Alternative in the same step: rasterize via `pdfplumber`/`pypdfium2` and run the `tesseract` CLI directly. 300 DPI greyscale is the sensible default.
- **Step 3 — extraction:** `pdfplumber` for text and tables from the (now searchable) PDF; feed page text to `ai/extract.py`.
- **Step 4 — confidence flags:** use Tesseract TSV confidence scores to flag low-confidence pages for manual review; combine with §8.2 reconciliation checks.

**Dependency changes (when this phase starts):**

- `Dockerfile` (`python:3.12-slim` / Debian bookworm): add to the existing `apt-get install` line: `tesseract-ocr tesseract-ocr-eng ghostscript qpdf` (bookworm ships Tesseract 5; `ocrmypdf` can come from pip).
- `requirements.txt`: add `ocrmypdf`, `pdfplumber`, `pypdf`, `python-multipart`.
- Note: Ghostscript is AGPL and called as an external binary subprocess (not linked); fine for this personal project.

**Rejected / deferred alternatives:**

- **PyMuPDF (AGPL-3.0)** — convenient rasterizer but avoid adding an AGPL library; `ocrmypdf` + `pdfplumber`/`pypdf` keep the Python deps permissive.
- **RapidOCR (`rapidocr-onnxruntime`)** — pip-only ONNX PaddleOCR models, no apt deps; decent clean-text accuracy but no table structure. Fallback only if apt packages are unwanted.
- **PaddleOCR / Docling / EasyOCR** — stronger layout/table understanding but pull PyTorch/Paddle and layout model downloads; too heavy for the `web`/`scheduler` containers on the WSL host.
- **macOS Vision framework** — great quality but prod is Linux Docker; local dev only.
- **Vision LLM via Ollama (Qwen-VL style)** — skips OCR by sending page images, but the configured model (`Qwen4-35B-A3B-Uncensored-oQ4e-mtp`) is text-only, needs a separate vision model resident, and is less deterministic. **Skipped for now (user decision 2026-12-20 — see §11.10); do not implement.**
- **Cloud OCR (Textract / Google / Azure)** — best accuracy, rejected: statements and W-2s are PII and the privacy stance is local-only.

### 8.4 Privacy & security

- Prod `LLM_HOST` is the user's omlx server on m4-max (`http://100.92.57.68:11434` over the tailnet), so extraction text can stay on the user's own machines. Add a local-only guard: warn/refuse to send document text to a `LLM_HOST` that is not localhost/internal/private; no cloud egress by default.
- Auth-gate every upload/preview/commit endpoint; allowlist content types (`application/pdf`, `text/csv`); cap file size (~10 MB) and page count (~25); reject unknown/oversized files with clear errors.
- Do **not** log extracted text or PII; avoid returning raw file content in error messages; store only `sha256` + parsed data unless the user explicitly archives documents.
- Keep `core/` air-gapped: OCR/LLM/extraction code lives in `api/services/` and `ai/`, never imported by `core/` (the AST test enforces this).
- Tests must use synthetic/fake statement text — never commit real bank/W-2 data or fixtures.

### 8.5 Phased delivery

1. **CSV bank importer foundation** (§8.1): preview/commit, merchant→category rules, dedupe hash, preview grid UI. Deterministic, no AI, no OCR deps. **Done** — JSON bodies (no `python-multipart`/`UploadFile` needed; the browser reads the file with `file.text()`).
2. **Document extraction (text-layer PDFs + CSV):** `ai/extract.py`, `api/services/documents.py`, upload/preview/commit endpoints, `tax_documents` + `merchant_rules` migration, W-2 and mortgage extraction (rigid, easiest), bank PDF extraction, reconciliation checks, preview UI. **Done** — backend in `58d112a` (pure-JSON bodies: PDFs travel as base64, no multipart; `document_imports` audit + `tax_documents` upsert + `mortgage_statements` insert-only + reconciliation warnings), frontend slice in `b90e05d` (`DocumentUploadCard` + history/summary cards + Tax section "Employment income & withholding" fed by `GET /api/documents/tax-documents`), and the bank-statement PDF placement slice in `4063830` (upload cards in both settings tabs + AG Grid bank preview per `specs/bank_pdf_placement_spec.md`). OCR shipped with step 4 below.
3. **Tax Center + mortgage integration:** "Employment income & withholding" section (read-only W-2 totals + withholding vs estimated tax), mortgage card/auto-filled schedule in Payments; 1099-INT/DIV if wanted. **Done** — the W-2 read-only section (now in the dedicated **Tax** section at `/tax`) and the mortgage summary card shipped with the frontend slice; the auto-filled recurring schedule shipped with the schedule-suggestion slice (`GET /api/documents/mortgage-statements/{id}/schedule-suggestion` + the "Seed monthly schedule" button on the Payments mortgage summary card, posting straight to `POST /api/tracker/recurring`); 1099-INT/DIV ingestion shipped in `791117c` (kind `tax_1099`, migration `0007_tax_documents_form_type`, DIV ledger cross-check warning, Form column on the Tax grid).
4. **Scanned-image OCR:** add OCRmyPDF/Tesseract deps to Dockerfile/requirements, Tesseract confidence flags, test on synthetic scans. Add vision-LLM fallback only if needed *(skipped for now — user decision 2026-12-20, §11.10)*. **Done (core)** — `ocr_pdf_pages` in `api/services/documents.py` (lazy `ocrmypdf` import, `skip_text=True`, temp files cleaned up in `finally`, any failure degrades to `[]` so the endpoint never 500s); `prepare_document_text` tries OCR for image-only PDFs and returns the new `"pdf-ocr"` source (added to the `DocumentPreview.source` Literal + the frontend `types.ts` union), with an "OCR'd from a scanned PDF" review warning in `_build_preview`; the no-text-layer 400 message now mentions OCR; `ocrmypdf>=16.0` in requirements.txt and `tesseract-ocr tesseract-ocr-eng ghostscript qpdf` in the Dockerfile apt line. Confidence flags are deferred (ocrmypdf TSV is a follow-up) — the review warning covers the manual-review intent. The §8.4 local-only guard shipped with it: `llm_host_is_local()` (localhost/127.0.0.1/0.0.0.0/::1/host.docker.internal/.internal/.lan/**100.** markers; unset counts as local) and a warn-only "LLM_HOST is not local" preview warning.

### LLM-ops fix (2026-12-20): the LLM is omlx on m4-max, not Ollama

- **Symptom:** the §12.2 inbox's first document preview failed with "Extraction failed: Fail-safe: URLError - \<urlopen error [Errno 111] Connection refused\>" — the fail-safe working as designed, but the endpoint was wrong.
- **Root cause:** prod's `LLM_HOST=http://host.docker.internal:11434` points at the WSL host's port 11434, where **nothing listens**. The only Ollama on the box is the sibling app's `planner-prod-ollama` container (no published port, `gemma3:4b` only). The real LLM is the **omlx server on m4-max** (Mac Studio, Tailscale `m4-max` / `100.92.57.68`, port 11434, omlx 0.8.5), serving exactly `Qwen4-35B-A3B-Uncensored-oQ4e-mtp` from `~/mlx-models/dsif2012/`. The "Ollama/omlx" wording in the notes conflated the two — the user confirmed: **they run omlx, not Ollama**.
- **Fix applied:**
  1. Prod `.env` on meeks-server: `LLM_HOST=http://100.92.57.68:11434` + `LLM_API_KEY` (m4's `~/.omlx/settings.json` `auth.api_key`, 21 chars); web container recreated; a real chat completion from inside the container verified (model echoes back, ~0.2 s).
  2. GitHub secrets `LLM_HOST` + `LLM_API_KEY` set, so the deploy workflow's `.env` rewrite keeps them on the next push (it already wires both — `LLM_HOST: ${{ secrets.LLM_HOST || secrets.OLLAMA_HOST || 'http://host.docker.internal:11434' }}`).
  3. `LOCAL_HOST_MARKERS` gains `"100."` (Tailscale CGNAT) so the m4-max endpoint counts as local — otherwise every preview would warn "LLM_HOST is not local". New test `test_llm_host_guard_silent_for_tailscale_hosts`.
  4. Stale wording cleared: AGENTS.md + `.opencode/rules/ai-airgap.md` ("Ollama Safety" → "omlx Safety"), compose comments, note.md §5/§6/§8.4 + code-map lines, `specs/documents_extraction_spec.md`, `specs/ocr_guard_spec.md`. The `OLLAMA_HOST` fallback in compose/deploy stays as a harmless legacy default.
- **Gotchas:** (1) omlx **requires** `Authorization: Bearer` — an empty `LLM_API_KEY` 401s; the app's `ai/extract.py`/`ai/gate.py` already send it when set. (2) omlx's `/v1/models` lists models by bare id (`Qwen4-35B-A3B-Uncensored-oQ4e-mtp`) — exactly the `llm_model` default. (3) m4-max accepts the Mac's own key but NOT root@meeks-server's key — read the key on the Mac and ship it. (4) The model emits `reasoning_content` first (MTP/thinking model); `ai/extract.py` parses `message.content`, which is unaffected.

### 8.6 Open questions for the user (confirm before starting §8.2+)

- **Order:** CSV importer foundation first, then W-2 + mortgage extraction? — **Resolved: CSV foundation shipped; W-2 + mortgage extraction shipped (backend `58d112a`, frontend `b90e05d`); Tax became its own section; 1099s shipped (`791117c`); OCR shipped (`3c90bd6`) — §8 core complete.**
- **Formats first:** CSV + text-layer PDF only, scanned OCR in a later phase? (Default: yes.)
- **LLM privacy:** require local-only `LLM_HOST` and warn/block remote endpoints? (Default: local-only, warn/block.)
- **W-2 scope:** W-2 only first (Boxes 1–6, 16–17) vs. W-2 + 1099-INT/DIV immediately? (Default: W-2 first, 1099s later.)
- **UI placement:** upload cards in Settings per section vs. a dedicated Import tab? (Default: Settings cards, preserving report-tab read-only IA.)

---

## 9. Working with subagents / dividing work

- Delegate scoped edits with exact file paths and acceptance criteria; don't dump whole files/codebase into a subagent prompt.
- Parallelize non-overlapping files (e.g., backend schema+migration+service vs. frontend tab wiring) and reconcile with one full verification pass afterward.
- Always finish with the §2 verification commands; fix failures at the root cause instead of suppressing them.
- Current baselines to preserve or intentionally update: **214 backend tests, 209 frontend tests (18 files)** as of §11.9 (mortgage payoff planner). Update this line (and §2's table) whenever a slice adds tests.
- For document/AI ingestion work (§8): never call a real LLM or OCR binary in unit tests — inject/monkeypatch the extractor, use fake OpenAI-compatible responses, and synthetic PDFs/CSVs only (no real PII). Test the reconciliation checks directly.

---

## 10. Open decisions (confirm with user as needed)

- ~~Whether #1 cadence should extend `recurring_entries` with new columns vs. a new `planned_items` table~~ — resolved: **new `cadence` column** on `recurring_entries` (migration `0004_schedule_cadence`); less churn, one-offs fit as `cadence = one_time` rows.
- ~~Whether #2/#3 Overall switches and `starting_cash` persist in `section:overall` settings (recommended) or stay what-if-only~~ — **resolved: both persist** in `section:overall` settings JSON (`starting_cash` default `0.00`; `sweep_surplus` default `false`). No migrations needed — settings are a JSON blob.
- ~~Whether #9 calibration snapshots are written at "Save assumptions" time only, or also by a monthly scheduler job~~ — **resolved: both.** `save_section_settings` captures that section's snapshots (fail-safe), and the daily runner cycle refreshes all three sections (fail-safe via `db.session`). No separate monthly job needed.
- Return convention for #5 — **resolved: explicit `return_convention` choice** (`nominal` APR/12 default, backward-compatible; `effective` annual equivalent), user picks per assumption set.
- #5(c) annual contribution step-up (+2%/yr deposit raise) — deferred; revisit only if the user wants it after seeing the sweep/duration levers.
- Document ingestion defaults (§8.6): CSV importer first, text-layer PDFs first (OCR later), local-only LLM guard, W-2 first before 1099s, upload cards in Settings; mortgage storage either a small `mortgage_profiles` table or recurring entry + summary card.

---

## 11. Feature & improvement backlog — qwen4 work briefs (added 2026-12-20)

**Status:** proposed by the lead at the user's request; the user asked for this list to be written in the notes **so qwen4 can start on it**. **§11.1–§11.9 are all SHIPPED and committed as `0eff160`** (214 backend / 209 frontend tests green, migration head `0008_import_batches`); §11.10 skipped per user 2026-12-20. Code base state at the time the briefs were written: HEAD `8b9aac0`, 148 backend / 149 frontend tests green, migration head `0007_tax_documents_form_type`.

### 11.0 How qwen4 should work a slice

Read first: `AGENTS.md`, `.opencode/rules/*.md`, this entire note (sections 0, 1, 2, 6 are required; 4 is the code map), and the target files before editing. Never guess signatures — grep/read them first.

**Hard rules (restated so you don't need to re-derive them):**
- Money: `decimal.Decimal` with `ROUND_HALF_UP`; store/bind Decimal; API payloads carry money as **decimal strings**; request inputs go through `_strict_decimal` (rejects JSON floats/bool/non-finite); never `float` math. Frontend money display helpers use BigInt cents (`frontend/src/lib/format.ts`); JS `Number` only for chart geometry.
- `core/` air-gap: never import `ai`, `ollama`, `httpx`, `requests`, `edgar` from `core/`. The AST test in `tests/` enforces it.
- No new pip/npm/apt dependencies without lead approval. No `python-multipart`/`UploadFile` (uploads stay pure JSON — see §6).
- Tests: synthetic data only; never call a real LLM, real OCR binary, real network or Alpaca. Monkeypatch `ai_extract.extract_structured` / `documents_service.subprocess.run` / `urllib` as the existing tests do. API tests bootstrap env vars at module import **before** importing the app — copy `tests/test_api_tax.py` lines 1–45; test sessions need `db.commit()` (not just `flush()`) for cross-request visibility.
- Schema change → ORM in `api/models.py` + Alembic revision under `alembic/versions/` + update the head assertion in `tests/test_migrations.py` (`assert revision == "0007_tax_documents_form_type"` at ~line 63) + keep ORM↔migration parity green. Use `op.batch_alter_table` when altering existing tables/constraints (SQLite-safe, see `0007`).
- IA: Report tabs read-only; Settings owns entry/edit; Forecast tabs are playgrounds. Grids use `frontend/src/components/grid/DataGrid.tsx` (AG Grid Community). Cards must handle loading / empty / error states (`components/common/States.tsx`) and stay responsive/accessible (labels on inputs).
- No `any`, `@ts-ignore`, bare `except`, `# pragma`, TODO stubs, or suppressed type errors. Surgical edits only — do not reformat unrelated code.

**Workflow per slice:**
1. Pick the first unchecked slice in the index (§11.0a). Start with 11.1. Read the referenced files end-to-end for the touched functions.
2. Backend: service function + Pydantic schemas (`api/schemas.py`) + router route (`api/routers/*.py`, always `require_user`) → tests → run `py_compile` + full `pytest`.
3. Frontend: types (`frontend/src/types.ts`), pure helper in `frontend/src/lib/*.ts` with vitest, component wiring + states → `npx tsc --noEmit`, `npx vitest run`, `npm run build`.
4. Update `README.md` (route list + relevant notes/formulas) for anything user-visible. When reporting, state the new test counts so the lead can update §2/§0.
5. Report: files changed, endpoints added/changed, response shapes, tests added, exact pass counts (`N passed`), any open question. **Do not push** — the lead reviews, commits and pushes.

**Verification commands** (see §2 for recreating the venv if missing):
```sh
PY=/private/var/folders/rb/phywhcrx2f3bgyzjpvf2p7h00000gn/T/opencode/ma-venv/bin/python
$PY -m py_compile <changed .py files>
$PY -m pytest tests/ -q
cd frontend && npx tsc --noEmit && npx vitest run && npm run build
```

### 11.0a Slice index (check off as shipped)

| # | Slice | Effort | Schema? | Status |
| --- | --- | --- | --- | --- |
| 11.1 | Recurring-transaction detection → schedule suggestions | M | no | ✅ shipped (162 backend / 153 frontend tests green; see §11.1a) |
| 11.2 | Cash-flow calendar + projected balance dips (Overall) | M | no | ✅ shipped (170 backend / 160 frontend tests green; see §11.2a) |
| 11.3 | Import batch history + undo | M | migration `0008_import_batches` | ✅ shipped (179 backend / 166 frontend tests green; see §11.3a) |
| 11.4 | Frontend route-level code splitting + component tests | S–M | no | ✅ shipped (no backend change; 179 backend / 179 frontend tests green; see §11.4a) |
| 11.5 | Edit extracted document fields before commit + TIN/EIN masking | M | commit payload only | ✅ shipped (185 backend / 192 frontend tests green; see §11.5a; spec `specs/edited_fields_spec.md`) |
| 11.6 | Tax hub upgrades (safe harbor, quarterly tracker, tax-time package) | M–L | no | ✅ shipped (206 backend / 204 frontend tests green; see §11.6a; spec `specs/tax_hub_spec.md`) |
| 11.7 | Notifications / alerts (bills due, low projected balance, drift) | M | no | ✅ shipped (199 backend / 200 frontend tests green; see §11.7a; spec `specs/alerts_spec.md`) |
| 11.8 | Per-category budget targets | M | no (settings JSON) | ✅ shipped (191 backend / 197 frontend tests green; see §11.8a; spec `specs/budget_targets_spec.md`) |
| 11.9 | Mortgage / debt payoff planner | M–L | no | ✅ shipped (214 backend / 209 frontend tests green; see §11.9a; spec `specs/mortgage_planner_spec.md`) |
| 11.10 | Longer-term list (see bottom) | L | — | ☐ not started |

### 12.0a §12 slice index (the bank-category + Imports-hub track)

| # | Slice | Effort | Schema? | Status |
| --- | --- | --- | --- | --- |
| 12.1 | Bank-category resolution: map, or suggest creating | M | no (kv_state aliases) | ✅ shipped (228 backend / 239 frontend tests green; backend `e4c2aaa`, frontend `e79e0d1`; see §12.1a; spec `specs/bank_category_mapping_spec.md`) |
| 12.2 | Imports hub: folder-scan inbox (`/imports/inbox\|history\|rules`) | L | no | ✅ shipped (240 backend / 320 frontend tests green; backend prep `4e5e08c`, frontend part A `6a25c10`, part B `495bc12`; see §12.2a; spec `specs/imports_hub_spec.md`) |
| 12.6 | Category delete-with-replacement + inbox drop/picker UX fix | M | no | ✅ shipped (typed category creation `8775b41`; delete + inbox fix this slice — 255 backend / 347 frontend green; see §12.6a) |
| 12.3 | Server watched folder (`./imports` volume + watcher) | M | no | ☐ deferred — browsers cannot watch a folder, so scans stay explicit |
| 12.4 | Combined multi-account statement splitting (Navy Federal PDFs) | M | maybe | ☐ deferred (spec "Deferred") |
| 12.5 | Credit-card sign auto-correction (BOA Visa statements) | S–M | no | ☐ deferred (spec "Deferred") |

---

### 11.1 BRIEF — Recurring-transaction detection → schedule suggestions (ready to code)

**Goal:** scan existing tracker transactions for repeating payments/income and suggest recurring schedules in Incomes/Payments **Settings**, so forecast accuracy improves without manual entry. Mirrors the shipped mortgage "Seed monthly schedule" pattern (`GET /api/documents/mortgage-statements/{id}/schedule-suggestion` + `mortgage_schedule_suggestion` in `api/services/documents.py`).

**Data (already exists — no migration):**
- `Transaction` (`api/models.py` ~line 90): `date` DateTime(tz), `description` Text, `amount` MoneyColumn (`Decimal`; **expenses are negative, income positive** per `commit_import` sign rules and tracker conventions), `category` String, `is_child_support` Bool, `source`, `import_hash`.
- `RecurringEntry` (~line 151): `kind` `"income"|"payment"`, `description`, `category`, `amount` **positive** (validated by `RecurringEntryCreate`), `start_date` DateTime(tz), `duration_months` int, `cadence` (`monthly|quarterly|annual|one_time`), `notes`.
- `FinancialCategory` (`name`, `is_income`).
- Trackers: `api/services/tracker.py` (`list_recurring_entries` ~300, `create_recurring_entry` ~316), `api/routers/tracker.py` (prefix `/api/tracker`, per-route `_user: str = Depends(require_user)`), schemas in `api/schemas.py` (`RecurringEntryCreate` ~456, `RecurringSuggestionResponse` is the model to copy for response style: money typed `Decimal`).

**Backend spec:**
1. Add `suggest_recurring_entries(db: Session, *, months: int = 6, min_occurrences: int = 3, kind: Optional[str] = None) -> List[Dict[str, Any]]` in `api/services/tracker.py` (deterministic, Decimal-only):
   - **Anchor time:** use the latest `Transaction.date` in the DB as `anchor` (so results are stable and testable without freezing wall-clock time); if there are no transactions return `[]`. Window = transactions with `anchor - months` (calendar months back) `<= date <= anchor`.
   - Skip `is_child_support=True` rows (that is structured separately).
   - **Group key:** `(normalized description, category, sign of amount)` where normalized description = `description.strip().lower()` with internal whitespace collapsed to a single space. Do not strip digits/merchant IDs (keep it explainable).
   - **Frequency:** require `>= min_occurrences` rows in **distinct calendar months** (year*12+month). Sort occurrences by date ascending. Require consecutive gaps whose month difference is 1 for **monthly** cadence (support only `"monthly"` in v1; ignore groups that look quarterly/annual — add a note in README that only monthly is detected). Require at most one occurrence per month per group (if a group has 2+ rows in a month, use the last day? simpler: drop ambiguous groups — deterministic; document the choice).
   - **Amount consistency:** compute the median absolute amount over occurrences (Decimal; sort values, middle or average of two middles quantized to cents). Tolerance = `max(Decimal("0.10") * median, Decimal("1.00"))`; drop the group if any `abs(|amount| - median) > tolerance`. `amount` in the suggestion = positive median quantized to cents (`ROUND_HALF_UP`).
   - **Description / category:** use the most common original `description` string among occurrences (ties: alphabetical); category = most common existing category (ties: alphabetical).
   - **kind:** `"income"` if median amount is positive, else `"payment"`; if the `kind` query filter is provided and doesn't match, skip.
   - **start_date:** ISO date (`date`) of the most recent occurrence, day-of-month clamped into 1..31 already valid; the suggestion is meant to be POSTed to `POST /api/tracker/recurring` (amount positive, cadence `"monthly"`, duration `0`).
   - **existing:** `True` if any `RecurringEntry` has the same `kind`, normalized description equal to the group's normalized description, and `amount == median` (exact cents). Such suggestions are still returned (frontend shows an "Already scheduled" badge).
   - Cap at 20 suggestions; sort `(-occurrence_count, description)`; include `occurrence_count`, `months_covered` (distinct month count).
2. Schemas in `api/schemas.py`: `RecurringSuggestionResponse` with `kind: Literal["income","payment"]`, `description: str`, `category: str`, `amount: Decimal`, `start_date: date`, `cadence: Literal["monthly"]`, `occurrence_count: int`, `months_covered: int`, `existing: bool`; wrapper `RecurringSuggestionsResponse` `{suggestions: List[RecurringSuggestionResponse], window_months: int, min_occurrences: int}`.
3. Route in `api/routers/tracker.py`: `@router.get("/recurring/suggestions", response_model=RecurringSuggestionsResponse)` with `months: int = Query(default=6, ge=1, le=24)`, `min_occurrences: int = Query(default=3, ge=2, le=12)`, `kind: Optional[Literal["income","payment"]] = Query(default=None)`, and `_user: str = Depends(require_user)`.
4. No migration, no new dependencies.

**Frontend spec:**
- `frontend/src/types.ts`: add `RecurringSuggestion` / `RecurringSuggestionsResponse` types mirroring the schema (amount as string).
- Pure helper (add to `frontend/src/components/recurring/recurring.test.ts`'s tested module or a new `frontend/src/lib/recurring.ts` + `recurring.test.ts` — inspect what `components/recurring/recurring.test.ts` currently imports first): e.g. `recurringSuggestionRows` / `suggestionToCreatePayload` (maps suggestion → `RecurringEntryCreate`-shaped JSON with `amount` string, `duration_months: 0`, `notes: "Detected from transaction history"`). Add vitest coverage.
- `frontend/src/components/recurring/RecurringSchedulesCard.tsx` (already receives `kind: "income" | "payment"` prop; used in Incomes Settings and Payments Settings): add a **"Suggested schedules"** section above/below the list. On mount (or via existing `useAsyncData` hook if applicable) `GET /api/tracker/recurring/suggestions?kind=${kind}`; render rows with description, category, formatted amount (`formatMoney`), `${occurrence_count} of ${months_covered} months`; button **"Add schedule"** → `POST /api/tracker/recurring` with the helper payload → toast (sonner) → refresh both the schedule list and suggestions; `existing` rows show a badge ("Already scheduled") and no button. Loading / empty ("No recurring patterns detected yet.") / error states. Keep accessible button labels/aria.
- Commit flow unchanged otherwise.

**Backend tests:** create `tests/test_api_tracker.py` (bootstrap copied from `tests/test_api_tax.py`; login helper as in the other API test modules; `Base.metadata.drop_all`/`create_all` fixture) covering: auth required (401); empty history → empty suggestions; 6-month consistent `"NETFLIX" -15.99` monthly rows → one `payment` suggestion (occurrence_count 7? pick exact fixture dates and assert exact fields incl. amount `"15.99"`, start_date, cadence); inconsistent amount beyond tolerance dropped; rows missing a month dropped; positive amounts → `income`; `kind` filter excludes; `existing` true when a matching `RecurringEntry` exists (create via API first); child-support rows excluded; deterministic ordering; window filter excludes old rows; `min_occurrences` respected. Never call external services.

**README update:** add `GET /api/tracker/recurring/suggestions` to the route list and a short "Recurring detection" note under Incomes/Payments notes: monthly-only, window/min occurrences, median+tolerance rule, anchored on latest transaction date, disabled for child-support rows.

**Acceptance:** full verification loop green; existing tests unchanged; report new counts.

---

### 11.2 BRIEF — Cash-flow calendar + projected balance dips (Overall; ready to code)

**Goal:** day-level view of scheduled income/payments plus a running cash balance from `OverallSettings.starting_cash`, flagging when the balance dips below zero — in the **Overall Forecast** tab.

**Data / existing helpers:**
- `RecurringEntry` rows (see 11.1) and the existing occurrence semantics in `api/services/sections.py`: `_occurrence_offsets` / `_schedule_values` (cadence `monthly|quarterly|annual|one_time`, `duration_months` cut-off) — **reuse these** so labels/months agree with the forecast (inspect signatures first).
- `OverallSettings.starting_cash` (`Decimal`, default `"0.00"`, stored in the `section:overall` settings JSON; see `api/services/sections.py` settings helpers `get_section_settings`/`effective_*` and `OverallForecastResponse`).
- Router: `api/routers/sections.py` (prefix `/api`), existing month validation helper `_months` (~line 86), `require_user` per route. Schemas pattern: look at `OverallForecastResponse` / `DeflateRequest` area in `api/schemas.py`.

**Backend spec:**
1. `overall_cash_flow_calendar(db: Session, months: int) -> Dict[str, Any]` in `api/services/sections.py`:
   - Starting month = current calendar month (use the same "now"/month-offset helpers the forecasts use; inspect `_month_offset`/overall forecast to match month labeling). Horizon = next `months` months (default 6, clamp/validate via existing rules 1..60).
   - Expand every `recurring_entries` row across the horizon using the existing occurrence helper (respect `cadence` and `duration_months`; `start_date` anchor). Income entries add `+amount`; payment entries subtract `-amount` (amount stored positive; verify sign convention in `_schedule_values`/income/payment forecasts before coding).
   - Build entries sorted by `(date, kind, description)`; running `balance = starting_cash + cumulative signed delta` using Decimal cents `ROUND_HALF_UP`; each entry carries `date` (ISO `YYYY-MM-DD`), `kind` `"income"|"payment"`, `description`, `category`, `amount` (signed Decimal string? choose **signed delta** so the grid is additive; document it), `balance_after` (Decimal string).
   - Response fields: `starting_cash`, `months`, `entries`, `ending_balance`, `lowest_balance`, `lowest_balance_date: Optional[date]` (lowest balance across entries incl. starting point; `null` if no entries), `assumptions: str` provenance line (e.g. `"scheduled recurring + one-time entries only · starting cash $X · no category baselines or surplus sweep"`).
   - Explicitly **exclude** category-baseline averages and the surplus sweep from the calendar in v1 — document this assumption in README so it never silently disagrees with the monthly forecast (which includes baselines). This is intentional: day-level is for scheduled obligations only.
2. Schemas: `CashFlowCalendarEntry`, `CashFlowCalendarResponse` (money as `Decimal`).
3. Route: `GET /api/overall/cash-flow-calendar?months=N` (`months` optional, existing `_months` validation), `require_user`.

**Frontend spec:**
- `types.ts` additions; new `frontend/src/components/charts/CashFlowCalendarCard.tsx` (or place in `components/common/` matching import style) rendered in `frontend/src/pages/overall/OverallForecastTab.tsx`.
- Card: stat cards for Starting cash / Lowest balance (with date) / Ending balance; AG Grid (`DataGrid`) of entries (Date, Description, Category, Kind badge, Amount (`signedMoneyFormatter`), Balance after (`moneyFormatter`)); a warning `Alert` when `lowest_balance` < 0 ("Projected cash dips below zero on <date>"); loading/empty/error states; the assumptions line beneath. Follow existing stat-card/card patterns in `OverallForecastTab.tsx`.
- Pure helpers if any formatting logic (e.g. `lowestBalanceAlert` / `describeCashFlowAssumptions`) → `frontend/src/lib/` + vitest.

**Tests backend** (add to `tests/test_api_sections.py` or a new `tests/test_api_overall.py` using the bootstrap; reuse fixtures/settings helpers): auth required; monthly schedule on a fixed day in the horizon → expected `balance_after` sequence with starting cash; starting cash default 0; negative dip → `lowest_balance` negative + date; one-time cadence appears once; quarterly/annual honoured; duration_months cut-off; empty schedules → `entries: []`, `lowest_balance == starting_cash`, `lowest_balance_date null`; months bound validation. Decimal values asserted as strings in JSON.

**README:** add the route + note the assumptions (scheduled entries + starting cash; no baselines/sweep).

**Acceptance:** full verification loop green.

---

### 11.3 BRIEF — Import batch history + undo (ready to code; migration 0008)

**Goal:** every CSV/statement import records a batch so Settings can show import history and **revert** a bad import (rows deleted → the same file can be re-imported cleanly). Today `commit_import` inserts rows with no batch grouping; only document audit rows (`document_imports`) exist.

**Schema (migration `0008_import_batches`):**
- ORM `ImportBatch` in `api/models.py` (`__tablename__ = "import_batches"`): `id` Integer PK autoincrement; `created_at` DateTime(tz) default `_utcnow`; `source_kind` String(24) default `"csv"` (use `"statement"` for the document bank path if you can pass it through — otherwise derive from `source` label); `filename` String(200) default `""`; `account` String(80) default `""`; `source_label` String(40) default `"CSV Import"`; `transaction_count` Integer default `0`; `reverted_at` Optional[DateTime(tz)] nullable.
- Add `Transaction.import_batch_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("import_batches.id"), nullable=True, index=True)`.
- Alembic revision `alembic/versions/0008_import_batches.py` creating `import_batches` + the nullable column + index (use `op.batch_alter_table` for SQLite compatibility if needed; mirror the style of `0006_document_extraction.py`/`0007_tax_documents_form_type.py`). Update `tests/test_migrations.py` head assertion to `0008_import_batches` and keep parity green.

**Backend spec:**
- `api/services/imports.py::commit_import` (~line 522): after validating and before the insert loop, create the `ImportBatch` (`filename=payload.filename`, `account=payload.account`, `source_label=source`, `transaction_count=len(created)`), `db.flush()` to get its id, and set `import_batch_id=batch.id` on each inserted `Transaction`. (Document bank commits go through `_commit_bank` → `commit_import`, so they get batches automatically; the existing `Statement Import` source label is preserved.) Add `batch_id: Optional[int] = None` to `ImportCommitResult` (additive).
- `list_import_batches(db) -> List[ImportBatch]` newest first (`created_at desc, id desc`).
- `revert_import_batch(db, batch_id: int) -> int`: fetch batch (raise `ValueError("Import batch not found")` → router 404, or follow the existing service error pattern in `api/routers/imports.py`); if `reverted_at` is set raise `ValueError("Import batch was already reverted")` → 400; delete `Transaction` rows with `import_batch_id == batch_id`; count; set `reverted_at = now`, commit; return count. Only tracker `transactions` are touched (never ledger rows).
- Router `api/routers/imports.py`: `GET /api/imports/batches` → `List[ImportBatchResponse]`; `POST /api/imports/batches/{batch_id}/revert` → `ImportBatchRevertResponse {batch_id: int, reverted: int}` (200). Both `require_user` matching the file's existing style.
- Schemas: `ImportBatchResponse` (`id`, `created_at`, `source_kind`, `filename`, `account`, `source_label`, `transaction_count`, `reverted_at`), `ImportBatchRevertResponse`.

**Frontend spec:**
- `types.ts` additions (`ImportBatch`).
- New `frontend/src/components/imports/ImportHistoryCard.tsx` rendered in Incomes Settings and Payments Settings (near the existing import cards): fetch `/api/imports/batches`; grid or list of batches (date, filename or "—", source label, account, transaction count, reverted badge); **Revert** button with an inline two-step confirm (or existing project pattern — inspect how destructive actions are confirmed elsewhere and match), calls revert, toast, refresh (and trigger the page's existing refresh callback if the page passes one — inspect how `BankImportCard` is wired in both settings tabs); reverted batches show a badge and no button. Loading / empty ("No imports yet.") / error states. Pure helpers in `frontend/src/lib/imports.ts` (+ tests in `imports.test.ts`).
- Optionally show the `batch_id` in the commit toast via `describeCommit` — only if simple.

**Backend tests** (`tests/test_api_imports.py` + `tests/test_api_documents.py`): commit creates a batch with the right count and links transactions; revert deletes only that batch's transactions and marks `reverted_at`; reverting twice → 400; unknown id → 404; auth required on both routes; after revert the same CSV imports again (dedupe hash multiset no longer blocks); bank-statement document commit creates a batch (source `"Statement Import"`). Run all existing import/document tests unchanged.

**README:** route list + §5.4 contract note (batch semantics, revert deletes rows).

**Acceptance:** full verification loop green; migration head test updated.

---

### 11.4 BRIEF — Frontend route-level code splitting + component tests (ready to code)

**Goal (DONE — see §11.4a):** cut the single-chunk bundle (currently ~1.7 MB minified / ~500 kB gzip, Vite >500 kB warning) by lazy-loading routes, and add a few high-value component tests (today only `SliderField.test.tsx` is a component test; the rest are pure-helper tests).

**Frontend code splitting:**
- `frontend/src/App.tsx`: convert page imports (`OverallPage`, `InvestmentsPage`, `IncomesPage`, `PaymentsPage`, `TaxPage`, `LoginPage`) to `React.lazy(() => import("@/pages/..."))` with `<Suspense fallback={...}>` around the `Routes`; keep redirects/routes/auth guard (`RequireAuth` or equivalent) behavior identical. Fallback should be a lightweight loading element (reuse `components/common/States.tsx` if suitable). Verify `npx tsc --noEmit`, `npx vitest run`, and `npm run build` all pass and the build emits multiple route chunks (main entry chunk should drop well below 500 kB; report the chunk list).
- Ensure nothing breaks under vitest/jsdom (if tests import pages directly, they still work; if the build splits vendor code automatically, do not add manual `manualChunks` unless needed).

**Component tests** (add 3–5 focused tests using `@testing-library/react` — already a devDependency — and the setup in `frontend/src/test/setup.ts`; inspect `components/forms/SliderField.test.tsx` for the established pattern):
- Suggested targets (pick what is stable/low-mocking): `components/common/CategoryBreakdown.tsx` renders empty state and rows; `components/scenarios/ScenarioBar` renders nothing/saved list and fires delete with confirm; `components/imports/DocumentUploadCard.tsx` warnings alert renders each warning (and duplicate texts keep unique keys) with a mocked `api` module; `components/grid/DataGrid` renders empty message. Mock `@/lib/api` (or use `vi.mock`) instead of hitting the network. Keep tests deterministic and fast; don't snapshot huge DOM.

**No backend changes.** Update README only if you add user-visible notes (not needed otherwise).

**Acceptance:** full frontend verification loop green; report chunk sizes from `npm run build`. **DONE — see §11.4a.**

---

### 11.5–11.9 Design-first candidates — DO NOT CODE WITHOUT A LEAD-APPROVED SPEC

**All five shipped (2026-12-20):** 11.5 → §11.5a (`specs/edited_fields_spec.md`), 11.6 → §11.6a (`specs/tax_hub_spec.md`), 11.7 → §11.7a (`specs/alerts_spec.md`), 11.8 → §11.8a (`specs/budget_targets_spec.md`), 11.9 → §11.9a (`specs/mortgage_planner_spec.md`). Each spec carries a STATUS stamp with the resolved open questions. The original BRIEFs follow for reference.

For each of these, the first step is a short design spec in `specs/<name>_spec.md` (contract, formulas, routes, schema changes, tests) reviewed by the lead. Do not invent tax rules, investment advice logic, or external integrations on your own.

- **11.5 Edit extracted document fields before commit + TIN/EIN masking.** Today `commit_document` re-runs `_build_preview` (including LLM extraction) from the uploaded bytes/text, so the preview fields are read-only. Sketch: add an optional `fields` object to `DocumentCommitRequest` (re-validated via the existing `W2Fields`/`Tax1099Fields`/`MortgageFields`/`BankStatementFields` models + the same `_coerce_*`/`*_warnings` path; skip the LLM when provided; fingerprint still from raw/text); frontend makes preview fields editable (money as decimal strings validated client-side) before commit. TIN masking is a small separate frontend slice: mask `ein`/`tin` in `w2FieldRows`/`tax1099FieldRows` (`lib/documents.ts`) e.g. show last 4 digits with a reveal toggle; no storage change. Needs product confirmation of the commit contract change; split into two slices (masking can ship alone).
- **11.6 Tax hub upgrades**: quarterly estimated-tax tracker / safe-harbor status (compare withholding from `tax_documents` Box 2/17 against estimated tax from `GET /api/investments/tax`), lot-level cost basis + wash-sale calendar, tax-time package export (W-2/1099 vs ledger reconciliation), TIN masking. Involves tax rules → spec first, lead approves exact formulas; no tax-law improvisation.
- **11.7 Notifications / alerts**: upcoming bills, projected balance dips (from 11.2), forecast-vs-actual drift (calibration), low OCR confidence uploads. Needs a channel decision (SMTP email vs ntfy vs web-only history) and env/config additions; design first.
- **11.8 Per-category budget targets**: monthly target per category stored in Payments settings JSON (no migration, like `starting_cash`), compared to actual trailing-month spend in the Payments report; Settings entry + report summary/warning. Design first (data shape, section placement).
- **11.9 Mortgage / debt payoff planner**: uses `mortgage_statements` (balance, rate, payment) + Payments Forecast: extra-principal what-if, amortization schedule, payoff date. Deterministic Decimal math; exponential/closed-form or month-by-month amortization; design first.

### 11.10 Longer-term ideas (do not start unless the user asks)

Still candidates: broker positions/order-history visibility in the Investments report, multiple named goals with progress tracking, full JSON data export/restore, and the module-splitting refactor of `documents.py` / `sections.py` / `schemas.py` (coordinate with the lead; move code without behavior changes and keep tests green after each move).

**Skipped for now (user decision 2026-12-20) — do not implement, plan, or raise these again unless the user re-opens them:**
- **OCR degradation path** — the deferred vision-LLM fallback for stubborn scans (§8.3) / any alternative OCR engine. OCR stays exactly as shipped: Ghostscript + Tesseract CLI, fail-safe `([], [])`, low-confidence warnings, no vision model, no new OCR dependencies.
- **Bulk import workflows** — multi-file uploads, OFX/QFX statement support (single-file CSV/PDF import stays as-is).
- **Multi-user / household accounts** — the app stays single-owner login (`APP_USERNAME`/`APP_PASSWORD_HASH`).
- **PWA / mobile polish** — no PWA manifest/service worker/mobile-specific app work.
