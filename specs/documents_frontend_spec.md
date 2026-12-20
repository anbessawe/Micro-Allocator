# §8.2 Document extraction — frontend spec (upload cards + tax section)

Slice 2 of the §8.2 track (backend landed in `58d112a`): W-2/mortgage/bank
upload cards in Settings, the read-only "Employment income & withholding"
section in the Tax Center, and a mortgage summary card in Payments Settings.

## Backend contract (already live)

- `POST /api/documents/preview` — JSON body:
  `{filename: string (1..200), content_type: string (default "text/plain"),
  text?: string (≤400k chars), raw_base64?: string (≤14M), kind?:
  "w2"|"mortgage"|"bank_statement"}` → 200 `DocumentPreview`:
  `{kind, filename, source: "pdf-text-layer"|"pdf-no-text-layer"|"upload-text",
  page_count, duplicate: bool, duplicate_of: string|null, warnings: string[],
  fields: Record<string, unknown>}`; 400 on ValueError/preview errors; 422 on
  bad kind/content-type shapes.
- `POST /api/documents/commit` — same body minus optional `kind` (required
  there: `"w2"|"mortgage"|"bank_statement"`) → 201 `DocumentCommitResult`:
  `{status: "committed", document_id: number|null, imported: number,
  skipped_duplicates: number, warnings: string[]}`.
- `GET /api/documents` → `DocumentImportResponse[]` (newest first):
  `{id, filename, source_sha256, kind, status, warnings: string[], created_at}`.
- `DELETE /api/documents/{id}` → `{"deleted": true}`; 404 when missing.

File reading convention (match `BankImportCard`): browser reads files with
`file.text()` for text uploads; for PDFs read as ArrayBuffer and base64-encode
(`FileReader.readAsDataURL` → strip the `data:*;base64,` prefix, or
`btoa` on a binary string — pick one helper and reuse it). Cap client-side:
10 MB raw, 400,000 chars text; show the same style errors as the CSV card.

## Files

### 1. `frontend/src/types.ts` — append after the calibration types

```ts
/* --------------------- Document extraction ------------------------------ */

export type DocumentKind = "w2" | "mortgage" | "bank_statement";

export interface DocumentPreview {
  kind: DocumentKind;
  filename: string;
  source: "pdf-text-layer" | "pdf-no-text-layer" | "upload-text";
  page_count: number;
  duplicate: boolean;
  duplicate_of: string | null;
  warnings: string[];
  /** Per-kind extraction; money travels as decimal strings. */
  fields: Record<string, unknown>;
}

export interface DocumentCommitResult {
  status: "committed";
  document_id: number | null;
  imported: number;
  skipped_duplicates: number;
  warnings: string[];
}

export interface DocumentImport {
  id: number;
  filename: string;
  source_sha256: string;
  kind: string;
  status: string;
  warnings: string[];
  created_at: string;
}
```

### 2. `frontend/src/lib/documents.ts` (new) + `documents.test.ts`

Pure helpers (vitest coverage):

```ts
export function fileToBase64(file: File): Promise<string>;  // PDF path
export function kindLabel(kind: DocumentKind): string;      // "W-2" / "Mortgage statement" / "Bank statement"
export function w2FieldRows(fields: Record<string, unknown>): Array<{ label: string; value: string }>;
// W-2 display rows: Employer, EIN, Tax year, State, Box 1 Wages … Box 17
// State tax — formatMoney on decimal strings, "—" for null/absent.
export function mortgageFieldRows(fields: Record<string, unknown>): Array<{ label: string; value: string }>;
// Lender, Loan number, Statement date, Due day, Total payment, Principal,
// Interest, Escrow, Remaining balance, Interest rate.
export function bankRows(fields: Record<string, unknown>): Array<{ date: string; description: string; amount: string }>;
export function describeCommit(result: DocumentCommitResult): string;
// "Imported 3 transaction(s), skipped 1 duplicate(s)." / for w2/mortgage:
// "Saved to tax documents." / "Saved mortgage statement."
```

All display formatting reuses `@/lib/format` helpers (`formatMoney`,
`formatDate`). Tests: label mapping, field rows for a synthetic W-2/mortgage
payload (null boxes → "—"), `describeCommit` for all three kinds,
`fileToBase64` via a stubbed FileReader (or skip DOM test and test only the
pure helpers — your call, but at least 4 tests).

### 3. `frontend/src/components/imports/DocumentUploadCard.tsx` (new)

A generic document upload card, prop-driven:

```ts
interface DocumentUploadCardProps {
  title: string;               // e.g. "Import W-2 (PDF or text)"
  description: string;
  kind: DocumentKind;          // forced kind (upload card always knows)
  accept?: string;             // e.g. ".pdf,text/plain,.txt"
  onCommitted?: () => void;    // refresh sibling cards
}
```

Behavior (mirror `BankImportCard` states exactly):

- File input + Preview button. Reads text or base64 per content type
  (PDF → `fileToBase64`, else `file.text()`); client-side size caps with
  friendly errors.
- Preview → `POST /api/documents/preview` with `{filename, content_type,
  text?, raw_base64?, kind}`; renders:
  - duplicate badge ("Matches previously imported 'x'") when
    `preview.duplicate`;
  - warnings list (Alert variant="warning") when non-empty;
  - kind-specific field summary using the `lib/documents` row helpers
    (definition-list style, not AG Grid — these are single documents);
  - Commit button → `POST /api/documents/commit` (same body + kind), then
    toast `describeCommit(result)` and reset; `onCommitted?.()`.
- Loading/empty/error states per convention: LoadingState while previewing,
  ErrorState/Alert on failures with retry, EmptyState never needed here
  (preview always returns fields).
- After commit, reload the shared history list (see §5) via a callback or
  the history card's own `useAsyncData.reload`.

### 4. Placement

- `frontend/src/pages/incomes/IncomesSettingsTab.tsx`: add
  `<DocumentUploadCard kind="w2" title="Import W-2" … />` next to the
  existing `<BankImportCard>` (after it, before RecurringSchedulesCard),
  plus a `<TaxDocumentsHistoryCard />` (see §5) below it.
- `frontend/src/pages/payments/PaymentsSettingsTab.tsx`: add
  `<DocumentUploadCard kind="mortgage" title="Import mortgage statement" … />`
  next to its `<BankImportCard>`.
- `onCommitted` → reload both the history card and (payments) nothing else.

### 5. `TaxDocumentsHistoryCard` (inside DocumentUploadCard.tsx or its own
file — your choice) + `MortgageSummaryCard`

- `TaxDocumentsHistoryCard`: `useAsyncData(() => api.get<DocumentImport[]>("/api/documents"))`
  filtered client-side to `kind === "w2"`; list rows (filename, date via
  `formatDateTime`, warnings count badge, Delete button →
  `DELETE /api/documents/{id}` + reload). Loading/empty/error states; empty
  state title "No W-2s yet".
- `MortgageSummaryCard`: fetch `/api/documents` filtered to
  `kind === "mortgage"`; show the LATEST statement's fields (lender, total
  payment, principal/interest/escrow, remaining balance, rate) as a summary
  card + its audit row with Delete. Place it in **PaymentsSettingsTab**
  above the mortgage upload card. If no mortgage statements: EmptyState
  "No mortgage statements yet".

### 6. Tax Center — read-only W-2 section

`frontend/src/pages/investments/InvestmentsTaxTab.tsx`: after the existing
quarterly table, add a card "Employment income & withholding" listing W-2
tax documents (GET `/api/documents`, kind === "w2", newest first) with:
tax year, issuer, EIN, state, Box 1 wages, Box 2 federal withheld, Box 16/17
state wages/tax (formatMoney), and a total-withholding column (box2 +
box17). No editing (IA: report tabs read-only). Reuse `MoneyTextCell`-style
formatters already in the file. Empty state: "No W-2s uploaded yet — add
one in Incomes Settings." The data shape: `/api/documents` returns audit
rows only (no box values). Two options — pick ONE:
- (a) Simplest: extend `GET /api/documents` is already audit-only, so add a
  tiny backend endpoint `GET /api/tax-documents` returning
  `TaxDocumentResponse[]` (id, tax_year, issuer, ein, state, box1..box17 as
  decimal strings, created_at). **Preferred — do this.** Add
  `TaxDocumentResponse` schema + route in `api/routers/documents.py` (or
  sections) + a test; then the tax tab consumes it directly.
- (b) Frontend-only: reuse audit rows and show filename/date only (weaker).

Do (a): backend endpoint `GET /api/tax-documents` (require_user, newest
first) + `TaxDocumentResponse` schema + one API test; frontend consumes it.

### 7. README + note.md

- README: document routes under Key API routes (`POST /api/documents/preview`,
  `POST /api/documents/commit`, `GET /api/documents`, `DELETE
  /api/documents/{id}`, `GET /api/tax-documents`); a short §8.2 paragraph in
  the Incomes/Payments/Setup sections describing upload cards + tax section;
  migration head mention `0006_document_extraction` where the migration list
  lives.
- note.md: update the §8.5 phased-delivery status (step 2 done except OCR),
  the "Just shipped" line, and the open-questions section if any resolved.

## Verification (all green before finishing)

```sh
cd frontend && npx tsc --noEmit && npx vitest run && npm run build
cd .. && /private/var/folders/rb/phywhcrx2f3bgyzjpvf2p7h00000gn/T/opencode/ma-venv/bin/python -m pytest tests/ -q
```

(existing 108 backend + new tax-documents test; frontend 124 + new documents
tests.)

## Acceptance criteria

1. All four verification commands green.
2. Upload cards render in Incomes Settings (W-2) and Payments Settings
   (mortgage) with preview → warnings/duplicates → commit flow and
   loading/empty/error states.
3. Tax Center shows a read-only "Employment income & withholding" card fed
   by `GET /api/tax-documents`.
4. Mortgage summary card in Payments Settings shows the latest statement.
5. Money stays decimal strings end to end (formatMoney at display only).
6. No `any` in new TS except the `fields: Record<string, unknown>` boundary;
   no TODO stubs.