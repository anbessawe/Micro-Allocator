# §11.7 — Notifications / alerts (spec)

Design-first draft for lead approval. The backlog names four alert sources:
upcoming bills, projected balance dips (from §11.2), forecast-vs-actual
drift (calibration), and low-OCR-confidence uploads. This spec proposes a
**web-only, read-only alerts feed** first — no email/SMTP channel, no new
tables — and defers the channel decision to a follow-up slice.

## Contract decisions

1. **Channel: web-only v1.** An `AlertsResponse` computed on demand from
   existing data (no persistence, no scheduler writes). Email (SMTP) vs
   ntfy vs web history stays open (open question #1); the shape below is
   channel-agnostic so a push channel can reuse it later.
2. **Deterministic, fail-safe.** Every alert source degrades to "no alerts"
   on a query failure (same pattern as the 1099 cross-check and OCR
   confidence): an unanswerable source never breaks the feed.
3. **Severity + dedupe.** Each alert carries `severity`
   (`info|warning|critical`), a stable `key` (for client-side dedupe/order)
   and a human `message`. The feed is sorted by severity then key.
4. **Read-state is out of scope for v1** (no dismissed-alerts table); the
   UI shows the feed with a refresh button. Dismissal/persistence can ride
   the channel slice.

## Alert sources (v1)

| key pattern | severity | source | rule |
|---|---|---|---|
| `bill:{label}` | warning | recurring schedules | a payment schedule's next occurrence falls within the next 14 days |
| `dip:{month}` | warning | cash-flow calendar (§11.2) | the overall projected balance dips below 0 in a future month (the calendar already computes this — reuse its series) |
| `drift:{section}` | info | calibration | the latest calibration snapshot's |drift| exceeds 10% of the projected value for that section |
| `ocr:{document_id}` | info | document history | a committed document whose audit warnings mention low OCR confidence (or `ocr_confidence < 60` when stored on the preview path) |

All four are computed from existing services (`tracker.list_recurring_entries`,
the cash-flow calendar service, `calibration_report`, `list_documents`) —
**no new tables, no migration, no scheduler changes**.

## Backend

### `api/services/alerts.py` (new module)

```python
def alerts(db: Session, *, today: Optional[date] = None,
           horizon_days: int = 14, dip_threshold: Decimal = ZERO) -> Dict[str, Any]:
    """Deterministic alerts feed; every source fail-safe (None on error)."""
```

- `bill:` — iterate payment recurring entries; compute the next occurrence
  month/day with the same `_occurrence_offsets`-style math the forecast uses
  (or the cash-flow calendar's due-date derivation from §11.2 — prefer
  reusing that helper so bills and the calendar never disagree).
- `dip:` — call the overall cash-flow calendar service; flag months where
  the projected balance < `dip_threshold` (default 0).
- `drift:` — `calibration_report(db, …)` per section; flag when the latest
  snapshot's drift % exceeds the threshold.
- `ocr:` — audit rows whose stored `warnings` contain a low-confidence OCR
  line (the preview warnings are persisted in `document_imports.warnings`).

### `api/schemas.py`

- `AlertSeverity = Literal["info", "warning", "critical"]`
- `AlertItem` (`key`, `severity`, `message`, `due_date: Optional[str]`)
- `AlertsResponse` (`as_of`, `alerts: List[AlertItem]`)

### `api/routers/alerts.py` (new router, or a route on sections)

- `GET /api/alerts?horizon_days=14` → `AlertsResponse` (`require_user`;
  horizon 1..90, default 14).

## Frontend

- `components/alerts/AlertsFeedCard.tsx` — a card (placed in the Overall
  report tab and/or the AppShell as a bell dropdown — open question #2)
  rendering the feed: severity badge per row, message, due date; empty
  state "No alerts."; loading/error states; refresh button.
- `lib/alerts.ts` (pure): `severityBadge(severity)` (copy + variant),
  `formatAlertDueDate(date)` (reuse `formatDate`), `alertsSortKey(alert)`.
- `types.ts`: the three new shapes.

## Tests

- Backend: auth; bill alert fires for a schedule due in ≤14 days and not
  for one due later; dip alert from a synthetic negative-balance calendar;
  drift alert threshold; OCR alert from a committed doc with a low-confidence
  warning; every source fail-safe (monkeypatched raising service → no alert,
  feed still 200); ordering by severity.
- Frontend: `lib/alerts.test.ts` (badge copy, sort key, due-date copy).

## Open questions (lead decides)

1. **Channel:** web-only v1 now, email/ntfy later? Or pick the channel now
   (SMTP needs config + a sender; ntfy needs a topic URL)? Default: web-only.
2. **Placement:** Overall report tab card vs. an AppShell bell dropdown vs.
   both. Default: a card in the Overall report tab (discovery without a
   global component change).
3. **Dip threshold:** balance < 0 only, or < a configurable floor (e.g. one
   month of payments)? Default: < 0 (the calendar's existing semantics).
**STATUS: shipped (2026-12-20) — see note.md §11.7a. Open questions resolved
with the defaults:** web-only feed (no SMTP/ntfy yet, no persistence),
placement as a card at the top of the Overall report tab, and the dip
threshold stays `< 0` (the calendar's existing semantics).
