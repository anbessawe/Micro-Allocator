# Handoff Note — micro-allocator

**Snapshot:** 2026-12-20 · code HEAD = audit fixes `8b9aac0` (audit fixes + cleanup over §8 polish `13ebf9a`); §8 track COMPLETE: CSV importer, W-2/mortgage/bank/1099 extraction, Tax section, bank-PDF placement + preview status column, mortgage schedule seed, OCR + confidence + local-LLM guard, Statement Import source label; prod DB at `0007_tax_documents_form_type`; repo head migration is `0007_tax_documents_form_type`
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
- **Next work:** §8 is **COMPLETE** — core + all three polish follow-ups committed/pushed/deployed (HEAD `13ebf9a`); the audit pass and its fixes are committed/pushed too (HEAD `8b9aac0`, 148 backend / 149 frontend tests). Possible future directions (not yet requested): the user's §9 "wanted" items beyond ingestion (e.g. vision-LLM fallback for stubborn scans, more document kinds), resolving the deferred duplicate-commit product decision, or a module-splitting refactor.
- **Also wanted by the user (design approved in principle):** AI document ingestion — bank statements (CSV/PDF), mortgage statements (PDF), W-2s (PDF) → extracted, validated, previewed, then committed to transactions / recurring schedules / tax records. Full design + OCR choice in §8; CSV foundation (§8.5 step 1) is done.
- **Working tree:** clean; HEAD `8b9aac0` (audit fixes) committed/pushed; prod DB at `0007_tax_documents_form_type`. CI auto-deploys on push. The §8 track is complete; the audit pass is complete. Deferred product decisions from the audit: whether `commit_document` should block re-committing an already-seen fingerprint (currently warns at preview; mortgage commits insert a new `mortgage_statements` row each time — a 409/confirmation is the open choice), and a future logical split of the oversized modules (`documents.py`, `sections.py`, `schemas.py`).

---

## 1. Non-negotiable engineering rules

From `AGENTS.md`, `README.md`, `.opencode/rules/*.md`:

1. **Money is exact.** All currency, share counts, prices, and tax math use `decimal.Decimal` with `ROUND_HALF_UP` (Python) and decimal strings / BigInt cents (frontend). Never `float` for money. API payloads carry money as **decimal strings**; Pydantic `_strict_decimal` rejects JSON floats; scenario payloads reject nested floats (`_reject_json_floats`, 422). On Postgres, money columns are `NUMERIC(18,2)`, shares `NUMERIC(28,9)`; SQLite tests store them as TEXT.
2. **`core/` air-gap (AST-tested).** `core/` must never import `ai`, `ollama`, `httpx`, `requests`, or `edgar`. Deterministic Python only.
3. **Paper vs live isolation.** `ALPACA_PAPER=true` uses `data/paper_ledger.db` + `virtual_cap`; `ALPACA_PAPER=false` uses `data/live_ledger.db`. The web app's Postgres store is separate; the scheduled runner (`runner.py --use-app-db`) operates on the same Postgres ledger and honors `kv_state.trading_mode` (`paper|live|off`).
4. **AI fail-safe.** Ollama/omlx calls use Pydantic `model_json_schema()`, `temperature=0.0`, and default to `VETO` on timeout/connection/validation failure.
5. **Tax/ledger formulas.** `tax_escrow = max(0, net_taxable × tax_rate)`; `safe_to_pocket = max(0, net_taxable − tax_escrow − payouts)`; a realized loss starts a 31-day IRS wash-sale lockout. Default `tax_rate = 0.27` (federal + Georgia).
6. **Schema changes = Alembic revision** for Postgres (`alembic/versions/`, `alembic revision --autogenerate -m "..."`), and `tests/test_migrations.py` must stay green (it asserts the head revision and ORM↔migration parity). SQLite/tests still use `create_all`. Legacy DBs are stamped at `0001_baseline` then upgraded to head (`0002_named_scenarios`).
7. **IA contract.** Report tabs are read-only summaries; Settings tabs own entry/edit forms; Forecast tabs are playgrounds (sliders/levers, saved-plan-vs-what-if in ONE chart + ONE timeline per section). All grids are AG Grid Community. Details in `specs/tab_separation_design.md` and README.
8. **Workflow.** Load the `fullstack-guardian` skill before coding; inspect before editing; keep edits surgical; verify with backend pytest + frontend `tsc`/vitest/`npm run build` until green before committing. Never silence type errors or leave TODOs.

---

## 2. Verification commands (what "green" means)

As of `946e45e` (updated after the CSV importer slice):

| Check | Command | Result |
| --- | --- | --- |
| Backend tests | `python -m pytest tests/ -q` | **148 passed** |
| Frontend typecheck | `cd frontend && npx tsc --noEmit` | clean |
| Frontend tests | `cd frontend && npx vitest run` | **149 passed**, 8 files |
| Frontend prod build | `cd frontend && npm run build` | ok (Vite warns on >500 kB chunk; expected) |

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
5. Containers: `micro-allocator-web-1`, `-scheduler-1`, `-postgres-1`. The web container runs `alembic upgrade head` on startup under a Postgres advisory lock. Prod DB is currently at `0005_calibration_snapshots` (`forecast_snapshots`; `0004` added `recurring_entries.cadence`; `0003` brought `merchant_rules` + `transactions.import_hash`).

---

## 4. Code map

### Backend (`api/`)
- `api/main.py` — FastAPI app, routers (sections, scenarios, tracker, dashboard, auth), serves `frontend/dist`.
- `api/models.py` — ORM: `Transaction`, `AppSetting`, `RecurringEntry`, `NamedScenario`, ledger/positions/wash locks/kv_state, tracker tables.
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
- `api/services/imports.py` — CSV bank import parser + commit/dedupe (`preview_import`, `commit_import`, `import_hash`) and merchant rule CRUD; router `api/routers/imports.py` mounted at `/api/imports`. Design: `specs/csv_bank_import_design.md`.
- `api/migrations.py` — runs Alembic upgrade at startup (stamps legacy DBs at `0001_baseline`).
- `alembic/versions/0001_baseline_baseline_schema.py`, `0002_named_scenarios.py`, `0003_bank_imports.py` (merchant rules + `transactions.import_hash`), `0004_schedule_cadence.py` (`recurring_entries.cadence`), `0005_calibration_snapshots.py` (`forecast_snapshots`).
- `core/`, `engines/`, `ai/`, `ops/`, `runner.py` — deterministic engine + scanner/runner/security. `ai/gate.py` is the existing OpenAI-compatible LLM client pattern (stdlib `urllib` to `LLM_HOST`, Pydantic `model_json_schema()`, `temperature=0.0`, fail-safe) to copy for future `ai/extract.py`. `ops/config.py` defaults `llm_model` (`Qwen4-35B-A3B-Uncensored-oQ4e-mtp`); prod `LLM_HOST` defaults to `http://host.docker.internal:11434` (local Ollama/omlx). Tests: `tests/test_migrations.py`, `tests/test_core.py`, `tests/test_engines.py`, `tests/test_gate.py`, `tests/test_runner.py`, etc.

### Frontend (`frontend/src/`)
- `App.tsx` routes; `pages/InvestmentsPage.tsx` (+ `pages/investments/{InvestmentsReportTab,InvestmentsForecastTab,InvestmentsSettingsTab}.tsx`); same per-tab split for `incomes/`, `payments/`, `overall/`. Tax lives in `pages/TaxPage.tsx` + `pages/tax/TaxTab.tsx` (its own section at `/tax`).
- `components/charts/ForecastPlaygroundCard.tsx` — the unified playground: category sliders (seeded from baselines with Mean/Median + outlier toggle), `globalLevers`, `extraControls`, `overlays`, `scenarios`, `onSave`/`saveBusy`/`isDirty`/`onResetAll`, one `MultiLineChart` + `TimelineSlider`, collapsed table.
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
  `{imported, skipped_duplicates, transaction_ids, skipped_lines}`; validates
  category existence and sign rules, inserts in one transaction, sets
  `source="CSV Import"` and `notes="Imported from <filename>"` (unless row notes).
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
- Category suggestion order: bank category (if it exists) → matching rule
  (priority desc, then longest pattern) → `Other Income`/`Other Expenses`
  fallback by sign (shown for review in the UI).
- Frontend: `components/imports/BankImportCard.tsx` (upload CSV → preview →
  summary/warnings → grid → fallback-category review selects → invalid rows →
  commit; includes merchant-rule management) wired into Incomes Settings and
  Payments Settings; pure helpers in `lib/imports.ts` + `lib/imports.test.ts`.
  `GET /api/imports/preview` 404s — the route is POST-only (a plain curl
  smoke check of that path will always show 404).

---

## 6. Gotchas / known quirks

- **`InvestmentsSettings.splits`** must include all four buckets (`core`, `radar`, `shield`, `income`) summing to 1; the default was fixed to include `"income": "0.00"` (a GET→PUT defaults round-trip used to 422). Don't drop it.
- **`formatPercent`** uses integer string-shift truncation (not rounding) — existing tests encode that. Tax tab deliberately uses its own `rateToPercentLabel`. If you touch `formatPercent`, update tests and both call sites knowingly.
- **No JSON floats for money.** Pydantic schemas use strict decimal coercion; scenario payloads use `_reject_json_floats`. The frontend `MultiLineChart` converts decimal strings to JS `Number` for SVG geometry only — that's display, not money math.
- **CSV imports send JSON, not multipart.** The browser reads the file with `File.text()` and posts `{csv_text, ...}`; no `UploadFile`/`python-multipart` today. The §8.2 document design still assumes multipart — keep that in mind when adding PDF uploads (multipart becomes genuinely necessary there).
- **Commit payload `filename`.** `BankImportCard` sends `filename ?? ""` because the backend field defaults to `""`; the backend renders `"Imported from CSV"` when no filename is given.
- **Category levers vs assumptions.** Save assumptions persists the section settings; category lever overrides only persist via named scenarios.
- **Scenario apply path.** `useNamedScenarios` calls the page callback (`applyScenario`); on success it applies `appliedLevers` into the card (keyed by `appliedToken`). When adding scenario fields, update: page state, build/validate functions, and the defensive key checks in each `applyScenario`.
- **Recurring schedules now support cadence.** `recurring_entries.cadence` is one of `monthly` (default) | `quarterly` | `annual` | `one_time` (migration `0004_schedule_cadence`; `tests/test_migrations.py` asserts that head). Occurrence math lives in `api/services/sections.py::_occurrence_offsets`, which returns `(label_index, months_from_start)` pairs — `label_index` buckets into the forecast array, `months_from_start` is what `duration_months` must be compared against (a schedule starting mid-horizon still pays on its first month). Scenario rows carry `cadence` optionally (omitted = `monthly`, the backend default); legacy named scenarios saved before cadence existed default to `monthly` on apply in both forecast tabs.
- **`_forecast_series`** computes the saved income/payment base from the trailing `history_months` **mean**, while playground levers seed from the 3-month baseline (mean/median + outliers). Item #4 unifies this.
- **Overall forecast** currently chains income/payments/investments and reports `projected_net_worth = investment value + cumulative net cash flow` with no starting cash buffer (item #2) and no surplus sweep (item #3).
- **Alembic test parity.** `tests/test_migrations.py` asserts head revision == `0005_calibration_snapshots` today; every new migration must update that assertion and keep model↔migration parity.
- **Subagent/non-interactive shells** don't have the temp venv on PATH; always invoke the venv python explicitly or recreate it (see §2).
- **OCR is degrade-safe by design.** `ocrmypdf` (via `pikepdf`) has no cp315 wheel yet, so `pip install ocrmypdf` FAILS in the local Python 3.15 test venv — that's expected and fine: `ocr_pdf_pages` imports it lazily inside the function and swallows every exception to `[]`, so the whole suite stays green without it (prod is 3.12-slim, where the wheel exists). If you need real OCR locally, use a 3.12 venv; tests never call the real binary.
- **`LLM_HOST` guard is warn-only.** `llm_host_is_local()` treats an UNSET host as local (extraction fails safe to a VETO anyway) and matches substring markers (`localhost`, `127.0.0.1`, `0.0.0.0`, `::1`, `host.docker.internal`, `.internal`, `.lan`). Prod's default `http://host.docker.internal:11434` is deliberately on the local list. Tests monkeypatch `LLM_HOST` env + `ai_extract.extract_structured`; nothing in the suite calls the real OCR binary or LLM.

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
- **Vision LLM via Ollama (Qwen-VL style)** — skips OCR by sending page images, but the configured model (`Qwen4-35B-A3B-Uncensored-oQ4e-mtp`) is text-only, needs a separate vision model resident, and is less deterministic. Keep as a *later* fallback for ugly statements only.
- **Cloud OCR (Textract / Google / Azure)** — best accuracy, rejected: statements and W-2s are PII and the privacy stance is local-only.

### 8.4 Privacy & security

- Prod `LLM_HOST` is the user's local Ollama/omlx (`host.docker.internal:11434`), so extraction text can stay on the user's own host. Add a local-only guard: warn/refuse to send document text to a `LLM_HOST` that is not localhost/internal/private; no cloud egress by default.
- Auth-gate every upload/preview/commit endpoint; allowlist content types (`application/pdf`, `text/csv`); cap file size (~10 MB) and page count (~25); reject unknown/oversized files with clear errors.
- Do **not** log extracted text or PII; avoid returning raw file content in error messages; store only `sha256` + parsed data unless the user explicitly archives documents.
- Keep `core/` air-gapped: OCR/LLM/extraction code lives in `api/services/` and `ai/`, never imported by `core/` (the AST test enforces this).
- Tests must use synthetic/fake statement text — never commit real bank/W-2 data or fixtures.

### 8.5 Phased delivery

1. **CSV bank importer foundation** (§8.1): preview/commit, merchant→category rules, dedupe hash, preview grid UI. Deterministic, no AI, no OCR deps. **Done** — JSON bodies (no `python-multipart`/`UploadFile` needed; the browser reads the file with `file.text()`).
2. **Document extraction (text-layer PDFs + CSV):** `ai/extract.py`, `api/services/documents.py`, upload/preview/commit endpoints, `tax_documents` + `merchant_rules` migration, W-2 and mortgage extraction (rigid, easiest), bank PDF extraction, reconciliation checks, preview UI. **Done** — backend in `58d112a` (pure-JSON bodies: PDFs travel as base64, no multipart; `document_imports` audit + `tax_documents` upsert + `mortgage_statements` insert-only + reconciliation warnings), frontend slice in `b90e05d` (`DocumentUploadCard` + history/summary cards + Tax section "Employment income & withholding" fed by `GET /api/documents/tax-documents`), and the bank-statement PDF placement slice in `4063830` (upload cards in both settings tabs + AG Grid bank preview per `specs/bank_pdf_placement_spec.md`). OCR shipped with step 4 below.
3. **Tax Center + mortgage integration:** "Employment income & withholding" section (read-only W-2 totals + withholding vs estimated tax), mortgage card/auto-filled schedule in Payments; 1099-INT/DIV if wanted. **Done** — the W-2 read-only section (now in the dedicated **Tax** section at `/tax`) and the mortgage summary card shipped with the frontend slice; the auto-filled recurring schedule shipped with the schedule-suggestion slice (`GET /api/documents/mortgage-statements/{id}/schedule-suggestion` + the "Seed monthly schedule" button on the Payments mortgage summary card, posting straight to `POST /api/tracker/recurring`); 1099-INT/DIV ingestion shipped in `791117c` (kind `tax_1099`, migration `0007_tax_documents_form_type`, DIV ledger cross-check warning, Form column on the Tax grid).
4. **Scanned-image OCR:** add OCRmyPDF/Tesseract deps to Dockerfile/requirements, Tesseract confidence flags, test on synthetic scans. Add vision-LLM fallback only if needed. **Done (core)** — `ocr_pdf_pages` in `api/services/documents.py` (lazy `ocrmypdf` import, `skip_text=True`, temp files cleaned up in `finally`, any failure degrades to `[]` so the endpoint never 500s); `prepare_document_text` tries OCR for image-only PDFs and returns the new `"pdf-ocr"` source (added to the `DocumentPreview.source` Literal + the frontend `types.ts` union), with an "OCR'd from a scanned PDF" review warning in `_build_preview`; the no-text-layer 400 message now mentions OCR; `ocrmypdf>=16.0` in requirements.txt and `tesseract-ocr tesseract-ocr-eng ghostscript qpdf` in the Dockerfile apt line. Confidence flags are deferred (ocrmypdf TSV is a follow-up) — the review warning covers the manual-review intent. The §8.4 local-only guard shipped with it: `llm_host_is_local()` (localhost/127.0.0.1/0.0.0.0/::1/host.docker.internal/.internal/.lan markers; unset counts as local) and a warn-only "LLM_HOST is not local" preview warning.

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
- Current baselines to preserve or intentionally update: 78 backend tests, 86 frontend tests (4 files).
- For document/AI ingestion work (§8): never call a real LLM or OCR binary in unit tests — inject/monkeypatch the extractor, use fake OpenAI-compatible responses, and synthetic PDFs/CSVs only (no real PII). Test the reconciliation checks directly.

---

## 10. Open decisions (confirm with user as needed)

- ~~Whether #1 cadence should extend `recurring_entries` with new columns vs. a new `planned_items` table~~ — resolved: **new `cadence` column** on `recurring_entries` (migration `0004_schedule_cadence`); less churn, one-offs fit as `cadence = one_time` rows.
- ~~Whether #2/#3 Overall switches and `starting_cash` persist in `section:overall` settings (recommended) or stay what-if-only~~ — **resolved: both persist** in `section:overall` settings JSON (`starting_cash` default `0.00`; `sweep_surplus` default `false`). No migrations needed — settings are a JSON blob.
- ~~Whether #9 calibration snapshots are written at "Save assumptions" time only, or also by a monthly scheduler job~~ — **resolved: both.** `save_section_settings` captures that section's snapshots (fail-safe), and the daily runner cycle refreshes all three sections (fail-safe via `db.session`). No separate monthly job needed.
- Return convention for #5 — **resolved: explicit `return_convention` choice** (`nominal` APR/12 default, backward-compatible; `effective` annual equivalent), user picks per assumption set.
- #5(c) annual contribution step-up (+2%/yr deposit raise) — deferred; revisit only if the user wants it after seeing the sweep/duration levers.
- Document ingestion defaults (§8.6): CSV importer first, text-layer PDFs first (OCR later), local-only LLM guard, W-2 first before 1099s, upload cards in Settings; mortgage storage either a small `mortgage_profiles` table or recurring entry + summary card.
