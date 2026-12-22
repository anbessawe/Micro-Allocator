# Category policy rule engine (spec, QUEUED 2026-12-22)

User (2026-12-22): *"maybe it's time to consider some kind of rule engine
that is section specific and that can be configured so that we don't lose
what we're doing down the line — so define what is an income etc."*

Today the sign semantics (income vs payment vs transfer vs refund) are
hardcoded across five call sites:

1. `api/services/imports.py::_category_map` — name → `is_income` table
2. `api/services/imports.py::resolve_bank_category` — the `compatible()` gate
3. `api/services/imports.py::commit_import` — the sign-strict commit check
4. `api/services/tracker.py::create_transaction` — the manual sign check
5. `api/services/tracker.py::validate_allocations` — income-only slices

plus `refund_match` (§12.7c) and the frontend `signCompatibleNames`.

## Goal

One declarative policy table that **defines what a category IS** (income,
payment, transfer, refund), which signs it accepts, and which report bucket
it feeds — consumed by every call site instead of scattered flags.

## Design

### 1. The policy vocabulary (per category)

A `CategoryPolicy` derived from the existing columns (no new migration in
v1 — computed from `is_income` / `is_transfer` / `sign_agnostic`):

| `kind` | columns | `signs` | `report_bucket` |
|---|---|---|---|
| `income` | `is_income=True` | positive | income |
| `payment` | `is_income=False` | negative | payment |
| `transfer` | `is_transfer=True` | either | excluded |
| `refund` | `sign_agnostic=True` | either | income (money back into the card) |

### 2. The section-specific configuration layer

`app_settings` rows keyed `category_policy:<section>` (the existing
`section:investments` pattern) with a JSON override map:

```json
{ "Merchandise": { "kind": "payment", "signs": "either" },
  "Airfare":     { "kind": "payment" } }
```

- **imports section** — the CSV bank-label chain consumes the policy: the
  bank label's resolution target is looked up in the policy table, and a
  sign-flipped label resolves to the section's configured sink
  (`Refund` by default) instead of proposing a duplicate.
- **banking/payments sections** — the report bucketing reads the policy so
  a category the user redefined (e.g. "Merchandise" as payment) feeds the
  right bucket without touching the global default.
- **Unconfigured sections inherit the global default** — the engine never
  loses the base semantics; overrides are additive and reversible.

### 3. One resolver

`resolve_category(row, section) → (category, source)` runs:

1. stored alias (sign-compatible per the policy)
2. normalized/squashed/token-subset match (sign-compatible per the policy)
3. merchant rules + built-in transfer patterns
4. the sign-mismatch sink (the section's configured sink, `Refund` default)
5. propose-new fallback

Every call site (imports preview/commit, tracker create, validation) calls
it — the scattered `is_income` checks collapse into policy lookups.

### 4. Frontend

`signCompatibleNames` becomes a policy lookup (the engine exposes the
section's sign-compatible category list); the mapping panel's Create/Map
actions post the policy override when the user redefines a category.

## Scope / slices

- **Slice A (backend):** `CategoryPolicy` derivation + `resolve_category`
  + the five call-site collapses. Pure refactor, no behavior change —
  pin with the existing 352 tests.
- **Slice B (config):** `app_settings` section overrides + the imports
  section's sink configuration + the UI to redefine a category per
  section.
- **Slice C (frontend):** the policy-aware Selects + the mapping-panel
  override posting.

## Open questions for the user

1. Should a per-section override be visible/editable in the UI (a "rules"
   editor), or config-file-only for now?
2. When the user redefines a category's kind (e.g. Merchandise → payment),
   should existing rows migrate, or only future imports?
3. Should the sink be per-section configurable (imports → Refund,
   banking → Uncategorized)?