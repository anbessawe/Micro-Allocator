# Data-table template — the one grid for every table (spec, §12.7zn)

User (2026-12-24): *"do we have a table template that allows to filter based on
what exist and select and edit multiple rows and change a row cell by clicking
on it selecting from a drop down things that are available and applying it to
multiple areas. if so i want this table to be applied to all tables"* — and
after the AG Grid assessment: *"lets find a better template then."*

## 0. Why not AG Grid (the incumbent)

`components/grid/DataGrid.tsx` wraps **AG Grid Community v34** (`ag-grid-community`
+ `ag-grid-react`, ~1.0 MB chunk — the largest asset in the app). The features
this slice needs are AG Grid **Enterprise** features: checkbox row selection,
cell-range/batch editing. On Community we would hand-roll both against a heavy
theme. MUI X Data Grid needs `@mui/material` as a peer dep (we don't use
Material) and caps free-tier pages/virtualization at 100 rows. Material React
Table is Material-flavored and stale (last release March 2025).

## 1. The chosen template: TanStack Table v9 (headless)

- **License/cost:** MIT, free, no per-developer tier.
- **Size:** ~25 KB min+brotli, feature-based — `tableFeatures()` registers only
  what a grid uses; the rest tree-shakes. v9 is the current major (9.3.x);
  `useTable({ features, data, columns })` replaces v8's `useReactTable`.
- **Design fit:** it is the engine under shadcn/ui's data table, and this app's
  UI *is* shadcn-style primitives (`components/ui/{button,card,select,input,
  label,badge,table…}`). Headless = we render every cell with OUR primitives,
  so the table matches the design system instead of fighting a grid theme.
- **What it gives us for free (state + handlers, UI is ours):**
  - `columnFilteringFeature` + `globalFilteringFeature` — filter by what exists.
  - `rowSelectionFeature` + `actionBarFeature` — multi-select + the action bar.
  - `rowSortingFeature`, `rowPaginationFeature`, `columnVisibilityFeature`.
  - `editingFeatures` / `editableCell()` — in-place cell editing (text/number/
    **select**) with validation on commit.
  - `cellSelectionFeatures` — spreadsheet-style ranges (arrow keys, copy) if we
    ever want them; not in v1.

## 2. The prop contract — `DataTable` (replaces `DataGrid`)

New `frontend/src/components/grid/DataTable.tsx` (+ `.test.tsx`), the same
single-responsibility shape as today's `DataGrid` so call sites migrate 1:1:

```ts
export interface DataTableColumn<T> {
  id: string;
  header: string;
  /** Accessor for a data field; omit for computed/action columns. */
  accessor?: (row: T) => unknown;
  /** Render override — formatters (money/date/percent/text) and action cells. */
  cell?: (row: T) => ReactNode;
  /** In-place editor: a dropdown of these options turns the cell into a Select. */
  edit?: {
    kind: "select" | "text" | "number";
    options?: { value: string; label: string }[];
    /** Commit hook — defaults to the grid's onCellEdit. */
    onCommit?: (row: T, value: string) => void | Promise<void>;
  };
  /** Sort/comparison key (defaults to the accessor value). */
  sortValue?: (row: T) => string | number;
  /** Hide from the default filter menu (action columns etc.). */
  filterable?: boolean;
  /** Hide from the column-visibility menu. */
  hideable?: boolean;
}

export interface DataTableProps<T> {
  data: T[];
  columns: DataTableColumn<T>[];
  /** Stable row key — selection/pagination/editing keep their place by it. */
  getRowId: (row: T) => string;
  height?: number;              // keeps the current card layout contract
  loading?: boolean;            // the States.tsx loading pattern
  emptyMessage?: string;
  error?: string | null;        // ErrorState + retry
  onRetry?: () => void;
  /** Selection + action bar + in-cell editing all on (opt-in per grid). */
  editable?: boolean;
  /** Bulk-apply handler: receives the selected rows + the committed value. */
  onBulkApply?: (rows: T[], columnId: string, value: string) => Promise<void>;
  /** Row-click passthrough (the existing onRowClicked contract). */
  onRowClicked?: (row: T) => void;
  className?: string;
}
```

### Internal features registry (one shared module)

`grid/dataTableFeatures.ts` registers the v9 features every grid needs
(`rowSortingFeature`, `rowPaginationFeature`, `rowSelectionFeature`,
`columnFilteringFeature`, `globalFilteringFeature`, `columnVisibilityFeature`,
`editingFeatures` + the row models + `filterFns`/`sortFns`). A grid that wants
fewer features passes its own list — but the shared registry keeps the 17 call
sites boring.

### Behaviour contract

1. **Filter by what exists** — a filter row under the header: per-column text
   inputs for `filterable` columns + a global search box; enum-ish columns
   (category, account, kind, status) render a `Select` of the DISTINCT values
   present in the data (computed from `data`, memoized) instead of free text.
2. **Multi-select** — a leading checkbox column (header = select-all on the
   filtered page, indeterminate state) + the action bar:
   `"{n} of {total} selected · [Apply …] · Clear"`. Selection survives
   pagination; `getRowId` keeps it stable across reloads.
3. **Click a cell → dropdown** — `editable` grids: clicking an `edit` cell
   swaps in the editor (Radix `Select` for `kind: "select"`, `Input` for
   text/number); commit on select/blur/Enter, `Escape` cancels; invalid values
   flash the error in-place (the shadcn editable-table pattern) and never reach
   the data. Money cells stay read-only displays (Decimal strings — the
   BigInt-cents formatters render them; editing money is a dialog job).
4. **Apply to multiple rows** — the action bar's "Apply" opens a Select of the
   editable columns × their options; committing calls `onBulkApply(selectedRows,
   columnId, value)` once. The parent does the batched `PUT`s (or a bulk
   endpoint — see §4) and reloads; the grid re-renders from the fresh data.
5. **States** — loading (`LoadingState`), empty (`EmptyState`/`emptyMessage`),
   error (`ErrorState` + retry) — the same contract every card has today.
6. **Pagination** — client-side, page sizes 10/25/50 (the current defaults),
   page controls in the footer; selection is per-filtered-row-model.
7. **Accessibility** — real `<table>` semantics, `aria-sort` on sortable
   headers, labelled inputs, keyboard-navigable cells (the existing grid's
   a11y bar).

## 3. Migration map — 34 usages across 17 files

| Tier | Files | What changes |
|---|---|---|
| **A — editable transaction grids** (the slice's payoff) | `pages/payments/PaymentsReportTab.tsx`, `pages/incomes/IncomesReportTab.tsx` | `editable` + selection; Category/Account/Subcategory cells become dropdowns (options from the fetched categories/accounts); bulk-apply → `PUT /transactions/{id}` per row (or the bulk endpoint); the Edit/Delete action cells carry over as `cell` renderers; `TransactionEditDialog` stays the full-edit surface. |
| **B — read-only report grids** | the monthly-series grids (`PaymentsReportTab` month columns, `IncomesReportTab`, `OverallReportTab`, `TaxTab` quarters/years), reconciliation grids (`BankingReportTab` deposits/transfers/loans), forecast grids (`PaymentsForecastTab`, `IncomesForecastTab`, `OverallForecastTab`, `BankingForecastTab`), `CashFlowCalendarCard`, `MortgagePlannerCard`, `IncomeWaterfallCard`, `CategoryBreakdown` | plain `DataTable` (sort/filter/paginate only); `getRowId` + formatters carry over; no `editable`. |
| **C — import preview grids** | `imports/CsvImportItem.tsx`, `imports/DocumentImportItem.tsx` | the per-row override Selects become `edit: { kind: "select" }` cells (the existing override state is the commit hook); `getRowId` = the row `line`. |

`renderers.tsx` survives as the formatter/cell-renderer library (money/date/
percent/text + the action cells) — only its AG Grid `params` signatures change
to the TanStack `cell` contract. `DataGrid.tsx` + its test are deleted when the
last call site migrates; `ag-grid-community`/`ag-grid-react` leave
`package.json` (the 1 MB chunk goes with them).

## 4. Backend — one optional bulk endpoint

`PUT /api/tracker/transactions/bulk` (`TransactionBulkUpdate`: `ids[]`,
`category?`, `account_id?`, `subcategory?`) → the service re-runs the existing
per-row validation (sign/category/account) and returns
`{ updated: int, failed: [{id, detail}] }` so a partial failure surfaces per
row instead of 400-ing the batch. v1 can ship without it (the parent loops
`PUT /transactions/{id}` with `Promise.allSettled`); the endpoint lands with
tier A if the loop proves noisy. No schema change beyond the new request/
response models; no migration.

## 5. Hard rules this slice keeps

- Money stays **Decimal TEXT** end to end — no cell ever parses to float;
  the BigInt-cents formatters (`lib/format.ts`) render display only.
- No new dependency beyond `@tanstack/react-table`; `ag-grid-*` is removed
  only after every call site migrates (one commit per tier keeps the tree
  green between commits).
- Every grid keeps loading/empty/error states; `DataTable` owns them once.
- Synthetic-data tests only; the existing `DataGrid.test.tsx` expectations
  (sorting, filtering, pagination, empty overlay) are ported, not dropped.

## 6. Rollout — two stages, one slice number (§12.7zn)

1. **Stage 1 (the primitive + tier A):** `DataTable` + the feature registry +
   the transaction grids (Payments/Incomes) with selection, dropdown cells and
   bulk-apply; tests for the new behaviours; `DataGrid` still serves tiers
   B/C. Deploy + verify.
2. **Stage 2 (the sweep):** tiers B + C migrate; `renderers.tsx` re-signs;
   `DataGrid` + the ag-grid deps are deleted; CODEBASE.md §4.1 + note.md
   updated in the same commit.

## 7. Open questions (for the user, before stage 1)

1. **Bulk-apply scope** — (a) *recommended:* category + account + subcategory
   only (the fields the grids actually mis-file); (b) also amount/date via the
   dialog; (c) every column editable in-cell.
2. **Bulk endpoint vs. loop** — (a) *recommended:* ship stage 1 with the
   `Promise.allSettled` loop (zero backend), add `PUT /transactions/bulk` in
   stage 2 only if partial failures get noisy; (b) build the endpoint now.
3. **Tier order** — (a) *recommended:* stage 1 = primitive + the two
   transaction grids (visible payoff first), stage 2 = the sweep; (b) do the
   whole sweep in one go.