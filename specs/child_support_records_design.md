# More Income Categories + Drop Child-Support Records Design

## Goal

1. **More income category options** — seed additional income categories so the
   Add income form and recurring income schedules offer real choices.
2. **Child support is just a payment category** — remove the parallel
   `child_support_payments` structured table/tracking entirely:
   - Delete the "Child support paid" stat cards on Payments and Overall.
   - Remove the "Record child support payment" form (Payments Settings) and
     the "Child support records" / "Child support payments" grids.
   - Remove the `ChildSupportPayment` model, `ChildSupportImpact` payload,
     `/api/tracker/child-support` endpoints, and the `child_support_payments`
     report fields. Child support transactions are recorded via the normal
     Add payment form and auto-flagged via `is_child_support`.

## Decisions (confirmed with user)

- Remove "Child support paid" stat cards (Payments + Overall hint stays, since
  `child_support_paid` remains available from transactions).
- New income categories: Bonus, Freelance / Contract, Rental Income,
  Dividends & Interest, Side Business, Gifts & Inheritance.
- Full backend cleanup: model + endpoints + schemas removed; the table stays
  in existing databases (harmless, `create_all` never drops).

## Changes

### Backend

1. `api/seed.py` — add 6 new income categories to `DEFAULT_CATEGORIES`
   (seed is idempotent; existing DBs gain them on startup).
2. `api/models.py` — delete `ChildSupportPayment`.
3. `api/services/tracker.py`
   - Delete `list_child_support_payments` and `create_child_support_payment`.
   - Rewrite `_child_support_impact` to compute from `is_child_support`
     transactions only (drop `db`, `payments`, `child_support_payments` keys;
     keep totals/percentage/count).
   - `get_tracker_summary` / `monthly_report` pass transactions only.
4. `api/services/sections.py` — payments + overall reports drop the
   `child_support_payments` key; `_child_support_impact(db, start, end, tx)`
   call sites updated.
5. `api/schemas.py` — delete `ChildSupportCreate`, `ChildSupportResponse`,
   `ChildSupportImpact`; `TrackerSummaryResponse.child_support` and
   `MonthlyReportResponse.child_support_analysis` become
   `ChildSupportPaidImpact` (total + percentage + count); remove
   `child_support_payments` from `OverallReportResponse` and
   `PaymentReportResponse`.
6. `api/routers/tracker.py` — remove GET/POST `/child-support` endpoints and
   unused schema imports.

### Frontend

7. `frontend/src/types.ts` — delete `ChildSupportPayment`; rewrite
   `ChildSupportImpact`; drop `child_support_payments` from `OverallReport`
   and `PaymentReport`.
8. `frontend/src/pages/PaymentsPage.tsx`
   - Remove `childSupportColumns`, the "Child support records" card, the
     "Child support paid" stat card (stat grid → `sm:grid-cols-3`), and the
     whole "Record child support payment" form + support state/submit.
9. `frontend/src/pages/OverallPage.tsx` — remove `childSupportColumns` and
   the "Child support payments" card.
10. `frontend/src/pages/IncomesPage.tsx` — "Add income" card description:
    recurring schedules now live below in Settings (no longer "below" relative
    to Report).

### Tests

11. `tests/test_api_sections.py` — POST `/api/tracker/child-support` becomes a
    normal transaction `POST /api/tracker/transactions`
    (category "Child Support", amount "-300.00"); assertions for
    `child_support_payments` lists replaced by `number_of_child_support_payments`.

## Verification

- `cd frontend && npm run build`
- `pytest` if a venv with deps is available.