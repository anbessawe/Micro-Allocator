# Architectural Notes — micro-allocator major rehaul

**Started:** 2026-12-21 · **Driver:** user vision message + file inventory of
`/Users/meeks/Downloads/Financial Statements/Type Of Files`.
**Status:** living document. Section 0 = decision log (must stay current),
§1–§4 = research, §5–§7 = target architecture, §8–§10 = slice plan,
§11 = open questions, §12 = implementation record (append as slices ship).

---

## 0. Decision log

| # | Decision | Status |
|---|---|---|
| D1 | New `accounts` entity (institution, type, account number) as the backbone of every imported transaction; existing free-text account labels migrate onto it | ✅ shipped S1 (`2d18b81`) |
| D2 | New `Transfers` concept: inter-account money movement (card payment, mortgage payment from checking, NFCU internal transfers) is ONE row + a pair link, excluded from income/payment reports and counted once in net worth | ✅ shipped S2 (`0010_transfers`) |
| D3 | New **Banking** section between Payments and Imports (report + forecast + settings); settings owns accounts, mapping rules | ✅ shipped S1/S5 (`/banking/report\|forecast\|settings`) |
| D4 | Incomes rearchitected as **gross-to-net**: source categories (employer deposits, W-2, personal deposits) + allocation categories (401k, healthcare, deferred comp, garnishment, taxes) | ✅ shipped S4 (`0012_income_sources`) |
| D5 | W-2 becomes the gross baseline; deposits reconcile against it (variance = deferred/withheld allocations) | ☐ placeholder — D12 defers the full wiring; the variance card lights up when a W-2 exists |
| D6 | Two mortgages supported natively (NFCU 8050512014 + NewRez 0580112914) as two `accounts` rows of type `mortgage`; planner is per-loan, Banking shows combined | ✅ shipped S5 (`DebtSummaryCard` + per-loan planner) |
| D7 | 401k/investments alignment deferred until the user supplies the W-2 template + investment-account statements (§11 Q6) | ☐ agreed — **gates S6** |
| D8 | BOA templates are now TWO files: `BankOfAmericaTemplateDebit.pdf` (checking `3340 2895 5110`) and `BankOfAmericaTemplateCredit.pdf` (Visa Signature card `4400 6600 2720 2802` — a NEW account, not a duplicate) | ☑ confirmed 2026-12-21 |
| D9 | Import strategy: existing Imports hub, folder-select run (no watched folder yet) | ☑ agreed 2026-12-21 |
| D10 | Card payments are **transfers** (D2 applied to BOA Visa + Capital One cards) | ☑ agreed 2026-12-21 |
| D11 | Card numbers / account numbers are parsed automatically as account identifiers | ☑ agreed 2026-12-21 — extended by the auto-create slice (`fa93f6f`: digits-first → institution+number → label-as-institution) |
| D12 | W-2 + garnishment/deferred inputs arrive **later**; S4 holds architectural space for allocations now and ships the deposit-side first | ☑ agreed 2026-12-21 |
| D13 | Two mortgages: per-loan cards + combined debt summary in Banking; payoff planner runs per loan | ☑ confirmed 2026-12-21 |
| D14 | Both Capital One CSVs are **credit-card** accounts (6132 and 3683, kind `credit_card`); together with the BOA Visa they make three card accounts total | ☑ confirmed 2026-12-21 |

---

## 1–3. Pre-build research (compressed 2026-12-23)

The rehaul shipped; the pre-build inventory/reuse-map/research sections were
compressed to pointers. What survived and still matters:

- **File inventory (now in `tests/test_golden_fixtures.py`):** the 7 document
  shapes — BOA debit eStmt (`Account number: 3340 2895 5110`), BOA Visa credit
  eStmt (`Account# 4400 6600 2720 2802`, purchases print positive → flip at
  commit), NFCU combined statements (per-row account headings → one batch per
  account, `279b53b`), two mortgages (NFCU 8050512014 $198k@4.75%, NewRez
  0580112914 $123,169.96@3.75%), the Capital One credit CSV (Debit/Credit
  split columns + bank Category labels → §12.1 alias pipeline), the second
  Capital One CSV (distinct card, same schema). `Type Of Files/` exemplars are
  md5 byte-duplicates of the real files — import one set only.
- **Reuse map (built):** imports hub (`§12.2`), CSV pipeline (header sniffing,
  mapping, merchant rules, aliases, `import_hash` dedupe, batches), document
  pipeline (PDF/OCR + LLM extraction + per-account split), mortgage stack,
  sign-aware categories (+ the third `is_transfer` class), report/forecast/
  settings tab IA.
- **Research that drove the design:** account-first model (Monarch/YNAB/
  Copilot → D1/D3); transfers first-class and excluded from budgets (→ D2,
  the single most important correctness fix); rule-based auto-categorization
  with editable mappings (→ the merchant-rule + alias tables); gross-to-net
  paycheck modeling (→ D4/D5 two-sided Incomes); reconciliation as a
  first-class deterministic report (→ §5.4); per-loan detail + one aggregated
  debt summary for multiple loans (→ D6).

## 4. The user's vision, restated as requirements

- **R1** Incomes = gross-to-net: W-2 / personal deposits define income
  sources; allocation categories (401k, healthcare, deferred, garnished,
  taxes, other) show where gross went before it hit the bank.
- **R2** Source categories AND allocation categories are editable and
  mappable (the existing alias/rule UX pattern).
- **R3** New **Banking** section: every bank/lender/account; money in/out
  per account; account-type grouping (loan, mortgage, checking, savings,
  card) matched by account number.
- **R4** End-to-end reconciliation: deposit of income → deposit into
  banks; loan payments tracked as **transfers**; transactions mapped to
  payments and reconciled back to the bank.
- **R5** Imports auto-categorize into the appropriate sections
  (document kind → target section), and data consolidates end-to-end
  (one model per imported document).
- **R6** Forecasting built on the same model (deposit trends, scheduled
  payments, payoff scenarios).
- **R7** 401k/investments alignment deferred until templates/statements
  arrive (D7).

## 5. Target architecture

### 5.1 Data model — `accounts`, transfer pairs, category dimensions

```
accounts                              transactions (additive columns)
  id            PK                     account_id     FK → accounts, indexed, NULLable
  institution   str  (BOA/NFCU/CapOne) transfer_pair_id FK → transfers, NULLable
  account_no    str  (3340 2895 5110)  direction      enum: inflow|outflow|transfer
  kind          enum: checking|savings|credit_card|
                      mortgage|investment|employer|other
  label         str  (display name; unique per institution+no)
  is_asset      bool (asset accounts count toward net worth)
  rate_percent / lender / loan_number  (mortgage-kind extras; nullable)
  created_at / updated_at

transfers                             income_allocations (new)
  id            PK                     id             PK
  from_account_id  FK                  transaction_id FK → transactions
  to_account_id    FK                  allocation     str (401k, Healthcare,
  amount            Money                  Deferred, Garnishment, Taxes, …)
  transfer_date     date               amount         Money
  note              str                source_id      FK → income_sources, nullable
  created_at
```

- **Categories gain two columns**, not a new table: `FinancialCategory`
  gets `is_transfer: bool` (third sign class; mutually exclusive with
  `is_income`) and stays the single category axis. `is_transfer` rows are
  excluded from Incomes/Payments reports and Overall flows, included in
  Banking and net-worth deltas.
- **`income_sources`** (new, tiny): `id`, `name` (employer, client,
  person), `kind` enum: `w2_employer|personal|other`, `notes`. Backs R1's
  "source" axis. Source categories map here, not to `FinancialCategory`
  (a source is *where* money came from; a category is *what kind* it is —
  Monarch/YNAB keep these separate too).
- **`income_allocations`** backs R1's allocation axis: one row per
  (transaction, allocation) with amount, so one paycheck can split into
  401k + healthcare + deferred + net deposit. Allocation names are an
  editable, mappable vocabulary — stored in `kv_state` (same pattern as
  `bank_category_aliases`), no migration for the vocabulary itself.
- **Money stays Decimal TEXT** (existing rule); `account_id`/`direction`
  are the only new transaction columns; everything else is additive —
  existing rows stay valid with `account_id NULL` and migrate per D1.

### 5.2 Import binding (R5)

Every import path gains a **binding step** that resolves the target
account(s) before rows are written:

1. CSV importer: account comes from the user's chosen label → matched or
   created as `accounts` row (institution from label, kind chosen in UI;
   card number parsed from the `Card No.` column when present).
2. Document pipeline: `suggest_account_label` output → fuzzy/normalized
   match against `accounts` (label similarity + account-number extract);
   unmatched → preview proposes a new account row for confirmation.
   NFCU combined statements bind TWO accounts via the per-row split
   already shipped.
3. Merchant rules + bank-category aliases gain an optional
   `account_id`/`transfer_to` outcome (same table, new column) so
   "PAYMENT THANK YOU → Transfer to Capital One Card 6132" is one rule.

### 5.3 Sections & IA (R3, R5)

Nav becomes: **Overall · Banking (new) · Incomes · Payments · Investments ·
Imports · Tax**. `BankingPage` mirrors the existing three-tab pattern:

- **report**: account list grouped by kind (Banking accounts / Lenders /
  Cards / Investments); per-account in/out/month net; transfer ledger;
  reconciliation cards (§5.4).
- **forecast**: per-account balance projections from scheduled recurring
  payments + deposit schedules; combined mortgage payoff (D6).
- **settings**: accounts CRUD + merge/relabel; transfer rules; document →
  section mapping overrides.

Document-kind → section mapping (R5, defaults, editable):
`bank_statement` → Banking (rows may still feed Incomes/Payments via
categories — Banking owns the account view, not the row);
`mortgage` → Banking; `w2`/`tax_1099` → Incomes/Tax; `csv` → bound at
import (card CSVs → Banking card accounts).

### 5.4 Reconciliation (R4) — deterministic, no LLM

- **Deposit reconciliation**: per month, sum of `direction=inflow` rows on
  bank accounts (grouped by `income_source`) vs expected recurring income
  schedules → variance table. W-2 gross − allocations ≈ net deposited
  (D5 variance card once W-2 exists).
- **Transfer reconciliation**: every transfer row must have both legs
  accounted (outflow on source account, inflow on target); unpaired
  transfers flagged. Loan scheduled payment vs actual bank outflow per
  month → matched/unmatched/mismatched.
- **Card reconciliation**: card purchases (CSV) vs card-payment transfers —
  prevents the double count from research finding 2.

### 5.5 Forecasting (R6)

Forecast inputs become account-aware: recurring schedules gain
`account_id` (where the money lands/leaves); banking forecast = per-account
balance curves; existing section forecasts keep working unchanged on the
category axis. Mortgage payoff planner already works per statement →
just gets per-loan naming (D6) and a combined debt-summary card in
Banking report.

### 5.6 What to report vs forecast (summary table)

| Surface | Reports | Forecasts |
|---|---|---|
| Incomes | gross-to-net waterfall, source breakdown, allocation breakdown, W-2 vs deposits | deposit trend projection from schedules + W-2 baseline |
| Banking | per-account in/out, transfer ledger, reconciliation variances, loan status | balance curves, payoff scenarios |
| Payments | category spend, scheduled vs actual, card vs debit split | spend projection, sweep effects |
| Investments | (current) + 401k allocations feed deferred column when D7 lands | (current) |
| Overall | net worth incl. transfers counted once | (current) |

## 6. Mapping model — "a model of the document imported"

Each committed document produces an **ImportModel** record
(`document_imports` gains `account_ids` JSON + `row_counts` +
`transfer_count`): filename → sha256 → kind → accounts touched →
transactions/batches created → transfers linked. This is the
consolidation spine (R5): the Banking report, reconciliation and history
all query through it. The `Type Of Files/` exemplars double as **golden
fixtures**: each template's expected extraction is pinned in tests
(BOA rows, NFCU split, two mortgages, both CSV schemas) so regressions in
prompts/parsers are caught per shape.

## 7. Migration & compatibility

- Additive columns + new tables only; Alembic revisions
  `0009_accounts` (S1) + `0010_transfers` (S2), `op.batch_alter_table`
  for SQLite safety (pattern of `0007`).
- Existing transactions get `account_id = NULL` → a **backfill slice**
  maps known account labels (from `ImportBatch.account` + batch sources)
  onto `accounts` rows; anything unmatched surfaces in Banking settings as
  "unbound" for manual assignment.
- `is_transfer` categories: seed `Transfers` (income side false, transfer
  true); existing `Transfer From/To Checking` NFCU rows re-categorize
  during backfill via merchant rule.

## 8. Slice plan (proposed order)

| Slice | Scope | Size | Depends |
|---|---|---|---|
| **S1 Accounts backbone** | `accounts` model+migration, account binding in CSV + document import (D11 number parsing), Banking section skeleton (report tab: accounts list + per-account in/out), golden fixtures for ALL 7 document shapes (BOA debit, BOA credit, NFCU combined, 2 mortgages, 2 CSV schemas) | L | — |
| **S2 Transfers** | `transfers` table, `is_transfer` category, transfer detection rules (D10: BOA Visa payment, Capital One payments, NFCU internal), Banking transfer ledger, double-count fix in reports | M | S1 |
| **S3 Reconciliation** | deposit + transfer + loan reconciliation services and Banking report cards | M | S2 |
| **S4 Incomes rehaul** | `income_sources`, `income_allocations`, gross-to-net waterfall report, editable source/allocation vocab, W-2 baseline variance | L | S1 |
| **S5 Forecast wiring** | schedules gain accounts; Banking forecast tab; two-loan mortgage summary | M | S2–S4 |
| **S6 Investments alignment** *(gated on user files)* | 401k/deferred comp alignment with Investments section | M | D7 inputs |

S5 shipped 2026-12-21 (see the §12 record): the Banking forecast tab
(`BankingForecastTab` — per-account balance curves + trailing-average
projection), the two-loan combined `DebtSummaryCard` (D13) in both the
Banking report and forecast tabs, and the §11.9 payoff planner embedded
in the forecast tab (per loan). Schedules gained accounts in S3.

Backfill (unbound-transaction assignment UI) rides with S1/S2.

## 9. Verification per slice

Baseline: 327 backend / 405 frontend tests after S5 (S4, committed on
`main` unpushed: 321 backend / 389 frontend). Every slice:
`pytest tests/ -q`, `npx tsc --noEmit && npx vitest run && npm run build`,
migration head assertion updated, README route/IA table updated,
`architecturalnotes.md` §12 record appended. Real-file smoke: import the
6 exemplars through the hub and check the golden-fixture expectations.

## 10. Gotchas carried forward

- Credit-card sign convention (purchases negative) — shipped guidance in
  `bank_prompt()`; card CSVs use Debit/Credit split columns instead.
- NFCU page-2 transfer pairs appear under BOTH accounts — keep both legs,
  link them as one transfer (S2).
- BOA overlapping biweekly cycles — dedupe hash already handles overlap;
  Banking in/out sums must not double-count overlapping statements
  (dedupe is per-row, so safe once account binding is in).
- `Type Of Files/` exemplars are byte-duplicates of real files — import
  one set only; sha256 duplicate flag catches the rest.

## 11. Open questions

1. ~~Import strategy~~ — **resolved (D9): existing Imports hub**, folder
   select; watched folder (§12.3) stays deferred.
2. ~~Card payments~~ — **resolved (D10): transfers.**
3. ~~Two mortgages~~ — **resolved (D13): per-loan cards + combined
   summary; planner per loan.**
4. **Employer/gross source of truth** — **resolved (D12): W-2 + garnishment/
   deferred inputs come later**; S4 ships the deposit-side report now and
   holds the allocation schema (empty vocabulary + waterfall placeholder)
   so allocations plug in without a second migration.
5. ~~Garnishment/deferred visibility~~ — covered by D12 (architectural
   space now, data later).
6. **D7 inputs**: W-2 template + investment-account statements — when
   provided, S6 unlocks.
7. ~~Account numbering~~ — **resolved (D11): parse card/account numbers
   automatically as account identifiers** (CSV `Card No.` column, PDF
   account-number lines, NFCU per-row account headings).

- 2026-12-21: notes created; research + file inventory + slice plan. No
  code yet. (The full inventory/research now lives in §1–3 compressed above.)
- 2026-12-21: user answers folded in (D8–D12); Q3 confirmed (D13); both
  Capital One CSVs confirmed as credit-card accounts (D14). **S1 starts.**
- 2026-12-21: **S1 shipped (accounts backbone + Banking section).** `Account`
  model + migration `0009`; CRUD/match/bind/activity at
  `api/routers/accounts.py` (`/api/accounts`); `Transaction.account_id`
  nullable FK (CSV commit binds `account_id`, bank commit binds `account_ids`
  in group order); `suggest_account_label` implements D11; `BankingPage`
  (settings + report tabs) at `/banking/:tab`; golden fixtures pin all 7
  document shapes + binding contracts + planner anchors. 299 backend / 367
  frontend green. Deferred to S2: CSV-path frontend `account_id` binding.
- 2026-12-21: **S2 shipped (transfers).** `Transfer` model + migration
  `0010_transfers`; `is_transfer` category flag + seeded Transfers category;
  `TRANSFER_PATTERNS` detection; `_plan_transfer_pairs` (same-commit pairing)
  + `pair_legs` (cross-commit, NFCU combined statements); transfer ledger
  `GET /api/accounts/transfers`; transfer exclusions from income/payment/
  overall reports. 304 backend / 367 frontend green.
- 2026-12-21: **S3 shipped (reconciliation).** `RecurringEntry.account_id`
  + migration `0011_account_bindings`; `api/services/reconciliation.py` —
  deposit/transfer/loan reconciliation; `GET /api/accounts/reconciliation`;
  `ReconcileCards` in the Banking report tab; schedule-binding Select.
  312 backend / 371 frontend green.
- 2026-12-21: **S4 shipped (Incomes rehaul).** `income_sources` +
  `income_allocations` tables + migration `0012_income_sources`;
  `api/services/incomes.py` (sources CRUD, vocabulary CRUD,
  `income_waterfall`); `/api/incomes` router; transaction allocation wiring
  (`PUT /transactions/{id}/allocations`); `IncomeWaterfallCard` +
  `IncomeSourcesCard` + `AllocationVocabularyCard`. 321 backend / 389
  frontend green.
- 2026-12-21: **S5 shipped (forecast wiring).** `api/services/banking.py` —
  `banking_balance_forecast` (per-account curves + trailing-average
  projection) + `debt_summary` (latest statement per loan, combined totals,
  D6/D13 two-loan); `GET /api/accounts/forecast` + `/debt-summary`;
  `BankingForecastTab` (3rd Banking tab) + `DebtSummaryCard` (both Banking
  tabs) + `MortgagePlannerCard` embedded per loan. 327 backend / 405
  frontend green.
- 2026-12-21: **CI fix + push.** The two Capital One golden-fixture tests
  read exemplar CSVs from the user's Downloads folder — CI checkouts hit
  FileNotFoundError (latent since S1). The tests now skip when the templates
  are absent; `d2416c9` pushed, CI green. Prod DB upgraded
  `0007 → 0012`.
- 2026-12-21: **Mortgage-sniff fix + prod data re-import.** `sniff_pdf`
  now accepts `List[str] | str` (a combined bank+mortgage PDF list crashed
  the classifier; `2cd5c39`). Prod DB cleaned: mis-committed mortgage
  batches 2/5 reverted, the two mortgage PDFs re-uploaded as clean batches
  9/10 (zero warnings). Prod holds 455 transactions (2025-01 → 2026-01).
- 2026-12-21: **pair_legs from/to inversion fix (`869d6ef`).** `pair_legs`
  now selects the outflow/from leg by SIGN (negative = money leaves) with
  id-order fallback for same-sign legs; regression test
  `test_pair_legs_picks_negative_leg_as_outflow` pins both paths. Prod
  pairs' leg directions swapped to match. 329 backend green.
- 2026-12-21: **Import auto-create slice (`fa93f6f`).** Silent auto-create
  at commit + post-commit confirmation panel. `_account_spec_from_label`
  parses statement labels deterministically (4+ digit number, kind keywords,
  institution); `_auto_create_account` emits the "Auto-created account"
  warning (a bad label never fails the commit — stays unbound);
  `CommitConfirmation` panel; `ImportsInbox` sends `account_ids` on both
  commit paths. 332 backend / 410 frontend green.
- 2026-12-21: **Password-change slice (`87400af`).** `kv_state` password
  override + `POST /api/auth/password` (min 12 chars, rate-limited);
  `ChangePasswordCard` in the AppShell. 344 backend / 414 frontend green.
- 2026-12-21: **CI runner re-entry fix (`4622070`).** The imports preview
  runner's re-entry guard read stale `running` state; fixed with a
  synchronous `runningRef`. 414 frontend green.
- 2026-12-21: **Prod DB wiped for a fresh import (`d47e1f3` docs).**
  transactions/transfers/mortgage_statements/document_imports/
  import_batches/recurring_entries/merchant_rules deleted; 38 categories +
  kv_state aliases kept. Credentials + wiped-DB note in `CODEBASE.md` §6.
- 2026-12-21: **Bind-batch card slice (`fb24c25`).**
  `ImportBatchResponse.unbound_count` + `unbound_counts_by_batch`;
  `BindBatchesCard` in Banking settings (per-batch account Select + Bind
  posts `/api/accounts/bind`). 345 backend / 419 frontend green.
- 2026-12-21: **PeriodPicker slice (`278a5bb`).** The report tabs'
  30/60/90-day `PeriodSelect` replaced by `PeriodPicker` (This-month
  default, 30/90/180/365 presets, Year/Month/From/To custom); the three
  report endpoints accept optional `start`/`end` ISO dates (explicit range
  wins; `days` legacy fallback). `PeriodSelect` deleted. 346 backend / 430
  frontend green.
- 2026-12-21: **Docs consolidation ×2.** note.md 748 → ~360 → ~200 lines
  (rules/verification/code-map/gotchas folded into `CODEBASE.md`/`README.md`);
  `CODEBASE.md` §7 gotchas added; §11/§12 numbering preserved for the
  specs' cross-references. (The shipped `specs/*.md` were later deleted in
  the 2026-12-23 consolidation — only `category_policy_spec.md` remains.)
- 2026-12-22: **CI date-flake fix + picker "Custom range…" default.**
  `test_reports_accept_an_explicit_start_end_range` now anchors on a FIXED
  date (today − 45 days) — clock-independent. PeriodPicker's first entry is
  **Custom range…** (the selected default for the month-to-date range);
  picking it reveals the Year/Month/From/To controls. 346 backend / 431
  frontend green.
- 2026-12-22: **Account-suggestion slice.** `bank_prompt()` prefers the
  statement's OWN account-identity line; `_prefer_numbered_label` upgrades a
  digitless extracted label only when the suggestion carries a 4+ digit run;
  `ImportPreviewResponse.account_match` (digits-first → institution/label →
  type-style labels); the missing-account alert offers select-existing or
  inline create-account. 349 backend / 436 frontend green.

- **2026-12-22 → 2026-12-23 session records:** §12.7a (S1), §12.1a/§12.2a/
  §12.2b/§12.6a (the bank-category + Imports-hub track), and the §12.7b–§12.7c
  slices live in **`note.md` §12** (implementation records); the §12.7d–
  §12.7za slices (overnight walkthrough, balances/cash view, missing-deposit
  warning, investable-cash advisor, loan paid-to-date, router 400-collapse,
  account display names, statement draft-saves, binding-panel polish,
  per-row category overrides, card-number heuristic, seeded categories +
  93 rules, re-run rule engine, history purge) also live in `note.md` §12.
  `note.md` §0 TL;DR is the current-state summary.
