# Handoff Note — micro-allocator

**Snapshot:** 2026-12-19 · HEAD `946e45e` (pushed, CI green, deployed to https://money.cascadeplanner.com)
**For:** whoever picks up next (another agent or qwen4), especially if the previous model's free quota runs out.
Read this file top-to-bottom before editing anything, then read `AGENTS.md`, `.opencode/rules/*.md`, and `README.md`.

---

## 0. TL;DR

- **Just shipped (live in prod):** Investments Tax Center, robust category baselines (mean/median + outlier exclusion), named forecast scenarios with URL restore and save-diff confirmation.
- **Next work (already approved by the user — they answered "all of them"):** the 12 forecast improvements in §7. Recommended order is in §7.3.
- **After that:** CSV bank importer with preview-then-commit, merchant→category rules, and dedupe (§8).
- **Working tree:** clean at `946e45e`. Everything below is described relative to that commit.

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

As of `946e45e`:

| Check | Command | Result |
| --- | --- | --- |
| Backend tests | `python -m pytest tests/ -q` | **78 passed** |
| Frontend typecheck | `cd frontend && npx tsc --noEmit` | clean |
| Frontend tests | `cd frontend && npx vitest run` | **86 passed**, 4 files |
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
5. Containers: `micro-allocator-web-1`, `-scheduler-1`, `-postgres-1`. The web container runs `alembic upgrade head` on startup under a Postgres advisory lock. Prod DB is currently at `0002_named_scenarios`.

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
- `api/migrations.py` — runs Alembic upgrade at startup (stamps legacy DBs at `0001_baseline`).
- `alembic/versions/0001_baseline_baseline_schema.py`, `0002_named_scenarios.py`.
- `core/`, `engines/`, `ai/`, `ops/`, `runner.py` — deterministic engine + scanner/runner/security. `tests/test_migrations.py`, `tests/test_core.py`, `tests/test_engines.py`, `tests/test_gate.py`, `tests/test_runner.py`, etc.

### Frontend (`frontend/src/`)
- `App.tsx` routes; `pages/InvestmentsPage.tsx` (+ `pages/investments/{InvestmentsReportTab,InvestmentsForecastTab,InvestmentsSettingsTab,InvestmentsTaxTab}.tsx`); same per-tab split for `incomes/`, `payments/`, `overall/`.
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
- Tab at `/investments/tax` (`InvestmentsTaxTab.tsx`, wired in `InvestmentsPage.tsx` SectionTabs); custom `rateToPercentLabel` string-shift (does not use the buggy `formatPercent`).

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

## 6. Gotchas / known quirks

- **`InvestmentsSettings.splits`** must include all four buckets (`core`, `radar`, `shield`, `income`) summing to 1; the default was fixed to include `"income": "0.00"` (a GET→PUT defaults round-trip used to 422). Don't drop it.
- **`formatPercent`** uses integer string-shift truncation (not rounding) — existing tests encode that. Tax tab deliberately uses its own `rateToPercentLabel`. If you touch `formatPercent`, update tests and both call sites knowingly.
- **No JSON floats for money.** Pydantic schemas use strict decimal coercion; scenario payloads use `_reject_json_floats`. The frontend `MultiLineChart` converts decimal strings to JS `Number` for SVG geometry only — that's display, not money math.
- **Category levers vs assumptions.** Save assumptions persists the section settings; category lever overrides only persist via named scenarios.
- **Scenario apply path.** `useNamedScenarios` calls the page callback (`applyScenario`); on success it applies `appliedLevers` into the card (keyed by `appliedToken`). When adding scenario fields, update: page state, build/validate functions, and the defensive key checks in each `applyScenario`.
- **Recurring schedules are monthly-only today** (`_schedule_values` builds month offsets from `start_date`; `duration_months = 0` means ongoing). Cadence/one-off support is item #1 below.
- **`_forecast_series`** computes the saved income/payment base from the trailing `history_months` **mean**, while playground levers seed from the 3-month baseline (mean/median + outliers). Item #4 unifies this.
- **Overall forecast** currently chains income/payments/investments and reports `projected_net_worth = investment value + cumulative net cash flow` with no starting cash buffer (item #2) and no surplus sweep (item #3).
- **Alembic test parity.** `tests/test_migrations.py` asserts head revision == `0002_named_scenarios` today; every new migration must update that assertion and keep model↔migration parity.
- **Subagent/non-interactive shells** don't have the temp venv on PATH; always invoke the venv python explicitly or recreate it (see §2).

---

## 7. Immediate roadmap — forecast improvements ("all of them")

The user asked what would help forecasts; the list below was proposed and the user said **"all of them"**. Effort tags are rough (S/M/L). None of these are started — the tree is clean at `946e45e`.

### Tier 1 — Modeling realism

1. **One-off & non-monthly planned items (cadence on recurring schedules).** Add a cadence (`monthly | quarterly | annual | one-time`) and optional category to recurring entries/schedules; apply in `_schedule_values`/`_apply_growth` and the previews. This is the biggest realism gap (bonuses, quarterly taxes, insurance premiums, one-time purchases/payoffs). Touches: `api/models.py` + migration, tracker recurring schemas/router, `api/services/sections.py` (`_schedule_values` ~646, `_apply_growth` ~665, forecasts), `api/services/scenarios.py`/tabs' schedule validation (`key,label,amount,start_date,duration_months` rows), `ScenarioScheduleEditor.tsx`, `RecurringSchedulesCard.tsx`. **Effort: M.**
2. **Liquid-cash runway in Overall.** Add `starting_cash` (persisted Overall setting, default `0.00`) plus a projected cash-balance series and a "lowest cash month" marker/alert when projected cash goes negative. Touches `OverallSettings` (`api/schemas.py:480`, today only `forecast_months` + `savings_target_percent`), `overall_forecast`/`overall_scenario` (~938/~995), `OverallForecastTab.tsx` chart inputs, `OverallSettingsTab.tsx`. **Effort: M.**
3. **Sweep monthly surplus into investments.** Optional switch in Overall assumptions so income − payments surplus is compounded at the investment return instead of sitting at 0% in `cumulative_net_cash_flow`, plus optional starting cash interaction. Reconciles Overall with Investments' `monthly_deposit`. Touches `overall_forecast`, Overall settings schema + migration only if persisted, forecast tabs. **Effort: S–M.**
4. **Consistent baseline basis between saved plan and what-if.** Make saved income/payment forecasts use the same baseline settings (mean/median/outliers) as the playground levers, let the saved curve respect the chosen basis, stop the lever what-if from ignoring recurring schedules, and surface which basis the saved curve uses. Touches `_forecast_series` (~599), `income_forecast`/`payment_forecast`, baseline query params on forecast routes, playground hint text. **Effort: S–M.**
5. **Return/tax fidelity in Investments.** (a) Make the nominal-vs-effective annual return convention explicit (offer a choice or state compounding convention clearly); (b) add a dividend-yield lever taxed like income/at its own rate so forecasts match the Tax Center's dividends/escrow view instead of "gain × tax_rate"; (c) optional annual contribution step-up (e.g. +2%/yr deposit raise). Touches `investment_forecast` (~793), `investment_forecast_scenarios` (~876), `InvestmentsSettings` (+ migration if persisted), `InvestmentsForecastTab.tsx` levers, `InvestmentsTaxTab` maybe for shared dividend rate. **Effort: M.**

### Tier 2 — Decision support

6. **Goal solver.** "What monthly deposit hits $100k by <date>?", "When does principal reach $25k?", "What annual return is needed?" — deterministic inverse using the same Decimal math (closed form or binary search over ≤120 months) exposed as a preview-style endpoint + compact card. **Effort: S.**
7. **Sensitivity ranking (tornado).** Compute which lever moves the horizon outcome most (+1pt return vs +$100/mo deposit vs +1% growth vs −$100/mo payments) via a preview-style endpoint; render a compact ranked card in the playground. **Effort: M.**
8. **Today's-dollars toggle.** Deflate all projected curves at the inflation assumption so the chart shows real purchasing power (pure presentation/math toggle, no schema change). **Effort: S.**
9. **Forecast-vs-actual calibration.** Snapshot each saved forecast (or store the projection at save time/monthly) and compare to realized ledger/tracker actuals; report e.g. "6-month income forecast averaged 8% high; investments within 2%". New table + migration + endpoint + card. This converts the projection into a calibratable model. **Effort: M–L.**

### Tier 3 — Playground & comparison

10. **Saved scenarios as chart overlays in all four sections.** Investments already overlays ±2pt/no-growth; let other sections overlay selected named scenarios on the single chart with delta-at-horizon readouts (`+$4,210 at 36 mo vs saved`). Touches `ForecastPlaygroundCard` overlays API + `useNamedScenarios`/tabs. **Effort: M.**
11. **Deterministic confidence bands (low/base/high envelope).** Not stochastic — compute the projection at min/base/max return/growth/inflation and render a shaded range on the chart. Preserves explainability. **Effort: M.**
12. **Forecast export / assumption provenance.** "Export this forecast as CSV" plus a one-line provenance stamp (e.g. `saved plan · 12 mo · 6-mo mean income · 2 schedules · growth +2%/mo`). Pairs with named-scenario URLs and the Tax Center CSV. **Effort: S.**

### 7.3 Recommended build order

- **Phase A — modeling fixes (do first, highest leverage):** #1 cadence/one-offs → #2 cash runway → #3 surplus sweep → #4 consistent baseline basis → #5 investment return/tax fidelity.
  - #1 needs a migration (+ `tests/test_migrations.py` head assertion update) and touches schedule editors; #2–#4 mostly `api/services/sections.py` + settings schemas + tabs; #5 is isolated to Investments.
- **Phase B — decision support:** #6 goal solver → #7 sensitivity ranking → #8 today's-dollars toggle → #12 forecast export/provenance (all low-risk, no schema except possibly goal presets if desired).
- **Phase C — comparison & calibration:** #10 named-scenario overlays → #11 confidence bands → #9 calibration snapshots (new table + migration + monthly snapshot job/at-save capture).

For each phase: backend tests in `tests/test_api_*.py`, frontend helper tests in `frontend/src/lib/*.test.ts`, update `README.md` (formulas + routes + notes), run the full verification loop (§2), commit, push, confirm CI + prod smoke check (§3).

---

## 8. Slice after the forecast work — CSV bank importer

Agreed as the next roadmap pick once forecasts are done:

- **Preview-then-commit:** `POST .../imports/preview` parses a CSV into normalized candidate rows with per-row validation and duplicate flags; `POST .../imports/commit` inserts only approved rows in one transaction.
- **Merchant → category rules:** persisted table (+ Alembic migration) and CRUD; rules auto-suggest categories in the preview.
- **Dedupe by hash:** deterministic hash of date + amount + description + account (or similar) to prevent double imports and flag re-uploads.
- **Decimal-safe parsing:** no floats; strip currency symbols/thousands separators into `Decimal`; reject malformed rows with line numbers; signed amounts (payments negative, income positive); optional child-support flag.
- **Frontend:** upload/paste → column mapping → preview grid (AG Grid) → commit; rules management in Settings. Keep report tabs read-only.

---

## 9. Working with subagents / dividing work

- Delegate scoped edits with exact file paths and acceptance criteria; don't dump whole files/codebase into a subagent prompt.
- Parallelize non-overlapping files (e.g., backend schema+migration+service vs. frontend tab wiring) and reconcile with one full verification pass afterward.
- Always finish with the §2 verification commands; fix failures at the root cause instead of suppressing them.
- Current baselines to preserve or intentionally update: 78 backend tests, 86 frontend tests (4 files).

---

## 10. Open decisions (confirm with user as needed)

- Whether #1 cadence should extend `recurring_entries` with new columns vs. a new `planned_items` table (new columns is less churn; new table cleaner if many one-offs).
- Whether #2/#3 Overall switches and `starting_cash` persist in `section:overall` settings (recommended) or stay what-if-only.
- Whether #9 calibration snapshots are written at "Save assumptions" time only, or also by a monthly scheduler job.
- Return convention for #5 (nominal APR compounded monthly vs. effective annual) — default: make it explicit and keep backward-compatible default behavior unless the user chooses otherwise.
