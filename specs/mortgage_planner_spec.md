# §11.9 — Mortgage / debt payoff planner (spec)

Design-first draft for lead approval. Deterministic amortization over the
committed `mortgage_statements` data (balance, rate, payment) plus an
extra-principal what-if, month-by-month Decimal math. **No migration** —
reads `mortgage_statements` only; the planner is a pure computation exposed
as a route.

## Contract decisions

1. **Month-by-month amortization** (not a closed form): a planner that
   supports extra-principal what-ifs and mid-term rate changes reads better
   as an explicit loop, and the ledger house style is Decimal-exact loops
   anyway. All math `Decimal` with `ROUND_HALF_UP`, quantized to cents per
   step; interest = `balance × monthly_rate`, monthly rate =
   `interest_rate_percent / 100 / 12` (same convention as
   `_monthly_rate_from_annual` in `sections.py`).
2. **Inputs:** the **latest committed statement** per loan (or the single
   statement when only one exists): `remaining_balance`,
   `interest_rate_percent`, `total_payment` (the scheduled payment), plus
   an optional user-supplied `extra_principal` (what-if) and `months`
   horizon. A statement missing balance/rate/payment degrades to a 422 with
   a clear message (the planner needs all three).
3. **Payoff rule:** each month, `interest = balance × monthly_rate`;
   `principal_paid = payment + extra − interest` (floored at 0 — an
   interest-only month when payment ≤ interest, which the response flags);
   `balance −= principal_paid`; when `balance ≤ 0` the loan is paid off
   that month (final principal = the remaining balance, so the last payment
   never overshoots by a cent).
4. **Horizon cap:** 600 months (50 years) max; a loan that does not pay off
   within the horizon returns `paid_off: false` with the schedule truncated
   (the UI shows "not paid off within the horizon").
5. **No persistence:** the planner is a GET/POST computation; nothing is
   stored. The schedule-suggestion seed (§8.5) already covers the
   recurring-schedule side.

## Contract shape

### `GET /api/payments/mortgage-planner?statement_id=&extra_principal=&months=`

- `statement_id` (required): the mortgage statement to plan from (404 when
  unknown).
- `extra_principal` (optional decimal string, ≥ 0, default 0): the monthly
  extra-principal what-if.
- `months` (optional, 1..600, default 360): the planning horizon.

### Response (`MortgagePlannerResponse`)

```
statement: MortgageStatementResponse        # the source statement
monthly_rate_percent: Decimal               # rate/100/12, 6 dp
scheduled_payment: Decimal
extra_principal: Decimal
months: int                                 # the horizon used
paid_off: bool
payoff_month: Optional[str]                 # "YYYY-MM" when paid_off
total_interest: Decimal                     # summed interest over the schedule
total_principal: Decimal
points: List[MortgagePlannerPoint]          # month, interest, principal,
                                            # extra, balance, paid_off flag
warnings: List[str]                         # e.g. "Payment does not cover
                                            # interest — no principal is
                                            # paid until the balance falls."
```

`MortgagePlannerPoint`: `month: str` (YYYY-MM), `interest: Decimal`,
`principal: Decimal`, `extra: Decimal`, `balance: Decimal`,
`paid_off: bool`.

## Backend

### `api/services/sections.py` (or a new `mortgage.py` service — decide at
implementation; the amortization loop is small and self-contained either way)

```python
def mortgage_payoff_plan(
    db: Session,
    statement: MortgageStatement,
    *,
    extra_principal: Decimal = ZERO,
    months: int = 360,
) -> Dict[str, Any]:
```

- Validate `remaining_balance > 0`, `interest_rate_percent ≥ 0`,
  `total_payment > 0` → `ValueError` (400/422 mapping per the router's
  existing pattern).
- Loop up to `months` steps; accumulate `total_interest`/`total_principal`;
  stop early when the balance reaches 0 (record `payoff_month` from the
  statement's anchor month + the step index; when `statement_date` is
  missing, anchor at the current month — same convention as
  `mortgage_schedule_suggestion`).
- Warnings: interest-only months (payment + extra ≤ interest) flagged once
  ("Payment does not cover interest…"); a zero-rate loan is allowed (pure
  principal amortization, no warning).

### `api/schemas.py`

- `MortgagePlannerPoint`, `MortgagePlannerResponse` (decimal strings;
  `paid_off` bool; `payoff_month` Optional[str]).

### `api/routers/sections.py`

- `GET /api/payments/mortgage-planner` (query params above) →
  `MortgagePlannerResponse`; 404 unknown statement, 400 missing inputs.

## Frontend

- `components/mortgage/MortgagePlannerCard.tsx` (new; rendered in Payments
  Settings under `MortgageSummaryCard`, or the Payments Forecast tab — open
  question #2):
  - Statement picker (the committed statements the summary card already
    lists), extra-principal input (decimal string, client-validated ≥ 0),
    horizon slider/input (1..600, default 360).
  - Result: payoff month + total interest/principal stat cards; a schedule
    grid (Month, Interest, Principal, Extra, Balance) via the shared
    `DataGrid`; `paid_off: false` shows a "Not paid off within the horizon"
    warning banner; loading/empty ("No mortgage statements committed.")
    /error states.
- `lib/mortgage.ts` (pure): `plannerSummaryCopy(result)` (payoff-month /
  not-paid-off copy), `plannerPointRows(points)` (grid rows), input
  validation helpers; vitest.
- `types.ts`: the two new shapes.

## Tests

- Backend: amortization correctness on a known loan (e.g. $200k @ 6% /
  $1,199.10 → payoff ≈ 360 months; assert the first/last points and
  totals); extra-principal shortens the schedule; interest-only warning;
  zero-rate loan; missing balance/rate/payment → 400; unknown statement →
  404; horizon truncation (`paid_off: false`); auth.
- Frontend: `lib/mortgage.test.ts` (summary copy, point rows, validation).

## Open questions (lead decides)

1. **Placement:** Payments Settings (next to the mortgage summary) vs. the
   Payments Forecast tab. Default: Payments Settings.
2. **Multiple loans:** plan one statement at a time (v1) vs. aggregate all
   committed statements. Default: one statement at a time — the summary
   card already deletes stale statements, and aggregating mixes lenders.
3. **Rate changes mid-term:** v1 keeps the statement's rate constant.
   Acceptable? Default: yes (a rate-change input can ride a later slice).
**STATUS: shipped (2026-12-20) — see note.md §11.9a. Open questions resolved
with the defaults:** the planner card lives in Payments Settings under the
mortgage summary, one statement is planned at a time, and the statement's
rate stays constant (no mid-term rate-change input). Deviation: the route
lands at `/api/documents/payments/mortgage-planner` (the documents
router's prefix) rather than `/api/payments/mortgage-planner`.
