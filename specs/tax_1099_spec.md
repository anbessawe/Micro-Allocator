# §8.2 remainder — 1099-INT/DIV ingestion (spec)

Last item of the §8 track: 1099-INT / 1099-DIV documents land in the same
`tax_documents` store as W-2s, flagged by `form_type`, with the Investment
Tax Center's dividend total cross-checked against committed 1099-DIV
interest+dividend money. Money stays Decimal cents end to end.

## Contract decisions

- `tax_documents.form_type` already exists (`String(16)`, default `"W-2"`) —
  **no migration**.
- The unique constraint is `(tax_year, issuer)`; a W-2 and a 1099-DIV from
  the same issuer in the same year collide. Extend it to
  `(tax_year, issuer, form_type)` via a new Alembic revision `0007`.
- New document kind `"tax_1099"` in `DOCUMENT_KINDS`; one fields model
  (`Tax1099Fields`) covers both forms via `form: Literal["1099-INT",
  "1099-DIV"]`.
- Money columns reuse the W-2 box columns (no new columns):
  - 1099-INT: `box1_wages` = interest income, `box2_federal_withheld` =
    federal tax withheld.
  - 1099-DIV: `box1_wages` = ordinary dividends, `box3_ss_wages` =
    qualified dividends, `box2_federal_withheld` = federal tax withheld.
- The Tax tab grid gains a **Form** column (W-2 / 1099-INT / 1099-DIV) and
  the 1099 rows show the relevant amounts with adapted headers. Keep one
  grid; adapt per-row via valueFormatter reading `form_type` (no second grid).
- Cross-check (design note: "DIV/INT can cross-check the Investment Tax
  Center's dividend totals"): commit-time warning when a committed 1099-DIV's
  `box1_wages` (ordinary dividends) differs from the ledger dividend total
  for that tax year — warning only, never a block.

## Backend

### `api/services/documents.py`

```python
class Tax1099Fields(BaseModel):
    model_config = ConfigDict(extra="ignore")
    form: Literal["1099-INT", "1099-DIV"]
    payer: str            # issuer (broker/bank name)
    tin: str = ""         # payer TIN (stored in ein column)
    tax_year: int
    interest_income: Optional[Decimal] = None      # INT box 1
    federal_withheld: Optional[Decimal] = None      # INT box 4 / DIV box 7
    ordinary_dividends: Optional[Decimal] = None    # DIV box 1a
    qualified_dividends: Optional[Decimal] = None   # DIV box 2a
```

- `DOCUMENT_KINDS` gains `"tax_1099"`.
- `sniff_pdf`: `"form 1099-int"` / `"form 1099-div"` / `"1099-int"` /
  `"1099-div"` hints (before the mortgage hints, after the W-2 hint).
- `_upsert_tax_document` generalizes: a `form_type` parameter + per-form
  money mapping (W-2 keeps its current mapping; 1099-INT maps
  interest_income→box1_wages, federal_withheld→box2_federal_withheld;
  1099-DIV maps ordinary_dividends→box1_wages,
  qualified_dividends→box3_ss_wages, federal_withheld→box2_federal_withheld).
  Existing rows with `form_type == "W-2"` are never overwritten by a 1099
  commit and vice versa (the constraint change makes them distinct rows).
- `commit_document`: the `w2` branch stays; add a `tax_1099` branch.
- Reconciliation warning: on committing a 1099-DIV whose
  `ordinary_dividends` is non-null and whose tax year's ledger dividends
  (sum of DIV-category ledger entries in `api/services/tax.py`'s
  aggregation) differ by more than a cent → append
  `"Committed 1099-DIV ordinary dividends ({x}) differ from the ledger's
  {year} dividend total ({y})."` to warnings. Fail-safe: any exception in
  the ledger query → no warning.
- `describe`/preview field labels: the preview fields are displayed via
  `w2FieldRows`-style rows on the frontend — add `tax1099FieldRows` there
  (see frontend).

### `api/schemas.py`

- `DocumentKind` Literal gains `"tax_1099"`.
- `TaxDocumentResponse` gains `form_type: str`.
- Preview `fields` payload: for `tax_1099` it is the `Tax1099Fields` dict.

### `api/routers/documents.py`

- `GET /api/documents/tax-documents` stays; response now includes
  `form_type`.

### Migration `0007_tax_documents_form_type`

- Drop `uq_tax_documents_year_issuer`, create
  `uq_tax_documents_year_issuer_form` on `(tax_year, issuer, form_type)`.
- Downgrade reverses. Update `tests/test_migrations.py` head assertion
  (pattern: latest revision id).

### Tests (`tests/test_api_documents.py`)

- Commit a 1099-INT (fake extract) → `GET /api/documents/tax-documents`
  shows `form_type == "1099-INT"`, interest income as `box1_wages` decimal
  string, withheld as `box2_federal_withheld`.
- Commit a 1099-DIV with ordinary dividends ≠ ledger dividends → warning
  mentions both amounts; with a matching ledger dividend → no warning.
- Same year + issuer, W-2 then 1099-DIV → two distinct rows (no unique
  violation).
- `sniff_pdf` unit: 1099 text → `"tax_1099"`.
- Unauthenticated 401 for the new kind on preview/commit (reuse existing
  pattern).

## Frontend

### `frontend/src/types.ts`

- `DocumentKind` union gains `"tax_1099"`.
- `TaxDocument` gains `form_type: string`.

### `frontend/src/lib/documents.ts`

- `kindLabel("tax_1099")` → `"1099-INT/DIV"` (extend the map).
- `tax1099FieldRows(fields)` → FieldRow[] with labels: Form, Payer, TIN,
  Tax year, Interest income / Ordinary dividends, Qualified dividends,
  Federal tax withheld (only show the non-null relevant boxes per form).
- Vitest: 2 tests for `tax1099FieldRows` (INT form shows interest +
  withheld; DIV form shows ordinary + qualified + withheld).

### `DocumentUploadCard.tsx`

- New placement: an "Import 1099-INT / 1099-DIV" `DocumentUploadCard`
  (kind `tax_1099`) in **Incomes Settings** next to the W-2 card, and
  `TaxDocumentsHistoryCard` in that tab already lists tax docs — extend its
  filter to include 1099s (it fetches `/api/documents` audit rows; the
  `kind` filter should accept `tax_1099` too). Update empty-state copy to
  "No tax documents yet".
- The preview renders `tax1099FieldRows` for `kind === "tax_1099"`.

### `frontend/src/pages/tax/TaxTab.tsx`

- The tax-documents grid gains a **Form** column (`form_type`, textFormatter,
  maxWidth 110) as the first column.
- Card title stays "Employment income & withholding" but the description
  mentions W-2 + 1099 records; adapt the per-form money columns: keep the
  W-2 box columns, and render 1099 amounts in the same columns with a
  form-aware `valueFormatter` (e.g. Box 1 wages shows "interest/dividend
  income" semantics only when form_type is 1099). Simplest robust approach:
  one grid, Form column first, money columns as-is (the headers become
  generic: "Box 1 / interest / ordinary dividends", "Box 2 federal
  withheld / federal withheld"). Update `totalWithholding` usage: for 1099
  rows, withholding = `box2_federal_withheld` only (state box is null).

## Verification

```sh
cd frontend && npx tsc --noEmit && npx vitest run && npm run build
cd .. && ma-venv pytest tests/ -q
```

All green (121 backend / 142 frontend baseline).

## Acceptance criteria

1. 1099-INT and 1099-DIV commit into `tax_documents` with correct
   `form_type` and money mapping; same-year/issuer W-2 + 1099 coexist
   (migration 0007).
2. 1099-DIV ledger cross-check warning fires only on mismatch (> 1 cent).
3. Tax tab grid shows the Form column; 1099 rows read correctly.
4. `tax1099FieldRows` has 2 vitest tests; no `any`; no TODO stubs.
5. Money decimal strings everywhere; `form_type` in the TS type mirror.
