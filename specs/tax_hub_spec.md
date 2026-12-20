# §11.6 — Tax hub upgrades (spec)

Design-first draft for lead approval. Four additions to the Tax section's
read-only center, all deterministic Decimal math over existing data
(`tax_documents`, `ledger`, `WashLock`). **No migration** — everything reads
from tables that already exist. Money as decimal strings end to end.

## Contract decisions

1. **Safe-harbor / estimated-tax tracker (11.6a).** Compare the year's
   *withheld* money (W-2 Box 2 + 1099 box 4/7 federal withheld, summed per
   tax year from `tax_documents`) and *estimated* tax (the existing
   `investments_tax` quarterly estimates) against the standard safe-harbor
   rules. **Rule (product decision needed — default chosen):** the IRS
   general safe harbor is 90% of the current year's tax, but we only have
   investment income; the practical proxy used here:
   - `paid_to_date` = sum of quarterly `estimated_tax` for quarters whose
     due date has passed **or** withholding already collected (W-2/1099
     withheld counted once, in Q4 by default — see open questions).
   - `safe_harbor_target` = `0.90 × estimated_tax_total` for the year
     (the 90%-of-current-year rule; the 100/110%-of-prior-year variant is
     skipped because prior-year totals are not stored anywhere).
   - Status: `on_track` when `paid_to_date ≥ safe_harbor_target`;
     `short` otherwise, with the shortfall = `target − paid_to_date`
     (floored at 0).
   This is deliberately simple and warning-only; the exact rule is the
   lead's call (open question #1).
2. **Lot-level cost basis + wash-sale calendar (11.6b).** The ledger has no
   per-lot granularity today (SELL rows carry aggregate `pnl`). v1 scope:
   a **wash-sale calendar** view — group `WashLock` rows by unlock week
   (ISO week of `unlock_date`), showing each lock's ticker, unlock date and
   remaining days, plus a per-week summary ("N locks unlock the week of
   …"). Lot-level basis is deferred (needs a ledger schema change — open
   question #2).
3. **Tax-time package export (11.6c).** `GET /api/tax/package.csv` — one
   CSV reconciling `tax_documents` (W-2/1099 rows: year, issuer, form,
   boxes) against the ledger's per-year totals (realized P&L, dividends,
   estimated tax), so filing season has a single downloadable file.
   Deterministic; no LLM.
4. **TIN masking** already shipped in §11.5b — nothing to do.

## Backend

### `api/services/tax.py`

- `safe_harbor(db, tax_rate, today) -> Dict[str, Any]`:
  - withheld per year: `SELECT tax_year, SUM(box2_federal_withheld) FROM
    tax_documents WHERE form_type IN ('W-2','1099-INT','1099-DIV') GROUP BY
    tax_year` (None when no rows).
  - reuse `investments_tax(db, …)` for `estimated_tax_total` and the
    quarterly list (same `tax_rate` the Tax tab uses).
  - output: `{year, estimated_tax_total, withheld_total, paid_to_date,
    safe_harbor_target, status: "on_track"|"short", shortfall}`.
- `wash_sale_calendar(db, today) -> Dict[str, Any]`:
  - `{weeks: [{week_start: iso, locks: [{ticker, unlock_date,
    days_remaining}]}], total_locks, next_unlock: {ticker, unlock_date} |
    null}`; weeks sorted ascending; a lock with `days_remaining < 0` is
    included with `days_remaining: 0` (already expired — same convention
    as `wash_locks` in `investments_tax`).

### `api/schemas.py`

- `TaxSafeHarborResponse`, `TaxWashCalendarWeek`, `TaxWashCalendarResponse`
  (decimal strings; `status` Literal).

### `api/routers/sections.py` (or a small `tax` router addition)

- `GET /api/tax/safe-harbor` → `TaxSafeHarborResponse` (400 on bad rate —
  same mapping as `investments_tax`).
- `GET /api/tax/wash-calendar` → `TaxWashCalendarResponse`.
- `GET /api/tax/package.csv` → `PlainTextResponse` (media type text/csv),
  built by a new `tax_package_csv(db, tax_rate, today)` in `tax.py`
  (columns: `source, tax_year, issuer, form_type, box1_wages,
  box2_federal_withheld, box3_ss_wages, realized_pnl, dividends,
  estimated_tax` — tax_documents rows first, then one ledger-totals row
  per year).

## Frontend

- `TaxTab.tsx` gains two cards:
  - **Safe harbor** — stat cards (withheld, estimated, paid-to-date,
    target) + a status badge (`on_track` outline / `short` warning with the
    shortfall); loading/empty/error states.
  - **Wash-sale calendar** — grouped grid (week → locks); empty state
    "No wash-sale locks." when there are none.
- `lib/tax.ts` (new, pure helpers): `safeHarborStatusBadge(status)`,
  `washCalendarWeeks(data)` (grouping/label copy), `packageCsvName(year)`
  + a "Download tax package" button hitting `/api/tax/package.csv`.
- `types.ts`: the three new response shapes.

## Tests

- Backend (new `tests/test_api_tax.py` additions or `test_api_sections.py`):
  auth on both routes; safe-harbor on_track/short/empty cases (monkeypatched
  ledger + tax_documents fixtures); withheld summed across W-2 + 1099;
  wash-calendar grouping + expired-lock convention + empty; package CSV
  columns + row count.
- Frontend: `lib/tax.test.ts` (badge copy, week grouping, csv name).

## Open questions (lead decides)

1. **Safe-harbor rule:** the 90%-of-current-year proxy above vs. adding a
   prior-year comparison (needs stored prior-year totals — small migration
   or compute-on-the-fly from ledger history). Default: the simple proxy.
2. **Lot-level cost basis:** deferred (needs ledger per-lot rows). OK to
   ship the wash-sale calendar alone for 11.6b? Default: yes.
3. Withholding counted in Q4 for `paid_to_date`: acceptable? Default: yes
   (withholding is annual information; quarter placement only affects the
   monthly pacing view, not the annual target).
**STATUS: shipped (2026-12-20) — see note.md §11.6a. Open questions resolved
with the defaults:** the 90%-of-current-year proxy ships (no prior-year
comparison), lot-level cost basis stays deferred (the wash-sale calendar
ships alone), and withholding counts into `paid_to_date` via passed-due
quarters rather than a Q4 placement.
