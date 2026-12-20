# §8.2 bank-statement PDF upload placement (spec)

The `bank_statement` extraction path (LLM rows → CSV bridge → imports
preview/commit with dedupe) is fully built and tested, but no upload card is
rendered — §8.2 places bank-statement imports in **Incomes Settings** and
**Payments Settings** next to the CSV importer. This slice wires them in.

## Frontend only

### `frontend/src/pages/incomes/IncomesSettingsTab.tsx`

Add, immediately after the existing `<BankImportCard categories={...} />`:

```tsx
<DocumentUploadCard
  kind="bank_statement"
  title="Import bank statement (PDF or text)"
  description="Upload a bank statement PDF (or paste its text) to extract transactions, review the preview with suggested categories and duplicate flags, then commit them to the ledger."
  onCommitted={() => setDocumentsNonce((value) => value + 1)}
/>
```

(The W-2 card + history card stay where they are; the bank card goes between
`BankImportCard` and the W-2 card.)

### `frontend/src/pages/payments/PaymentsSettingsTab.tsx`

Same pattern after its `<BankImportCard>`:

```tsx
<DocumentUploadCard
  kind="bank_statement"
  title="Import bank statement (PDF or text)"
  description="Upload a bank statement PDF (or paste its text) to extract transactions, review the preview with suggested categories and duplicate flags, then commit them to the ledger."
  onCommitted={() => setDocumentsNonce((value) => value + 1)}
/>
```

### `DocumentUploadCard.tsx` — bank preview polish

The bank preview currently renders a plain `<ul>` of rows. Per the §8.2
design ("Same preview→commit grid, suggested categories, dedupe by hash")
upgrade it to reuse the existing `DataGrid` + column defs pattern from
`BankImportCard`:

- Columns: Date (`dateFormatter`), Description (`textFormatter`), Amount
  (`signedMoneyFormatter`), plus a **Status** badge column:
  - `duplicate` when the row's content hash already exists (the backend
    preview rows carry `duplicate` — but `bankRows()` currently drops it).
  - Extend `lib/documents.ts::bankRows` to also return `duplicate: boolean`
    (read `row.duplicate` from the fields payload; default false) and
    `errors: string[]` (read `row.errors`; default []). The backend
    `BankStatementFields.rows` are `BankRow` (date/description/amount/
    running_balance) — the *fields* payload has no duplicate/errors flags.
    So instead: keep `bankRows` as-is for the display rows, and compute the
    status client-side is NOT possible (no hash). **Decision:** the bank
    preview grid shows Date/Description/Amount only (no status column) —
    the commit result already reports imported/skipped_duplicates, and the
    warnings list carries per-row parse errors. Simpler, no backend change.
    (If a status column is wanted later, the backend BankRow would need
    duplicate/errors fields — note as a follow-up, not this slice.)
- Keep the existing `<ul>` fallback when `bankRows` is empty? No — replace
  the `<ul>` entirely with the DataGrid; the empty message ("No transaction
  rows were found in this statement.") moves to the grid's `emptyMessage`.
- Height ~320, `getRowId` by index, `emptyMessage` preserved.

### `lib/documents.ts` / tests

No helper changes (bankRows unchanged). No new vitest needed unless the
DataGrid swap changes bankRows' contract — it doesn't.

## Backend

No changes (the bridge CSV + imports dedupe already work; the preview
response already carries everything the grid needs).

## Verification

```sh
cd frontend && npx tsc --noEmit && npx vitest run && npm run build
cd .. && ma-venv pytest tests/ -q
```

All green (121 backend / 142 frontend baseline).

## Acceptance criteria

1. Bank-statement upload cards render in Incomes Settings and Payments
   Settings (between the CSV importer and the W-2/mortgage cards).
2. The bank preview renders an AG Grid (date/description/amount) with the
  320px height + empty message preserved; commit reports imported +
   skipped duplicates via the existing toast.
3. No backend changes; no `any`; loading/empty/error states unchanged.