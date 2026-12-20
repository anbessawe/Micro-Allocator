# §8 polish follow-ups (combined spec)

Three small deferred items from the §8 track, shipped together:

## (a) Bank-row status column in the document bank preview

The document preview's bank grid (Date/Description/Amount) shows no
per-row status, while the CSV importer's preview already carries
`duplicate` + `errors` per row. The bridge preview in `_commit_bank`
computes them — surface them.

### Backend — `api/services/documents.py`

- Extend the bank preview path: `_build_preview` (or a dedicated helper)
  must run the *same* `imports_service.preview_import` bridge that
  `_commit_bank` uses (without committing) for `kind == "bank_statement"`
  and expose per-row status.
- New preview field on `DocumentPreview` (schemas): `bank_rows_status` is
  overkill — instead put the status **inside** `fields`: for
  `bank_statement`, add a `rows_status` list to the payload
  (`_fields_payload` output), e.g.
  `{date, description, amount, duplicate: bool, errors: List[str]}`
  aligned 1:1 with `fields.rows` (same order/length — assert this in the
  builder; the bridge may drop/reorder nothing today, but guard anyway:
  when lengths differ, emit empty status).
- Keep `BankStatementFields.rows` unchanged (the LLM contract) — the
  status rides alongside via `_fields_payload`.

### Frontend

- `frontend/src/lib/documents.ts`: extend `bankRows()` to also return
  `duplicate: boolean` and `errors: string[]` (default false/[] when the
  payload lacks them — backward compatible). Update `BankRow` type.
- `DocumentUploadCard.tsx`: the bank preview grid gains a **Status**
  column rendering badges ("Duplicate" warning badge; error count via
  TriangleAlert tooltip or a truncated error string). Keep the existing
  three columns.
- Vitest: extend the existing bankRows tests (duplicate flag surfaces,
  errors array passes through, defaults when absent).

## (b) OCR confidence flags via ocrmypdf TSV

`ocrmypdf` supports `sidecar=`/`tsv=` output; per-page confidence lets the
preview flag low-confidence OCR for manual review.

### Backend — `api/services/documents.py`

- `ocr_pdf_pages` gains confidence output: run ocrmypdf with
  `sidecar=f"{dst_path}.tsv"` (ocrmypdf ≥16 supports `sidecar`; the TSV
  format is ocrmypdf's own — parse per-page mean confidence with the csv
  module). Return `(List[str], List[Optional[float]])` — page text +
  per-page mean confidence (None when the TSV is missing/unparseable).
- Update the single caller (`prepare_document_text` PDF branch) and the
  OCR-failure degradation (still `[]` / `[]`).
- New preview warning: when any OCR'd page's mean confidence < 60.0 →
  `"Low OCR confidence (page N: X%) — verify the extracted text."`
  (one warning per low-confidence page, cap at the first 3 to avoid
  noise; X formatted to 1 decimal via Decimal).
- `DocumentPreview` gains `ocr_confidence: Optional[float] = None` —
  the *minimum* per-page mean confidence across OCR'd pages (None when
  not OCR'd). Schemas + TS type mirror.

### Frontend

- `types.ts`: `ocr_confidence: number | null` on `DocumentPreview`.
- `DocumentUploadCard.tsx`: when `preview.source === "pdf-ocr"` and
  `ocr_confidence !== null`, show a small badge next to the source label:
  `"OCR confidence {n}%"` (formatted via a new `formatPercent`-style
  helper or inline — keep money/format conventions; confidence is a
  percentage, not money). The existing warnings alert already carries
  the low-confidence messages.

### Tests

- Backend: fake ocrmypdf module (the existing `_Boom`-style pattern or a
  fake `ocr` function writing a synthetic TSV) → low-confidence page
  produces the warning + `ocr_confidence` set; missing TSV → None + no
  warning. Keep the existing degrade tests green.
- Frontend: no new helper tests needed unless a helper is added.

## (c) Distinct transaction source label for bank-statement rows

Bank-statement PDF rows currently commit with source `"CSV Import"` via
the shared imports path. Give them their own label.

### Backend

- `api/schemas.py`: `ImportCommitRequest` gains
  `source: str = Field(default="CSV Import", max_length=40)` (stripped,
  like account/filename).
- `api/services/imports.py`: `commit_import` uses `payload.source or
  IMPORT_SOURCE` (default path unchanged for the CSV importer).
- `api/services/documents.py::_commit_bank`: pass
  `source="Statement Import"` (or "Bank Statement Import" — pick one,
  max 40 chars; use **"Statement Import"**).
- Tests: a bank-statement commit produces transactions with
  source "Statement Import"; the CSV importer's own commit keeps
  "CSV Import".

### Frontend

- Report grids (Incomes + Payments Report tabs): add a **Source** column
  (`source`, textFormatter, maxWidth 130) to the transaction grids so
  manual vs CSV vs statement rows are distinguishable. `Transaction.source`
  already exists in types.ts.
- No lib changes needed (plain passthrough).

## Verification

```sh
cd frontend && npx tsc --noEmit && npx vitest run && npm run build
cd .. && ma-venv pytest tests/ -q
```

All green (129 backend / 145 frontend baseline).

## Acceptance criteria

1. Bank preview grid shows per-row Duplicate/Error status; bankRows +
   vitest updated; defaults backward compatible.
2. OCR previews expose `ocr_confidence` (min page mean) + low-confidence
   warnings; degrade-safe when the TSV is absent.
3. Bank-statement rows commit with source "Statement Import"; both
   report grids show a Source column; CSV importer unchanged.
4. No `any`, no TODO stubs; money/Decimal untouched.
