# §11.8 — Per-category budget targets (spec)

Design-first draft for lead approval. A monthly target per payment category,
stored in the Payments settings JSON (**no migration** — same pattern as
`starting_cash` / `sweep_surplus`), compared against actual trailing-month
spend in the Payments report.

## Contract decisions

1. **Storage:** `PaymentsSettings.budget_targets: Dict[str, Decimal]`
   (category → monthly target, decimal strings). Stored via the existing
   `save_section_settings` JSON path — **no Alembic revision**. Defaults to
   `{}` (no targets → the report shows no budget rows, fully backward
   compatible).
2. **Validation:** keys are trimmed, non-empty, unique; values are
   non-negative decimals (`_coerce_decimal` + `ge=0`); an empty dict is
   valid. Unknown/oversized payloads degrade through the existing
   `model_validate` failure path (`get_section_settings` returns defaults
   on a bad stored JSON — same as today).
3. **Comparison basis:** the trailing **3 calendar months** (this month
   included) — the same window as `_category_baselines` — so budget vs.
   actual uses one consistent history basis. Actual = the category's mean
   monthly spend over the window (window total ÷ months, inactive months
   count as zero — the `mean` baseline convention).
4. **Report-only:** targets never feed the forecast (the forecast levers
   already let the user override monthly amounts). The budget comparison is
   a read-only summary in the Payments report + an editor in Payments
   Settings.

## Backend

### `api/schemas.py`

- `PaymentsSettings` gains `budget_targets: Dict[str, Decimal] = Field(default_factory=dict)`
  with a `field_validator` that trims keys, rejects empty keys and negative
  values (422 on a bad PUT payload).
- `BudgetStatusRow` (`category`, `target`, `actual`, `delta`, `over: bool`)
  and `BudgetStatusResponse` (`months: int`, `rows: List[BudgetStatusRow]`,
  `total_target`, `total_actual`).

### `api/services/sections.py`

- `budget_status(db, months: int = 3) -> Dict[str, Any]`:
  - load `PaymentsSettings.budget_targets`; empty → `{}` rows.
  - per target category: sum the category's negative-amount transactions
    over the trailing `months` calendar months (reuse `_transactions` +
    `_month_key` + `_split` conventions; amounts negated to positive spend),
    mean = total ÷ months (Decimal, ROUND_HALF_UP cents).
  - `delta = actual − target`; `over = delta > 0`.
  - rows sorted by `delta` desc (worst overruns first); totals quantized.

### `api/routers/sections.py`

- `GET /api/payments/budget-status?months=3` → `BudgetStatusResponse`
  (`require_user`; months 1..12, default 3).

## Frontend

- `types.ts`: `PaymentsSettings.budget_targets: Record<string, string>` +
  the two new response shapes.
- `PaymentsSettingsTab.tsx`: a **Budget targets** section — one row per
  category with an existing category name (from the category list the tab
  already fetches) + a monthly-target input (decimal string, validated
  client-side like the other money fields); add/remove rows; saves through
  the existing settings PUT. Empty state: "No budget targets yet."
- `PaymentsReportTab.tsx`: a **Budget vs actual** card — grid
  (Category, Target, Actual, Delta, Over badge) fed by
  `/api/payments/budget-status`; loading/empty ("No budget targets set.")
  /error states; the Over badge uses the existing warning-variant pattern.
- `lib/budget.ts` (pure): `budgetRowCopy(row)` (delta formatting with sign),
  `budgetOverBadge(over)`; vitest.

## Tests

- Backend: settings round-trip (targets persist, default `{}`); bad payload
  (negative value, empty key) → 422; budget-status rows (over/under/empty
  categories, mean math with inactive months, ordering, totals); months
  param bounds; auth.
- Frontend: `lib/budget.test.ts` (copy + badge); settings-form and report
  rendering covered by the existing tab tests' patterns (helper-level is
  enough — no new component-test requirement).

## Open questions (lead decides)

1. **Category source:** free-text targets vs. picking from the existing
   tracker categories. Default: pick-from-categories (the tab already lists
   them) with free text as a fallback for a category with no history.
2. **Window:** trailing 3 months (baseline convention) vs. trailing 1 month
   vs. calendar month-to-date. Default: 3 months.
3. Should targets also appear in the **Overall** report? Default: no —
   Payments-only for v1.
**STATUS: shipped (2026-12-20) — see note.md §11.8a. Open questions resolved
with the defaults:** targets pick from the seeded tracker categories (the
Settings editor's Select), the comparison window is the trailing 3 months
(the `_category_baselines` convention), and targets stay Payments-only for
v1 (no Overall inclusion).
