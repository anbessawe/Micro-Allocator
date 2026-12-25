# Codebase map — micro-allocator

> **Why this file exists:** a durable, low-token orientation map so agent
> sessions stop re-reading the whole tree to find things. Read this FIRST,
> then open only the files you need. Update it whenever a folder's purpose,
> a major symbol's location, or the test/deploy commands change.
>
> **Companion docs:**
> - `AGENTS.md` — hard rules (Decimal-only money, core air-gap, VETO fail-safe, paper/live isolation)
> - `.opencode/rules/` — the same rules in per-topic slices (ai-airgap, financial-ledger)
> - `architecturalnotes.md` — the rehaul: §0 decision log (D1–D14), §5 target architecture, §8 slice plan, §12 implementation record. **The single source of truth for *why* the code is shaped this way.**
> - `note.md` — backlog (§11) and slice detail
> - `specs/category_policy_spec.md` — the QUEUED rule-engine spec (the only surviving spec; the shipped ones were deleted 2026-12-23)

Last verified: 2026-12-24 (at `main` = §12.7zn stage 2 — the sweep: every remaining `<DataGrid>` call site migrated to the ONE `DataTable` implementation (zebra striping + hover added), `DataGrid.tsx` + `ag-grid-*` deleted, `renderers.tsx` stripped to the explicit-props action cells, on top of stage 1.5 (the density fix + the import grids' select-and-apply) and stage 1 (the primitive + the editable Payments/Incomes transaction grids); 548 backend / 613 frontend green).

---

## 1. Mental model (one paragraph)

Deterministic personal-finance app: **FastAPI + SQLAlchemy + PostgreSQL**
(`api/`) serving a **React + Vite + Tailwind/shadcn-style UI** (`frontend/`),
plus a legacy **pure-Python CLI/engine** (`core/` + `runner.py`, `ai/`,
`scanners/`, `engines/`, `ops/`) that the web app does not depend on. Money is
`decimal.Decimal` (ROUND_HALF_UP) stored as TEXT everywhere in the ledger. The
`accounts` backbone (S1) binds every imported transaction to a bank/card/loan
account; imports are the single upload entry point (§12.2). The LLM (omlx on
m4-max) only runs lazily inside `api/services/documents.py` extraction — the
deterministic side never calls it.

---

## 2. Top-level folder map

| Folder | What it is | Read when |
|---|---|---|
| `api/` | The FastAPI service: routers, services, schemas, models, auth, config | Any backend work. See §3. |
| `frontend/` | React SPA (Vite). `src/components`, `src/lib`, `src/pages`, `src/types.ts` | Any UI work. See §4. |
| `core/` | Deterministic ledger engine (broker/ledger/db). **Air-gapped**: must never import `ai`, `ollama`, `httpx`, `requests`, `edgar` (AST test enforces). | CLI/ledger-engine work only. |
| `ai/` | Lazy LLM helpers (`extract.py`, `gate.py`) used by the document pipeline | Extraction tuning. |
| `engines/` | `allocation.py`, `sec_radar.py` — strategy-side engines | Backlog strategy features. |
| `scanners/` | `watchlist.py` — the watchlist scanner | Scanner work. |
| `ops/` | `config.py`, `notify.py`, `scorecard.py`, `security.py` — runner-side ops | CLI/ops work. |
| `alembic/` | DB migrations (`alembic/versions/`) | Schema changes (additive-only policy). |
| `tests/` | **All** pytest (backend + golden fixtures + AST air-gap test) | Every backend change. See §5. |
| `specs/` | `category_policy_spec.md` (QUEUED rule engine) + `data_table_spec.md` (§12.7zn — the TanStack DataTable template: the prop contract, the 3-tier migration map for the 34 `<DataGrid>` call sites, the two-stage rollout; ALL stages shipped — stage 2 closed the sweep and deleted `DataGrid`/`ag-grid-*`) — the other shipped specs were deleted 2026-12-23; their contracts live in note.md's slice tables + git history | When the rule engine is designed; when the bulk endpoint becomes worth it. |
| `fixtures/`, `exports/`, `data/` | Test fixtures, export dumps, SQLite/DB files (`data/paper_ledger.db`, `data/live_ledger.db`) | Rarely. |
| `runner.py` | CLI entry for the core engine | CLI work. |
| `docker-compose.prod.yml`, `Dockerfile` | Prod stack (postgres + web + scheduler; CI publishes the image to GHCR and deploys over Tailscale SSH). | Deploy. See §6. |

---

## 3. `api/` — backend layout

### 3.1 Files

| File | Role |
|---|---|
| `main.py` | FastAPI app + router mounting |
| `models.py` | SQLAlchemy models (money = TEXT): `Account`, `Transaction` (§12.7zo: nullable indexed `bucket` tag — `deposit`/`payment`/`loan`, written at commit by `imports._transaction_bucket`), `Transfer`, `ImportBatch`, `RecurringEntry` (table `recurring_entries`), `DocumentImport`, `MortgageStatement`, `TaxDocument`, `LedgerEntry`, `KVState`, `MerchantRule`, `FinancialCategory` (§12.7zo: not-null `bucket` column, default `"payment"` — the relatedness grouping; seeded via `seed.CATEGORY_BUCKETS`) |
| `schemas.py` | ALL pydantic request/response schemas (~2,700 lines). Money arrives as decimal strings (`_strict_decimal` rejects floats). Key anchors below. |
| `database.py` | Engine/session, `money()`, `parse_decimal()` helpers |
| `auth.py` | `require_user` dependency (session/password) |
| `config.py` | Settings (env; `LLM_API_KEY`, `LLM_HOST`, `ALPACA_PAPER`…) |
| `migrations.py`, `seed.py` | Startup migration runner + seed data (merchant rules + categories; `DEFAULT_CATEGORIES`/`DEFAULT_MERCHANT_RULES` — §12.7zi adds the BOA card-payment family `payment from chk`/`recurring from chk` → Transfers and re-points the legacy `mobil` rule Transportation → Shopping via `_LEGACY_RULE_REPOINT`; §12.7zj promotes the prod vocabulary's 92 manual rules + 6 categories (`Merchandise`/`Gas/Automotive`/`Fee/Interest Charge`/`Other Services`/`Phone/Cable`/`Internet`) into the seed so "keep" and "rebuild" agree — the seed is the vocabulary's single source of truth — plus the spaced-variant `kinder care` → Kids pattern; §12.7zm adds `newrez-shellpoin` → Mortgage at priority 0 — the 16-char pattern must beat the 7-char "paid to" on the equal-priority length tiebreak, a bare `"newrez"` (6) would lose; §12.7zo adds `CATEGORY_BUCKETS` (deposit: the 9 income categories + Refund; loan: Mortgage + Debt Payments; payment: the 26 spend/catchall + Withdrawals + Transfers) + `KIND_BUCKETS` (checking → payment) + the `seed_defaults` bucket pass AND the legacy-row backfill — a NULL-bucket transaction is tagged from its bound account's kind, falling back to its category's bucket, idempotently) |

### 3.2 Routers (`api/routers/`)

| Router | Prefix | Notes |
|---|---|---|
| `accounts.py` | `/api/accounts` | CRUD + `/bind`, `/activity/{id}`, `/transfers`, `/transfers/monthly` (§12.7zl — the monthly transfer totals; every month from first to last, zeros included), `DELETE /transfers/orphans` (§12.7zk — the legless-ghost sweep), `/reconciliation`, `/forecast` |
| `documents.py` | `/api/documents` | `/preview`, `/commit`, `/tax-documents`, `/mortgage-statements`, `DELETE /mortgage-statements/{id}` (§12.7zg — the statements table was insert-only), `/mortgage-statements/{id}/schedule-suggestion`, `/payments/mortgage-planner`, DELETE (audit rows only) |
| `imports.py` | CSV `/preview`, `/commit`, batch history, merchant rules + `/rules/rerun` (re-apply engine) + `/batches/purge` (drop reverted ghosts) |
| `incomes.py`, `sections.py`, `tracker.py`, `scenarios.py`, `dashboard.py` | various | Incomes waterfall/sources/allocations + §12.7zl `GET /incomes/sources/monthly` (the per-source monthly income series — top 8 + "Other sources" fold, every month on every row), §12.7zl `GET /overall/category-monthly` (the per-category monthly spend — top 6 + "Other" fold), section targets, recurring entries & tracker, scenarios, dashboard; `tracker.create_category` (§12.7zo: the manual category's bucket derives from the sign class — income → deposit, else payment — an explicit `CategoryCreate.bucket` wins) |

### 3.3 Services (`api/services/`) — business logic

| Service | Responsibility | Key symbols |
|---|---|---|
| `documents.py` | Document pipeline (PDF/text → LLM extract → validate → commit) | `preview_document`, `commit_document`, `_commit_bank` (+ `_parse_ending_balance`/`_ending_as_of_date` — §12.7ze: the extracted ending balance wins when rows carry no running_balance; §12.7zo: each preview row's group row is keyed by the bridge CSV's stable line number so that row's review-selected `source_id` rides the imports bridge), `_bank_account_groups` (first-appearance label order), `_resolve_group_account_ids` (account_ids 1:1 alignment), `_match_account_labels` (D11 number matching), `_suggest_account_kinds` + `_classify_account_type` + `_ACCOUNT_PRODUCT_KINDS` (§12.7zf: per-label kind suggestion from the statement's product words / label keywords), `_account_spec_from_label` + `_auto_create_account` (silent auto-create: digits-first → institution+number → label-as-institution; never fails the commit), `_account_create_from_spec` (§12.7zm: the kind-aware asset default — `credit_card`/`mortgage` specs create non-asset accounts), `suggest_account_label`, `mortgage_schedule_suggestion`, `mortgage_payoff_plan`, `_bank_bridge_csv` (statement rows → imports CSV; optional Category column carries per-row overrides) |
| `imports.py` | CSV preview/commit/dedupe/merchant rules | `preview_import`, `commit_import` (§12.7zo: every inserted Transaction is tagged with its bucket via `_transaction_bucket` — bound-account kind (`KIND_BUCKETS`) → generic statement label (`_LABEL_BUCKETS`: Debit→deposit, Credit Card→payment, Mortgage→loan) → the category's bucket; and a per-row `source_id` validated against the sources table — unknown id → 400), `_plan_transfer_pairs`, `pair_legs` (cross-group transfer pairing, sign-based), `import_hash`, `list_import_batches`, `unbound_counts_by_batch` (bind-batch card feed), `rerun_rule_engine` (§12.7z: re-apply rules to existing rows; catchall/orphan guard), `purge_reverted_batches` (§12.7za: drop reverted ghost rows), `_legless_transfer_ids`/`purge_orphan_transfers` (§12.7zk: the ghost-Transfer sweep — a Transfer whose legs are all gone dies with the revert / the reset; cross-batch pairs survive while any leg lives), `WITHDRAWAL_PATTERNS` (§12.7zd: the built-in atm/withdrwl fallback — checked before `TRANSFER_PATTERNS`), `_suggest_category` (§12.7zi: the SIGN-AWARE chain — the first sign-compatible rule match wins; all-incompatible matches AND a positive built-in-Withdrawals match (an "ATM … DEPOSIT" row) sink to the §12.7c Refund sign instead of the opposite-signed category the commit would 400), `_unruled_families`/`_unruled_families_for_rows`/`_statement_suggestion_rows`/`propose_category_suggestion`/`accept_category_suggestion` (§12.7y-next + §12.7zh-next: the shared unruled-family core feeds the gate for BOTH the CSV `csv_text` and the statements `rows` suggest sources — a per-row category override claims its row like a bank label) |
| `accounts.py` | Account CRUD + binding | `create_account` (409 on normalized dup), `normalize_account_number` (digits-only, D11), `find_account`, `bind_transactions`, `account_activity`, `transfers_ledger`, `transfers_monthly` (§12.7zl: one point per month from the first to the last transfer, zeros included — the continuous-x-axis internal-flow chart), `delete_account` (unbinds, keeps Transfer rows), `purge_orphan_transfers` (§12.7zk: delegates to the imports sweep — the endpoint + the reset script's ghost cleaner) |
| `banking.py` | Balance forecasts (S5) + debt summary (D6/D13, slice C) | `banking_balance_forecast`, `debt_summary` (paid-to-date reconstruction: observed balance-delta primary, payment-decomposition fallback, planner fail-safe) |
| `reconciliation.py` | Deposits/transfers/loans reconciliation (S3) | `reconciliation_report` |
| `incomes.py` | Sources, allocations, waterfall (S4); §12.7zj: the trailing-window `_period` anchors naive-local wall-clock (matching the stored dates — the aware-UTC bound used to drop same-day rows from `days=1` fallbacks); §12.7zk: `propose_income_source_suggestions` — the deterministic unassigned-income source proposals (`_source_family_label` normalizes NFCU boilerplate/digit-tokens/role-tails/merchant-codes into the source name + bind needle, `_source_kind_for` heuristics, largest-12 cap) | |
| `ledger.py`, `tax.py`, `tracker.py`, `sections.py`, `scenarios.py`, `alerts.py` | Ledger/tax/recurring/sections/scenarios/alerts | `sections.py` §12.7zl: `income_source_monthly` (per-source monthly income — `SOURCE_MONTHLY_TOP` 8 + "Other sources" fold, the `Unassigned` bucket, every month on every row zeros included) + `category_monthly` (per-category monthly spend — `CATEGORY_MONTHLY_TOP` 6 + "Other" fold); `alerts.py`: `_collect_alert_items` (unfiltered feed), `acknowledge_alerts` (§12.7zc: kv_state `alerts_acknowledged` key→due-date; idempotent; the feed suppresses while the due-date matches) |
| `invest_advisor.py` | Investable-cash advisor (slice B, §12.7n) | `invest_advice` (projected month-end cash − emergency-reserve floor + omlx-gated AI verdict), `invest` (one-click bank→brokerage transfer pair + ledger deposit), `_scheduled_net` (recurring-occurrence net flow for the projection month) |

### 3.4 Schema anchors (`api/schemas.py`)

| Schema | Line ≈ | Purpose |
|---|---|---|
| `AccountCreate` / `AccountUpdate` / `AccountResponse` | 2240/2265/2311 | accounts backbone; `ACCOUNT_KINDS` at 2229 |
| `AccountMatch` / `AccountBindRequest` / `AccountBindResult` | 2336/2349/2358 | import-path account resolution + bind |
| `DocumentPreview` (`.account_labels`, `.account_matches`, `.suggested_kinds`) | 2020 | bank-statement binding preview + §12.7zf per-label kind suggestion |
| `ImportPreviewResponse` (`.account_match`) | 470+ | CSV-path account suggestion (D11 digits-first, institution/label, then `_KIND_LABELS` type-style); `None` = missing-account flow |
| `DocumentCommitRequest` (`.account_ids`) / `DocumentCommitResult` (`.bound_accounts`) | 2044/2081 | commit contract: ids align with `_bank_account_groups` order; `bound_accounts` feeds the confirmation panel |
| `AlertAckRequest` / `AlertAckResponse` | 2186/2205 | §12.7zc alert acknowledge (`keys[]` → `{acknowledged}`) |
| `MortgageSuggestionResponse` | 2142 | shape == `RecurringEntryCreate`; POST straight to `/api/tracker/recurring` |
| `RecurringEntryCreate` | 625 | schedule create payload |
| `IncomeWaterfallResponse` etc. (S4) | 2503+ | incomes rehaul; §12.7zk: `IncomeSourceSuggestion`/`IncomeSourceSuggestionsResponse` (name/kind/row_count/amount/examples/bind_needles/existing_source_id) |
| `SourceMonthlyResponse` / `CategoryMonthlyResponse` / `TransfersMonthlyResponse` (§12.7zl) | ~2088/2183/3082 | the monthly-series shapes: `SourceMonthPoint`/`SourceMonthlyRow` (source + months + total), `CategoryMonthPoint`/`CategoryMonthlyRow` (a point is `{month, amount}` — the category lives on the row), `TransferMonthPoint`/`TransfersMonthlyResponse` (months + total_transfers) |
| `BankingForecastResponse` (S5) | 2647+ | forecast curves |
| `ImportCommitRow.source_id` / `BankRow.source_id` / `CategoryResponse.bucket` / `CategoryCreate.bucket` / `TransactionResponse.bucket` (§12.7zo) | 664 / documents.py:520 / 313 / 339 / 487 | the bucket + source channels: the commit-row source id (validated backend-side), the bank-row source id, the category bucket (`Literal["deposit","payment","loan"]`, optional on create — derived from the sign class when absent) and the transaction bucket tag |

---

## 4. `frontend/src/` — UI layout

### 4.1 Structure

| Path | Role |
|---|---|
| `types.ts` | ALL API types. S1 block starts ≈ line 1029 (`AccountKind`, `Account`, activity, transfers, reconciliation, forecast); §12.7zl monthly-series block (`SourceMonthlyResponse`/`CategoryMonthlyResponse`/`TransfersMonthlyResponse` + point/row interfaces) sits after `IncomeReport` |
| `lib/api.ts` | `api.get/post/put/delete` + auth; the only HTTP layer |
| `lib/hooks.ts` | `useAsyncData` (the data-fetch pattern everywhere) |
| `lib/accounts.ts` | **Pure helpers, already unit-tested**: `bankCommitAccountIds` (label→ids for commit), `defaultBankSelections` (preview→selections), `groupAccountsByKind`, `accountDisplayName` |
| `lib/importQueue.ts` | Queue item types: `DocumentQueueItem.accountSelections` (99), `CsvQueueItem.accountId` (115), `planScan`, `itemKey`; §12.7zo — `CsvQueueItem.sourceOverrides` (line → source id) + `DocumentQueueItem.rowSourceOverrides` (`date|description` → source id), both reset on re-preview and carried onto the commit payload |
| `lib/documents.ts` | `bankRows`, `describeCommit` (297), `mortgageScheduleSeed` (317), `commitFieldsFor` (carries the preview's non-row bank fields verbatim — `rows_status`/`ending_balance`/`ending_balance_date`/`account_type`; §12.7zo — patches `source_id` onto each row from the 5th `sourceOverrides` argument), `editableFieldsFor` |
| `lib/format.ts` | `safeErrorMessage`, `formatDateTime`, money formatters |
| `lib/imports.ts` | `buildCommitRows(preview, overrides, sourceOverrides?)` — §12.7zo adds the per-line source-id overrides carried onto the commit rows (`source_id` validated backend-side against the sources table); `batchDisplayName`, `categorySourceLabel`, `rowStatus*`, `newCategory*`, etc. |
| `lib/` (others) | `banking.ts`, `budget.ts`, `cashflow.ts`, `incomes.ts` (`INCOME_SOURCE_KIND_LABELS`/`INCOME_SOURCE_KIND_ORDER` — the 10-kind IRS-mapped vocabulary; `IncomeSourcesCard`'s kind Select derives from the ORDER list so it never drifts), `mortgage.ts`, `recurring.ts`, `scenarios.ts`, `tax.ts`, `alerts.ts`, `baselines.ts`, `deflate.ts` — each with a co-located `.test.ts` |
| `components/ui/` | shadcn-style primitives (Button, Card, Select, Alert, Input, Label, Badge…). **No Dialog/Modal primitive exists** — popups are inline panels or sonner toasts |
| `components/imports/` | `ImportsInbox.tsx` (queue owner, ~1080 lines; §12.7zo — fetches `/api/incomes/sources` via `useAsyncData` next to categories/accounts and passes `sources` + the source-override handlers to both import items; the CSV commit carries `item.sourceOverrides`, the document commit carries `rowSourceOverrides` through `commitFieldsFor`) + `DocumentImportItem.tsx` (incl. `CommitConfirmation` panel + the bank rows grid — §12.7zn stage 1.5: a `DataTable` with the Category column as an in-cell dropdown AND the bulk-apply target; selecting rows + "Apply Category…" writes `rowCategoryOverrides` (`date|description` keys, read by `commitFieldsFor`) so multiple rows get categories during review; §12.7zo: the same grid's **Source** column — in-cell dropdown + bulk-apply writing `rowSourceOverrides`, `"— unassigned —"` clears; `RowCategoryCell` deleted; `parsedSeedFor` §12.7zf pre-fills the create form from `suggested_kinds`; the `AiCategorySuggestionsCard` mount for bank statements, §12.7zh-next), `CsvImportItem.tsx` (+ tests — same §12.7zn stage 1.5 `DataTable` grid: Category in-cell dropdown + bulk-apply into the queue's `overrides` (line keys, read by `buildCommitRows`), plus the compact filter row + pagination; §12.7zo: the **Source** column with the same in-cell/bulk-apply contract writing `sourceOverrides` — cell index 6 after Category — and `buildCommitRows(preview, overrides, sourceOverrides)` carrying `source_id` onto the commit row) — the CSV item pre-selects `preview.account_match` and shows the missing-account create/select flow. AI suggestions (§12.7y-next → §12.7zh-next): `AiCategorySuggestionsCard.tsx` is the SHARED ask/accept card — `CategoryMappingPanel` mounts it for the CSV path, `DocumentImportItem` for the statements path (`onSuggest`/`onAcceptSuggestion` props; `ImportsInbox` posts the statement rows + `rowCategoryOverrides` to the same `/api/imports/rules/suggest` + accept endpoints). History: `ImportsHistoryCard.tsx` (§12.7zh — the CONSOLIDATED one-table history: batches + document audit rows joined via `ImportBatch.document_import_id`, pure `joinHistoryRows` export, per-row Revert/Delete + purge; what `ImportsHistoryTab` renders; §12.7zk — every header sorts via `SortableHeader` (aria-sort + icons, `rowSortKey`/`compareRows`), the fill status renders as `Filled`/`Filled · reverted`/`Saved` via `rowStatusLabel`, and `ImportsPage` remounts it on the `pages/imports/importsRevision.ts` store bump the Inbox's `markCommitted` fires — the committed queue item leaves after `COMMITTED_LINGER_MS`). `ImportHistoryCard.tsx` retitled "Import batches" (batch-only view, kept); `DocumentImportsHistoryCard` deleted — fully superseded. |
| `components/banking/`, `mortgage/`, `incomes/`, `recurring/`, `section/`, `scenarios/`, `alerts/`, `charts/`, `grid/`, `forms/`, `layout/`, `common/` | Per-section cards; `MortgageSummaryCard.tsx` shows the schedule-seed POST pattern (74–92); `banking/BindBatchesCard.tsx` (bind-batch card, `BankingSettingsTab`); `banking/AccountEditDialog.tsx` (submits the FULL account identity — kind/asset/rate/lender/loan/notes; §12.7v); `incomes/IncomeSourcesCard.tsx` (§12.7zk: the "Suggested sources for unassigned income" panel — one Accept & bind per proposal: create the source (409-recovery re-fetches the id) then `PUT /sources/{id}/bind` with the family's needle; both lists reload after); `charts/StackedBarChart.tsx` (§12.7zl: the stacked-bar primitive — one bar per month, segments bottom-up, zero months render an axis marker, `role="img"` + `aria-label` on the root div, ~8-tick x-axis cap; feeds the spending-composition, budget-vs-actual and transfer-flow charts); `charts/MultiLineChart.tsx` (§12.7zl: the optional `xLabels` prop — real month ticks instead of numeric indices); `common/PeriodPicker.tsx` (`PeriodRange`, `thisMonthRange`, `rangeQuery` — the report-tabs period control); `common/TransactionEditDialog.tsx` (§12.7zm: the Account Select with an "Unbound" item — fetches `/api/accounts` inside the dialog via `useAsyncData`, both grid callers stay prop-free; a failed fetch leaves the row's binding in the PUT); `grid/DataTable.tsx` (§12.7zn stage 1 + 1.5 + 2: the ONE table template — stage 2 made it the ONLY one: all 30 remaining call sites migrated, `DataGrid.tsx` + `ag-grid-*` deleted, zebra `bg-muted/30` + `hover:bg-muted/50` rows added — a headless TanStack v9 `useTable` grid rendered with the app's own primitives; `data`/`columns`/`getRowId`/`height`/`loading`/`emptyMessage` mirror the old `DataGrid`, plus `editable`/`onCellEdit`/`onBulkApply`; selection checkbox column + the "{n} of {m} selected · [Apply …] · Clear" action bar (renders only once a row is selected — the stage-1.5 density fix); per-column + global filters with a `<datalist>` of the distinct values present; `columns[].edit: { kind: "select", options }` in-cell dropdowns; compact `text-xs`/`py-1` rows + 460 px default height; client-side pagination 10/25/50; `grid/renderers.tsx` stripped to the three action cells with the EXPLICIT `ActionCellProps` signature only — the AG Grid dual signature + the whole `valueFormatter` library deleted with the last `DataGrid` call sites; call sites import `formatMoney`/`formatDate`/… from `lib/format` directly); `alerts/AlertsFeedCard.tsx` (§12.7zc: per-alert Acknowledge + Acknowledge all buttons → `POST /api/alerts/acknowledge`; helpers in `lib/alerts.ts`). Rules (§12.7zh): Imports → Rules is the single home (`ImportsRulesTab` exports `MerchantRulesCard` + `MerchantRulesSummaryCard`); `BankingSettingsTab` renders only `MerchantRulesSummaryCard` (rule count + "Manage rules" link) |
| `pages/` | `BankingPage.tsx`, `ImportsPage.tsx`, `IncomesPage.tsx`, `LoansPage.tsx` (§12.7zo — the Loans section: `loans/LoansReportTab` mounts `DebtSummaryCard`, `loans/LoansForecastTab` mounts `DebtSummaryCard` + `MortgagePlannerCard`, `loans/LoansSettingsTab` mounts `MortgageSummaryCard` + `LoansReconciliationCard` (the loan-recon section moved out of `BankingReportTab`'s Reconciliation card); the old mounts in `BankingReportTab`/`BankingForecastTab`/`PaymentsSettingsTab` are gone) + per-page tab dirs |

### 4.2 The import flow (most-edited path — know this cold)

1. `ImportsInbox` queues files (`planScan`), runs sequential document previews (`previewDocument` → `POST /api/documents/preview`), and seeds `defaultBankSelections` so every label starts pre-bound to its best match.
2. `DocumentImportItem` renders review UI; **bind-Selects exist at ≈461–527 but render only when the parent passes `accounts` + `onAccountSelectionChange`**; the bank rows grid's Category column (§12.7v) keys overrides by `date|description` into `rowCategoryOverrides`, which `commitFieldsFor` patches onto the commit's rows.
3. `commitDocument`/`commitDocumentClean` post `POST /api/documents/commit` **with** `account_ids` (per-label selections via `bankCommitAccountIds`); backend contract ready (`DocumentCommitRequest.account_ids`).
4. Backend `_commit_bank` binds per label group via `_resolve_group_account_ids`; unbound labels fall back to `_auto_create_account` (D11 digits-first, then institution+number); result carries `batch_ids` + `bound_accounts` + warnings. `CommitConfirmation` then renders the post-commit panel (counts, label → account, "Auto-created" badge, Banking-settings hint) and `ImportsInbox` calls `accounts.reload()` so new accounts appear immediately.
5. CSV path is fully wired (`CsvImportItem` → `accountId` → `commit_import`).

---

## 5. Tests & verification commands

| Suite | Command | Baseline |
|---|---|---|
| Backend pytest | `/private/var/folders/rb/phywhcrx2f3bgyzjpvf2p7h00000gn/T/opencode/ma-venv/bin/python -m pytest tests/ -q` | **558 green** (§12.7zo — the category buckets (`FinancialCategory.bucket` + `Transaction.bucket` + migration 0017 + the seed/KIND/LABEL bucket maps + the legacy-row backfill in `seed_defaults`), the `ImportCommitRow.source_id` channel + the bank-bridge source_id line-number keying, the manual-category sign-class derivation, +5 imports bucket/source tests, +4 tracker bucket tests, +1 bank-commit source test — on top of §12.7zm the post-import triad — the NewRez seed rule + golden row, the card-as-non-asset auto-create contract — on top of §12.7zl the monthly-series endpoints — `GET /incomes/sources/monthly`, `GET /overall/category-monthly`, `GET /accounts/transfers/monthly` with the zero-fill shared-axis contract + the top-N folds — on top of §12.7zk the ghost-transfer sweep + the unassigned-income source proposals — revert kills legless Transfers, `DELETE /transfers/orphans`, the reset-script sweep, `GET /incomes/sources/suggestions` — on top of §12.7zj the seed becomes the vocabulary's single source of truth — 92 promoted manual rules + 6 categories + the spaced-`kinder care` pattern + the trailing-window naive-local anchor fix — on top of §12.7zi sign-aware rule chain + the built-in-pattern sign guard (ATM deposits sink to Refund) + the BOA card-payment seed family + the folder-import acceptance driver — on top of §12.7zh-next statements AI-suggest rows variant: `StatementSuggestionRow` + exactly-one-source validator + the shared `_unruled_families_for_rows` core — on top of §12.7zh dashboard optimization: `cash_balance`/`net_worth_incl_cash`, unassigned-income + uncategorized-row report fields, the `document_import_id` batch→audit link + migration 0016 — on top of §source-kinds + §waterfall-period + §12.7ze follow-up + §12.7zg + §12.7ze–zf/zc/zd + §12.7y/§12.7z/§12.7za/§12.7yb) |
| Backend (venv alt) | `PY=…/ma-venv/bin/python; $PY -m pytest` | same |
| Frontend | `cd frontend && npm run test` (vitest) | **627 green** (§12.7zo — the Loans section (`LoansPage.test.tsx` +4: report/forecast/settings/default-fallback), the review grids' Source-column tests (CsvImportItem +2, DocumentImportItem +2, ImportsInbox +2), the `buildCommitRows`/`commitFieldsFor` source contracts (imports.test +2, documents.test +2) + the re-pointed BankingForecastTab suite — on top of §12.7zn stage 2 — the sweep: `DataGrid.test.tsx` deleted (−2), every migrated tab's suite re-run green without edits; on top of stage 1.5 — the import-preview grids' select-during-review + in-cell-dropdown tests (3) + the re-pointed ImportsInbox override-commit test, on top of stage 1 — the `DataTable.test.tsx` primitive suite (12) + the migrated Payments grid's bulk-apply + in-cell-dropdown integration tests (2) on top of §12.7zm — the TransactionEditDialog account-binding tests (rebind / unbind / failed-fetch-keeps-binding) on top of §12.7zl's `StackedBarChart` unit tests + the report-tab chart assertions + §12.7zk's committed-item queue + filled/sorted history + the source-proposal panel tests) |
| Frontend build/typecheck | `cd frontend && npm run build` + `npx tsc --noEmit` | must pass (§12.7zn stage 2: `dist/assets` ~1.0 MB total, the ag-grid chunk gone; no chunk-size warning) |
| Golden fixtures | `tests/test_golden_fixtures.py` — pins the full prod-shaped statement commits incl. `account_ids` alignment/dup/short-list degradation |

Backend test files: `test_api_accounts.py`, `test_api_documents.py`,
`test_api_imports.py`, `test_api_incomes.py`, `test_api_sections.py`,
`test_api_tracker.py`, `test_api_tax.py`, `test_api_scenarios.py`,
`test_invest_advisor.py`, `test_gate.py`,
`test_golden_fixtures.py`, + conftest/support. Frontend tests are
co-located `*.test.ts(x)` next to sources.

---

## 6. Prod / deploy

- Remote: `ssh meeks@100.70.66.15 'wsl -d Ubuntu -- bash -lc "…"'` (Tailscale host `100.70.66.15`, repo at `~/micro-allocator`).
- Deploy: `git pull` + `docker compose -f docker-compose.prod.yml up -d --build`.
- URL: https://money.cascadeplanner.com · DB via `docker-compose.prod.yml exec -T postgres psql`.
- **Prod API credentials** (for curl/session calls): username `Michaelhaile83@gmail.com` (case-insensitive), temporary password `h6aX6EPcGMZyDnk` (user-created 2026-12-21; the user will swap to a personal password later via the UI change-password card). Login: `POST /api/auth/login` with `{"username": "...", "password": "..."}` → session cookie.
- **Prod smoke test:** `scripts/prod_smoke.py` (stdlib urllib; login → openapi check → live-gate suggest → commit catchall row → accept → idempotent re-accept → full cleanup to 0 batches). Run it as `cat scripts/prod_smoke.py | ssh meeks@100.70.66.15 'wsl -d Ubuntu -- bash -lc "cat > /tmp/prod_smoke.py && python3 /tmp/prod_smoke.py"'` — the heredoc/scp detour is dead; stdin is the only reliable transfer (scp lands on the host, not inside WSL). Its CSV carries NO Category column on purpose: a labelled row is claimed at the chain's "bank" step, so the unruled-family pre-filter only sees label-less exports (the real UX shape).
- **Prod walkthrough script:** `scripts/prod_walkthrough.py` (§12.7 verification: clean slate → live-omlx preview of eStmt_2026-01-06.pdf → account create with the suggested kind → commit → Zelle split → balance/alerts/reports). The statement PDF lives in the user's Downloads; pipe it to the WSL box first (`cat "…/eStmt_2026-01-06.pdf" | ssh … 'cat > ~/data/eStmt_2026-01-06.pdf'`).
- **Prod reset script ("clean the app"):** `scripts/prod_reset.py` — one idempotent run clears mortgage statements / recurring entries / import batches (revert + purge) / document audit rows / accounts (`--keep-cash` keeps the accounts + balances), then prints the final state. **When the user asks for a clean app, run THIS** — don't re-derive the cleanup. Pipe it: `cat scripts/prod_reset.py | ssh meeks@100.70.66.15 'wsl -d Ubuntu -- bash -lc "cat > /tmp/reset.py && python3 /tmp/reset.py"'`.
- **Folder-import acceptance driver (§12.7zi):** `scripts/folder_import_sim.py` — pure-stdlib replay of the UI queue flow for a whole folder (planScan walk → documents preview/commit with `commitFieldsFor`-equivalent field rebuild → CSV preview/commit with `buildCommitRows`, the shared Capital One label, bind-select defaults from `account_match`, accept-all AI suggestions, mortgage schedule seed) with one whole-file retry per entry (transient omlx gate timeouts). Run inside WSL: `python3 /tmp/fis.py ~/import-test/Financial\ Statements`. Exit 0 = every queued file previewed AND committed with zero errors.
- Prod DB notes (2026-12-21): **wiped for a fresh import** — 0 transactions / 0 batches / 0 doc imports / 0 accounts (38 financial_categories + kv_state aliases kept). Previously 455 unbound transactions. Reports gated on accounts > 0 look empty until the fresh import creates them.
- LLM: omlx on m4-max (Tailscale `100.92.57.68:11434`, model `Qwen4-35B-A3B-Uncensored-oQ4e-mtp`, key via `LLM_API_KEY`). Ollama fallbacks are legacy.

---

## 7. Gotchas (live quirks — absorbed from the old note.md §6)

- **`formatPercent` has two behaviors.** Numbers → `toFixed(1)`; decimal strings → integer string-shift truncation at 2 decimals (not rounding). The Tax tab deliberately uses its own `rateToPercentLabel`. Update tests + call sites knowingly.
- **No JSON floats for money.** Pydantic `_strict_decimal` rejects floats/bools/non-finite; scenario payloads use `_reject_json_floats` (422). `MultiLineChart` converts to JS `Number` for SVG geometry only — display, not money math.
- **Uploads are pure JSON, not multipart.** CSV imports send `{csv_text}`; document uploads send `{text}`/`{raw_base64}` (client-side base64). No `UploadFile`/`python-multipart` anywhere — keep it that way.
- **Cadence occurrence math lives in `sections._occurrence_offsets`** — returns `(label_index, months_from_start)` pairs; `months_from_start` is what `duration_months` cuts off against. Legacy named scenarios saved before cadence default to `monthly` on apply.
- **OCR is Ghostscript + Tesseract, degrade-safe.** `ocr_pdf_pages` fails safe to `([], [])`; `MAX_PDF_PAGES = 25` → 400. Tests monkeypatch `subprocess.run` — no real binary/LLM/network in the suite; bootstrap env vars before importing the app (copy `tests/test_api_tax.py`).
- **`LLM_HOST` guard is warn-only.** Unset counts as local; `100.` (Tailscale CGNAT) is on the local list, so prod's omlx endpoint (`100.92.57.68:11434`) passes silently. omlx requires a non-empty `Bearer` key.
- **Alembic parity.** `tests/test_migrations.py` asserts head == `0017_category_buckets`; every new migration updates that assertion. Use `op.batch_alter_table` when altering existing tables/constraints (SQLite-safe); keep `server_default` on added not-null columns (SQLite can't drop a default).
- **`InvestmentsSettings.splits` must include all four buckets** (`core`, `radar`, `shield`, `income`) summing to 1 — a GET→PUT round trip used to 422 when `income` was dropped.
- **Testing-library quirks.** jsdom `File` lacks `.text()`/`webkitRelativePath` (define in helpers); Radix Select needs `fireEvent.click(trigger)` then `click(itemText)`; AG Grid rows rendered async (`findByText`; cell renderers needed `waitFor` with a 4s timeout — the layout pass was the slow part; the stage-2 DataTable rows are synchronous, so the `waitFor`s remain harmless); jsdom lacks `ResizeObserver` (shared stub in `src/test/setup.ts`) and `scrollIntoView` (per-file `Element.prototype` stub); Radix Switch is `role="switch"` — a `<Label htmlFor>` does not reach it, query by role; StrictMode inflates `api.get` counts (assert `>=`); `mockReset()` in `beforeEach` wipes factory impls; `getByText` is exact-normalized — use function matchers for split/long text; **two renders in one test share the screen** — `cleanup()` between renders when asserting per-render button clicks.

---

## 8. Current state / open threads (as of this commit)

- **Shipped:** the post-import triad (§12.7zm: the NewRez seed rule + the kind-aware card auto-create + the edit-dialog account binding) on top of the §12.7zl monthly-series graphs slice (`a2c32fb`) and the BOA eStmt support slice (`278d7e5` §12.7ze–zf + zc + zd: ending balance, kind suggestion, alert ack, Withdrawals category). Prod ran the eStmt_2026-01-06.pdf walkthrough end-to-end (preview → account create with the suggested kind → commit → Zelle split → reports); the atm/withdrwl rules re-pointed to Withdrawals on deploy. Prod one-offs ride the §12.7zm deploy: recategorize the 12 NewRez rows (Transfers → Mortgage), flip account 60 `is_asset=false`, bind the NewRez schedule to account 57. Prod runs `a2c32fb` until this deploy lands.
- **Queued (user's order):** 1. mortgage schedule-seed offer at commit; 2. incomes/forecast latest-tx anchoring fix; 3. router `ValueError→400` boilerplate collapse (58 blocks across 8 routers).
- **Blocked on user:** S6 (W-2 template + investment statements, D7/D12); the statements-pipeline AI suggestions (the §12.7yb follow-up) wait on the user's W-2 template + investment statements.

---

## 9. Maintenance rules for this file

1. When a folder's purpose changes → edit §2.
2. When a new service/router/schema block ships → add a row (§3) — one line, keep it terse.
3. When a lib helper or component becomes load-bearing → §4.
4. When the test baseline changes → §5.
5. When a live quirk bites (or one is found) → add it to §7 (gotchas).
6. Never paste code here; this file is a map, not a narrative (narrative lives in `architecturalnotes.md` §12).