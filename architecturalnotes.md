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

## 1. File inventory (what we actually have)

`/Users/meeks/Downloads/Financial Statements/` (md5-verified duplicates):

| Exemplar (`Type Of Files/`) | Identical real file(s) | Institution / account | Kind | Volume |
|---|---|---|---|---|
| `BankOfAmericaTemplateDebit.pdf` | `eStmt_2026-*.pdf` ×20 (2026-01-06 … 2026-12-07, biweekly) | BOA Adv Plus **Checking 3340 2895 5110** | bank_statement (4pp text layer) | 20 PDFs |
| `BankOfAmericaTemplateCredit.pdf` | `eStmt_2026-{01,02,03,04,05,06,07,08,09,10,11}-23.pdf` ×11 (monthly, 24th→23rd cycles) | BOA **Visa Signature card 4400 6600 2720 2802** ($34,000 line, $64.99 balance) — **NEW account** (D8), sign convention: purchases positive on the statement → negative amounts at commit (existing `bank_prompt()` credit-card guidance) | bank_statement (credit card) | 11 PDFs |
| `NavyFederalTemplate.pdf` | `Statements/2026-*_STMSSCM.pdf` ×4 (01-11 … 04-11) | NFCU **EveryDay Checking 7077096985 + Membership Savings 3097190072** (combined statement) | bank_statement | 4 PDFs |
| `NavyFederalMortgageStatment.pdf` | `2026-12-18_MORTSTMT.pdf` | NFCU mortgage **8050512014** — $198,000 @ 4.750%, $2,511.13/mo, due day 1 | mortgage | 1 PDF |
| `NewRezMortgage.pdf` | *(unique)* | NewRez mortgage **0580112914** — $123,169.96 @ 3.7500%, $1,721.52/mo, Tucker GA property | mortgage | 1 PDF |
| `CaptialOneCreditCardTemplate.csv` | `2026-12-20_transaction_download.csv` (416 rows) | Capital One **credit card 6132** (D14) — columns: Transaction Date, Posted Date, Card No., Description, Category, Debit, Credit | csv | 1 CSV |
| *(none yet — no template)* | `2026-12-20_transaction_download (1).csv` (309 rows) | Capital One **credit card 3683** (D14) — same schema | csv | 1 CSV |

**Credit-template volume note (D8, verified 2026-12-21):** every top-level
`eStmt_*.pdf` is classified — 12 DEBIT (checking, dates 03/06/07…) and 11
CREDIT (Visa card, all dated the 23rd); the 2026-12 cycle has no credit
statement yet. `BankOfAmericaTemplateCredit.pdf` is md5-identical to
`eStmt_2026-01-23.pdf`, `BankOfAmericaTemplateDebit.pdf` to
`eStmt_2026-01-06.pdf`. S1's golden fixtures pin BOTH layouts separately;
the import run (D9) imports the folder and the sha256 duplicate flag
absorbs the template copies.

Not yet available (user to provide): **W-2 template**, **investment-account
statements** (401k/brokerage). These gate D5's full wiring and §5.5's
401k alignment.

Known extraction quirks per template (verify against prod behaviour):

- **BOA eStmt (debit):** account-number line is `Account number: 3340 2895
  5110` (handled by `_ACCOUNT_LINE_RE`); page 1 carries an Account summary
  block (beginning/ending balance, deposits/withdrawals totals) —
  currently extracted by the LLM but **discarded** at commit (only
  transaction rows are imported). See §5.6.
- **BOA Visa (credit, D8):** page 1 is a payment coupon + Account Summary
  (Previous Balance / Payments and Other Credits / Purchases and
  Adjustments / credit line); the Transactions table starts on page 3 with
  `Transaction Date / Posting Date / Description / Reference / Amount`.
  The statement prints purchases positive and payments negative — the
  existing `bank_prompt()` credit-card sign guidance must flip them
  (negative = money out). Card payment rows (`PAYMENT THANK YOU` etc.)
  become **transfers** to the card account (D10). The account-number
  line here is `Account# 4400 6600 2720 2802` / `Account Number:  4400 …`
  (two spaces) — `_ACCOUNT_LINE_RE` covers both, but the golden fixture
  must prove it.
- **NFCU combined**: rows must carry per-row `account` section headings
  (`EveryDay Checking - 7077096985` / `Membership Savings - 3097190072`)
  — shipped in `279b53b`; `_bank_account_groups` splits into one batch per
  account. Internal `Transfer From/To` rows are **transfers** (D2), not
  income/expenses.
- **Capital One CSVs**: `Debit`/`Credit` split columns + bank `Category`
  labels (Merchandise, Other Services, …) → §12.1 alias pipeline. The card
  *payment* rows (e.g. `PAYMENT THANK YOU` / autopay) are **transfers** to
  the card account (D2). Two distinct cards must import under distinct
  account labels (`Capital One Card 6132`, `Capital One Card 3683`).
- **Mortgages**: two different servicers with different field layouts;
  `MortgageFields` covers both (principal/interest/escrow split, rate,
  balance). NFCU statement date is the transaction-activity window end,
  NewRez has an explicit `Statement Date:`.

## 2. What the current app already gives us (reuse map)

- **Imports hub** (§12.2): folder-select → auto preview → per-item review →
  commit; `DocumentImport` audit; batch revert. The rehaul feeds *through*
  this; the hub UI stays.
- **CSV pipeline** (`api/services/imports.py`): header sniffing, mapping
  resolution, merchant rules, bank-category aliases (KVState), multiset
  dedupe via `import_hash`, `ImportBatch` grouping. New: account binding,
  transfer detection.
- **Document pipeline** (`api/services/documents.py`): PDF text/OCR, LLM
  extraction (W-2 / 1099 / mortgage / bank_statement), per-account split,
  reconcile warnings. New: account binding, transfer tagging, BOA summary
  capture.
- **Mortgage stack**: `MortgageStatement` rows, schedule suggestion,
  payoff planner (`mortgage_payoff_plan`). New: per-loan naming, Banking
  surfacing, combined view.
- **Categories** (`FinancialCategory` + seed defaults): sign-aware
  income/payment flags. New: a third sign class (transfer) + two
  *dimension* columns (source/allocation) — categories stop being one
  axis (§5.1).
- **Reports/forecast scaffolding**: every section already has
  report/forecast/settings tabs; the new Banking section clones that IA.

## 3. Research — what other money apps converge on

Sources consulted 2026-12-21 (Monarch, YNAB, Copilot, Simplifi reviews +
payroll gross-to-net articles):

1. **Account-first model** (Monarch, YNAB, Copilot): every institution is
   an `Account` (bank, credit card, loan, investment); every transaction
   belongs to exactly one account. Reports never sum accounts blindly —
   net worth sums asset accounts, reports sum expense/income accounts.
   → Validates D1/D3.
2. **Transfers are first-class and excluded from budgets** (all of them):
   card payments, internal transfers and loan payments are *moves*, not
   spending; otherwise income and spending both inflate (Copilot review
   names this explicitly as a strength). The credit-card double-count
   (purchases on card + payment from checking) is the classic case.
   → Validates D2. This is the single most important correctness fix in
   the rehaul.
3. **Rule-based auto-categorization with editable mappings** (Monarch
   "Transaction rules", YNAB category rules): pattern → category/transfer
   + "apply to future" + bulk edit history. We already have merchant
   rules + bank-category aliases; extend the same tables with an account
   and transfer target instead of inventing new storage.
4. **Gross-to-net paycheck modeling** (payroll reconciliation software):
   gross pay → deductions (taxes, 401k, benefits, garnishment) → net pay
   deposited. Most consumer apps only see the *net* deposit; the user's
   ask (show allocations) needs the gross side, which is exactly what the
   W-2 (and future pay stubs) provide. → Validates D4/D5: Incomes becomes
   a two-sided view — gross sources on top, net deposits below, allocations
   in between.
5. **Reconciliation as a first-class report** (YNAB's reconciled status,
   bank feeds): "expected deposits vs actual deposits per period" and
   "scheduled loan payments vs bank outflows" are the two checks the user
   described. Both are deterministic joins over the transaction table
   once account + transfer columns exist — no new math, just new
   aggregation. → §5.4.
6. **Two mortgages / multiple loans** are normal in Monarch (mortgage +
   HELOC + auto loans coexist); the pattern is per-loan detail cards plus
   one aggregated debt summary. → Validates D6.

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

## 12. Implementation record (append per slice)

- 2026-12-21: notes created; research + file inventory + slice plan. No
  code yet.
- 2026-12-21: user answers folded in (D8–D12). BOA template split
  verified: 12 debit + 11 credit eStmts classified by page-1 content;
  credit template = `eStmt_2026-01-23.pdf`. Q1/Q2/Q4/Q5/Q7 resolved;
  Q3 (two mortgages) still open. Ready to start S1.
- 2026-12-21: Q3 confirmed (D13); both Capital One CSVs confirmed as
  credit-card accounts (D14). All questions resolved — **S1 starts**.
- 2026-12-21: **S1 shipped (accounts backbone + Banking section).**
  Backend: `Account` model + migration 0009 (additive only; money/number
  columns TEXT); unique key institution+kind+account_number; mortgage
  per-loan fields (D13); CRUD/match/bind/activity at `api/routers/accounts.py`
  (prefix `/api/accounts`); `Transaction.account_id` nullable FK — CSV commit
  binds `account_id` (`api/services/imports.py`), bank commit binds
  `account_ids` in group order (one batch per account group,
  `batch_id` = first batch for back-compat), bad/duplicate ids warn and
  stay unbound, delete unbinds rows; `suggest_account_label` implements D11
  (CSV `Card No.`, PDF account-number lines, NFCU per-row headings).
  Frontend: `BankingPage` (settings tab = account CRUD incl. mortgage
  fields; report tab), route `/banking/:tab`, `lib/accounts.ts` pure
  helpers, imports-inbox wiring (per-row account selection on bank
  previews; CSV account label). Golden fixtures (`tests/test_golden_fixtures.py`,
  13 tests) pin all 7 document shapes + binding contracts + planner
  anchors (NFCU 2034-10/95 pts/$39,813.24; NewRez 2033-09/82
  pts/$16,459.83 — first point's label == anchor month) + NewRez
  P&I/escrow split (607.09/384.91/729.52) + W-2 untouched + the
  credit-card sign convention in `bank_prompt`. Real CSV facts re-verified
  on disk: template = header + 415 data rows + trailing blank (417
  physical lines); second export = header + 308 + blank; mixed-sign bank
  labels (Merchandise/Airfare) commit with majority sign, sign-conflicting
  rows fall back to Other Income/Other Expenses (client-side remap; the
  commit endpoint validates sign per row). Verification: 299 backend
  tests (286 + 13 new), 367 frontend tests, `tsc --noEmit` clean,
  `npm run build` green. Deferred to S2: CSV-path frontend `account_id`
  binding (commits carry the account label only).
- 2026-12-21: **S2 shipped (transfers — the S2 commit on `main`,
  unpushed; do not push without the user).** Backend: `Transfer` model +
  migration `0010_transfers` (`transfers` table +
  `transactions.transfer_pair_id`/`direction` +
  `financial_categories.is_transfer`; additive only, money TEXT, autogenerate
  compare clean); seeded `Transfers` category (`is_transfer=True`) +
  `Payment/Credit → Transfers` alias (kv_state, idempotent seed); third
  sign class wired everywhere — `resolve_bank_category`/`_suggest_category`
  (transfer targets sign-agnostic), built-in `TRANSFER_PATTERNS` detection
  (`payment to card`, `autopay`, `mobile pymt`, `transfer from/to`,
  `credit(-)travel reward`), `commit_import` + `create_transaction` accept
  either sign for transfer categories, `_validate_recurring_category`
  rejects them, `delete_category` replacements inherit `is_transfer`;
  pairing: `_plan_transfer_pairs` (same-date/opposite-sign/equal-amount legs
  within one commit → one `Transfer` row, legs stamped
  `transfer_pair_id` + `direction`; surplus legs get `direction="transfer"`)
  and `pair_legs` (cross-group same-sign legs for combined statements,
  called from `_commit_bank`); `revert_import_batch` deletes a batch's pair;
  `delete_account` nulls a transfer side; exclusions from
  income/payment/overall reports, monthly buckets, `_category_baselines`,
  `budget_status`, `_decimal_totals`/`_realized_actual` and
  `get_tracker_summary`; `GET /api/accounts/transfers` ledger
  (`TransferRow`/`TransfersResponse`, display labels, `partially_bound`).
  Frontend: `Category.is_transfer` + `Transaction.direction` types,
  `TransfersResponse`/`TransferRow`, transfer badge in CategoriesCard,
  `signCompatibleNames` includes transfers, `CsvQueueItem.accountId` +
  commit-body `account_id` (the S1 deferral) + hub account-binding Select,
  `TransfersCard` in the Banking report tab, settings tabs exclude
  transfers. Golden fixtures: Capital One template 306 new-category rows +
  17 `Payment/Credit` rows → Transfers (mapped), NFCU combined legs pair
  cross-commit into one Transfer (from = checking, to = savings, note =
  "Transfer From Shares"). Tests: +5 backend (`test_api_accounts.py`
  transfers-ledger suite), fixture assertions updated; **304 backend / 367
  frontend tests green** (tsc clean, build green). S6 (investments/401k)
  still awaits the W-2 template + investment statements (D7/D12).
- 2026-12-21: **S3 shipped (reconciliation — the S3 commit on `main`,
  unpushed; do not push without the user).** Backend: `RecurringEntry.account_id` (nullable FK,
  migration `0011_account_bindings`, additive; `index=True` dropped so the
  named `__table_args__` index is the single source) + `TransactionCreate`/
  `TransactionResponse.account_id` + `RecurringEntryCreate/Update/Response`
  `account_id` (update unbinds on an explicit null); new
  `api/services/reconciliation.py` — deposit reconciliation (trailing-24
  month window; expected = account-bound income schedules via
  `sections._occurrence_offsets`, actual = bound positive transactions,
  variance rows sorted month/label), transfer reconciliation (paired = both
  legs linked + both sides bound; flags for unpaired legs/unbound sides),
  loan reconciliation (matched/mismatched/unscheduled month counts per
  bound payment schedule), `GET /api/accounts/reconciliation` route before
  `/{account_id}`; `ReconciliationResponse`/`DepositReconciliationRow`/
  `TransferReconciliationRow`/`LoanReconciliationRow` schemas. Frontend:
  `Transaction.account_id`/`RecurringEntry.account_id` + reconciliation
  types, `ReconcileCards` in the Banking report tab (three stat cards +
  deposit/transfer/loan grids + ok/review badge + empty/loading/error
  states), `RecurringSchedulesCard` account-binding Select on the edit
  rows and the create form (create/update send `account_id`; suggestions
  bind null), new `BankingReportTab.test.tsx` (3 tests). Tests: +8 backend
  (`test_api_accounts.py` reconciliation suite incl. binding round trips);
  **312 backend / 371 frontend tests green** (tsc clean, build green).- 2026-12-21: **S4 shipped (Incomes rehaul — the S4 commit on `main`,
  unpushed; do not push without the user).** Backend: `income_sources`
  table (name unique case-insensitively via the service, kind
  `w2_employer|personal|other`, notes) + `income_allocations` table
  (transaction FK, allocation, Decimal TEXT amount) + migration
  `0012_income_sources` (additive; seeds the D12 default vocabulary into
  `kv_state["income_allocations"]`; `transactions.source_id` nullable FK
  via batch_alter_table + named FK/index); new `api/services/incomes.py`
  (sources CRUD with `IncomeSourceNotFoundError`/`IncomeSourceConflictError`,
  KVState vocabulary CRUD, `income_waterfall` — trailing-window
  net-deposit/allocated/unallocated aggregation + by_source/by_allocation
  breakdowns + latest W-2 box-1 baseline and deposits-vs-gross variance)
  + `api/routers/incomes.py` (`/api/incomes`: sources CRUD, allocations
  vocabulary, waterfall; 400/404/409 typed errors); tracker wiring —
  `TransactionCreate.source_id`/`allocations` (validated: vocabulary
  membership, duplicates, slice ≤ amount, income-only), new
  `PUT /api/tracker/transactions/{id}/allocations`, delete + import
  revert cascade allocation rows, `income_report` surfaces
  `allocations_by_transaction`. Frontend: `IncomeWaterfallCard` in the
  Incomes report tab (stat cards + source/allocation grids + W-2 badge/
  variance block or the D5 pending placeholder), `IncomeSourcesCard` +
  `AllocationVocabularyCard` in the Incomes settings tab (CRUD, grouped
  by kind, loading/empty/error states), `lib/incomes.ts` helpers +
  tests, `IncomeSourcesCard.test.tsx` (7 tests) +
  `IncomeWaterfallCard.test.tsx` (3 tests). Tests: +9 backend
  (`test_api_incomes.py`: auth gating, sources CRUD + 409/404, vocabulary
  seeding/editing, transaction wiring validation, revert cascade,
  waterfall aggregation + W-2 variance); **321 backend / 389 frontend
  tests green** (tsc clean, build green). S6 (W-2 full wiring) still
  awaits the W-2 template + investment statements (D7/D12); the D5
  variance card is the placeholder until then.
- 2026-12-21: **S5 shipped (forecast wiring — the S5 commit on `main`,
  unpushed; do not push without the user).** Backend: new
  `api/services/banking.py` — `banking_balance_forecast` (per-account
  balance curves: the cumulative net of each bound account's transactions
  over a trailing window, plus a projection extending the trailing-12-
  month average monthly net forward `projection_months`; accounts with no
  bound transactions omitted) and `debt_summary` (latest committed
  statement per loan keyed by `(lender, loan_number)` — D6/D13: two
  mortgages, two rows — with remaining balance, monthly payment and rate,
  plus combined totals and a `loan_count`); routes
  `GET /api/accounts/forecast?months=&projection_months=` (400 on
  out-of-range windows) and `GET /api/accounts/debt-summary`;
  `BankingForecastResponse`/`BankingForecastCurve`/`BankingForecastPoint`/
  `DebtSummaryResponse`/`DebtLoanRow` schemas. Frontend: new
  `BankingForecastTab` (the 3rd Banking tab — §5.5 explanation banner,
  balance-curve chart + per-account curve grid + the D13 `DebtSummaryCard`
  + the §11.9 `MortgagePlannerCard` for per-loan payoff scenarios; empty
  state when no bound transactions, error state with retry) +
  `BankingPage` wiring (`TABS = report/forecast/settings`);
  `components/banking/DebtSummaryCard.tsx` (+test) — per-loan cards with
  an "Incomplete" badge for statements missing balance and payment, the
  combined totals + summary line, empty/error states — mounted in BOTH
  the Banking report tab and the forecast tab; `lib/banking.ts` helpers +
  vitest (`balanceCurveSeries`, `combinedMonthAxis`,
  `paddedSeriesValues`, `debtSummaryCopy`, `loanLabel`);
  `MultiLineChart` `values` widened to `(string | null)[]` with null-gap
  segment support (accounts share a combined month axis; the legend/
  tooltip fall back to the last finite value). Tests: +6 backend
  (`test_api_accounts.py`: forecast auth/empty/curve+projection/
  window validation; debt-summary empty/two-loans-combined with a
  superseded-statement case); +12 frontend (`banking.test.ts` 11 lib
  assertions, `DebtSummaryCard.test.tsx` 4, `BankingForecastTab.test.tsx`
  3); **327 backend / 405 frontend tests green** (34 files; tsc clean,
  build green; 4 consecutive full-suite runs). S6 (investments/401k
  alignment) still awaits the W-2 template + investment statements
  (D7/D12); the queued router `ValueError→400` boilerplate collapse
  follows.
- 2026-12-21: **CI fix + push.** The S5 push (`73bfd8a`) failed CI: the two
  Capital One golden-fixture tests read exemplar CSVs from the user's
  Downloads folder (not the repo), so CI checkouts hit FileNotFoundError —
  a latent failure since S1 (the files predate the first CI run of the
  golden fixtures). `tests/test_golden_fixtures.py` now skips those two
  tests when the template files are absent (the other 11 shapes pin via
  monkeypatched extraction and run everywhere). `d2416c9` pushed; CI green
  (test → publish → deploy ✓); prod runs the S5 image and upgrades the DB
  `0007_tax_documents_form_type` → `0012_income_sources`.
- 2026-12-21: **Mortgage-sniff fix + prod data re-import.** `sniff_pdf`
  accepted only `str`, so a combined bank+mortgage PDF list crashed the
  classifier; it now accepts `List[str] | str` and joins identically
  (`2cd5c39`, pushed, CI green). The prod DB was then cleaned: the two
  mis-committed mortgage batches (2/5) reverted via SQL
  (`DELETE FROM transactions WHERE import_batch_id IN (2,5)` +
  `reverted_at` stamps; their `document_imports` audit rows deleted) and
  the two mortgage PDFs re-uploaded as clean batches 9/10 (zero warnings).
  Prod now holds 455 transactions (2025-01 → 2026-01), 7 import batches
  (2 reverted), 5 document_imports, 0 accounts/schedules/income sources/
  merchant rules. Mortgage statements validated: NEWREZ 0580112914
  2026-12-05 total 1721.52 = 607.09+384.91+729.52, balance 123169.96
  @3.75%; NFCU 8050512014 2026-12-18 total 2511.13 =
  828.14+783.75+899.24, balance 198000.00 @4.75%. Planner anchors
  reproduced on the real statements (NewRez 2033-09/82 pts/$16,459.83;
  NFCU 2034-10/95 pts/$39,813.24).
- 2026-12-21: **pair_legs from/to inversion fix (`869d6ef`, pushed).**
  The cross-commit S2 pairing (`pair_legs`, used by `_commit_bank` for
  NFCU combined statements split into one batch per account) sorted legs
  by id and stamped the id-first leg outflow/from — inverted for the prod
  NFCU pairs where the positive "Transfer From Shares" checking leg
  (batch 3) has the lower id than the negative "Transfer To Checking"
  savings leg (batch 4). `pair_legs` now selects the outflow/from leg by
  SIGN (negative = money leaves, matching `commit_import`'s same-commit
  convention) with the deterministic id-order fallback for same-sign
  legs (the golden fixture's both-positive legs keep the old path). New
  regression test `test_pair_legs_picks_negative_leg_as_outflow` pins
  both paths; **329 backend tests green**. Prod data swapped to match:
  the 3 committed pairs' leg directions inverted (311/313/315 → inflow,
  318/319/323 → outflow) and the Transfer notes re-taken from the new
  outflow leg ("Transfer To Checking"); prod deployed on `869d6ef`.
- 2026-12-21: **Import auto-create slice (`fa93f6f`, pushed; docs refresh
  `23f3ae8`).** User decision: **silent auto-create at commit + post-commit
  confirmation panel** (no pre-commit checkbox). Backend
  (`api/services/documents.py`, `api/schemas.py`): `CommittedAccountLabel`
  schema + `DocumentCommitResult.bound_accounts`; `_account_spec_from_label`
  parses statement labels deterministically — number = first run of 4+ digit
  groups joined by spaces/dashes (`3340 2895 5110`), kind from the ordered
  `_ACCOUNT_KIND_KEYWORDS` list ("credit card" before "card", etc.),
  institution = text before the kind keyword or number, label = full
  original verbatim (≤120 chars), no 4+ digit number → `None` (unbound);
  `_auto_create_account` mirrors `_match_account_labels` (digits-first, then
  institution+number, then label-as-institution) and emits the
  "Auto-created account '<label>' from the statement label." warning — a bad
  label never fails the commit, it stays unbound; `_commit_bank_group`
  refactor + `_BankCommitAccumulator`; `_commit_bank` returns `bound_accounts`
  (wired into `commit_document`). Frontend: `CommitConfirmation` panel
  (counts, label → account, "Auto-created" badge via the warning text,
  Banking-settings hint; non-bank kinds keep the plain line); `ImportsInbox`
  seeds `defaultBankSelections`, sends `account_ids` on both commit paths and
  calls `accounts.reload()` after commit. Golden fixtures updated for the new
  contract (a group left unbound by missing/duplicate/short `account_ids` now
  resolves via number-matching or auto-create instead of staying unbound —
  D11 digits-only matching). **332 backend / 410 frontend tests green**; tsc
  clean; build green. Prod deploy walkthrough pending (Banking settings →
  imports → Banking report). S6 still awaits the W-2 template + investment
  statements (D7/D12).
- 2026-12-21: **.md consolidation (`docs` commit).** note.md trimmed from
  748 → ~360 lines (duplicated §1–§6 rules/verification/code-map/contracts/
  gotchas folded into `CODEBASE.md` §5/§7 + `README.md`; TL;DR rewritten to
  HEAD `23f3ae8`; §11/§12 numbering preserved for the `specs/*.md`
  cross-references); `CODEBASE.md` gained a §7 gotchas section (absorbed
  from note.md §6) + line-ref fixes + the §9 maintenance rule; `README.md`
  config block fixed (omlx-on-m4-max note) + the auto-create/confirmation-
  panel IA note; this file's §0 decision log flipped to shipped statuses.
- 2026-12-21: **Password-change slice (`87400af`, pushed).** `kv_state`
  password override (`app_password_hash`) seeded from `APP_PASSWORD_HASH`;
  `POST /api/auth/password` (current+new+confirm, min 12 chars, rate-limited);
  `login`/`me` resolve the effective hash. Frontend `ChangePasswordCard` in
  the AppShell. 12 backend tests (`tests/test_api_auth.py` incl. the
  rate-limiter autouse-reset fixture) + 4 frontend — 344 backend / 414
  frontend green at the time.
- 2026-12-21: **CI runner re-entry fix (`4622070`, pushed).** The imports
  preview runner's re-entry guard read the stale `running` **state**; fixed
  with a synchronous `runningRef` (state kept only for the "N of M
  processed" UI line). tsc clean, 414 frontend green, build green.
- 2026-12-21: **Prod DB wiped for a fresh import (`d47e1f3` docs).**
  transactions/transfers/mortgage_statements/document_imports/
  import_batches/recurring_entries/merchant_rules deleted (FK order:
  transactions before transfers); 38 categories + kv_state aliases kept.
  Prod credentials + wiped-DB note recorded in `CODEBASE.md` §6. Prod
  deployed at `87400af`.
- 2026-12-21: **Bind-batch card slice (`fb24c25`, pushed).** Backend:
  `ImportBatchResponse.unbound_count` + `unbound_counts_by_batch` service
  helper (group-by count of rows with no `account_id`, fail-safe); the
  batches endpoint merges it per row. Frontend: `BindBatchesCard`
  (`components/banking/`) in Banking settings — every non-reverted batch
  with unbound rows gets a row (batch label + unbound count + account
  Select); Bind posts `/api/accounts/bind {account_id, import_batch_id}`
  and reloads both lists; loading/empty/error states; disabled Bind when no
  account exists. `ImportBatch` type gains `unbound_count`. 1 backend test
  + 5 frontend tests — 345 backend / 419 frontend green.
- 2026-12-21: **PeriodPicker slice (`278a5bb`, pushed; user request).**
  Replaces the bare 30/60/90-day `PeriodSelect` on the Overall/Incomes/
  Payments report tabs. Backend: the three report endpoints accept optional
  `start`/`end` ISO-date query params (explicit range wins; `days` stays the
  legacy fallback; inverted/oversized range → 400 with the picker's
  wording); the service report functions take keyword `start`/`end` windows.
  Frontend: `PeriodPicker` (`components/common/`) — presets keep 30/90/180/
  365 and add **This month** (month-start → today) as the DEFAULT
  selection (`thisMonthRange()`); custom mode = Year select (current year
  back 3) + Month select (defaults to current month) + From/To date inputs
  (arbitrary range or a single date; inverted input ignored); `rangeQuery()`
  builds the fetch suffix; old `PeriodSelect` deleted. 1 backend test + 11
  frontend tests — 346 backend / 430 frontend green. Prod redeployed;
  range endpoint verified live.
- 2026-12-21: **.md consolidation round 2 (this commit).** note.md trimmed
  363 → ~200 lines: the completed qwen4 BRIEFs (§11.1–§11.9), the §11.0
  worker how-to and the §11.5–11.9 design-first preamble removed (all
  shipped — the specs carry the design); §11/§12 numbering anchors
  preserved for the `specs/*.md` cross-references. `CODEBASE.md` refreshed
  (test baselines 346/430, current state, §8 threads). README: the
  PeriodPicker period wording, `POST /api/auth/password`, the report
  `start`/`end` params, the bind-batch card IA row, and the
  `APP_PASSWORD_HASH` kv_state override note.
- 2026-12-22: **CI date-flake fix + picker "Custom range…" default
  (pushed).** CI (Dec-22 clock) failed
  `test_reports_accept_an_explicit_start_end_range`: the fixture row was
  stamped `today+12:00` while the legacy `days=90` fallback window ends at
  `datetime.now()`, so a near-midnight run excluded the row (`0.00` vs
  `5000.00`). The test now anchors on a FIXED date (today − 45 days) and
  additionally covers the end-only pair and the legacy days-only window —
  clock-independent at any run time. PeriodPicker (user request): the
  dropdown's first entry is **Custom range…** (the selected default for
  the month-to-date range) and picking it from a preset emits the
  month-to-date range + reveals the Year/Month/From/To controls; the old
  "This month" dropdown entry is gone; the **This month reset button
  stays** (one-click back to the default). 346 backend / 431 frontend
  green, tsc + build clean.
- 2026-12-22: **Account-suggestion slice (`HEAD`, unpushed).** User
  decisions: the PDF label gets BOTH the prompt guidance AND the
  deterministic heuristic; the CSV path shows "Account missing" with
  select-existing or create-new; institution/type-style labels
  ("credit card" / "debit" / "mortgage") should match. Backend
  (`api/services/documents.py`, `api/services/imports.py`,
  `api/schemas.py`): `bank_prompt()` now tells the LLM to prefer the
  statement's OWN account-identity line (`Account number: 3340 2895
  5110`) over the cardholder name, keeping the digits; new
  `_prefer_numbered_label(extracted, filename, text)` upgrades a
  digitless extracted label to the deterministic
  `suggest_account_label` result ONLY when the suggestion carries a 4+
  digit run (NFCU's digitless combined labels survive) — wired into
  both `_build_preview` and `commit_document`'s re-extract path (the
  edited-fields path keeps the client's account verbatim); the
  cardholder-name root cause (BOA templates extracted
  `MICHAEL DAMTE HAILE`, no digits → never matched D11). New
  `ImportPreviewResponse.account_match` + `_match_preview_account`:
  digits-first (D11 normalized number), then institution/label
  equality, then type-style labels (`_KIND_LABELS`: credit card →
  credit_card, debit/checking → checking, savings, mortgage,
  investment, employer; first account of that kind, unnumbered
  accounts ranked first), then institution+label with an empty
  account number; `None` when nothing matches. Frontend
  (`CsvImportItem.tsx`, `ImportsInbox.tsx`, `types.ts`): the Bind
  Select pre-selects the preview's match with a hint; the
  missing-account alert offers select-existing or an inline
  create-account form (POST `/api/accounts`, `account_number` = the
  CSV's typed label so future exports match by number) and
  `accounts.reload()`; `ImportPreview.account_match: Account | null`.
  Gotchas found: `preview?.account_match ?? undefined` collapses the
  null into undefined (the two states must stay distinct — use
  `preview === null ? undefined : preview.account_match`); the
  create-account form lives INSIDE the missing-account block, so
  `creatingAccount` must NOT gate the block's visibility. Tests: +3
  backend (digitless-upgrade preview+commit, digitless-combined
  survival, CSV match matrix) + 5 frontend — **349 backend / 436
  frontend green**, tsc clean, build green.
