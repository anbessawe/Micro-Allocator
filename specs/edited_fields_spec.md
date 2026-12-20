# §11.5 — Edit extracted document fields before commit + TIN/EIN masking (spec)

Drafted for lead approval before coding. Two independent slices behind one
contract: **§11.5a** editable fields before commit (backend + frontend),
**§11.5b** TIN/EIN masking (frontend-only, can ship alone). No migration, no
new deps, uploads stay pure JSON, money stays decimal strings end to end.

## Contract decisions

1. **Commit accepts edited fields.** `DocumentCommitRequest` gains an optional
   `fields: Dict[str, Any] | None` (default null). When present it must carry
   *every* key of the kind's fields model (`W2Fields`, `Tax1099Fields`,
   `MortgageFields`, `BankStatementFields` — same key sets the preview
   emits); missing keys or a wrong type → **422** (Pydantic), unknown keys
   ignored (`extra="ignore"` on the models). When null, commit behaves exactly
   as today (LLM re-extracts). No fingerprint change — still from raw/text.
2. **Edited path skips the LLM but re-runs the deterministic pipeline:**
   `model_validate(payload.fields)` → the same `_coerce_*` → `*_warnings`
   chain the preview uses, so warnings are identical for identical values.
   The `DocumentImport.source_sha256` audit row keeps the raw/text
   fingerprint; the duplicate check is unchanged.
3. **Commit still runs everything that needs bytes/text:**
   `prepare_document_text` (→ `page_count`, `source`, the OCR warnings, the
   fingerprint), the duplicate check, `_fields_payload` (bank rows_status
   bridge for bank statements), and `_tax1099_commit_warnings` (the DIV
   cross-check against ledger dividends). Only `_extract_fields` (the LLM)
   is skipped.
4. **Bank statements are edited at row level, not scalar level.** The rows
   grid stays read-only; only the `account` text is editable. Rationale:
   per-cell editing of a ~200-row grid is a larger UI slice and the rows'
   duplicate/errors status already surfaces problems; scalar-only editing
   keeps `fields.rows` validation identical to the LLM path.
5. **TIN/EIN masking is display-only** (§11.5b): show the last 4 digits with
   a per-row reveal toggle. Stored values are untouched.

## Backend — `api/services/documents.py`, `api/schemas.py`, `api/routers/documents.py`

### Schema (`api/schemas.py`)

```python
class DocumentCommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # ... existing fields unchanged ...
    fields: Optional[Dict[str, Any]] = None   # NEW: full fields object from the preview
```

No new response shape; `DocumentCommitResult` unchanged (it already carries
`document_id`, `imported`, `skipped_duplicates`, `warnings`, `batch_id`).

### Service (`commit_document`)

```python
def commit_document(db, payload) -> DocumentCommitResult:
    raw = decode_raw_base64(payload.raw_base64)
    page_texts, source, ocr_confidences = prepare_document_text(...)  # unchanged
    fingerprint = sha256(raw or joined text)                          # unchanged
    duplicate/warnings block                                          # unchanged

    if payload.fields is not None:
        model, field_warnings = _validate_edited_fields(payload.kind, payload.fields)
    else:
        model, field_warnings = _extract_fields(payload.kind, joined)  # LLM path

    warnings.extend(field_warnings)
    fields_payload = _fields_payload(db, payload.kind, model)   # rows_status bridge for bank
    # then the existing per-kind upsert/commit branches (w2 / tax_1099 /
    # mortgage / bank) run on `model`, including _tax1099_commit_warnings.
```

New helper:

```python
def _validate_edited_fields(kind: str, payload: Dict[str, Any]) -> Tuple[BaseModel, List[str]]:
    """Validate the client's full fields object and run the same
    coerce/warnings chain the LLM path uses. Raises DocumentPreviewError
    (→ 422) when a required key is missing or a value fails validation."""
```

- Kind→model map: `w2 → W2Fields`, `tax_1099 → Tax1099Fields`,
  `mortgage → MortgageFields`, `bank_statement → BankStatementFields`.
- Missing required key (e.g. `employer`) → `DocumentPreviewError` with the
  Pydantic message → router maps to 422 (same mapping as extraction failures).
- The mortgage "unparseable statement_date → cleared + warning" behaviour
  applies here too (it lives in `_coerce_mortgage`/the warnings chain).

### Router (`api/routers/documents.py`)

No new routes. `POST /api/documents/commit` body gains optional `fields`;
the existing `DocumentPreviewError → 400` mapping becomes `400` for
pipeline errors (no text layer / too long / extraction failed) and the
edited-fields validation error maps to **422** (documented in the route
docstring + OpenAPI). Decision: keep one error class, but distinguish by
raising `ValueError`/`DocumentPreviewError` subclass? **Chosen: reuse
`DocumentPreviewError` with a distinct message prefix "Invalid edited
fields: …" and map it to 422** — the router already catches
`DocumentPreviewError`; add a flag or subclass `EditedFieldsError(
DocumentPreviewError)` for the 422 mapping. (Implementation detail; either
is fine — spec leans toward the subclass.)

## Frontend — `DocumentUploadCard.tsx`, `lib/documents.ts`, `types.ts`

### §11.5a editable fields

- New pure helpers in `lib/documents.ts`:
  - `editableFieldsFor(kind, fields): Record<string, string>` — flatten the
    preview `fields` payload into `{ key: rawValue }` editable state
    (strings; numbers → `String()`; null → `""`; bank rows stay out —
    only `account` participates for bank statements).
  - `commitFieldsFor(kind, edited): Record<string, unknown> | null` —
    rebuild the commit `fields` object: trim strings; `""` → `null` for
    nullable keys; numbers via `Number.isFinite(Number(v))` check; invalid
    returns `null` (caller blocks commit + shows an inline error).
- `DocumentUploadCard`:
  - After preview, the `<dl>` field list becomes an **edit form** for the
    scalar kinds (`w2`, `tax_1099`, `mortgage`): each row renders an `Input`
    (money keys show a `$` adornment-free decimal string, `tax_year`/
    `due_day` integer inputs, text keys plain inputs), labelled by the same
    `FieldRow.label` text. Loading/empty/error states: the form replaces the
    read-only `<dl>`; an invalid entry disables Commit and shows an inline
    "Fix the highlighted fields before committing." alert (error state).
  - Bank statements: `account` becomes an editable `Input`; the rows grid
    stays read-only.
  - Commit sends `fields: commitFieldsFor(kind, edited)` when the preview is
    present; `Clear`/re-preview resets the edit state.
  - Accessible: every input has a `htmlFor`/`id` tied to its label; the
    edit form is a `<form>` whose submit triggers commit (Enter works).
- `types.ts`: `DocumentCommitRequest`-side shape gains `fields?:
  Record<string, unknown>` (the commit call body type).

### §11.5b TIN/EIN masking (ships alone)

- Pure helper `maskTin(value: string): string` in `lib/documents.ts`:
  `""` → `"—"`; ≤4 chars → the value itself; else `"•".repeat(len - 4) +
  last4` (e.g. `12-3456789` → `•••••789`); plus `revealTin(value): string`
  returning the raw value (identity).
- `w2FieldRows`/`tax1099FieldRows` gain an optional `masked?: boolean`
  default-true path? **Chosen: keep the helpers pure (raw values) and mask
  in the component** — `DocumentUploadCard` renders the EIN/TIN row with a
  small reveal toggle (`Eye`/`EyeOff` lucide icon button,
  `aria-label="Reveal EIN"` / `"Hide EIN"`, per kind). Component-local state
  `tinRevealed: boolean`; no storage change; the toggle resets with
  `resetFileState`.
- Tests: `maskTin` unit tests (empty, short, long, non-digit) + component
  test that the masked row shows `••••789` and the toggle reveals the full
  value.

## Tests

**Backend (new, `tests/test_api_documents.py`):**
1. Commit with edited `fields` (W-2: fix box1 wages + employer) persists the
   edited values and records the audit row with the raw fingerprint; the LLM
   extractor is **not** called (monkeypatch counter).
2. Edited fields re-run the warnings chain (e.g. an edited W-2 with a
   missing Box 2 still warns).
3. `fields` missing a required key → 422.
4. Edited `fields` for a bank statement changes `account` only; rows commit
   through the same dedupe/batch path (batch_id present).
5. Edited 1099-DIV fields still trigger the ledger-dividend cross-check
   warning.
6. `fields: null` → unchanged behaviour (regression).

**Frontend:**
- `lib/documents.test.ts`: `editableFieldsFor` (all kinds, null/number
  coercion), `commitFieldsFor` (trim, empty→null, invalid→null), `maskTin`
  (4 cases).
- `DocumentUploadCard.test.tsx`: edit form renders after preview; invalid
  money disables commit + shows the error alert; commit posts `fields`;
  TIN mask/reveal toggle.

## Out of scope / open questions

- No per-cell bank-grid editing (row-level editing deferred; may become its
  own slice if wanted).
- No field-level "reset to extracted value" per row (the whole-form Clear
  covers it).
- The 422-vs-400 mapping for edited-field errors is an implementation
  detail the lead may flip without changing the contract.

**STATUS: shipped (2026-12-20) — see note.md §11.5a. Deviations from the
sketch above:** the client-side validator only enforces whole-number fields
(`tax_year`, `due_day`); money strings pass through to the backend's Decimal
boundary (a bad money value surfaces as a 422 there, not a client block);
`commit_document` no longer calls `_build_preview` (the shared warning block
is inlined); bank statements edit `account` only (as specced).