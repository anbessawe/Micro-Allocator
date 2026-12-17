# Tab Separation of Concerns Design

## Goal

Separate concerns across the three tabs of every section:

- **Report** — purely reporting: stat cards, category breakdowns, monthly grids,
  transaction grids, CSV export, refresh. Row-level **delete** actions stay here
  (reporting-adjacent cleanup). No add/edit forms.
- **Forecast** — unchanged: temporary what-if editors plus the explicit
  "Save assumptions" convenience button.
- **Settings** — owns **all entry/edit forms** in addition to assumption fields.

## Moves per section

| Section | From Report → Settings | Stays in Report |
| --- | --- | --- |
| Incomes | "Add income" transaction form; `RecurringSchedulesCard` (kind=income) | Stat cards, category breakdown, monthly grid, transactions grid + delete, Export CSV, Refresh |
| Payments | "Add payment" form; "Record child support" form; `RecurringSchedulesCard` (kind=payment) | Stat cards, category breakdown, monthly grid, transactions grid + delete, child-support records grid, Export CSV, Refresh |
| Investments | "Record deposit" and "Record payout" forms; "Pause new buys" switch | Verdict/regime/mode badges, paused + price-warning alerts (read-only), stat cards, scorecard chart, positions/engine-cash/wash-lock/ledger grids, Refresh |
| Overall | (nothing — report tab is already read-only) | unchanged |

## Implementation

### Cross-component refresh

Forms in Settings mutate data shown in Report (new transactions, deposits,
payouts, pause state, recurring schedules). Tabs unmount on navigation, so each
Settings tab owns a `useAsyncData` report/dashboard loader and calls its `reload()`
after every successful mutation. The report refetches fresh data on mount.

### File changes

1. `frontend/src/pages/IncomesPage.tsx`
   - `IncomesReportTab`: remove add-income form state/submit, category defaulting
     effect, and `RecurringSchedulesCard`; keep delete + export + refresh. The
     two-column `xl:grid-cols-[1.1fr_1fr]` wrapper collapses — `CategoryBreakdownCard`
     becomes a full-width card in the reporting stack.
   - `IncomesSettingsTab`: load settings + categories + report in parallel; render
     the moved "Add income" form card and `RecurringSchedulesCard` above the
     existing "Forecast assumptions" card (outside the assumptions `<form>` to
     avoid nested forms). Category select options from `/api/tracker/categories`
     filtered by `is_income`.
   - Update copy: settings intro alert mentions record entry + schedules; forecast
     alert text "managed in the Report tab" → "Settings tab" (README note likewise).

2. `frontend/src/pages/PaymentsPage.tsx`
   - Same pattern: move "Add payment" and "Record child support" forms plus
     `RecurringSchedulesCard` into `PaymentsSettingsTab`; Report keeps
     breakdown + monthly/transactions/child-support grids with deletes.
   - Report's category list is no longer needed in the report tab (only forms
     used it); move the categories fetch into Settings.

3. `frontend/src/pages/InvestmentsPage.tsx`
   - `InvestmentsReportTab`: remove deposit/payout form state + submits and the
     pause Switch; keep the paused-state alert (read-only, driven by report data)
     and everything else. Toolbar keeps only Refresh.
   - `InvestmentsSettingsTab`: load settings + dashboard report; render a new
     "Ledger actions" area above `InvestmentsSettingsForm` containing the
     deposit form, payout form, and pause switch (each wired to
     `/api/deposit`, `/api/payout`, `/api/pause`), reloading the dashboard
     loader after success. Deposit/payout error alerts render inline as today.

4. `README.md`
   - Information-architecture table notes: Report = read-only reporting with
     delete; Settings = entry forms + assumptions.

### Verification

- `cd frontend && npm run build` (tsc --noEmit + vite build) must pass.
- Manual smoke: each section's Report shows no forms; Settings shows all moved
  forms; mutations from Settings reflect after returning to Report.
