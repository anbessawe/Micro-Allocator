# Handoff Note — micro-allocator

**Snapshot:** 2026-12-23 · `main` HEAD = §source-kinds (the income-source vocabulary covers the IRS income categories — w2_employer/self_employed/gig/investments/retirement/rental/benefits/personal/other_income/other — on top of `7d0b70b` docs + `fb9a8e5` §waterfall-period). **Everything pushed; prod deployed** — the clean-app reset ran and the re-import verified: account 21 (BOA **savings**, display "BOA - Savings", number 334028955110), 8/8 rows committed, **stored balance 2,532.23 @ 2026-01-06**, cash view total 2,532.23; the Overall section's January 2026 audit reconciles card-by-card (total resources 2,000.00, payments 293.10, free cash flow 1,706.90 = net financial position; investments 0.00 until S6). **496 backend / 557 frontend tests green**; tsc clean; build green.

**This file is the narrative + backlog layer.** Before editing, read `CODEBASE.md` first — it is the orientation map (folder/symbol map, verification commands, deploy, gotchas). The rehaul's decision log (D1–D14), target architecture, slice plan and the S1–S5 record live in `architecturalnotes.md` (§12); the user-facing product docs live in `README.md`; the standing rules live in `AGENTS.md` + `.opencode/rules/*.md`. Section numbering below is preserved so the `architecturalnotes.md` cross-references stay valid.

---

## 0. TL;DR

- **Just shipped (§source-kinds):** the income-source kind vocabulary now covers the IRS income categories — `w2_employer`, `self_employed` (freelance/business), `gig` (side work), `investments` (dividends/interest/capital gains — S6), `retirement` (pension/SS/IRA), `rental` (rents/royalties), `benefits` (assistance), `personal`, `other_income`, `other` (catch-all). Schemas (`INCOME_SOURCE_KINDS` + Create/Update), the frontend labels/order list, and `IncomeSourcesCard`'s kind Select (now derived from `INCOME_SOURCE_KIND_ORDER` — no more hand-listed drift). +1 backend test (the full vocabulary round-trips; unknown kind 422s; re-knock works).
- **Just shipped (pushed `fb9a8e5`, §waterfall-period):** the incomes waterfall honors the PeriodPicker's start/end range (the card hard-coded `?days=90` and ignored the page's selection — a January pick still got the trailing-90-day window showing 0.00). `/api/incomes/waterfall` takes explicit `start`/`end` (explicit wins, days stays the fallback; inverted/oversized ranges are 400s); `IncomeWaterfallCard` takes the page's period prop.
- **Just shipped (pushed `343bb98`, §12.7ze follow-up):** the review UI's commit dropped the preview's `ending_balance`/`ending_balance_date`/`account_type` (only `account` + `rows` rode) — so a BOA statement (balance ONLY in its summary block) committed through the UI stored **no balance** on the account (verified: account 20 had balance=NULL; the re-extract path stored it fine). `commitFieldsFor` now rides every non-row preview field verbatim; the re-import in prod stores **2,532.23 @ 2026-01-06** and the cash view totals 2,532.23.
- **Just shipped (pushed `bb3236e`, §12.7zg):** **the mortgage-statement delete** (`DELETE /api/documents/mortgage-statements/{id}` — the table was insert-only and the audit-row delete kept stale statements alive forever) + **`scripts/prod_reset.py`**, the standing "clean the app" script: one idempotent run clears mortgage statements / recurring entries / import batches / document rows / accounts (`--keep-cash` keeps accounts). Ran in prod: every residue gone; 95 rules + 43 categories kept.
- **Just shipped (pushed `278d7e5`, §12.7ze–zf + zc + zd):** **the BOA eStmt import support slice** — the statement's own ending balance (BOA prints the balance ONLY in the summary: `ending_balance`/`ending_balance_date` extraction fields + the commit stores them when rows carry no running balance); the **account-type suggestion** (`suggested_kinds` on the preview — "Adv Plus Banking" → checking for a digits-only label; the create form pre-fills from it); the **alert acknowledge** ("clear until they happen again": `POST /api/alerts/acknowledge` + the Alerts card's Ack buttons); and the **Withdrawals category** (rules + a built-in fallback pattern so ATM rows never land in Transfers). Verified end-to-end in prod via `scripts/prod_walkthrough.py`.
- **Just shipped (pushed `3d35bb4`, §12.7yb):** **the AI-proposes-a-category-and-rule approval flow** — `POST /api/imports/rules/suggest` + `/rules/suggestions/accept`; the omlx category gate proposes a category + merchant rule per unruled description family (validated server-side: substring patterns, sign-checked categories, or a new category the accept creates); the Imports hub's mapping panel gains the "Ask the AI" card with per-proposal Accept; a fail-safe error never blocks the manual path. **CSV pipeline only** (statements = follow-up).
- **Just shipped (pushed `12eabd8`, §12.7za):** **Clear history** — `POST /api/imports/batches/purge` drops every reverted ghost batch; the Import history card gains a two-step-confirm Clear-history button (only when reverted batches exist). Prod ran it: batches 24–27 reverted, 17 ghosts purged, 11 orphan transfers deleted → **0 batches / 0 transactions / 0 transfers**; accounts + recurring entries + mortgage statements kept.
- **Just shipped (pushed `f1a176c`, §12.7y/§12.7z):** **5 new categories** (Kids, Shopping, Subscriptions, Travel, Bank Fees) + **93 seeded rules** from the full statement scan + the **re-run rule engine** (`POST /api/imports/rules/rerun`, catchall/orphan guard) + the "Re-run rules" button in Banking settings.
- **Just shipped (pushed `d1dc247`, §12.7w):** the **16-digit card-number heuristic** in `spec_from_label` — a keyword-less exactly-16-digit run reads as `credit_card` ("BOA Visa 4400…" → institution "BOA").
- **Just shipped (pushed `049e658`, §12.7v):** **per-row category overrides** on bank statements (the `Category` column outranks merchant rules/fallback; the review grid gains a per-row override Select) + the **full account edit** (`AccountEditDialog` submits the full identity — kind/asset/rate/lender/loan/notes) + merchant-rule authoring embedded in Banking settings.
- **Shipped before that:** the statement draft-saves (`3277827`), the binding-Select-primary control (`fdef334`), binding-panel polish (`8e8d257`), statement-preview per-label account create (`0daa105`), account display names (`ea3f20a`), the router `ValueError→400` collapse (`04cb3ba`), the loan paid-to-date view (§12.7o), the investable-cash advisor (§12.7n), the missing-deposit warning (§12.7m), account balances + true cash view (§12.7l), the transaction-edit surface (`3e452f8`) + category-breakdown pie charts (`3050f78`), the mortgage-commit schedule seed (`a61a059`), the transfer-ledger edit (`e4a5b9e` + `b7b8198`), the Refund sink (§12.7c), the account-suggestion slice (§12.7b), the latest-tx anchoring fix (`162ea27`), the transfer-pattern family fix (`bdddd1d`), the income-source bind (`8fc1881`), the mortgage payoff horizon (`491f0bc`), the rehaul S1–S5 + pair_legs/mortgage-sniff/CI fixes, the password slice (`87400af`), the runner re-entry fix (`4622070`), the bind-batch card (`fb24c25`), PeriodPicker (`278a5bb`), §12.1 bank-category mapping, §12.2 Imports hub, §11.1–§11.9. **Full records:** `architecturalnotes.md` §12 (rehaul + session slices) and §12 below (per-slice implementation records).
- **Prod:** https://money.cascadeplanner.com — history purged for a fresh start (2026-12-23); the 94 merchant rules + 30 categories + aliases are live. Credentials in `CODEBASE.md` §6.
- **Next work:** extend the AI-suggestion flow to the **statements pipeline** (the accept endpoint is pipeline-agnostic; only the suggest half needs a rows-based variant); the **category-policy rule engine** (`specs/category_policy_spec.md` — the match DSL + the pgvector embedding tier). S6 (investments/401k) still awaits the user's W-2 template + investment statements (D7/D12).
- **Skipped per user (2026-12-20) — do not raise again unless re-opened:** OCR degradation/vision fallback, bulk import workflows (OFX/QFX), multi-user/household, PWA/mobile polish (§11.10).

---

## 11. Feature & improvement backlog

**Status:** §11.1–§11.9 are **all SHIPPED** (committed `0eff160`). §11.10 skipped per user 2026-12-20. The original self-contained BRIEFs were removed in consolidation round 2; the shipped `specs/*.md` designs were removed in consolidation round 3 (2026-12-23) — only `specs/category_policy_spec.md` (QUEUED) remains.

### 11.0 How qwen4 should work a slice

Read first: `AGENTS.md`, `.opencode/rules/*.md`, `CODEBASE.md` (the orientation map — it supersedes this note's old §1–§6), and the target files before editing. Never guess signatures — grep/read them first.

**Hard rules (restated so you don't need to re-derive them):**
- Money: `decimal.Decimal` with `ROUND_HALF_UP`; store/bind Decimal; API payloads carry money as **decimal strings**; request inputs go through `_strict_decimal` (rejects JSON floats/bool/non-finite); never `float` math. Frontend money display helpers use BigInt cents (`frontend/src/lib/format.ts`); JS `Number` only for chart geometry.
- `core/` air-gap: never import `ai`, `ollama`, `httpx`, `requests`, `edgar` from `core/`. The AST test in `tests/` enforces it.
- No new pip/npm/apt dependencies without lead approval. No `python-multipart`/`UploadFile` (uploads stay pure JSON — see `CODEBASE.md` §7).
- Tests: synthetic data only; never call a real LLM, real OCR binary, real network or Alpaca. Monkeypatch `ai_extract.extract_structured` / `documents_service.subprocess.run` / `urllib` as the existing tests do. API tests bootstrap env vars at module import **before** importing the app — copy `tests/test_api_tax.py` lines 1–45; test sessions need `db.commit()` (not just `flush()`) for cross-request visibility.
- Schema change → ORM in `api/models.py` + Alembic revision under `alembic/versions/` + update the head assertion in `tests/test_migrations.py` (head today = `0015_account_display_name`) + keep ORM↔migration parity green. Use `op.batch_alter_table` when altering existing tables/constraints (SQLite-safe, see `0007`).
- IA: Report tabs read-only; Settings owns entry/edit; Forecast tabs are playgrounds. Grids use `frontend/src/components/grid/DataGrid.tsx` (AG Grid Community). Cards must handle loading / empty / error states (`components/common/States.tsx`) and stay responsive/accessible (labels on inputs).
- No `any`, `@ts-ignore`, bare `except`, `# pragma`, TODO stubs, or suppressed type errors. Surgical edits only — do not reformat unrelated code.

**Workflow per slice:**
1. Pick the slice. Read the referenced files end-to-end for the touched functions.
2. Backend: service function + Pydantic schemas (`api/schemas.py`) + router route (`api/routers/*.py`, always `require_user`) → tests → run `py_compile` + full `pytest`.
3. Frontend: types (`frontend/src/types.ts`), pure helper in `frontend/src/lib/*.ts` with vitest, component wiring + states → `npx tsc --noEmit`, `npx vitest run`, `npm run build`.
4. Update `README.md` (route list + relevant notes/formulas) for anything user-visible. When reporting, state the new test counts so the lead can update `CODEBASE.md` §5 / this note's §0.
5. Report: files changed, endpoints added/changed, response shapes, tests added, exact pass counts (`N passed`), any open question. **Do not push** — the lead reviews, commits and pushes.

**Verification commands** (venv may be gone; recreate per `CODEBASE.md` §5):
```sh
PY=/private/var/folders/rb/phywhcrx2f3bgyzjpvf2p7h00000gn/T/opencode/ma-venv/bin/python
$PY -m py_compile <changed .py files>
$PY -m pytest tests/ -q
cd frontend && npx tsc --noEmit && npx vitest run && npm run build
```

### 11.0a Slice index (check off as shipped)

| # | Slice | Effort | Schema? | Status |
| --- | --- | --- | --- | --- |
| 11.1 | Recurring-transaction detection → schedule suggestions | M | no | ✅ shipped (`0eff160`; 162 backend / 153 frontend green) |
| 11.2 | Cash-flow calendar + projected balance dips (Overall) | M | no | ✅ shipped (`0eff160`; 170 backend / 160 frontend green) |
| 11.3 | Import batch history + undo | M | migration `0008_import_batches` | ✅ shipped (`0eff160`; 179 backend / 166 frontend green) |
| 11.4 | Frontend route-level code splitting + component tests | S–M | no | ✅ shipped (`0eff160`; 179 backend / 179 frontend green) |
| 11.5 | Edit extracted document fields before commit + TIN/EIN masking | M | commit payload only | ✅ shipped (`0eff160`; 185 backend / 192 frontend green) |
| 11.6 | Tax hub upgrades (safe harbor, quarterly tracker, tax-time package) | M–L | no | ✅ shipped (`0eff160`; 206 backend / 204 frontend green) |
| 11.7 | Notifications / alerts (bills due, low projected balance, drift) | M | no | ✅ shipped (`0eff160`; 199 backend / 200 frontend green) |
| 11.8 | Per-category budget targets | M | no (settings JSON) | ✅ shipped (`0eff160`; 191 backend / 197 frontend green) |
| 11.9 | Mortgage / debt payoff planner | M–L | no | ✅ shipped (`0eff160`; 214 backend / 209 frontend green) |
| 11.10 | Longer-term list (see bottom) | L | — | ☐ not started |

### 12.0a §12 slice index (the bank-category + Imports-hub track)

| # | Slice | Effort | Schema? | Status |
| --- | --- | --- | --- | --- |
| 12.1 | Bank-category resolution: map, or suggest creating | M | no (kv_state aliases) | ✅ shipped (backend `e4c2aaa`, frontend `e79e0d1`; 228 backend / 239 frontend green) |
| 12.2 | Imports hub: folder-scan inbox (`/imports/inbox\|history\|rules`) | L | no | ✅ shipped (backend prep `4e5e08c`, frontend `6a25c10` + `495bc12`; 240 backend / 320 frontend green) |
| 12.6 | Category delete-with-replacement + inbox drop/picker UX fix | M | no | ✅ shipped (typed category creation `8775b41`; 255 backend / 347 frontend green) |
| 12.3 | Server watched folder (`./imports` volume + watcher) | M | no | ☐ deferred — browsers cannot watch a folder, so scans stay explicit |
| 12.4 | Combined multi-account statement splitting (Navy Federal PDFs) | M | no | ✅ shipped `279b53b` (also fixed the commit dropping `rows`, `null` cells, voucher-header label; see the record in git history) |
| 12.5 | Credit-card sign auto-correction (BOA Visa statements) | S–M | no | ☐ deferred |

---

## 12. Implementation records (per slice)

> **The rehaul records (S1–S5, the pair_legs/mortgage-sniff fixes, the CI fix, the auto-create slice, the password/runner/bind-batch/PeriodPicker slices) live in `architecturalnotes.md` §12** — that file is the single source of truth for *why* the code is shaped this way and what each slice shipped. The records below are the §12.7-era slices; §12.7a/§12.1a/§12.2a/§12.2b/§12.6a and the §11.xa records were compressed out (their content survives in the slice-index tables above, `architecturalnotes.md` §12, and git history).

### 12.7d Overnight walkthrough data-fix + transfer family (2026-12-22, pushed `bdddd1d`)

- **Why (user question):** December 2025 "Other Expenses" totals **$8,186.04** while the NFCU statement shows two payments — neither tagged as a transfer. Root cause: NFCU's export spells the card payment **"Mobile Pmt"** but `TRANSFER_PATTERNS` only carried **"mobile pymt"**; `"Paid To -"`, `"WITHDRWL"`, `"ATM"` had no pattern at all.
- **Backend:** `TRANSFER_PATTERNS` += `mobile pmt` / `paid to` / `atm` / `withdrwl`; `DEFAULT_MERCHANT_RULES` seeds the same four patterns → Transfers idempotently. New `PUT /api/tracker/transactions/recategorize` (`source`, `target`, optional `description_contains` filter) — bulk re-tags one category into another without re-importing.
- **Frontend:** `PaymentsReportTab` gains a **Re-categorize card** (source → target Selects + description filter).
- **Prod data-fix:** the December mystery resolved — `mobile pmt`/`atm` → Transfers, `paid to - Gpc` → Utilities, payroll ACH → Salary, dividends, Zelle rent/gift, the card payment's two legs paired into a Transfer row; **Other Expenses fell 16,632.92 → 450.00** (3 genuinely-uncategorized rows).
- **Tests:** +3 backend → **356 backend / 439 frontend green**.
- **Gotchas:** (1) `import_hash` includes the category — a recategorized row's hash no longer matches its batch's hash (dedupe on re-import would double-insert; acceptable for a one-time fix); (2) `func.lower(...).contains(...)` for the filter, not `ilike`; (3) the recategorize path doesn't run pairing — the unpaired legs needed a manual `transfers` row insert.

### 12.7e Income-source bind — the "income from where" wiring (2026-12-22, pushed `8fc1881`)

- **Why:** payroll deposits landed **Unassigned** at import — `source_id` was only settable at transaction-create time; the waterfall showed 16,235.97 in "Other Income" with no source split.
- **Backend:** `bind_transactions_to_source(db, source_id, description_contains)` — bulk-binds unbound positive non-transfer rows (never overwrites a bound row); `PUT /api/incomes/sources/{id}/bind` + `IncomeSourceBindRequest`.
- **Frontend:** `IncomeSourcesCard` gains a **"Bind unbound income"** row (source Select + description filter).
- **Prod run:** created Assurecare + Infosys Limited (w2_employer); bound the payroll rows. Waterfall now splits: **Assurecare 7,038.16 / Infosys 5,251.22 / Unassigned 5,313.49**.
- **Tests:** +1 backend → **357 backend / 439 frontend green**.

### 12.7f Mortgage schedule-suggestion payoff horizon (2026-12-22, pushed `491f0bc`)

- **Why:** the suggestion returned `duration_months=0` (open-ended) even when the statement carries balance + rate + payment — the forecast never ends the mortgage (NFCU 95 months / NewRez 82).
- **Backend:** `mortgage_schedule_suggestion` now runs `_payoff_duration_months` — the deterministic payoff plan gives the remaining horizon; `0` when the planner's preconditions are missing (degrades, never fails).
- **Tests:** the seeded-payment payload test pins the computed horizon → **357 backend / 439 frontend green**.

### 12.7g Transaction edit surface — PUT /transactions/{id} (2026-12-22, pushed `3e452f8`)

- **Why (user ask):** transaction rows were delete-only — a mis-typed amount, category or note required delete+re-add.
- **Backend:** `TransactionUpdate` schema (full editable surface minus allocations; `extra="forbid"`, stripped text, non-zero amount), `update_transaction` (re-runs the create-path sign/category validation; validates `source_id`/`account_id` bindings), `PUT /api/tracker/transactions/{id}` (404/400).
- **Frontend:** `TransactionEditDialog` — pre-filled inline dialog (date, signed amount, description, category, subcategory, source label, income source, notes, child-support flag) + `EditActionCell` wired into the Payments and Incomes grids.
- **Tests:** +6 backend, +6 frontend → **363 backend / 445 frontend green**.
- **Gotchas:** the Radix Select trigger's accessible name collides with the dialog title — query by `aria-label`; jsdom lacks `Element.prototype.scrollIntoView` (stub at module scope).

### 12.7h Category-breakdown pie charts (2026-12-22, pushed `3050f78`)

- **Why (user ask):** the category-breakdown row grids ate vertical space; the user wanted pie charts. No chart library — the app hand-rolls SVG charts (shared palette).
- **Frontend:** `CategoryPieChart` — one arc per category sized by share, full ring for a single category, slice tooltips, the legend carrying the exact decimal strings (money never passes through float). `CategoryBreakdownCard` gains a **pie/table toggle** (pie default); used by Payments/Incomes/Overall.
- **Tests:** +5 → **450 frontend green**; verified on prod.

### 12.7j Mortgage commit offers the schedule seed (§12.7f follow-up) (2026-12-22, pushed `a61a059`)

- **Why:** seeding still required importing the statement then navigating to Payments settings. The user wanted the offer AT the commit.
- **Backend:** `DocumentCommitResult.schedule_suggestion` — the mortgage commit path runs `mortgage_schedule_suggestion` on the just-committed statement (null for non-mortgage kinds / no usable `total_payment`).
- **Frontend:** `DocumentImportItem`'s `CommitConfirmation` gains the mortgage branch — a "Seed monthly schedule" button with the horizon copy; the parent posts via the shared `mortgageScheduleSeed` mapping.
- **Tests:** +3 backend, +2 frontend → **376 backend / 459 frontend green**.

### 12.7i Transfer ledger edit + flag resolution (2026-12-22, pushed `e4a5b9e` + `b7b8198`)

- **Why (user ask):** "Transfer leg accounting rows are not editable and I cannot resolve a flagged issue in the app." A flagged transfer (unpaired legs / unbound side) had no repair path.
- **Backend:** `TransferUpdate` (partial: date, amount, from/to account, note, outflow/inflow leg ids); `update_transfer` — legs re-stamp `transfer_pair_id`+`direction` (negative leg = outflow/from), the amount re-derives from the outflow leg (mismatch → 400); `delete_transfer` unlinks the legs (they survive as `direction="transfer"` rows). `PUT/DELETE /api/accounts/transfers/{id}`.
- **Frontend:** `TransferEditDialog` + `EditTransferActionCell` wired into the Banking Transfers grid AND the reconciliation grid — a flagged transfer is now resolvable in-app.
- **Fixup `b7b8198`:** a re-link detaches EVERY leg carrying the transfer's pair id (resetting `direction="transfer"`) before stamping the new leg.
- **Tests:** +10 backend, +7 frontend → **373 backend / 457 frontend green**.

### 12.7c Sign-mismatch → Refund sink (2026-12-22, pushed)

- **Why:** the bank label `Airfare` appears with both signs (1 refund vs 13 expenses); the §12.1 chain only matches sign-compatible categories, so the expenses proposed a second income-signed "Airfare" the Create button rejected.
- **User decision:** "if it's a negative it should be category of Refund" — all sign-mismatched rows land in a seeded `Refund` category.
- **Backend:** `financial_categories.sign_agnostic` flag (migration `0013_sign_agnostic_category`); `Refund` seeded idempotently; `_suggest_category`'s step-5 proposal resolves an opposite-sign existing category → `Refund` ("mapped"); commit/create skip the sign check for sign-agnostic rows.
- **Frontend:** `signCompatibleNames` offers Refund in both sign lists.
- **Tests:** +3 backend, +2 frontend → **352 backend / 438 frontend green**.
- **Gotchas:** `client.delete()` takes no `json=` — use `client.request("DELETE", …, json=…)`; the seeded Refund's `is_income` stays False (reports bucket it as a payment).

### 12.7b Account-suggestion slice shipped (2026-12-22, pushed)

- **Why:** the PDF path extracted the cardholder NAME instead of the statement's account-identity line; the CSV path had no suggestion, pre-selection or auto-create.
- **Backend:** `bank_prompt()` prefers the statement's own account-identity line; `_prefer_numbered_label` upgrades a digitless extracted label ONLY when the deterministic suggestion carries a 4+ digit run; new `ImportPreviewResponse.account_match` + `_match_preview_account` (digits-first → institution/label → type-style labels).
- **Frontend:** the Bind Select pre-selects the match; the missing-account alert offers select-existing or inline create-account.
- **Tests:** +3 backend, +5 frontend → **349 backend / 436 frontend green**.
- **Gotchas:** `preview?.account_match ?? undefined` collapses null into undefined — the "no preview" and "no match" states must stay distinct; the create form must not gate the block's visibility.

### 12.7l Account balances + true cash view (slice A) (2026-12-22, pushed `caad330`)

- **Why:** the planner knew flows but never balances — `starting_cash` sat at the 0.00 default. A: record each account's actual balance, sum it into a true cash view, suggest adopting the total as the starting cash.
- **Backend:** migration `0014_account_balances` (`accounts.balance` Decimal TEXT + `balance_as_of`); the bank-commit path stores the statement's ending balance (never regresses on older re-commits); `PUT /api/accounts/{id}` accepts `balance`/`balance_as_of` (null clears); `GET /api/accounts/cash` (per-account balances + total + suggested starting cash); a `cash:starting` alert suggests the adoption.
- **Frontend:** `CashPositionCard` (Banking report) + `BalanceEditDialog` (Banking settings, per-account "Record balance").
- **Tests:** +9 backend, +6 frontend → **386 backend / 472 frontend green**.

### 12.7m Missing-deposit warning — expected-vs-realized income (slice A2) (2026-12-22, pushed `7b20e11`)

- **Why (user's two-track income model):** accepted schedules = EXPECTED income; deposits = REALIZED. A partial deposit is a variance, but a missing month was never flagged.
- **Backend:** `missing_deposit_months(db, accounts, transactions)` — account-bound income schedules whose expected month realized ZERO deposits (3-month trailing lookback); `ReconciliationResponse.missing_deposit_count`; `deposit:{schedule_id}:{month}` alert warnings.
- **Frontend:** the ReconcileCards **Deposit gaps** stat folds in missing months with a dedicated hint.
- **Tests:** +3 backend, +1 frontend → **389 backend / 473 frontend green**.

### 12.7n Investable-cash advisor — surplus + one-click transfer-to-Alpaca (slice B) (2026-12-22, pushed `a695e05`)

- **Why:** the planner knew the FLOWS and the BALANCES but never answered "how much can I actually invest this month, and move it in one click".
- **Backend:** `ai/gate.py` `ask_invest_gate` (VETO fail-safe, may restate the surplus); `api/services/invest_advisor.py` — `invest_advice` (recorded cash + scheduled net for the projection month − emergency reserve, clamped ≥ 0) + `invest` (transfer pair via `pair_legs` sign conventions + `ledger.record_deposit` at the VOO price; idempotent ref `invest_{transfer_id}`); `InvestmentsSettings.emergency_reserve` (default 5000.00); routes `GET /api/investments/invest-advice` + `POST /api/investments/invest` (201).
- **Frontend:** `InvestAdviceCard` (Investments report) — four StatCards + the AI verdict + the action form; `InvestmentsSettingsTab` gains the emergency-reserve field.
- **Tests:** +14 backend, +4 gate, +7 frontend → **403 backend / 480 frontend green**.
- **Gotchas:** the projection month is NEXT month (a schedule starting this month already fires); the gate's restated amount is clamped to `[0, surplus]`; `ai` imports stay lazy in the service.

### 12.7o Loan paid-to-date view — reconstruction from statement history (slice C) (2026-12-22, pushed)

- **Why:** the debt summary showed only the LATEST statement per loan — "how much have I actually paid down?" went unanswered.
- **Backend:** `debt_summary` extended — `original_balance` (reconstructed), `paid_to_date_principal`/`_interest`, `total_cost_to_date`, `statements_on_record`, `percent_paid`, planner-derived `payoff_month` + `interest_remaining` (fail-safe None). **Two-signal reconstruction:** PRIMARY = the observed paydown (oldest older balance − latest balance); FALLBACK = the payment decomposition (`payment − interest − escrow`) when no anchor balance exists.
- **Frontend:** `DebtLoanCard` gains a "Paid to date (N statements)" block — accessible progress bar + the summary/payoff lines; renders only for loans with ≥ 2 statements.
- **Tests:** +4 backend, +7 frontend → **407 backend / 487 frontend green**.
- **Gotchas:** the two-signal split is the resolution when the decomposition disagrees with the observed delta — tests pin BOTH paths.

### 12.7p Router ValueError→400 collapse + prod statement-data wipe (2026-12-22, pushed `04cb3ba`)

- **Collapse:** new `api/routers/_errors.py` (`bad_request(exc)` → the 400-with-message contract); 51 identical blocks collapsed across 8 routers; the two local `_bad_request` helpers removed. **407 backend green**.
- **Prod wipe (user request):** remove everything the imports created. Via psql (backup first): deleted the 66 statement-import transactions, 4 transfers, 2 mortgage schedules, 2 income sources, 3 mortgage statements, 5 document audit rows, 5 auto-created accounts, 5 import batches — then the 415 CSV transactions. **Kept:** the 34-category set, the Spotify schedule, 4 merchant rules, the alias, settings. FK order mattered: legs → nulls BEFORE deleting transfers/accounts/batches.

### 12.7q Account display names (2026-12-22, pushed `ea3f20a`)

- **Motivation (user):** transfers should read "Capital One → Navy Federal" instead of account numbers; a **dedicated display name field** per account.
- **Backend:** `accounts.display_name` (migration `0015_account_display_name`, String(120) not-null default ""); display precedence **display_name > label > institution+number > institution** in `_account_label` and frontend `accountDisplayName` (26 call sites).
- **Frontend:** `AccountEditDialog` (institution/type/number/label/display name) with an Edit button on every account row; the create form gains a Display name field.
- **Tests:** +3 backend, +6 frontend → **410 backend / 493 frontend green**.

### 12.7r Statement-preview per-label account create (2026-12-22, pushed `0daa105`)

- **Motivation (user):** during the statement preview, an account number should display as a number and an account name should be creatable right there — the number and the name (display name) stay distinct fields.
- **Backend:** new `AccountSpec` schema + `accounts.spec_from_label` (the D11 label parser MOVES from documents to the accounts service); `DocumentCommitRequest.account_specs` — one spec per label, aligned 1:1 with the account groups; `_commit_bank` creates the spec'd account (reusing an existing normalized match) and binds the label's rows.
- **Frontend:** shared `AccountCreateForm` (five distinct fields); the statement binding panel gains a per-label **"New account…"** option pre-filled from the parsed label; the queue posts `account_specs` on both commit paths.
- **Tests:** +2 backend, +6 frontend → **412 backend / 502 frontend green**.

### 12.7s Binding-panel polish — explicit buttons + contextual commit (2026-12-22, pushed `8e8d257`)

- **Motivation (user):** the "Leave unbound" dropdown mixed three intents — explicit buttons; create and commit mean different things — the Commit button should say what it does.
- **Binding panel per label:** "Leave unbound" and "New account…" are explicit buttons; the existing-account Select only renders when accounts exist; a caption names the bound account.
- **Create ≠ commit:** the form's button reverts to plain "Create account"; the card's button becomes contextual — "Create account & commit" / "Create N accounts & commit" when a draft is open.
- **Tests:** +3 frontend → **412 backend / 506 frontend green**.

### 12.7t The statement draft SAVES — Edit reopens, commit creates (2026-12-23, pushed `3277827`)

- **Motivation (user):** the form's button "does not do anything when clicked" — it should SAVE the filled-out state, hide the form behind a binding caption, and an **Edit** button should reopen it.
- **Queue shape:** `accountDrafts` entries become `{ draft, open }` — `open: true` = the form is showing; `open: false` = a SAVED draft; absent = untouched.
- **Flow:** "New account…" opens the form (parser seed); **"Save draft"** stores the entry closed — the form hides behind *"New account: X (num) — the commit creates it."* plus **Edit** (reopens from a fresh parse) and **Remove**. The card's Commit counts SAVED drafts only.
- **Tests:** +7 frontend → **412 backend / 510 frontend green**.

### 12.7u The binding Select is the primary control again (2026-12-23, pushed `fdef334`)

- **Motivation (user):** the Select's whole purpose is choosing WHICH account to bind, so it belongs first.
- **Panel:** each label row is one **Select** ("Leave unbound" first item + every existing account by display name and number) with the **"New account…"** button beside it; the binding caption points at the list.
- **Tests:** the binding-panel tests retargeted to the Select → **412 backend / 510 frontend green**.

### 12.7v Per-row category overrides on bank statements + the full account edit (2026-12-23, pushed `049e658`)

- **Motivation (user, prod import of `BankOfAmericaTemplateCredit.pdf`):** every spend row landed in "Other Expenses" (the bridge carried no category column); the created account showed type "Other" (the commit predated the deployed bundle).
- **Backend:** the optional `Category` column on `_bank_bridge_csv` makes a per-row choice arrive as a **bank-provided category** — `_suggest_category`'s bank channel outranks merchant rules and the fallback. No new endpoints, no migration.
- **Frontend:** the bank rows grid gains a **Category column** — one compact override Select per row (choices key on `date|description`, stable across sorts); `commitFieldsFor` patches the chosen category onto the preview's rows. `AccountEditDialog` submits the FULL identity (institution, kind, number, label, display name, asset flag, rate, lender, loan number, notes). `MerchantRulesSettingsCard` embedded in Banking settings.
- **Tests:** +1 backend, +13 frontend → **413 backend / 523 frontend green**.
- **Gotchas:** AG Grid cell renderers fire after layout (tests `waitFor` the first cell, 4s); Radix needs `ResizeObserver` (shared setup stub) + `scrollIntoView` (per-file stub); two rows' override Selects share one aria-label — use `getAllByRole` + index; the grid keys rows by index, so the override column keys on `date|description` (two identical rows share the choice).

### 12.7w 16-digit card-number heuristic in the label parser (2026-12-23, pushed `d1dc247`)

- **Motivation (user, prod):** "BOA Visa 4400660027202802" carries no kind keyword — the digits-only label defaulted to "other". A 16-digit run IS the card number.
- **Backend:** `spec_from_label` gains `_looks_like_card_number` (exactly-16-digit run) + `_KIND_NOISE_RE` (Visa/Amex strip from the institution). A keyword-less exactly-16-digit run reads as `credit_card`; digits-only labels keep the full label; keywords and 10-digit runs unchanged.
- **Tests:** +1 backend → **414 backend green**; prod verified.

### 12.7x Seeded spend categories + merchant rules from the real statements + alphabetical category order (2026-12-23, pushed `082d6f1`)

- **Motivation (user):** the prod BofA import dumped every spend row into "Other Expenses" — only 4 transfer rules existed and the category list had no Groceries/Clothing. User asks: a Groceries category + starter rules; alphabetical ordering everywhere; rules from the REAL imported data; QT → Transportation, Lowes/Dillards/T.J. Maxx/Macy's → Clothing; DeKalb/Georgia Natural/GPC → Utilities; a table-driven golden test.
- **Backend (`api/seed.py`):** `DEFAULT_CATEGORIES` gains **Groceries + Clothing**. `DEFAULT_MERCHANT_RULES` grows 4 → **49 rules** in 5 families from the user's real prod data + Capital One template (groceries: publix, h mart, merkato, kroger, safeway, aldi, trader joe, costco, whole foods, walmart; gas/transport: qt, quiktrip, shell, chevron, exxon, mobil, uber, lyft; clothing: lowes, dillards, t.j. maxx, macys, old navy, gap, h&m, zara, ross, marshalls; food & dining: mcdonald, chick-fil, chipotle, starbucks, tous les jours, pizza, taco, subway; utilities: comcast, xfinity, at&t, verizon, t-mobile, dekalb, georgia natural, gpc). "coffee" dropped (collided with the precedence test).
- **Ordering:** `list_categories` drops the income-first grouping → purely `lower(name), name` alphabetical; every frontend Select consumes the server order directly.
- **Tests:** +19 parameterized golden rows (`_SEED_RULE_GOLDEN_ROWS` — the user's REAL descriptions, one data row per new rule); the 8 seed-shift assertions updated. **433 backend green**; 523 frontend green.
- **Gotchas:** the user-created "coffee" rule collided with a seeded one (409) — seed families must be checked against test user-patterns; seeded rules count into `usage_count`/`moved` totals; the ma-venv dies with server restarts — rebuild before the first suite run.

### 12.7y/§12.7z Five categories + 93 seeded rules + the re-run rule engine (2026-12-23, pushed `f1a176c`)

- **Motivation (user):** the full statement scan (26 eStmt PDFs + the two 12-20 Capital One CSVs + the template) found 42 uncovered eStmt families (Zelle ×13, WUVISAAFT ×9, scheduled payments ×8, fees ×9, BANA settlement) and Capital One's Merchandise/Phone-Cable families had no home. The user approved 5 new categories and asked for a "re-run the rule engine" control in Banking settings.
- **Backend (`api/seed.py`):** `DEFAULT_CATEGORIES` gains **Kids, Shopping, Subscriptions, Travel, Bank Fees**. `DEFAULT_MERCHANT_RULES` grows 49 → **93 rules** in 8 families from the real data: money movement (zelle, scheduled payment → Transfers; visaaft → Debt Payments), bank fees (overdraft, maintenance fee → Bank Fees), general retail (amazon, best buy, ebay, sams club, sherwin, samsung, target, wm supercenter → Shopping), digital subscriptions (spotify, udemy, netflix, hulu, disney, youtube, audible → Subscriptions), kids (kindercare, childcare), travel (airbnb, hotel, motel, airfare, turkish, spirit airl, ethiopian, expedia, marriott, hilton), transit (marta → Transportation), phone (visible → Utilities), food (wendys, grubhub, panda express, el authentico, raduni, wholefds, eyrus food mart, minimarket), settlement (→ Other Income). **Collision patterns dropped:** `"nsf"` (⊂ "transfer"), `"mobil"` (⊂ "MOBILE PYMT"), `"amz"` (no real hit).
- **Backend (§12.7z re-run engine):** `rerun_rule_engine` re-applies the rule chain to every existing Transaction. **Guard contract (no provenance column):** a row is re-tagged only when a rule matches AND the row sits in a fallback catchall (Other Expenses/Uncategorized) or its category was deleted (orphan repair); a deliberate category is kept. `POST /api/imports/rules/rerun` + `/rules/rerun/{rule_id}` (single-rule path, 404 unknown) return `RerunRuleEngineResult`.
- **Frontend:** `MerchantRulesCard` gains the **"Re-run rules"** button (Play icon, busy state, toast with the engine's summary, rules reload); `RerunRuleEngineResult` type added.
- **Tests:** golden table +15 rows; 4 rerun-engine tests; fixtures updated for the seed shift (bank-resolution tests use COFFEE SHOP as the unruled merchant; tracker counts Food & Dining 14/Debt Payments 1/Transfers 6; template CSV path fixed to `Downloads/Type Of Files` — 251 rule rows/49 new/17 transfers).
- **Verification:** **450 backend green**; tsc clean; **524 frontend green**; build clean.
- **Gotchas:** seeded rules shift EVERY golden count that counts them — the 12 failures were all fixture pins from earlier slices; short patterns collide as substrings — always grep the real data before seeding; the re-run guard cannot distinguish a manual edit from a bank-labelled row — the catchall-orphan contract is the honest signal.
- **Follow-ups:** the AI-proposes-a-category-and-rule approval flow (Tally-style; §12.7y-next); full rule-engine spec (match DSL: anyof/regex/amount-gates/subcategories; the pgvector embedding tier as the "unfamiliar merchant" fallback).

### 12.7za History clear + the purge control (2026-12-23, pushed `12eabd8`)

- **Motivation (user):** "clear the data imported from imports" then "remove the history" — the prod history card had 21 batch rows, 17 reverted ghosts + the 4 live batches the user had just re-imported. The user wanted the whole history gone for a fresh start.
- **Backend:** `purge_reverted_batches` deletes every `reverted_at IS NOT NULL` row from `import_batches` (their transactions were already deleted by the revert); active batches untouched. `POST /api/imports/batches/purge` returns `ImportBatchPurgeResult {purged}`; 400 when there is nothing to purge.
- **Frontend:** `ImportHistoryCard` gains a **"Clear history"** button (Trash2, two-step confirm, aria labels carry the count) shown only when reverted batches exist; `purgeToastMessage` helper; `ImportBatchPurgeResult` type. New `ImportHistoryCard.test.tsx` (9 tests) + a `purgeToastMessage` test.
- **Prod verification:** batches 24–27 reverted through the API, then the purge removed the remaining 17 ghosts (`{"purged":21}`), then the 11 orphan transfers (legs spanned *different* batches — the revert's same-batch guard keeps cross-batch pairs) via the transfers DELETE loop. Final state: **0 batches, 0 transactions, 0 transfers** (6 recurring entries + 5 mortgage statements + 5 accounts kept).
- **Verification:** **454 backend green** (450 + 4 purge tests); **534 frontend green** (524 + 10); build clean. CI green on `12eabd8`.
- **Gotchas:** `revert_import_batch` only deletes transfers whose BOTH legs belonged to the same batch — a cross-account pair from two imports leaves an orphan transfer when the batches are reverted separately; after purging a batch row, Postgres may reuse the freed id (don't assert a new batch id); the curl-via-wsl path mangling (`$id` eaten by the outer shell) — write the loop into a script file on the box.

### 12.7yb The AI-proposes-a-category-and-rule approval flow (2026-12-23, pushed `3d35bb4`)

- **Motivation (user):** Tally-style — "if a category is not found during import, the AI should create a category or rule and ask me to approve it." The 93 seeded rules + the re-run engine covered the known merchants; the UNRULED families (no rule/alias/label/transfer claimed them) still needed a human decision per import.
- **Backend (`ai/gate.py`):** `ask_category_gate` + `CategorySuggestion`/`CategorySuggestionResult` — one gate call proposing a rule pattern + category per family; `DEFAULT_MODEL` extracted (all three gates use it). Fail-safe contract: every failure mode (no host, timeout, connection error, malformed JSON, schema mismatch) returns the error string, never an exception — a missing LLM never invents a rule.
- **Backend (`api/services/imports.py`):** `propose_category_suggestion` — re-parses the CSV, keeps ONLY the unruled rows (the `_suggest_category` chain claims a row at `rule`/`bank`/`mapped`/transfer; `fallback`/`new` = unruled), groups them into `(sign, description)` families, sends ONE structured summary to the gate, then validates every proposal server-side: the pattern must be a substring of at least one family description (the model never invents a token), the category must exist AND carry the proposal's sign (a cross-sign category 400s at commit) OR be `create_category` true. `accept_category_suggestion` — creates the category first (idempotent on a duplicate name), seeds each pattern (a taken pattern is skipped, not an error), then re-runs the engine with only the NEW rules (the catchall/orphan guard keeps deliberate choices); multi-pattern accepts re-run per rule.
- **API (`api/routers/imports.py`):** `POST /api/imports/rules/suggest` (`AiCategorySuggestionRequest` — csv_text/account/mapping; returns `AiCategorySuggestionResponse` with the validated proposals + the fail-safe error string) and `POST /api/imports/rules/suggestions/accept` (`patterns[]`/category/create_category/is_income → `CategorySuggestionAcceptResult`; 400 on an unknown category). Lazy `from ai import gate` inside the service keeps the imports module LLM-free on import.
- **Frontend:** `CsvQueueItem` gains `csvText` (the hub stores the file text at preview time so the suggest endpoint re-parses the same rows); `CategoryMappingPanel` gains the **"AI category suggestions"** card (Ask the AI button → the proposals render with examples + the AI's reason + an Accept button per proposal; the fail-safe error string shows inline; an empty answer shows the manual-path hint); `CsvImportItem` owns the two POSTs (`suggestRules` relays, `acceptSuggestion` posts + toasts the seeded rule + re-previews + refetches categories when the accept created one).
- **Tests:** +12 backend (auth gating, empty-when-everything-ruleled, failsafe-without-LLM, validated proposals, invented-pattern drop, wrong-sign drop, accept seeds + engine re-run, accept idempotent, multi-pattern accept, unknown-category 400, deliberate-choice guard, ruled-row skip) → **471 backend green** (454 + 12 + 5 gate); +10 frontend (panel: card visibility, suggest render, fail-safe error inline, Accept callback, reject alert, busy disable; item: the suggest POST with csv_text, the accept POST + category reload + re-preview, inline fail-safe) → **544 frontend green** (534 + 10); tsc clean; build clean.
- **Scope (user question):** CSV pipeline ONLY in this slice — the suggest request is CSV-shaped (`csv_text`) and `CategoryMappingPanel` is only mounted in `CsvImportItem`; the statements (document pipeline) keep their own per-row override surface (§12.7v). The accept endpoint is pipeline-agnostic, so extending the suggest half to statement rows is a follow-up slice.
- **Prod smoke fix (same push):** the omlx structured-output mode answered the category gate with the **bare items array** (`[{...}]`, the schema's `items` shape) instead of the wrapped `{"suggestions": [...]}` object — the wrapped-object-only validation fail-safed on a perfectly valid answer. `ask_category_gate` now accepts both shapes (`_wrapped`); +5 gate tests (unconfigured host, wrapped object, bare array, malformed JSON, connection error) → **471 backend green** (466 + 5). Prod re-smoke after the redeploy returned a real proposal (pattern → category + reason) through the live gate.
- **Smoke script (follow-up push):** `scripts/prod_smoke.py` replaces the three ad-hoc heredoc smoke scripts — login → openapi check → live-gate suggest → commit catchall row → accept (engine re-categorizes) → idempotent re-accept → cleanup to 0 batches. Run via `cat scripts/prod_smoke.py | ssh meeks@100.70.66.15 'wsl … python3 /tmp/prod_smoke.py'` (stdin is the only reliable ssh→WSL transfer; the nested-quote heredoc died twice). Its CSV deliberately carries NO Category column: a labelled row is claimed at the chain's "bank" step, so the unruled-family pre-filter only sees label-less exports — the first run's 0-suggestion answer was the script's fault, not the gate's. AGENTS.md gains the reading-discipline + control-byte gotchas (a stray `\x00` made `read` refuse the panel file as binary).
- **Gotchas:** `AiCategorySuggestionRequest` needs a `mapping` field (extra="forbid" — the service re-derives the mapping from the CSV); the accept body is `patterns[]` (plural) because one family may yield several description variants — the service skips taken patterns; the hub's `previewCsv` is the natural place to capture `csvText` (it already reads the file); **the omlx `format` schema's `items`-only mode can emit a bare array** — always accept both shapes when the schema is a wrapper object.
- **Follow-ups:** extend the suggest half to the statements pipeline (rows-based variant); the category-policy rule engine (`specs/category_policy_spec.md` — the match DSL + the pgvector embedding tier as the "unfamiliar merchant" fallback).

### 12.7ze–zf + zc + zd The BOA eStmt import support slice (2026-12-23, pushed `278d7e5`)

- **Motivation (user):** import `eStmt_2026-01-06.pdf` (BOA Adv Plus Banking) end-to-end through the API: fresh clean slate, alert acknowledge, ending-balance capture, account-kind suggestion, Zelle-as-income, Withdrawals category — then walk the import and report the values entered, whether a type was suggested, and whether the section reports make sense.
- **Backend (§12.7ze ending balance):** `BankStatementFields` gains `ending_balance`/`ending_balance_date`/`account_type`; `bank_prompt()` asks for them and keeps the summary rows OUT of `rows` (they feed the fields instead). `_commit_bank` prefers the extracted ending balance over the rows' running balances (BOA's rows carry none; the field's own date is the as-of, else the last row's date); single-account statements only — a combined multi-account statement keeps the per-row path (its summary has no per-account balance). `_parse_ending_balance`/`_ending_as_of_date` are fail-safe per the AI contract.
- **Backend (§12.7zf kind suggestion):** `DocumentPreview.suggested_kinds` — `_suggest_account_kinds` derives a kind per label from the statement's OWN `account_type` words first (`_ACCOUNT_PRODUCT_KINDS`: "Adv Plus Banking" → checking, the BOA product-name table), else a generic keyword scan (`_classify_account_type` over the accounts service's D11 keyword list), else the label's own keyword parse; null = no false guess. `parsedSeedFor` pre-fills the create form's Type select from the suggestion (client mirror in `lib/accounts.ts` defaults to "other" — the form shows it, the user confirms).
- **Backend (§12.7zc alert ack):** `ACKS_KEY = "alerts_acknowledged"` in kv_state (key → due-date ISO, "" for the no-due-date alerts); `_collect_alert_items` (the unfiltered feed) is shared by `alerts` (suppresses acknowledged alerts whose due-date still matches) and `acknowledge_alerts` (idempotent; the horizon mirrors the feed's so the stored due-date matches); `POST /api/alerts/acknowledge?horizon_days=` returns `{acknowledged}`. An acknowledged bill alert re-fires when its next occurrence changes the due-date.
- **Backend (§12.7zd Withdrawals):** the `Withdrawals` category seeds (payment-side); `("withdrwl"/"atm") → Withdrawals` rules + `_LEGACY_RULE_REPOINT` re-points prod rows still on Transfers; `WITHDRAWAL_PATTERNS` built-in fallback in `_suggest_category` (checked BEFORE the transfer patterns) so a rule-less import still files ATM rows under Withdrawals, never Transfers. Zelle deposits: `"zelle payment from"` → Other Income (the rule engine's longest-pattern sort wins over bare "zelle" → Transfers).
- **Frontend:** `AlertsFeedCard` gains per-alert **Acknowledge** buttons + an **Acknowledge all** header button (busy state, toast "re-fires when it happens again", reload); `lib/alerts.ts` helpers (`acknowledgeAllKeys`, `acknowledgeToast`) + tests; `types.ts` `AlertAckResponse` + `DocumentPreview.suggested_kinds`; `DocumentImportItem.parsedSeedFor(label, index)` uses the suggestion.
- **Prod walkthrough (`scripts/prod_walkthrough.py`, the verification):** clean slate (mortgage statements 4–9, recurring 3–9, document 31, account 16, batch 30 + 8 txns — categories/rules/aliases kept; the deploy's `seed_defaults` re-pointed the atm/withdrwl rules) → live-omlx preview (8 rows, account label "3340 2895 5110", account_type "Adv Plus Banking", ending_balance 2532.23 as of 2026-01-06, **suggested_kinds = ["checking"]** ← the product-name suggestion) → create the account (institution "Bank of America", kind checking, number "3340 2895 5110", label as the statement prints it) → commit (8 imported, batch bound, **balance stored 2532.23 as of 2026-01-06**, cash view total 2532.23) → per-row Zelle split (rent → Rental Income, family → Gifts & Inheritance; the sign check passes — income categories need positive amounts) → categories: Zelle deposits Other Income, both ATM rows Withdrawals, all four utility rows Utilities (dekalb/georgia natural/gpc rules) → alerts: one `cash:starting` info alert, acknowledged, cleared, then re-fired semantics verified by adopting the suggested starting cash (alert gone; a new `drift:overall` alert surfaced) → reports: monthly 2026-01 income 2000.00 / expenses 293.10 / net 1706.90 / savings rate 85.35 / health 85; incomes report (Dec 6–Jan 6) 2500.00 split Gifts & Inheritance 500.00 + Rental Income 2000.00; payments report 1648.67 split Utilities 348.67 + Withdrawals 1300.00; overall report net cash flow 851.33 / savings rate 34.05 / health 34 (paper mode).
- **Tests:** +6 ack endpoint tests (auth, empty keys 422, clear-until-re-fire, acknowledge-all, unknown key), +3 ending-balance commit tests (field wins without running balances, falls back to row dates, running-balance regression guard), +4 prompt/preview tests (bank_prompt pins ending_balance/ending_balance_date/account_type; suggested_kinds from account_type / from label keyword / null when no signal), +1 rule-less Withdrawals fallback test. Fixtures updated for the Withdrawals seed shift (tracker delete-category test: Transfers 6 → 4 + Withdrawals 2). **488 backend green** (471 + 17); **549 frontend green** (544 + 5); tsc clean; build clean.
- **Gotchas:** the ack endpoint must resolve due-dates from the UNFILTERED feed (`_collect_alert_items`) — a re-acknowledge of an already-suppressed alert otherwise records "" and loses idempotency; `TransactionUpdate` is `extra="forbid"` (the walkthrough's PUT body carried `id`/`transfer_pair_id` → 422; rebuild the body from the response's allowed fields); the Radix Select in the create form fires `onChange` on mount, so a test asserting the form's pre-fill must render in isolation (cleanup between renders); the client's `parseAccountLabel` defaults to "other" (the backend's `spec_from_label` matches — the form pre-fill shows "other" for a keyword-less digits-only label and the suggested_kinds suggestion is what makes it "checking").
- **Follow-ups:** the statements-pipeline AI suggestions (the §12.7yb follow-up); S6 (investments/401k) still awaits the user's W-2 template + investment statements (D7/D12).

### 12.7zg Mortgage statement delete + the prod_reset clean-app script (2026-12-23, pushed `bb3236e`)

- **Motivation (user):** "i still see a mortgage statement that i am not able to delete" + "create a script that does that so you can execute when asked." Root cause: the `mortgage_statements` table was **insert-only** — `DELETE /api/documents/{id}` drops only the *audit row* (its docstring said so), and `MortgageSummaryCard.deleteStatement` hunted a matching audit row that the history purge had already removed ("The audit row for this statement was already deleted") — so the statement itself had NO delete path anywhere. The walkthrough script had the same bug (it deleted mortgage ids through the documents endpoint → 404s).
- **Backend:** `delete_mortgage_statement` + `DELETE /api/documents/mortgage-statements/{id}` (404 when missing). The schedule seeded from a statement survives the delete (it lives on its own in `recurring_entries`). +4 tests.
- **Frontend:** `MortgageSummaryCard.deleteStatement` calls the real endpoint; new `MortgageSummaryCard.test.tsx` (+5: empty state, split render, the delete endpoint call, busy copy, the seed path).
- **`scripts/prod_reset.py`:** the standing "clean the app" script — one idempotent run clears mortgage statements / recurring entries / import batches (revert each + purge ghosts) / document audit rows / accounts (`--keep-cash` keeps accounts + balances), prints what it removed + the final state. **The user's rule: when asked for a clean app, run THIS script instead of re-deriving the cleanup.**
- **Prod:** deployed; the script ran and removed all 6 mortgage statements (4–9) + the remaining ghosts → **0 accounts / 0 transactions / 0 batches / 0 statements / 0 recurring / 0 documents; 95 rules + 43 categories kept** (the user's next imports start from a truly clean DB).
- **Verification:** **492 backend green** (488 + 4); **554 frontend green** (549 + 5); tsc clean; build clean; CI green on `bb3236e`.
- **Gotchas:** the user's "clean app" ask is now a standing instruction — `prod_reset.py` is the single source of truth for the reset (CODEBASE §6 documents the pipe command); mortgage statements and recurring entries are the two insert-only tables that outlived every "clear the imports" pass — both now have delete paths.

### 12.7zh Dashboard optimization + the consolidated Imports history (2026-12-23, pending push)

- **Motivation (user):** de-duplicate repeated numbers, make every section judgment-ready, give the rules ONE home, and surface missing data — plus "consolidate the Imports history tab's two stacked cards into one table."
- **Backend — overall report:** `overall_report` gains `cash_balance` + `net_worth_incl_cash` (`_recorded_cash` sums the recorded account balances); `net_worth` stays (investment-only view).
- **Backend — incomes report:** gains `unassigned_income`/`unassigned_count` (the unbound sweep rows — e.g. the 1,444.49 "PAYMENT FROM CHK 5110" one-sided outflow) + `bound_source_count`.
- **Backend — payments report:** gains `uncategorized_count`/`uncategorized_amount` (`_CATCHALL_NAMES` = Uncategorized / Other Expenses) so the catchall rows are a judgment signal, not a filler card.
- **Backend — history link (§12.7zh):** `ImportBatch.document_import_id` column + migration `0016_batch_document_link` (head assertion updated); `commit_document` stamps every batch it creates with the audit row's id and returns it (`DocumentCommitResult.audit_id`); CSV commits keep `null`. +2 tests (doc link stamped / CSV null).
- **Frontend — OverallReportTab:** rebuilt as a headline row (Net worth incl. cash / Cash on hand / FCF / Savings rate) + an `ActionList` "Needs your attention"; the investment-only cards dropped (linked to Investments). **IncomesReportTab:** de-duped + `UnassignedIncomeCallout`. **PaymentsReportTab:** de-duped + the catchall callout (the "Payment transactions" count card replaced by the catchall card — the grid card keeps the title, so the test asserts exactly one occurrence).
- **Frontend — rules home (§12.7zh):** Imports → Rules is the single home (`ImportsRulesTab`); `MerchantRulesSettingsCard` → `MerchantRulesSummaryCard` (rule count + "Manage rules" link) in Banking settings. Both test files rewritten with `MemoryRouter` wrappers.
- **Frontend — consolidated history:** `ImportsHistoryCard.tsx` — ONE table joining batches to their document audit rows (newest-first; pure `joinHistoryRows` export: doc-linked batches first, then orphan audit rows, then CSV-only batches). Per-row **Revert** (batch) + **Delete** (audit) actions, per-row warning lists, "Clear history" purge for the reverted ghosts. `ImportsHistoryTab` renders it alone; `ImportHistoryCard` retitled **"Import batches"** (kept for batch-only views); `DocumentImportsHistoryCard` (+test) deleted — fully superseded.
- **Tests:** +4 backend report tests + 2 doc-link tests → **502 backend green** (496 + 6); +Overall/Incomes/Payments report-tab tests + the 12-test `ImportsHistoryCard.test.tsx` (joined render, CSV-only, orphan audit, empty/error, revert + failed revert, purge, delete + failed delete, newest-first sort) − 5 deleted doc-card tests → **577 frontend green** (554 − 5 + 12 + 3 + 3 + 10); tsc clean; build clean.
- **Prod shapes (paper):** Jan income 3,444.49 (1,444.49 unassigned sweep); cash 2,597.22 (savings 2,532.23 + checking 64.99); payments 979.44; 95 rules / 43 categories.
- **Gotchas:** the Confirm-revert button's accessible name is its `aria-label` (`revertConfirmMessage` copy), NOT its "Confirm revert" text — test matchers must match the aria-label; a joined row's filename/source come from the BATCH (`rowFilename` prefers `batchDisplayName`), so joined-batch test stubs must carry the document's own filename; `TransactionUpdate` is `extra="forbid"`; `ActionList` returns the settled banner INSTEAD of the "Needs your attention" card when empty.
- **Open data question:** the 1,444.49 "PAYMENT FROM CHK 5110" row is a one-sided sweep (outflow leg never imported) — shows Unassigned; the user hasn't said how to bind/pair it.
- **Follow-ups:** S6 (investments/401k) still awaits the user's W-2 template + investment statements (D7/D12).

### 12.7zh-next: statements-pipeline AI category suggestions (2026-12-23, pending push)

- **Motivation (user):** extend the §12.7y-next AI-proposes-a-category-and-rule approval flow to the statements (PDF) pipeline — the CSV path already had it; the statements review grid had no suggestions card.
- **Backend — the rows variant:** `AiCategorySuggestionRequest` gains `rows: List[StatementSuggestionRow]` (date/description/amount/category, null→"" coerced) and a `model_validator` enforcing exactly one of `csv_text`/`rows` (422 otherwise). `_unruled_families` refactored onto a shared `_unruled_families_for_rows` core — the SAME unruled test (rule / transfer pattern / bank label / alias) for both pipelines; the CSV path re-parses `csv_text` and feeds it, the statements path (`_statement_suggestion_rows`) feeds `BankStatementFields.rows`-shaped rows directly — so the per-row category override rides as a bank-provided category and a chosen row is never re-proposed. `propose_category_suggestion` dispatches on which source is present; the gate + `_validate_ai_suggestions` path is shared unchanged. +5 tests (auth, exactly-one-source 422s, validated proposals, override-skipped, everything-ruleed empty).
- **Frontend — the reusable card:** `AiCategorySuggestionsCard.tsx` extracted from `CategoryMappingPanel` (owns its ask/accept state; fail-safe error string inline; rejection → destructive alert); the panel now mounts it when `onSuggest` exists — behavior unchanged (31 panel tests green). `DocumentImportItem` mounts it under the bank rows grid when `onSuggest` is provided. `ImportsInbox` wires `suggestStatementRules` (posts the preview's statement rows + `item.rowCategoryOverrides` as the row's category, `"—"` placeholder cells → "") and `acceptStatementSuggestion` (the pipeline-agnostic accept endpoint + toast + `categories.reload()` when a category was created). +4 card tests.
- **Tests:** **507 backend green** (502 + 5); **581 frontend green** (577 + 4); tsc clean; build clean.
- **Gotchas:** the test's fake-gate pattern must substring-match a family description exactly ("unruled" vs "unrulled" typo cost a debug cycle); `BankRow.amount` is a display string that can be `"—"` for an unparsable cell — the suggest relay maps placeholders back to `""` so the server skips the row; `CategorySuggestion` (ai/gate.py) is the LLM's raw proposal — `CategorySuggestion.pattern` lives on `AiCategorySuggestion` (schemas.py) for the wire.
- **Open:** the 1,444.49 "PAYMENT FROM CHK 5110" one-sided sweep binding question (user hasn't answered); S6 still awaits the W-2 template + investment statements (D7/D12).

### 12.7zi Sign-aware rule chain + the folder-import acceptance test (2026-12-23, pending push)

- **Motivation (user):** end-to-end acceptance of the "Select Folder" batch import for `/Users/meeks/Downloads/Financial Statements` driven purely via HTTP (no frontend server), fixing every bug until a fresh, fully clean import succeeds with zero manual DB edits — subfolder by subfolder (BOA → Navy → New Rez → Capital One), ledger cumulative.
- **The failure (10 of 23 BOA eStmt commits 400'd):** `commit_import` validates the row's sign against the category, but `_suggest_category`'s rule chain was sign-blind — a positive refund/credit row (`HOMEGOODS 64.79`, `ONLINE/MOBILE RECURRING FROM CHK 127.00`) matched a payment-side rule target (Shopping/Transportation/Groceries) and the preview showed it "ready" while the commit rejected it. The bank-category path already had the §12.7c Refund sink; the rule path did not.
- **Backend — sign-aware rule chain:** the rule loop in `_suggest_category` now checks each match's sign compatibility (transfer target OR sign-agnostic target OR category sign == row sign) and returns the first compatible match in specificity order; when EVERY match is incompatible the row remembers the mismatch and falls through the built-in transfer detection (sign-safe) to the §12.7c Refund sink — never to the opposite-signed category (which would 400 at commit). A `sign_agnostic_names` preloaded-set parameter follows the existing per-row preload pattern; all three hot callers (`preview_import`, `rerun_rule_engine`, `_unruled_families_for_rows`) pass it.
- **Backend — the built-in-pattern sign guard (second run):** the first acceptance run still 400'd two BOA commits on `BKOFAMERICA ATM … DEPOSIT` rows — the built-in Withdrawals fallback (§12.7zd) matched "atm" and returned the payment-side Withdrawals category regardless of sign. It now sinks a positive ATM row to the Refund sign (the negative WITHDRWL shape keeps Withdrawals); the transfer-pattern branch is sign-safe by construction (transfers accept either sign).
- **Backend — seed:** the BOA card-payment family (`payment from chk` / `recurring from chk` → Transfers) is seeded, so a fresh DB files the card's own payment rows as money movement instead of income; the stale legacy `mobil` rule (retired from the seed but surviving in old DBs, hijacking "MOBILE RECURRING FROM CHK" rows) re-points Transportation → Shopping via `_LEGACY_RULE_REPOINT`.
- **Tests:** golden-row contract fixed — income families' rows carry their real POSITIVE shape (the old blanket `-12.34` let income rows pin a sign the sign-aware chain correctly demotes); +4 tests (`test_sign_aware_rule_chain_prevents_commit_400`, `test_boa_card_payment_family_is_seed_transfers`, `test_atm_deposit_row_sinks_to_refund`, the parametrized `test_sign_mismatch_rows_resolve_commit_safe`) + the seeded-rules assertion → **515 backend green** (507 + 8); **581 frontend green**; tsc clean.
- **Acceptance driver:** `scripts/folder_import_sim.py` — pure-stdlib replay of the exact UI queue flow (planScan walk → documents preview/commit with `commitFieldsFor`-equivalent field rebuild → CSV preview/commit with `buildCommitRows`, shared Capital One label, bind-select defaults from `account_match`, accept-all AI suggestions, mortgage schedule seed). Run inside WSL against `localhost:8000`. One whole-file retry per entry (the omlx gate can time out a single call — a retry mirrors the user clicking the card's button again).
- **Prod shapes:** fresh ledger via `prod_reset.py` (0 accounts/txns/batches/docs; rules + categories kept); the fix deployed by applying the patch to the prod checkout and rebuilding the web image (the container bakes code in — no volume mount for `api/`).
- **Gotchas:** the shell commands in this session `cd`'d into the MAIN repo, so the edits landed there and had to be patch-moved into the `sign-fix` worktree; the prod container has no `api/` volume — a file patch alone doesn't take effect without `docker compose build web && up -d web`; the driver must be piped via stdin (`cat x | ssh … 'cat > /tmp/x'`) because scp lands on the host, not inside WSL.
- **Open:** the fourth run (the label-fix re-run) is the final acceptance gate; S6 still awaits the W-2 template + investment statements (D7/D12).

- **Second-run result (2026-12-23):** the first post-fix run still failed 2 BOA commits (`BKOFAMERICA ATM … DEPOSIT` positive rows — the built-in Withdrawals fallback is sign-blind) + 1 Navy driver timeout (transient omlx gate). Fixed by the built-in-pattern sign guard + the driver's whole-file retry; the re-run against the reset ledger is the acceptance gate.
- **Third-run result (2026-12-23):** 39 of 40 files clean; the ONE failure was `Navy Statement/2026-08-11_STMSSCM.pdf` timing out on BOTH attempts — not transient: its document preview (the omlx extraction gate) takes ~196s on the 442 KB PDF, over the driver's 180s per-call timeout. Fix: the driver's default call timeout 180s → 420s (covers the slowest real stage with margin). The re-run is the acceptance gate.
- **Fourth-run result (2026-12-23):** ZERO errors — the full folder (40 files: 23 BOA + 14 Navy + 1 New Rez + 2 Capital One CSVs) imports clean on a fresh ledger via the UI-equivalent API flow. Ledger shape: 6 accounts (BOA checking/savings/2 cards, NFCU checking/savings, Capital One card), 1,676 transactions, 48 import batches, 38 document audit rows, 4 mortgage statements, 3 recurring entries, 31 categories in use (46 catchall rows — the AI-suggest gate's job, not import failures). One driver fix rode along: the Capital One label choice was inverted vs. the UI hint (the BARE export got the stem, the `(1)` duplicate got the shared label) — the hint says "use the same label for every export of the same account", so BOTH downloads now carry `Capital One Credit Card 1234` and the cross-file dedupe claims the overlap.

### 12.7zj The seed becomes the vocabulary's single source of truth (2026-12-23, pending push)

- **Motivation (user):** "either add them as seeded defaults or remove them" — prod carried 93 manual rules + 10 orphan categories the seed didn't know, so a keep-vs-rebuild of the vocabulary disagreed. Decision (confirmed): promote everything into the seed so the seed is the single source of truth, EXCEPT the four families with no data behind them (Airfare/Lodging/Other Travel → the seeded Travel already covers the trip families; Professional Services had zero rows).
- **Backend — seed categories (+6):** `Merchandise`, `Gas/Automotive`, `Fee/Interest Charge`, `Other Services`, `Phone/Cable`, `Internet` join `DEFAULT_CATEGORIES` (all payment-side, all real statement families — Capital One's own Merchandise label, the gas rows, the card's interest-charge family, the service/shipping rows, the phone and internet bills).
- **Backend — seed rules (+92):** the prod vocabulary's manual rules are promoted into `DEFAULT_MERCHANT_RULES` — 48 Food & Dining rows, the `chestnut place`/`manor at thorn` Housing rows, the interest-charge family, `cash app`/`ach` → Transfers, the `sunoco`/`racetrac`/`raceway`/`bmw`/`car wash`/`take 5` Gas family, `globalblue` → Refund, etc. Deliberately excluded: the retired `mobil` pattern (§12.7zi — it hijacks "MOBILE RECURRING FROM CHK" rows) and the four folded families above. `american airlines` re-points at Travel (prod had it on the manual Airfare category).
- **Backend — the spaced-kindercare gap:** `KINDER CARE ATLANTA GA` (spaced) matched nothing — `kindercare` doesn't substring-match it. `("kinder care", "Kids")` ships alongside `kindercare`/`childcare`; both spellings now file under Kids.
- **Backend — the trailing-window anchor fix (pre-existing failure):** `incomes._period` built its trailing window with `datetime.now(timezone.utc)` (AWARE), while every transaction date is stored NAIVE local wall-clock (manual rows via `tracker._normalize_dt`'s offset-strip; imports via `datetime.combine(row.date, time.min)`). The aware bound silently dropped same-day rows from the trailing window — the `days=1` waterfall fallback missed a deposit dated `date.today()` whenever the UTC-anchored window start passed midnight. Sections' `_period` already used naive-local; incomes is now aligned with it (the docstring documents the storage contract). This failure existed at HEAD (`526 passed` was the post-fix baseline; the pre-fix suite was 525 + this 1).
- **Tests:** the six "new proposal" tests pinned `Merchandise` as an unseeded label — now seeded, they use `Hobby Supplies` (label-less, no token-subset match among the seeded categories); the seven tracker category-count tests recount against the fresh seed (Food & Dining 61 rules, Housing 3, Transfers 8, total 188 rules / 39 categories); golden rows + one per promoted family (`CHESTNUT PLACE`/`7-ELEVEN`/`CASH APP`/`HOMEGOODS`/`KINDER CARE`/`AMERICAN AIRLINES`/`LATE FEE`/`GLOBALBLUE`/`SUNOCO`/`CNFC`); the Refund golden row keeps the sign its family actually carries (sign-agnostic). → **526 backend green** (515 + 11); **581 frontend green**; tsc clean.
- **Prod parity check:** fresh-DB rule/category counts verified against prod inside the web container — after deploy, prod's 189 rules drop the 4 folded patterns + the retired `mobil` and the seed supplies everything else; the 10 orphan categories reduce to the 6 promoted ones.
- **Open:** the user is importing manually via the UI on the clean ledger — watch for misroutes and fix as they surface; S6 still awaits the W-2 template + investment statements (D7/D12).

---

### 12.7zk The ghost-transfer sweep + the unassigned-income source proposals (2026-12-24, pending push)

- **Motivation (user, after the NFCU import):** the banking section showed **230 transfers** and a **$386,765.75** total with multiple same-date/same-amount rows; reconciliation sat on `review`; and the 49 unassigned income rows ($119,809.75 — Assurecare/Infosys payroll + dividends) had no source-detection surface at all ("it was not able to detect the income source").
- **Root cause — the ghost Transfers:** the 58 real paired rows (created today, both legs bound) were correct; **172 were ghosts** from the four-run folder-import acceptance session (created yesterday, no legs, no account sides, `from`/`to` empty). Two compounding bugs: (1) `revert_import_batch` deleted a Transfer only when **both** legs belonged to the reverted batch — but `pair_legs` puts a combined statement's legs into separate per-account batches, so the first revert clears one leg's pair id and the second finds only 1 leg and keeps the row; (2) `prod_reset.py` kept transfers by design, so the ghosts sailed through the reset.
- **Backend — revert kills legless Transfers:** `revert_import_batch` now sweeps every Transfer whose legs are all gone (this batch's own pairs + any cross-batch pair this batch just orphaned + any pre-existing ghost). `_legless_transfer_ids` counts legs with the batch's own rows treated as gone (`exclude_batch_id`); a pair whose legs still live in another batch survives. The same-batch contract is preserved (`test_transfer_legs_survive_batch_revert` still green).
- **Backend — the ghost-sweep endpoint + the reset step:** `purge_orphan_transfers` (imports service) + `DELETE /api/accounts/transfers/orphans` (accounts router, delegates) + a new `prod_reset.py` section that sweeps the ghosts after the batch reverts — the reset script is the "clean the app" tool, and the ghosts are regenerable import residue, not reference data.
- **Backend — income-source proposals (§12.7zk, deterministic, no LLM):** `GET /api/incomes/sources/suggestions` groups the UNBOUND positive non-transfer income rows into normalized families — the NFCU boilerplate ("Deposit - ACH Paid From"), digit tokens (the `01Afd1` suffix, check refs, merchant codes), trailing role tokens ("Payroll"/"Salary") and vowel-less merchant-code tails all strip, so `81581 Assurecare Payroll 01Afd1` and `Infosys Limited 0001301315 01Afd6` collapse to their employers. Each proposal carries a name (title-case of the label), a kind (payroll → w2_employer, dividend/interest → investments, else other_income), row_count, amount, examples, and the bind needle (the label — the same substring `PUT /sources/{id}/bind` matches). A family whose label matches an existing source carries its `existing_source_id` (the UI can offer a plain bind). The accept path is the existing create + bind endpoints; largest 12 families max.
- **Frontend — the proposals panel (wired same slice):** `IncomeSourcesCard` fetches `/api/incomes/sources/suggestions` and renders "Suggested sources for unassigned income" — one "Accept & bind" per proposal: create the source (with a 409-recovery re-fetch of the existing id when the name collides) then `PUT /sources/{id}/bind` with the family's needle; both lists reload after so the accepted family disappears. Add/delete/bind also reload the suggestions so the surface stays honest. `types.ts` gains `IncomeSourceSuggestion`/`IncomeSourceSuggestionsResponse`.
- **Reconciliation:** the ghosts were the `review` symptom — once they die, `status` returns to `ok` (the deposits grid is still empty: its expected side comes only from account-bound recurring INCOME schedules, and the only schedule in the ledger is the unbound NFCU mortgage payment — an input gap, not a bug).
- **Tests:** the cross-batch revert (combined-statement shape), the ghost sweep on revert, the endpoint's only-ghosts-delete contract, the reconciliation-returns-to-ok contract, and 5 proposal tests (families/kinds/amounts, bound+transfer+payment exclusion, existing-source flagging, the 12-family cap); frontend: 4 more (render the panel, create+bind accept, existing-source accept, 409-recovery accept). → **536 backend green** (526 + 10); **585 frontend green** (581 + 4); tsc clean.
- **Open:** the user re-imports on the clean ledger — watch the transfer counts, the reconciliation status and the proposals as they surface; S6 still awaits the W-2 template + investment statements (D7/D12).

---

## 12.x — where the rest lives

- **Rehaul records (S1–S5 + the pair_legs/mortgage-sniff/CI fixes + the auto-create slice + the password/runner/bind-batch/PeriodPicker slices):** `architecturalnotes.md` §12 (the single source of truth for the rehaul narrative).
- **Rules, verification commands, code map, deploy, gotchas:** `CODEBASE.md` (§1–§9) + `AGENTS.md` + `.opencode/rules/*.md`.
- **Product docs (IA, formulas, routes, config):** `README.md`.
- **Per-feature design docs:** `specs/category_policy_spec.md` (the QUEUED rule-engine spec). The other 21 shipped specs were deleted 2026-12-23 — their contracts live in the slice-index tables above, `architecturalnotes.md` §12 and git history.