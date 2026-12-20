# §8.5 step 3 — mortgage auto-filled recurring schedule (spec)

When a mortgage statement is committed, offer to seed (or refresh) a monthly
"Mortgage" payment schedule from the extracted statement. Deterministic
backend + a frontend button on the mortgage summary card.

## Backend

### `api/services/documents.py`

```python
def mortgage_schedule_suggestion(
    db: Session, statement: MortgageStatement
) -> Optional[Dict[str, object]]:
    """
    Return the suggested recurring-schedule payload for one statement, or
    None when it cannot seed one:
    - total_payment must be present and > 0 (else None).
    - start_date: due_day (1..31) clamped into the month of
      statement_date (or the current month when statement_date is None),
      as an ISO date string. E.g. due_day 40 -> 31, due_day 1 -> 1st.
    - description: f"{lender} mortgage" when lender non-empty else
      "Mortgage payment".
    - category: "Mortgage" (seeded payment category; the caller validates).
    - cadence: "monthly", duration_months: 0.
    - The payload dict keys match RecurringEntryCreate exactly:
      {kind: "payment", description, category, amount, start_date,
       duration_months, cadence, notes} where notes =
      f"Auto-filled from the {source} mortgage statement." (source =
      statement.statement_date ISO or "latest").
    """
```

### `api/routers/documents.py`

```python
@router.get("/mortgage-statements/{statement_id}/schedule-suggestion",
            response_model=MortgageSuggestionResponse)
def mortgage_schedule_suggestion_route(
    statement_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> MortgageSuggestionResponse:
    """
    404 when the statement is missing; 422 (HTTPException) when no
    schedulable amount (total_payment missing/non-positive) — use 422 with
    detail "The statement has no total payment to seed a schedule from."
    """
```

Response schema (api/schemas.py, next to MortgageStatementResponse):

```python
class MortgageSuggestionResponse(BaseModel):
    kind: Literal["payment"]
    description: str
    category: str
    amount: Decimal
    start_date: date
    duration_months: int
    cadence: str
    notes: str
```

(The frontend posts this shape straight to the existing
`POST /api/tracker/recurring` — no new create endpoint.)

### Tests (`tests/test_api_documents.py`)

- Commit a mortgage statement (existing `_fake_extract` pattern) → fetch
  `/api/documents/mortgage-statements/{id}/schedule-suggestion` → assert
  the payload: description contains the lender, category "Mortgage",
  amount = total_payment decimal string, start_date = the due day clamped
  into the statement month, cadence "monthly", notes mention the statement.
- Statement without total_payment → 422.
- Unknown statement id → 404.
- Unauthenticated → 401.

## Frontend

### `frontend/src/lib/documents.ts`

```ts
export function mortgageScheduleSeed(
  suggestion: MortgageSuggestion,
): { description: string; category: string; amount: string;
     start_date: string; duration_months: number; cadence: string;
     notes: string };
// Straight passthrough with trim guards — keeps the card dumb.
```

Type in `frontend/src/types.ts`:

```ts
export interface MortgageSuggestion {
  kind: "payment";
  description: string;
  category: string;
  amount: string;
  start_date: string;
  duration_months: number;
  cadence: string;
  notes: string;
}
```

### `MortgageSummaryCard` (DocumentUploadCard.tsx)

- New prop `onScheduleSeeded?: () => void` (PaymentsSettingsTab wires it to
  the existing `documentsNonce` bump so sibling cards refresh).
- When `latest !== null`: a "Seed monthly schedule" button (outline,
  CalendarDays icon) next to the audit-row Delete:
  - fetches the suggestion endpoint for `latest.id`;
  - on success POSTs it to `/api/tracker/recurring`;
  - toast "Mortgage schedule seeded — edit it in Recurring schedules.";
  - calls `onScheduleSeeded?.()`.
- If the category "Mortgage" is not among the payment categories the
  tracker returns 400 — surface via the existing deleteError-style alert
  (rename to a generic `actionError` if cleaner).
- States: button disabled while busy; error alert with the message.

### Placement

`PaymentsSettingsTab.tsx`: pass `onScheduleSeeded={() =>
setDocumentsNonce((value) => value + 1)}` to `<MortgageSummaryCard />`.

## Verification

```sh
cd frontend && npx tsc --noEmit && npx vitest run && npm run build
cd .. && ma-venv pytest tests/ -q
```

All green before finishing.

## Acceptance criteria

1. Committed mortgage statement → suggestion endpoint returns a complete
   RecurringEntryCreate-shaped payload (404/422 guards tested).
2. "Seed monthly schedule" button creates the schedule and toasts; the
   schedule then appears in the Payments recurring-schedules card.
3. Money stays decimal strings; no floats.
4. 2 vitest tests for `mortgageScheduleSeed`; no `any`, no TODO stubs.