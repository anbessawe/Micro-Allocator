# micro-allocator

A deterministic personal-finance and micro-investing workspace:

- **Investments** — a strict `Decimal` ledger, paper/live isolation, tax escrow,
  wash-sale lockouts, a risk scorecard, and deterministic portfolio forecasts.
- **Overall** — a combined financial view showing what comes from investments,
  what comes from income, what goes out as payments, and how those flows change
  overall financial standing.
- **Incomes** — income reporting, transaction entry, and growth projections.
- **Payments** — outflow reporting (including child support and mortgage),
  transaction entry, and inflation projections.
- **Banking** (S1) — the accounts backbone: bank/card/lender accounts with
  normalized account numbers, per-account monthly money in/out reports, and
  import binding (CSV commits carry `account_id`; bank statements bind per
  extracted account label). Transfers shipped in S2, reconciliation in S3,
  the forecast tab + debt summary in S5.
- **Incomes rehaul** (S4) — gross-to-net modeling: income sources
  (employer/client/person) + the editable allocation vocabulary
  (401k, healthcare, deferred comp, garnishment, taxes), a waterfall
  report splitting net deposits into allocated vs unallocated with the
  source/allocation breakdowns, and the W-2 baseline variance placeholder
  (lights up when a W-2 document exists).

micro-allocator is a deterministic personal-finance and micro-investing
workspace delivered as a React + FastAPI + PostgreSQL web application. The
deterministic `core/` engine and CLI runner remain available for automated
ledger operations.

**Imports** (§12.2) is the single upload entry point: select a folder (or
drop files/folders) and every importable statement inside it is queued,
previewed and committed explicitly from the **Imports → Inbox**
review queue. The per-section upload cards (CSV importer, bank statement /
mortgage / W-2 / 1099 document uploads, import history, merchant rules) were
removed from Incomes/Payments Settings — the domain cards stay where they
are.

## Goals

1. **Make the numbers explainable.** Every summary figure has a clear formula
   and underlying records viewable in the app's grids.
2. **Keep money exact.** All money, share, price, and tax calculations use
   `decimal.Decimal` with `ROUND_HALF_UP`. JavaScript never performs money math
   with floats; display helpers use BigInt cents.
3. **Separate current facts from projections.** Report tabs show recorded data;
   Forecast tabs show deterministic projections with visible assumptions.
4. **Lead with overall standing.** Users land on `/overall/report` to see how
   investment flows, income and payments combine into their net financial
   position, then drill into **Investments** to review the ledger, scorecard,
   projections and strategy settings.
5. **Respect the accounting air-gap.** `core/` stays deterministic Python and
   never imports `ai`, `ollama`, `httpx`, `requests`, or `edgar`. AI risk-gate
   calls go to the OpenAI-compatible omlx endpoint (`LLM_HOST`) via stdlib
   urllib, use Pydantic schemas and `temperature=0.0`, and fail safe to
   `VETO`.

## Information architecture

Primary navigation order: **Overall → Investments → Incomes → Payments →
Loans → Banking → Imports → Tax**. Each section has URL-addressable tabs
(Investments/Incomes/Payments/Loans/Banking carry report/forecast/settings;
Tax is a read-only report section; Imports carries inbox/history/rules):

| Section | Routes | Tabs |
| --- | --- | --- |
| Overall (default) | `/overall/report`, `/overall/forecast`, `/overall/settings` | Consolidated flows and standing, combined projection, targets |
| Investments | `/investments/report`, `/investments/forecast`, `/investments/settings` | Current portfolio, what-if forecast, persisted strategy settings |
| Incomes | `/incomes/report`, `/incomes/forecast`, `/incomes/settings` | Income summary and transactions, income projection, assumptions |
| Payments | `/payments/report`, `/payments/forecast`, `/payments/settings` | Outflow summary and transactions, payment projection, assumptions |
| Loans (§12.7zo) | `/loans/report`, `/loans/forecast`, `/loans/settings` | Combined debt summary, per-loan payoff planner, mortgage statement summary + loan reconciliation |
| Banking (S1) | `/banking/report`, `/banking/forecast`, `/banking/settings` | Accounts by type + per-account monthly in/out activity, balance curves, account CRUD, bind-batch card (bind each unbound import batch to an account) |
| Tax | `/tax/report` | Tax center: realized gains, estimated tax, wash-sale locks, W-2/1099 withholding records, CSV export |
| Imports | `/imports/inbox`, `/imports/history`, `/imports/rules` | Folder-scan review queue, import history + undo, category list + delete-with-replacement, merchant rules |

Notes:

- The root route redirects to `/overall/report`.
- Report tabs are read-only reporting: stat cards, grids, breakdowns, CSV
  export and refresh, plus low-friction row-level deletes. All entry/edit
  forms (transactions, child support, recurring schedules, deposits, payouts,
  pause toggle) live in the Settings tab.
- Child support and mortgage are **Payments** categories, not separate sections
  or sub-tabs. Child support retains a structured record (payer, recipient, case
  number) and is listed with payment records.
- **Imports hub (§12.2)** — the Inbox tab is the only upload entry point:
  select a folder (browser folder selection or drag-and-drop; up to 40 files
  per scan, `.pdf`/`.txt` → document pipeline, `.csv` → CSV pipeline, other
  extensions skipped, hidden/AppleDouble/system files ignored) and every
  importable file is queued and previewed **sequentially** — the queue is
  browser state, nothing auto-commits. Documents auto-preview on scan (kind
  sniffed server-side, overridable per item); CSVs wait for an explicit
  account label (it feeds the dedupe fingerprint) + Preview. **Commit all
  clean** commits only unflagged items; flagged items keep their manual
  Commit after review. Re-scanning the folder merges by
  `path|size|lastModified` (existing items untouched), and an empty scan
  (nothing importable found) shows an extension hint instead of a silent
  "0 files queued". The history tab lists
  every import batch (revert) and every document audit row; the rules tab
  owns the category list (usage counts + delete-with-replacement, defaulting
  to "Uncategorized") and the merchant rules.
- **Account auto-create at commit** — when a bank-statement label matches no
  account, the commit **silently auto-creates** it from the label (number
  parsing first — e.g. `EveryDay Checking - 7077096985` → institution
  `EveryDay`, kind `checking`, number `7077096985`; then institution+number;
  a label with no 4+ digit number stays unbound with a warning, never fails
  the commit). The commit response carries `bound_accounts` and the inbox
  shows a **confirmation panel** (imported/skipped counts, every label → the
  account it bound to, an "Auto-created" badge, and a hint to review/rename
  in Banking settings); the account list reloads immediately.
- **CSV bank import** (the hub's CSV pipeline): upload a statement CSV →
  preview parsed rows with suggested categories, duplicate flags and parse
  errors → commit the approved rows. Headers are
  auto-detected (`date`, `description`, `amount` or `debit`/`credit`, optional
  `category`; US month-first dates); amounts accept `$`, thousands separators
  and parentheses for negatives. Suggested categories resolve through the §12.1
  bank-category chain — bank label alias, exact/squashed name match,
  sign-compatible close match, then `merchant_rules` (higher priority, then
  longest pattern), then a **sign-mismatch sink**: when the label resolves
  to an existing app category whose sign is the OPPOSITE of the row (the
  export flipped it — e.g. "Airfare" expenses on an income-signed
  category), the row lands in the seeded **Refund** category instead of
  proposing a duplicate; then a proposed-new category, then the `Other
  Income` / `Other Expenses` fallback for review. Re-uploaded rows are
  skipped using `transactions.import_hash` (account + date + amount +
  description), comparing occurrences so genuinely identical same-day rows are
  preserved.
- **CSV account suggestion** — the CSV preview carries `account_match`: the
  existing account the file's account label resolves to (4+ digit run →
  normalized account number per D11; then institution/label equality; then
  type-style labels — "credit card" / "debit" / "mortgage" → the first
  account of that kind, unnumbered accounts ranked first). The Bind Select
  **pre-selects the match** with a hint; when nothing matches the review shows
  an **"Account missing"** alert offering select-existing or an inline
  create-account form (POST `/api/accounts`; the account number defaults to
  the typed label so future exports of the same account match by number), and
  the account list reloads immediately.
- **Bank-statement label preference** — a statement whose extracted label
  carries no 4+ digit run (the LLM returning the cardholder name) is
  upgraded to the statement's **account-number line**
  (`Account number: 3340 2895 5110`) when the deterministic fallback finds
  one — the numbered label is what matches an existing account. Digitless
  combined-statement labels (`Navy Federal Checking + Savings`) survive:
  the upgrade only replaces a digitless label when the suggestion itself
  carries digits.
- **Import history + undo** (Imports → History): every committed CSV/statement
  import is one `ImportBatch`
  (migration `0008_import_batches`) and can be reverted — the batch's tracker
  transactions are deleted and the file can be re-imported cleanly (the
  dedupe hash multiset no longer blocks it). Reverted batches show a badge
  and no action. The same tab lists every committed document (all kinds) with
  a per-row delete of the audit entry only.
- **§8.2 document extraction** (the hub's document pipeline) feeds the same
  preview→commit flow as the CSV importer (LLM rows →
  bridge CSV → dedupe by import hash) and previews its extracted transactions
  in the app's grid (date/description/amount) with a **Status** column: the
  preview response carries a `rows_status` list (per-row `duplicate` flag +
  `errors`) aligned 1:1 with `fields.rows`, computed by the same imports
  bridge the commit uses (degrades to empty status when the bridge output
  does not align). Document queue items
  follow the CSV importer's preview → warnings/duplicate badge → commit flow;
  PDFs are read client-side as base64 (caps: 10 MB raw, 400,000 characters of
  text). The preview reports its origin in `source` (`pdf-text-layer`,
  `pdf-ocr`, `pdf-no-text-layer` or `upload-text`): scanned PDFs without a text
  layer are rasterized with Ghostscript at 300 DPI grayscale and OCR'd per page
  with the Tesseract CLI (`txt` + `tsv` mode) and flagged for manual review; if
  OCR finds nothing, the upload is rejected with a 400. Tesseract's per-page
  word confidences feed `ocr_confidence` (the minimum per-page mean, 0-100, or
  `null` when the document was not OCR'd or OCR returned no confidence), the
  preview shows an "OCR confidence {n}%" badge for OCR'd documents, and appends
  one "Low OCR confidence (page N: X%)" warning per page below 60% (capped at
  the first 3). PDFs over 25 pages are rejected with a 400. The OCR step fails
  safe to `([], [])`, so the endpoint never 500s when the OCR binaries are
  absent. Bank-statement rows commit with source `"Statement Import"` (the CSV
  importer keeps `"CSV Import"`; `ImportCommitRequest.source` carries the
  label, max 40 chars), and the Incomes/Payments report transaction grids show
  a **Source** column so manual vs CSV vs statement rows are distinguishable.
  When `LLM_HOST` points at a non-local endpoint, previews additionally
  carry a warning that document text was sent remotely (warn, never block).
  Committed W-2s and 1099-INT/DIVs feed `GET /api/documents/tax-documents` into
  the Tax section's read-only "Employment income & withholding" grid (with a
  Form column; 1099 money reuses the W-2 box columns); committed mortgage
  statements feed the Payments summary card, which can auto-fill a monthly
  "Mortgage" recurring schedule from the latest statement.
- Forecast what-ifs are temporary scenario overrides in the Forecast tab. Saving
  them is an explicit action; durable assumptions live in Settings.
- The forecast playground seeds category levers from the trailing 3-month
  category baselines (`GET /api/{incomes,payments,overall}/category-baselines`)
  computed as a mean by default. Pass `method=median` for a spike-resistant
  baseline and/or `exclude_outliers=true` to drop monthly amounts above `2 ×`
  the category median when a category has at least three active months.
- The income/payment forecast endpoints share the same basis: `GET
  /api/{incomes,payments}/forecast` accept `baseline_method=mean|median` and
  `baseline_exclude_outliers=true|false` query params (and the preview bodies
  accept the same fields), and the responses echo `baseline_method` /
  `baseline_exclude_outliers`. When the history-basis fallback is used (no
  recurring schedules and no saved override), the monthly base is recomputed
  from the per-category baselines over the same 3-month window the playground
  levers seed from, so the saved curve and the what-if sliders share one
  basis. Schedule-driven curves stay schedule-driven regardless of the basis.
- Named scenarios (`named_scenarios` table, `/api/scenarios`) snapshot a
  playground what-if — the section's scenario state plus non-default category
  lever overrides — under a name per section (`investments`, `incomes`,
  `payments`, `overall`). Applying a saved scenario restores the scenario state
  and lever overrides and pins `?scenario=<id>` in the URL so the view is
  shareable and reload-safe. "Save assumptions" shows a baseline → what-if
  delta confirmation before persisting. `POST /api/scenario-overlays` replays
  up to 10 saved scenarios for one section as chart overlay curves: each
  payload is re-run through the section's forecast machinery at the saved
  horizon (or a `months` override) and the response carries the curve plus
  the baseline value, the scenario value and the delta at horizon. The
  ScenarioBar renders a per-scenario overlay toggle with the delta tooltip,
  and all four forecast tabs plot the toggled scenarios on the single chart.

## Section assumptions and formulas

### Investments

- Report data comes from the ledger tables: `ledger`, `positions`, `wash_locks`,
  `ref_registry`, and `kv_state`.
- **Trading mode** (`kv_state.trading_mode`, persisted): `paper` (default,
  simulated/Alpaca-paper fills capped by virtual capital), `live` (real Alpaca
  orders; switching requires the app password), and `off` (trading stopped and
  the ledger, positions, wash locks and `virtual_cap` zeroed out; section
  settings and tracker transactions are preserved). Switch it from Investments
  → Settings → Trading mode, or `PUT /api/trading-mode`.
- Account/bucket formulas follow the deterministic ledger contract:
  - `tax_escrow = max(0, net_taxable * tax_rate)`
  - `safe_to_pocket = max(0, net_taxable - tax_escrow - payouts)`
  - A realized loss creates a 31-day wash-sale lockout for that ticker.
- Forecast assumptions (persisted in `app_settings` under `section:investments`):
  - `expected_annual_return` — decimal annual return, default `0.10`
  - `monthly_deposit` — planned monthly contribution, default `100.00`
  - `tax_rate` — tax escrow rate, default `0.27`
  - `dividend_yield` — annual dividend yield compounded monthly on the
    invested value, default `0.00` (between `0` and `1`)
  - `dividend_tax_rate` — rate dividends are taxed at (income-style, matching
    the Tax section's dividends/escrow view), default `0.15`
  - `return_convention` — `nominal` (APR / 12 monthly; the historic default,
    matching the ledger scorecard) or `effective` (annual effective rate
    converted to its monthly equivalent)
  - `min_order` — minimum order size, default `10.00`
  - `forecast_months` — default `12`, allowed `1..120`
  - `splits` — engine weights for `core`, `radar`, `shield`, must sum to `1.0`
  - `core_weights` — ticker weights, must be non-empty, non-negative, sum to `1.0`
  - `shield_ticker` — default `SGOV`
  - `watchlist` — ticker list
- Forecast mechanics: monthly compounding uses the selected convention; each
  month's dividends (`value × dividend_yield / 12`) are reinvested and taxed
  at `dividend_tax_rate`, so `projected_tax_escrow = max(0, gain × tax_rate +
  dividend_tax)`. Points expose `projected_dividends`; responses expose
  `dividend_total`. The forecast playground has dividend-yield and dividend-tax
  levers plus a nominal/effective convention switch, and the Settings tab owns
  all three fields.
- **Goal solver** (`POST /api/investments/goal`): deterministic inverse of the
  investment forecast via binary search over the same Decimal compounding.
  Exactly one unknown is solved: a value target solves the needed annual
  return (1e-4 quantization, reachability guard, up-nudge so the projection
  meets the target); a deposit solve (`target_deposit` + companion
  `target_value`) solves the needed monthly deposit (cent quantization +
  up-nudge); a return solve (`target_return` + companion `target_value`)
  solves the month count to the target (0 when already reached, capped at
  120). The horizon comes from `horizon_months` or `target_date` (saved
  `forecast_months` fallback). The Investments forecast tab renders a compact
  Goal solver card with the three solve modes and result stat cards.
- **Settings precedence:** persisted PostgreSQL investment settings override the
  YAML runtime config for reports, deposits, payouts, and forecasts. `config.yaml`
  remains the fallback/default source.
- **Tax center** (`GET /api/investments/tax`, section `/tax`): aggregates
  recorded `SELL` profit/loss, `DIVIDEND` income and `PAYOUT` totals by calendar
  year using `Decimal` math. Estimated tax uses the same `tax_rate` (default
  `0.27`, federal + Georgia) as the escrow bucket: `estimated_tax = max(0,
  net_taxable × tax_rate)` where `net_taxable = realized_pnl + dividends`.
  Quarterly estimates cover the current tax year with IRS-style due dates
  (Apr 15, Jun 15, Sep 15, and Jan 15 of the following year). Escrow swept is
  `kv_state.tax_sgov_basis`; unswept is `max(0, estimated_tax − swept)`. Wash
  locks show remaining days (`days_remaining = 0` stays active through the
  unlock date). `GET /api/investments/tax/export.csv` downloads the per-year
  summary for filing records.
- **Tax hub upgrades (§11.6):** `GET /api/tax/safe-harbor` tracks the
  current year's withholding (Box 2 across W-2/1099 documents) plus the
  estimated tax of every quarter whose due date has passed, against a
  90%-of-current-year target (`on_track`/`short` + shortfall).
  `GET /api/tax/wash-calendar` groups the wash locks by Monday-anchored
  unlock week with a `next_unlock` pointer. `GET /api/tax/package.csv`
  downloads one filing-season CSV reconciling the stored tax documents
  (box money fields) against the ledger's per-year totals.

### Overall

The Overall report decomposes flows for the selected period. The report
tabs' **period picker** defaults to the month-to-date window and its
dropdown's first entry is **Custom range…** (the selected default): the
picker shows the custom controls — a Year select (current year back 3) +
Month select (defaults to the current month) for a whole calendar month,
and From/To date inputs for an arbitrary range or a single particular
date — with a **This month** reset button beside them. The dropdown also
offers trailing-day presets (30/90/180/365 days):

- **From investments:** period contribution deposits (`DEPOSIT`) and payouts
  taken out (`PAYOUT`), plus current investment value
  (`principal + unrealized + safe_to_pocket`), tax escrow, and safe-to-pocket.
- **From income:** total income and category breakdown from positive-amount
  transactions.
- **Payments:** total outflows and category breakdown from negative-amount
  transactions, with child support and mortgage highlighted separately.
- **Combined standing:**
  - `total_resources = total_income + investment_payouts`
  - `free_cash_flow = total_resources - total_payments - investment_contributions`
  - `net_worth = investment_value + free_cash_flow`

The Overall forecast chains the Incomes, Payments, and Investments projections
and reports monthly projected income, payments, net cash flow, investment value,
tax escrow, and projected net worth. It also tracks a **cash runway**: the
`starting_cash` Overall setting seeds a projected cash balance
(`starting_cash + cumulative net cash flow`) per month, and the response
surfaces `starting_cash`, `lowest_cash_balance` and `lowest_cash_month` (the
month the projected balance is lowest, `null` when it never drops below the
starting balance). The Overall Settings tab owns `starting_cash` (default
`0.00`, any sign); the Forecast tab flags a warning when the runway dips
negative.

The Overall Settings tab also owns the **surplus sweep** (`sweep_surplus`,
default off): when enabled, each month's non-negative income−payments surplus
is invested at the expected annual return instead of sitting at 0% in cash.
`investment_forecast` accepts per-month `sweep_amounts` and reports
`swept_surplus` per point plus `swept_surplus_total`; the combined forecast
excludes the swept total from both the cash balance and the cash side of net
worth (it already lives inside the investment value) and reports
`swept_surplus_total`. The Investments forecast grid shows the per-month
`swept_surplus` column.

The Overall forecast tab also carries a **sensitivity ranking** (tornado):
`POST /api/overall/sensitivity` nudges one saved assumption at a time —
expected annual return (Δ percentage points), monthly deposit (Δ dollars),
income growth (Δ points), payment inflation (Δ points), and every payment
category (Δ dollars) — and reports each lever's net-worth impact at the
horizon versus the saved plan, ranked by absolute impact. The card renders
the five deltas and the ranked list.

The Overall forecast tab also carries **confidence bands**:
`POST /api/overall/confidence-bands` replays the full net-worth chain three
times at the saved horizon — pessimistic nudges return/growth/inflation DOWN
by the request deltas (default ±2.00 return, ±1.00 growth/inflation, clamped
so rates stay sane), optimistic nudges them UP, and base = the saved plan —
returning low/base/high money curves. The card renders the three deltas, a
Compute Bands button, a low/base/high chart, and terminal-value + spread
badges. Note: per-month `low ≤ base ≤ high` is only guaranteed in month 1 —
net worth includes a 0%-interest cash component, so a pessimistic replay
(lower inflation) can outrun base once a schedule ends and idle cash
dominates.

The forecast playgrounds also support a **today's-dollars toggle**:
`POST /api/deflate` divides each plotted value by `(1 + rate)^i` (rate =
`monthly_rate_percent`/100; the first value is never discounted) using
Decimal cents math, and the card deflates the baseline, what-if and overlay
curves so the chart shows real purchasing power while the monthly table
keeps the nominal values. The Overall playground deflates at the saved
payment-inflation rate, the Payments playground at its lever inflation rate,
and the Investments playground at the dividend-yield proxy; a deflation
failure falls back to the nominal curves.

The Overall forecast also carries an **export + provenance stamp**:
`GET /api/overall/forecast/export.csv` downloads the saved combined forecast
as CSV (row 1 is `# provenance,<stamp>`, then the monthly columns), and
`GET /api/overall/forecast/provenance` returns the one-line stamp built from
the saved section settings — e.g. `saved plan · 12 mo · 6-mo mean income ·
2 income schedules · growth +2.0%/mo · 1 payment schedules · inflation
+1.0%/mo · return 9.00%/yr · deposit $150.00/mo`. The Overall forecast tab
renders the stamp under the settings badges and offers an Export CSV button
(same download pattern as the Tax section).

The Overall forecast tab also carries a **day-level cash-flow calendar**
(`GET /api/overall/cash-flow-calendar`): each recurring tracker schedule
expands across the horizon with its due date, signed amount and running
balance from the starting cash, so projected dips below zero are visible
before they happen. The calendar shows scheduled obligations only — no
category baselines, no surplus sweep — and may intentionally disagree with
the monthly combined forecast.

The Overall forecast tab also carries **forecast-vs-actual calibration**:
`forecast_snapshots` (migration `0005_calibration_snapshots`) stores one
idempotent row per (section, month) for the saved plan, captured whenever
assumptions are saved and refreshed by the daily runner cycle.
`GET /api/calibration?section=overall|incomes|payments` compares the
snapshots against realized actuals — tracker transactions for the income
and payment sections, the ledger bucket net worth for overall — reporting
per-month projected/actual/delta/error percent plus an aggregate verdict
(e.g. "6-month income forecast averaged 8% high"). `POST
/api/calibration/capture` refreshes snapshots on demand and `GET
/api/calibration/snapshots` lists them. The CalibrationCard in the Overall
forecast tab renders the section selector, the month-by-month table, the
verdict alert and a Capture now button.

### Incomes

- Income = transactions with `amount > 0`; categories are seeded as income
  categories.
- Forecast uses a trailing monthly average over `history_months` (default 6) of
  recorded income, or `recurring_monthly_income` as an explicit override.
- Recurring income schedules are persisted in `recurring_entries` with
  description, category, amount, start date, duration in months (`0` means
  ongoing/open-ended) and cadence (`monthly` (default), `quarterly`, `annual`,
  `one_time`). Schedules repeat every N months from their start date; a
  one-time schedule pays only on its start month. When at least one recurring
  schedule exists it takes precedence over the history average and monthly
  override. S3: schedules can bind to an account (`account_id`, nullable —
  the deposit/loan reconciliation compares bound schedules against the
  account's bound transactions); manual transactions carry the same
  optional binding via `POST /api/tracker/transactions`. S4: income
  transactions can additionally carry a `source_id` (the income-source
  axis) and `allocations` (the gross-to-net slices, validated against the
  editable allocation vocabulary); the waterfall report
  (`GET /api/incomes/waterfall`) aggregates them.
- `monthly_growth_percent` compounds monthly starting from month 1's base value.
- Forecast what-ifs can override `history_months`, `monthly_growth_percent`,
  `recurring_monthly_income` and the recurring schedule rows (`amount`,
  `start_date`, `duration_months`, `cadence`) without saving. Saved schedules
  are edited in the Incomes Settings tab.
- **Recurring detection** (Incomes/Payments Settings):
  `GET /api/tracker/recurring/suggestions` scans the transaction history and
  suggests monthly schedules the user did not type manually. Deterministic
  rules: the analysis window is `months` calendar months (default 6) ending at
  the newest transaction date; a group is (normalized description, category,
  amount sign) and must span at least `min_occurrences` (default 3)
  *consecutive* distinct months with exactly one transaction per month; every
  amount must sit within `max(10% of the median, $1.00)` of the median
  absolute amount (quantized to cents); suggested `amount` is the positive
  median. Only **monthly** cadence is detected in v1; child-support rows are
  excluded. Suggestions whose pattern already has a matching schedule (same
  kind, normalized description, equal amount) come back with `existing: true`
  and render as "Already scheduled" in the settings cards instead of an
  "Add schedule" button.
- Imported bank CSV credits land as ordinary positive transactions (source
  `CSV Import`); card/statement rows do not bypass the income/payment sign
  rules of their chosen category.
- **W-2 uploads** (Imports → Inbox) extract employer, EIN, tax year, state
  and the money boxes into `tax_documents` (upserted per tax year + issuer +
  form type); they are listed read-only in the Tax section under "Employment
  income & withholding" with a Box 2 + Box 17 total-withholding column.
- **1099-INT / 1099-DIV uploads** (Imports → Inbox) extract the payer, TIN,
  tax year and interest/dividend/withheld money into the same `tax_documents`
  store (flagged by `form_type`; INT interest maps to the Box 1 column, DIV
  ordinary/qualified dividends to the Box 1/Box 3 columns, withheld tax to
  Box 2). A committed 1099-DIV whose ordinary dividends differ from the
  ledger's `DIVIDEND` total for that tax year by more than a cent appends a
  warning at commit time (warn, never block).

### Payments

- Payments = outflows with `amount < 0`; stored amounts remain negative so the
  ledger stays signed. Reports display payment totals as positive magnitudes.
- Child support is an ordinary payment category recorded through the normal
  Add payment form; transactions in that category are flagged for the
  child-support impact totals. Mortgage is likewise a standard category.
- Forecast uses the trailing monthly average or `recurring_monthly_payments`
  override, inflated by `monthly_inflation_percent`. Saved recurring payment
  schedules (with editable amount, start date, duration months and cadence)
  take precedence over both when present.
- Forecast what-ifs can override `history_months`, `monthly_inflation_percent`,
  `recurring_monthly_payments` and the recurring schedule rows without saving.
  Saved schedules are edited in the Payments Settings tab.
- Imported bank CSV debits land as ordinary negative transactions (source
  `CSV Import`) and are categorized with the same rules as income imports;
  `Child Support` rows are auto-flagged.
- **Mortgage statements** (Imports → Inbox; the summary card stays in
  Payments → Settings) extract the lender, payment
  split, remaining balance and rate into `mortgage_statements`; the newest
  statement's summary card shows the split and audit row with delete.
- **Recurring detection** (Payments Settings): the payment half of
  `GET /api/tracker/recurring/suggestions` (see the Incomes note) surfaces
  detected monthly payment patterns as one-click schedules; amounts are the
  positive median magnitudes of the negative transaction rows.

## Stack

- **Backend:** FastAPI + SQLAlchemy 2 + Pydantic v2, PostgreSQL via
  `postgresql+psycopg://`. SQLite is supported only for local fallback and
  stores decimals as TEXT.
- **Database:** money columns are `NUMERIC(18, 2)`, share columns
  `NUMERIC(28, 9)` on PostgreSQL; Decimal values are bound as Python `Decimal`.
- **Frontend:** React 19 + Vite + TypeScript, Tailwind CSS v4, shadcn/ui-style
  components (Radix primitives), the headless TanStack v9 DataTable as the ONE
  grid template (`components/grid/DataTable.tsx`), sonner toasts.
- **Auth:** signed HttpOnly session cookie via `SessionMiddleware`, PBKDF2
  password hashes from `ops/security.py`, and in-process login rate limiting.
- **Core engine:** deterministic `core/`, `ai/`, `engines/`, `ops/`, and
  `runner.py` used by the scheduled trading runner.

## Configuration

Environment variables (`.env`):

```sh
POSTGRES_USER=micro_allocator
POSTGRES_PASSWORD=use-a-url-safe-secret
POSTGRES_DB=micro_allocator
DATABASE_URL=postgresql+psycopg://micro_allocator:micro_allocator@localhost:5432/micro_allocator
APP_USERNAME=owner
APP_PASSWORD_HASH=...        # generate with: python -m ops.security; the UI
                             # change-password card overrides it via kv_state
                             # (`app_password_hash`) — env is only the seed
SESSION_SECRET=change-me
COOKIE_SECURE=false
ALPACA_PAPER=true
ALPACA_API_KEY=
ALPACA_SECRET_KEY=
LLM_HOST=http://localhost:11434
LLM_API_KEY=
CONFIG_PATH=config.yaml
CORS_ORIGINS=
```

**LLM note:** the LLM is the **omlx server on m4-max** (Tailscale
`100.92.57.68:11434`, model `Qwen4-35B-A3B-Uncensored-oQ4e-mtp`, key via
`LLM_API_KEY`) — not Ollama; the `OLLAMA_HOST`/`host.docker.internal`
fallbacks in compose/deploy are a harmless legacy default. In prod
`LLM_HOST=http://100.92.57.68:11434` over the tailnet.

For Docker Compose, `web` connects to the bundled PostgreSQL service using
`DATABASE_URL` built from `POSTGRES_USER`, `POSTGRES_PASSWORD`, and
`POSTGRES_DB`. Keep `POSTGRES_PASSWORD` URL-safe because it is embedded in the
database URL. The FastAPI app is published on port `8000`, and the deterministic
`runner.py` cycle runs in the `scheduler` service. Required deployment secrets
are `POSTGRES_PASSWORD`, `SESSION_SECRET`, and `COOKIE_SECURE=true` for the
public HTTPS deployment.

CI builds the image once and pushes it to GHCR
(`ghcr.io/<owner>/<repo>:<short-sha>`, plus `:latest`). To have the host pull
that image instead of rebuilding, add a `GHCR_TOKEN` repository secret (a PAT
with `read:packages`); without it the deploy falls back to building on the
host. The compose services take `IMAGE_NAME` / `IMAGE_TAG`, defaulting to
`micro-allocator:latest`.

The prod image (`python:3.12-slim`, Debian bookworm) installs
`tesseract-ocr`, `tesseract-ocr-eng` and `ghostscript` via apt alongside
`build-essential`, `cron` and `tzdata`; bookworm ships Tesseract 5, and
scanned-PDF OCR drives those binaries directly (Ghostscript rasterizes at
300 DPI grayscale; the Tesseract CLI recognizes each page — Ghostscript is
AGPL but is only invoked as an external subprocess).

In production the app is exposed through the existing Cloudflare Tunnel at
`https://money.cascadeplanner.com`, routed to `http://localhost:8000`.

Paper/live isolation is preserved for the core ledger: paper mode
(`ALPACA_PAPER=true`) uses `data/paper_ledger.db` and enforces `virtual_cap`;
live mode (`ALPACA_PAPER=false`) uses `data/live_ledger.db`. The PostgreSQL
store is the primary web application database.

The scheduled runner (`runner.py --use-app-db`, wired into the `scheduler`
service) operates on the **same PostgreSQL ledger the web app displays** and
honors the persisted `kv_state.trading_mode` (paper/live/off): `off` leaves
the engine idle, `live` forces a live Alpaca client, and `paper` simulates
with virtual capital. The SQLite paper/live files remain available for the
plain `python runner.py` cycle.

## Setup and run

### Backend

```sh
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in DB/auth values
uvicorn api.main:app --reload --port 8000
```

API docs: `http://localhost:8000/api/docs`
Health check: `GET /api/health`

### Schema migrations

PostgreSQL schemas are managed by Alembic (`alembic/`). `init_db()` runs
`alembic upgrade head` on startup, serialized by a PostgreSQL advisory lock, and
stamps databases created before Alembic at the baseline revision
(`0001_baseline`) before upgrading to head (currently
`0025_money_column_type`). SQLite local databases keep using `create_all`; the
deploy's startup check (alembic fails loudly on drift) is the revision's
parity proof.

After changing `api/models.py`, generate and commit a revision:

```sh
alembic revision --autogenerate -m "describe change"
alembic upgrade head
```

### Frontend

```sh
cd frontend
npm install
npm run dev      # http://localhost:5173, proxies /api to :8000
npm run build    # typecheck + production build to frontend/dist
```

The FastAPI app serves `frontend/dist` when present.

### Core CLI runner

```sh
python runner.py                      # normal cycle (SQLite ledger)
python runner.py --simulate-deposit 100
python runner.py --replay 2026-12-01
python runner.py --use-app-db         # normal cycle on the API's PostgreSQL
                                      # ledger, honoring kv_state.trading_mode
```

## Verification (the BDD loop — §12.7zzz21)

```sh
python -m ruff check core ai api engines ops runner.py
cd frontend && npx tsc --noEmit && npm run build
```

Then the slice's `features/<slice>.feature` scenarios are walked against the
running app (see `.opencode/skills/bdd/SKILL.md`), deployed, and prod-smoked.

## Key API routes

- `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`
- `POST /api/auth/password` — change the app password from the UI
  (`current`/`new`/`confirm`, min 12 chars, rate-limited); the new hash is
  stored in `kv_state` (`app_password_hash`) as an override of the
  `APP_PASSWORD_HASH` env seed, and `login`/`me` resolve the effective hash.
- `GET /api/investments/report|forecast|settings`,
  `PUT /api/investments/settings`
- `GET /api/investments/invest-advice` (slice B: projected month-end cash
  minus the emergency-reserve floor, plus the omlx-gated AI verdict) and
  `POST /api/investments/invest` (one-click: the bank→brokerage transfer
  pair + the ledger deposit recorded together)
- `POST /api/investments/goal` (goal solver: needed return/deposit/months)
- `GET /api/investments/tax`, `GET /api/investments/tax/export.csv`
- `GET /api/tax/safe-harbor`, `GET /api/tax/wash-calendar`,
  `GET /api/tax/package.csv` (§11.6 tax hub upgrades)
- `GET /api/scenarios`, `POST /api/scenarios`,
  `PUT|DELETE /api/scenarios/{id}`
- `POST /api/scenario-overlays` (replay saved scenarios as chart curves
  with a delta-at-horizon readout)
- `GET /api/{incomes,payments,overall}/category-baselines`
  (`method=mean|median`, `exclude_outliers=true|false`)
- `GET /api/overall/report|forecast|settings`, `PUT /api/overall/settings`
  (report accepts `days=N` or an explicit `start`/`end` range, as above.)
- `GET /api/overall/cash-flow-calendar?months=N` — day-level scheduled
  income/payments calendar with a running cash balance (N 1..120, default 6).
  Every recurring schedule expands across the horizon (monthly/quarterly/
  annual/one-time, `duration_months` cut-off); income adds `+amount`,
  payments subtract `-amount`, and the running balance starts from
  `OverallSettings.starting_cash`. **Assumption:** scheduled recurring +
  one-time entries only — category baselines and the surplus sweep are
  intentionally excluded, so the calendar may disagree with the monthly
  combined forecast (which includes baselines). The response carries
  `ending_balance`, `lowest_balance` (+ date, `null` when the balance never
  dips below the starting point) and an `assumptions` provenance line.
- `POST /api/overall/sensitivity` (tornado: ranked lever impacts on net worth)
- `POST /api/overall/confidence-bands` (low/base/high replay envelope)
- `GET /api/calibration`, `GET /api/calibration/snapshots`,
  `POST /api/calibration/capture` (forecast-vs-actual snapshots)
- `GET /api/alerts?horizon_days=14` — §11.7: deterministic web-only alerts
  feed (horizon 1..90, default 14). Sources: payment schedules due within
  the horizon (`bill:`), projected balance dips below zero from the
  cash-flow calendar (`dip:`), calibration drift whose mean forecast error
  exceeds 10% (`drift:`), and committed documents with low-OCR-confidence
  warnings (`ocr:`). Each source is fail-safe (a raising source contributes
  no alerts); the feed sorts by severity (critical first), then key.
- `POST /api/deflate` (today's-dollars: deflate a money curve at a monthly rate)
- `GET /api/overall/forecast/export.csv` (CSV download with provenance stamp)
- `GET /api/overall/forecast/provenance` (one-line assumption provenance)
- `GET /api/incomes/report|forecast|settings`, `PUT /api/incomes/settings`
  (report accepts `days=N` OR an explicit `start=YYYY-MM-DD&end=YYYY-MM-DD`
  range — the PeriodPicker's month/custom selections; explicit range wins,
  `days` is the legacy fallback; inverted/oversized range → 400.
  forecast accepts `baseline_method`/`baseline_exclude_outliers`; the
  report also carries `allocations_by_transaction` — the persisted
  gross-to-net slices per income transaction, S4)
- `GET /api/incomes/sources`, `POST /api/incomes/sources`,
  `PUT /api/incomes/sources/{id}`, `DELETE /api/incomes/sources/{id}` —
  the R1/R2 income-source axis (S4 / §5.1): employer/client/person
  sources with `kind` (`w2_employer|personal|other`); 400 blank name,
  404 missing, 409 case-insensitive duplicate name.
- `GET /api/incomes/allocations`, `POST /api/incomes/allocations`,
  `DELETE /api/incomes/allocations/{name}` — the editable allocation
  vocabulary (KVState-backed, D12): the names income transactions split
  into (401k, Healthcare, Deferred Comp, Garnishment, Taxes by default).
- `GET /api/incomes/waterfall?days=90` — the gross-to-net waterfall
  report (S4 / §5.6/D4/D5/D12): net deposits split into allocated vs
  unallocated, the source and allocation breakdowns, and the latest W-2
  box-1 baseline with the deposits-vs-gross variance (null until a W-2
  exists). Deterministic — no LLM.
- `PUT /api/tracker/transactions/{id}/allocations` — replace one
  transaction's allocation slices (validated against the vocabulary and
  the transaction amount; income transactions only).
- `POST /api/tracker/transactions` also accepts `source_id` and
  `allocations` (S4): the source link and the gross-to-net slices on
  manual income entries.
- `GET /api/payments/report|forecast|settings`, `PUT /api/payments/settings`
  (report accepts `days=N` or an explicit `start`/`end` range, as above.
  forecast accepts `baseline_method`/`baseline_exclude_outliers`; settings
  carry `budget_targets` — monthly per-category targets, §11.8)
- `GET /api/payments/budget-status?months=3` — §11.8: each budget target
  vs. the category's trailing-month mean spend (worst overruns first,
  decimal strings; 400 on an out-of-range `months`)
- `PUT /api/pause`, `POST /api/deposit`, `POST /api/payout`
- `GET|POST /api/tracker/transactions`,
  `DELETE /api/tracker/transactions/{id}`
- `GET|POST /api/tracker/child-support`
- `GET|POST /api/tracker/recurring`, `PUT|DELETE /api/tracker/recurring/{id}`
- `GET /api/tracker/recurring/suggestions` — detected repeating monthly
  patterns from the transaction history (`months` 1..24 window,
  `min_occurrences` 2..12, optional `kind=income|payment` filter); each
  suggestion carries `occurrence_count`, `months_covered` and an `existing`
  flag, POSTable (after dropping `existing` rows) straight to
  `POST /api/tracker/recurring`.
- `GET /api/tracker/categories` — every category plus its `usage_count`
  (exact-name rows summed across transactions, merchant rules and recurring
  schedules); `DELETE /api/tracker/categories/{id}` — delete a category,
  moving its rows to a replacement (body `{"replacement": "Name"}`, default
  "Uncategorized", created on demand inheriting the deleted category's
  `is_income`); 400 when the replacement is the deleted category itself or
  collides with another existing category, 404 on an unknown id;
  `GET /api/tracker/export/transactions.csv`
- `GET /api/tracker/summary`, `GET /api/tracker/reports/monthly`
- `GET /api/accounts` (list, with per-account bound-transaction counts),
  `POST /api/accounts` (create; 409 when the collapsed-institution +
  normalized-number key collides), `GET|PUT|DELETE /api/accounts/{id}` —
  S1 accounts backbone (migration `0009_accounts`). Account numbers are
  stored as digits-only normalized tokens (D11: statement/CSV card numbers
  parse into them automatically). Delete unbinds the account's transactions;
  the rows survive.
- `GET /api/accounts/activity/{id}` — one account's monthly in/out/net
  series from bound transactions (decimal strings) plus
  `unbound_transaction_count`/`unbound_inflow`/`unbound_outflow` stats.
- `GET /api/accounts/transfers` — the transfer ledger (S2 / §5.1 / D2):
  one row per inter-account money movement (migration `0010_transfers`),
  counted once in net worth and excluded from the income/payment reports.
  Each row carries the from/to account ids and display labels, the
  movement amount and note, and `partially_bound` when either leg is
  still unbound.
- `GET /api/accounts/reconciliation` — the Banking reconciliation summary
  (S3 / §5.4/R4; migration `0011_account_bindings`): per-month
  expected-vs-actual deposit rows over the trailing 24 months, every
  transfer's leg-accounting status (paired/flagged) and each bound payment
  schedule's matched/mismatched/unscheduled month counts, with an
  `ok`/`review` rollup. Deterministic — no LLM.
- `GET /api/accounts/forecast?months=12&projection_months=12` — the S5
  banking forecast (§5.5/R6): per-account balance curves — each account's
  cumulative net from its bound transactions (trailing window) plus a
  projection extending the trailing-12-month average monthly net forward.
  Accounts with no bound transactions are omitted. Deterministic — no LLM.
- `GET /api/accounts/debt-summary` — the combined debt summary (S5 / D6+
  D13): the latest committed mortgage statement per loan (keyed by
  `(lender, loan_number)`, so two mortgages are two rows) with remaining
  balance, monthly payment and rate, plus the combined totals. Slice C
  (§12.7o) adds the paid-to-date view per loan: the reconstructed
  original balance (the oldest statement's balance anchors it), principal
  and interest paid to date (the observed balance delta is the primary
  signal; the payment decomposition `payment − interest − escrow` is the
  fallback), the planner's payoff month and interest-to-payoff (fail-safe
  null), `statements_on_record` and `percent_paid`. Per-loan payoff
  planning stays in the Payments planner (§11.9). Deterministic.
- `POST /api/accounts/bind` — bind an import batch's unbound rows to an
  account (body `{account_id, import_batch_id?}`; returns `{bound,
  account_id}`).
- `POST /api/imports/preview`, `POST /api/imports/commit` — CSV bank statement
  preview → commit (header auto-mapping, merchant→category rules, multiset
  dedupe via `transactions.import_hash`). Every commit that inserts rows
  records an `ImportBatch` (migration `0008_import_batches`) and links the
  inserted transactions via `transactions.import_batch_id`; a fully-duplicate
  commit inserts nothing and creates no batch. The preview response carries
  `account_match` — the existing account the file's account label resolves to
  (D11 number match, then institution/label, then type-style labels);
  `null` means the review UI's select-existing/create-new flow.
- `GET /api/imports/batches`,
  `POST /api/imports/batches/{id}/revert` — import history (newest first)
  and one-click undo: revert deletes the batch's tracker transactions
  (never ledger rows), stamps `reverted_at` and returns
  `{batch_id, reverted}`; 404 on an unknown batch, 400 when already reverted.
  After a revert the same file re-imports cleanly because the dedupe hash
  multiset no longer blocks it. A transfer whose both legs belonged to the
  batch is deleted with it. The Imports → History tab lists batches
  with a two-step-confirm Revert action. Each batch row carries its
  `unbound_count` (how many of its rows still lack an account) — the
  Banking-settings **bind-batch card** lists every non-reverted batch with
  unbound rows and binds each one to a chosen account via
  `POST /api/accounts/bind`.
- S2 transfers (D2/D10): the seeded `Transfers` category is a third sign
  class (`FinancialCategory.is_transfer`) — card payments
  (`Payment/Credit` label resolves to it via a seeded alias), internal
  transfers and statement `Transfer From`/`Transfer To` legs. Two
  transfer rows in one commit with the same date, opposite signs and
  equal amounts become ONE `Transfer` row (migration `0010_transfers`)
  and each leg carries `transfer_pair_id` + `direction`
  (`inflow`/`outflow`/`transfer`); a combined statement's same-sign
  legs pair across the per-account commits. Transfers never enter the
  income/payment reports or Overall flows.
- `GET|POST /api/imports/rules`, `PUT|DELETE /api/imports/rules/{id}` —
  merchant pattern → category rules (case-insensitive, priority-ordered).
- `POST /api/documents/preview`, `POST /api/documents/commit` — §8.2 document
  extraction: W-2 / 1099-INT-DIV / mortgage / bank-statement uploads
  (pure-JSON bodies; PDFs
  arrive as base64, text uploads via `file.text()`), LLM structured extraction
  with deterministic re-validation, reconciliation warnings and duplicate
  flags, then an explicit commit (preview-only until confirmed). The commit
  also accepts an optional `fields` object (§11.5a — implementation record
  removed 2026-12-23; see the `edited_fields` path in `api/services/process_doc.py`): the user-edited fields
  from the preview — when provided the LLM extraction is skipped and the
  values go through the same coerce/warnings chain (missing keys or bad
  values → 422). The queue items render the preview fields as an editable
  form; TIN/EIN rows are masked with a reveal toggle.
- Bank statements (`bank_statement`) carry a per-row `account` label: a
  combined statement (e.g. Navy Federal checking + savings in one PDF) is
  committed as **one `ImportBatch` per effective account** (row label, else
  the statement `account`), each with its own dedupe hash; the commit result
  returns `batch_ids` (plus `batch_id` = the first) and the preview's
  `rows_status` flags duplicates per account. The commit's `fields` must
  carry the preview's `rows` array — the Imports inbox does this
  automatically. The commit also accepts optional `account_ids` (S1): one
  account id per effective account label, aligned to the preview's
  `account_labels`/`account_matches` order — matched labels pre-select their
  existing account, unmatched labels start "Leave unbound". The preview
  response carries `account_labels` and per-label `account_matches`
  (normalized-number match first, then institution-with-empty-number, D11).
  A digitless extracted label (the LLM returning the cardholder name) is
  upgraded to the statement's account-number line when the deterministic
  fallback carries digits — both in the preview and the re-extract commit.
  CSV commits accept an optional `account_id` on `ImportCommitRequest`.
- `GET /api/documents`, `DELETE /api/documents/{id}` — document-upload audit
  history (newest first) and per-row delete.
- `GET /api/documents/tax-documents` — read-only committed W-2/1099 records,
  newest tax year first, money boxes as decimal strings plus `form_type`
  (feeds the Tax section's "Employment income & withholding" grid).
- `GET /api/documents/mortgage-statements` — committed mortgage statements,
  newest first (feeds the Payments Settings mortgage summary card).
- `GET /api/documents/mortgage-statements/{id}/schedule-suggestion` —
  suggested monthly "Mortgage" recurring-schedule payload for one statement
  (404 unknown id; 422 when it has no total payment), POSTable straight to
  `POST /api/tracker/recurring`.
- `GET /api/documents/payments/mortgage-planner?statement_id=&extra_principal=&months=`
  — §11.9: deterministic month-by-month amortization of one statement
  (interest = balance × rate/100/12, principal floored at zero, final month
  clamped to the remaining balance). Optional extra-principal what-if
  (decimal string ≥ 0, default 0) and horizon `months` 1..600 (default 360).
  404 unknown statement; 400 missing balance/rate/payment or a bad extra;
  the response carries `paid_off`, `payoff_month`, `total_interest`,
  `total_principal`, the per-month `points` and warnings (interest-only
  months, horizon truncation).

Forecast endpoints accept an optional `months` query parameter. Section
forecast endpoints also accept temporary what-if query overrides matching their
assumption fields. `POST /api/{investments,incomes,payments}/forecast/preview`
accepts JSON what-if bodies; income and payment previews additionally accept a
temporary `recurring_entries` array (`amount`, `start_date`, `duration_months`,
and optional `cadence` — `monthly` (default), `quarterly`, `annual` or
`one_time`).
