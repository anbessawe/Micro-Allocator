/**
 * §12.7zn — the ONE table template for every table in the app.
 *
 * A headless TanStack Table v9 grid rendered with the app's own shadcn-style
 * primitives: a select-all/row-checkbox selection column, the GLOBAL search
 * box + the per-column filter Inputs (§12.7zzz17 restored them: the import
 * grid's review flow needs per-column narrowing; the user's 2026-12-25
 * "redundant" call applied to the report grids), sortable headers,
 * client-side pagination (10/25/50 — grids may pass wider ``pageSizes``),
 * and — on `editable` grids — in-place cell editing
 * (click a cell → a dropdown of the column's options) plus a bulk-apply
 * action bar ("{n} selected · [Apply …] · Clear").
 *
 * The contract mirrors the retired AG Grid `DataGrid` (data/columns/getRowId/
 * height/loading/emptyMessage) so call sites migrated 1:1; money stays a
 * Decimal string end to end — this component never parses it, it only renders
 * what the columns' `cell` renderers produce. §12.7zn stage 2: the LAST
 * table in the app — every former `DataGrid`/`ag-grid-*` call site renders
 * this now, and the dependency + `DataGrid.tsx` are deleted.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import {
  createColumnHelper,
  createFilteredRowModel,
  createPaginatedRowModel,
  createSortedRowModel,
  filterFn_includesString,
  globalFilteringFeature,
  rowPaginationFeature,
  rowSelectionFeature,
  rowSortingFeature,
  columnFilteringFeature,
  columnFacetingFeature,
  constructSortFn,
  sortFn_text,
  tableFeatures,
  useTable,
  type ColumnDef,
  type RowData,
  type Table as TanStackTable,
  type Row,
} from "@tanstack/react-table";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { cn } from "@/lib/utils";

/* -------------------------------------------------------------------------- */
/* Feature registry (one shared module — see the spec §2)                       */
/* -------------------------------------------------------------------------- */

/**
 * §12.7zw-next: the shared money-string parser — plain decimals, formatted
 * money (``$1,234.56``), the parenthesized accounting negative
 * (``(6087.02)``) and the trailing-minus form (``-4.50-``); null when the
 * value is not a finite number. Both the numeric-column detector
 * (:func:`numericSample`) and the numeric sortFn's resolver read through
 * this, so a column the detector calls numeric ALWAYS sorts numerically.
 */
function parseNumericValue(value: unknown): number | null {
  if (typeof value === "number") {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value !== "string") return null;
  const text = value.trim();
  if (text === "") return null;
  const bare = text
    .replace(/^\((.*)\)$/, "-$1")
    .replace(/[$, ]/g, "")
    .replace(/-$/, "");
  if (bare === "") return null;
  const parsed = Number(bare);
  return Number.isFinite(parsed) ? parsed : null;
}

/**
 * §12.7zr: the numeric sort — parses the accessor's value through
 * :func:`parseNumericValue`; an unparseable value sorts LAST (NaN last,
 * ascending order otherwise). The built-in registry has no number
 * strategy, so this is constructed through the same ``constructSortFn``
 * contract the built-ins use.
 *
 * §12.7zw-next: the resolver once used a bare ``Number(value)``, which
 * resolved every ``"$88.00"`` money-string to NaN — the comparator then
 * returned 0 for every pair and the rows kept the text order (the user's
 * 2026-12-25 report: the Payments-by-Category table "is not sorting").
 */
const sortFn_number = constructSortFn({
  resolveDataValue: (value: unknown): number =>
    parseNumericValue(value) ?? Number.NaN,
  sort: (left: number, right: number): number => {
    if (Number.isNaN(left) && Number.isNaN(right)) return 0;
    if (Number.isNaN(left)) return 1;
    if (Number.isNaN(right)) return -1;
    return left === right ? 0 : left > right ? 1 : -1;
  },
});

export const dataTableFeatures = tableFeatures({
  columnFilteringFeature,
  columnFacetingFeature,
  globalFilteringFeature,
  rowPaginationFeature,
  rowSelectionFeature,
  rowSortingFeature,
  filteredRowModel: createFilteredRowModel(),
  paginatedRowModel: createPaginatedRowModel(),
  sortedRowModel: createSortedRowModel(),
  filterFns: { includesString: filterFn_includesString },
  sortFns: { text: sortFn_text, number: sortFn_number },
});

export type DataTableFeatures = typeof dataTableFeatures;

/** The internal row type the shared table instance uses. */
type InternalRow = RowData;

/* -------------------------------------------------------------------------- */
/* The column + props contract                                                 */
/* -------------------------------------------------------------------------- */

export interface DataTableSelectOption {
  value: string;
  label: string;
}

/**
 * §12.7zzz6: the in-view grouping contract. When set, the grid body renders
 * GROUP HEADER ROWS (a sticky label row per group + a collapse toggle) over
 * the grouped rows instead of one flat row list. The chrome (search, sort,
 * pagination, selection, editing, bulk-apply) is UNCHANGED — grouping is a
 * render concern, not a row-model concern: the group order follows the
 * rows' current (sorted/filtered) order, so a group's rows keep whatever
 * order the user's sort produced.
 */
export interface DataTableGrouping<T extends RowData> {
  /** The column the group key derives from (its header labels the group). */
  column: { id: string; header: string };
  /** The group key + label for one row (the display text the header shows). */
  keyOf: (row: T) => { key: string; label: string };
  /** Render the groups COLLAPSED (headers only, no rows) at start. */
  collapsed?: boolean;
}

export interface DataTableColumn<T extends RowData> {
  id: string;
  header: string;
  /** Accessor for a data field; omit for computed/action columns. */
  accessor?: (row: T) => unknown;
  /** Render override — formatters (money/date/percent) and action cells. */
  cell?: (row: T) => React.ReactNode;
  /**
   * In-place editor. A `select` cell renders a dropdown of `options` when
   * open; committing calls the column's `onCommit` (or the grid's
   * `onCellEdit`). Money cells stay read-only displays. The editor opens
   * from a DOUBLE-CLICK on the cell (§12.7zw-next: the per-cell pencil
   * retired — the row-end Edit button is the prominent affordance; a single
   * click stays free for selection/row handlers).
   */
  edit?: {
    kind: "select" | "text";
    options?: DataTableSelectOption[];
    onCommit?: (row: T, value: string) => void | Promise<void>;
  };
  /** Column-level default sort direction (the header toggle flips it). */
  sortDesc?: boolean;
  /**
   * §12.7zr: the column's value semantics for sorting. `"number"` parses
   * the accessor's value as a number (missing/unparseable → sorted last);
   * the default is the text sort. Numeric columns also start ASCENDING on
   * the first click (the TanStack auto-sample starts non-string columns
   * descending, which reads backwards for Line/Amount).
   *
   * §12.7zw-next: an UNDECLARED column is auto-detected — when every data
   * value parses as a number (the money-as-decimal-string grids), it sorts
   * numerically without the declaration. The explicit ``sortType`` always
   * wins.
   */
  sortType?: "number" | "text";
  /** Widen this column's cell (a rough flex weight; the grid is table-auto). */
  width?: "sm" | "md" | "lg";
  /**
   * §12.7zs removed the per-column filter Inputs (the global search was
   * the only filter); §12.7zzz17 RESTORES them on the grid header cell —
   * the import grid's review flow narrows per column. This flag keeps the
   * escape hatch: a computed/action column (no accessor) never gets a
   * filter, and a caller can opt out explicitly.
   */
  filterable?: boolean;
}

export interface DataTableProps<T extends RowData> {
  data: T[];
  columns: DataTableColumn<T>[];
  /** Stable row key — selection/pagination/editing keep their place by it. */
  getRowId: (row: T) => string;
  /** The grid's pixel height (the body scrolls; the chrome stays fixed). */
  height?: number;
  loading?: boolean;
  emptyMessage?: string;
  /**
   * §12.7zxk: the rows-per-page options offered in the footer (the default
   * 10/25/50). The all-transactions tab passes the larger set (100/250/500)
   * — a full-ledger view wants whole quarters on screen, not a page at a
   * time. The initial page size stays 10 unless it is absent from the list.
   */
  pageSizes?: number[];
  /** Selection + in-cell editing + the bulk action bar (opt-in per grid). */
  editable?: boolean;
  /** Bulk-apply handler: the selected rows + the committed (columnId, value). */
  onBulkApply?: (rows: T[], columnId: string, value: string) => Promise<void>;
  /** Single-cell commit (the editable fast path); defaults to no-op. */
  onCellEdit?: (row: T, columnId: string, value: string) => Promise<void>;
  onRowClicked?: (row: T) => void;
  /** §12.7zp: the selected rows as they change (the processed grid's
   *  "Edit Selected" dialog feeds off this; selection is opt-in via
   *  ``editable``). Called on every selection change (select-all, per-row
   *  toggles, the bulk-apply reset). */
  onSelectionChange?: (rows: T[]) => void;
  /**
   * §12.7zw-next: the row-end "Edit" button — the prominent affordance
   * beside the per-cell double-click. When set, every rendered row gets a
   * trailing red Edit button whose click calls this with the row (the
   * preview grids use it to open the row's full-context edit dialog).
   */
  onRowEdit?: (row: T) => void;
  /**
   * §12.7zzz6: the in-view grouping — when set, the body renders group
   * header rows (a sticky label + row count + collapse toggle) over the
   * grouped rows. The chrome (search/sort/pagination/selection/edit) is
   * unchanged; the group order follows the rows' current order.
   */
  grouping?: DataTableGrouping<T>;
  className?: string;
}

/* -------------------------------------------------------------------------- */
/* Internals                                                                   */
/* -------------------------------------------------------------------------- */

const PAGE_SIZES = [10, 25, 50] as const;

/** §12.7zxk: the default page sizes when a grid passes no ``pageSizes``. */
const DEFAULT_PAGE_SIZES: readonly number[] = PAGE_SIZES;

/**
 * §12.7zw-next: the numeric-column detector — a column whose accessor
 * values are ALL numeric (plain decimals, ``$1,234.56``, ``(6087.02)``,
 * ``-4.50``) sorts numerically even when the caller never declared
 * ``sortType: "number"``. Every money/date-count column across the report
 * tabs stores money as decimal STRINGS (the strict-decimal convention),
 * so the text sort ordered them lexicographically (``"$88.00"`` >
 * ``"$6,087.02"`` — the user's 2026-12-25 report: the Payments-by-Category
 * table "is not sorting"). The detector reads the accessor's values over
 * the CURRENT data rows, so an empty grid stays text-sorted (no signal).
 * An explicit ``sortType`` always wins.
 */
function numericSample(values: unknown[]): boolean {
  if (values.length === 0) return false;
  return values.every((value) => parseNumericValue(value) !== null);
}

/**
 * Build the internal v9 column defs from our contract. Accessor columns get
 * `helper.accessor` (so the filter/sort machinery reads their values); cells
 * with a `cell` renderer or no accessor become display columns. The helper's
 * variadic `columns()` preserves each column's inferred type.
 */
function internalColumns<T extends RowData>(
  columns: DataTableColumn<T>[],
  data: T[],
): ColumnDef<DataTableFeatures, InternalRow, any>[] {
  const helper = createColumnHelper<DataTableFeatures, InternalRow>();
  return helper.columns(
    columns.map((column) => {
      const accessor = column.accessor;
      const cell = column.cell;
      // §12.7zw-next: an UNDECLARED column sorts numerically when every
      // data value parses as a number (the money-string grids). The
      // explicit ``sortType`` always wins.
      const numeric =
        column.sortType !== undefined
          ? column.sortType === "number"
          : accessor !== undefined &&
            numericSample(data.map((row) => accessor(row)));
      const sortType = numeric ? "number" : "text";
      if (accessor !== undefined) {
        return helper.accessor(
          (row: InternalRow) => accessor(row as T),
          {
            id: column.id,
            header: column.header,
            // §12.7zr: the column's declared value semantics — a numeric
            // column sorts numerically and starts ASCENDING on the first
            // click (the TanStack auto-sample starts non-string columns
            // descending, which reads backwards for Line/Amount); text
            // keeps the old behaviour.
            sortFn: sortType === "number" ? "number" : "text",
            ...(sortType === "number" ? { sortDescFirst: false } : {}),
            ...(column.sortDesc === true ? { sortDescFirst: true } : {}),
            ...(cell !== undefined
              ? {
                  cell: ({ row }: { row: Row<DataTableFeatures, InternalRow> }) =>
                    cell(row.original as T),
                }
              : {}),
          },
        );
      }
      return helper.display({
        id: column.id,
        header: column.header,
        ...(cell !== undefined
          ? {
              cell: ({ row }: { row: Row<DataTableFeatures, InternalRow> }) =>
                cell(row.original as T),
            }
          : {}),
      });
    }),
  ) as ColumnDef<DataTableFeatures, InternalRow, any>[];
}

/**
 * §12.7zzz17: the per-column filter's datalist values — the column's
 * DISTINCT non-empty values over the CURRENT data rows (the user's typed
 * filter can narrow the grid but the datalist always offers the full
 * option set). Computed/action columns (no accessor) have none.
 */
function distinctValues<T extends RowData>(
  data: T[],
  column: DataTableColumn<T>,
): string[] {
  if (column.accessor === undefined) return [];
  const values = new Set<string>();
  for (const row of data) {
    const value = column.accessor(row);
    if (value === null || value === undefined || value === "") continue;
    values.add(String(value));
  }
  return [...values].sort((left, right) => left.localeCompare(right));
}

/** One sortable header cell — the toggle handler lives on the column.
 *  §12.7zs removed the per-column filter Inputs (the global search box on
 *  its own line covered filtering); §12.7zzz17 RESTORES them — the user's
 *  2026-12-29 call: the filter belongs ON the column header, not on a
 *  crowded filter-row line above the grid, and the import review flow
 *  narrows per column. The Input's width matches the column's cell class
 *  so the header stays aligned with the body. */
function SortableHeader<T extends RowData>({
  column,
  table,
  filterInput,
}: {
  column: DataTableColumn<T>;
  table: TanStackTable<DataTableFeatures, InternalRow>;
  /** The header's filter control (null = no filter for this column). */
  filterInput: React.ReactNode;
}) {
  const internal = table.getColumn(column.id);
  const sorted = internal?.getIsSorted() ?? false;
  const canSort = internal?.getCanSort() ?? false;
  const handler = internal?.getToggleSortingHandler();
  // The column's width band — the filter Input matches it so a header with
  // a filter NEVER inflates its column past the band the cells declare
  // (the wrapping the user reported 2026-12-30: a full-width Input forced
  // the body cells to wrap).
  const widthClass =
    column.width === "sm"
      ? "max-w-28"
      : column.width === "lg"
        ? "min-w-48"
        : undefined;
  return (
    <th
      scope="col"
      className={cn(
        "px-2 py-1.5 text-left text-xs font-semibold text-muted-foreground",
        column.width === "sm" && "max-w-28",
        column.width === "lg" && "min-w-48",
      )}
      aria-sort={
        sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : "none"
      }
    >
      {/* §12.7zoo-next (the 2026-12-30 follow-up): the HEADER clamps to
          ONE line like the data cells — a long label ("Financial
          institution", "Imported from") wrapped onto 2 lines inside the
          max-w-28 sm band, and a header without a filter has no
          min-w-0 clamp at all. The sort button + its arrow icon are
          shrink-0 (the arrow never gets squashed); the label truncates
          with the full text in its title attribute. */}
      {canSort && handler !== undefined ? (
        <button
          type="button"
          className="flex w-full items-center gap-1 hover:text-foreground"
          onClick={handler}
          title={column.header}
        >
          <span className="min-w-0 flex-1 truncate">{column.header}</span>
          <span aria-hidden className="shrink-0 text-[10px]">
            {sorted === "asc" ? "▲" : sorted === "desc" ? "▼" : "⇅"}
          </span>
        </button>
      ) : (
        <span className="block truncate" title={column.header}>
          {column.header}
        </span>
      )}
      {filterInput !== null && (
        <div className={cn("mt-1", widthClass)}>{filterInput}</div>
      )}
    </th>
  );
}

/** The row checkbox (select column) — header select-all + per-row toggle. */
function SelectionCell({
  table,
  allSelected,
  someSelected,
  onToggleAll,
}: {
  table: TanStackTable<DataTableFeatures, InternalRow>;
  allSelected: boolean;
  someSelected: boolean;
  onToggleAll: () => void;
}) {
  void table;
  return (
    <th scope="col" className="w-8 px-2 py-1.5">
      <input
        type="checkbox"
        aria-label="Select all rows"
        checked={allSelected}
        ref={(node) => {
          if (node !== null) node.indeterminate = someSelected && !allSelected;
        }}
        onChange={onToggleAll}
        className="size-4"
      />
    </th>
  );
}

/** The in-place cell editor — a Radix Select for `select`, an Input for text. */
function CellEditor<T extends RowData>({
  column,
  value,
  onCommit,
  onCancel,
}: {
  column: DataTableColumn<T>;
  value: string;
  onCommit: (value: string) => void;
  onCancel: () => void;
}) {
  if (column.edit?.kind === "select") {
    const options = column.edit.options ?? [];
    // §12.7zt: the Select is CONTROLLED — the force-open `open` with no
    // `onOpenChange` left it stuck open when the user pressed Escape or
    // clicked away without choosing. Closing without a choice cancels the
    // edit; picking a value commits and closes.
    const [open, setOpen] = useState(true);
    return (
      <Select
        value={value}
        onValueChange={(next) => {
          onCommit(next);
        }}
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          if (!next) onCancel();
        }}
      >
        <SelectTrigger className="h-7 w-full" aria-label={`Edit ${column.header}`}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {options.map((option) => (
            <SelectItem key={option.value} value={option.value}>
              {option.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    );
  }
  return (
    <Input
      className="h-7"
      aria-label={`Edit ${column.header}`}
      defaultValue={value}
      autoFocus
      onBlur={(event) => onCommit(event.target.value)}
      onKeyDown={(event) => {
        if (event.key === "Enter") onCommit(event.currentTarget.value);
        if (event.key === "Escape") onCancel();
      }}
    />
  );
}

/* -------------------------------------------------------------------------- */
/* §12.7zzz6: the grouped-render row components                                */
/* -------------------------------------------------------------------------- */

/**
 * One data row — the flat-grid render extracted from the DataTable body so
 * the grouped render (one header row + the group's rows) reuses the exact
 * same cell markup: the selection checkbox, every column's cell (with the
 * in-place editor), the row-end Edit button. ``rowIndex`` drives the zebra
 * striping — the grouped render passes the row's position WITHIN its group.
 */
function DataTableRow<T extends RowData>({
  row,
  rowIndex,
  columns,
  editable,
  editingCell,
  setEditingCell,
  commitCell,
  onRowClicked,
  onRowEdit,
}: {
  row: Row<DataTableFeatures, InternalRow>;
  rowIndex: number;
  columns: DataTableColumn<T>[];
  editable: boolean;
  editingCell: string | null;
  setEditingCell: (cellKey: string | null) => void;
  commitCell: (row: T, column: DataTableColumn<T>, value: string) => void;
  onRowClicked?: (row: T) => void;
  onRowEdit?: (row: T) => void;
}) {
  const original = row.original as T;
  return (
    <tr
      className={cn(
        "border-t",
        // Zebra striping + hover — the AG Grid theme's reading aid
        // (user, 2026-12-24: the table's background should match the
        // grid's). The grouped render passes the row's position within
        // its group, so the alternation reads per section.
        rowIndex % 2 === 1 && "bg-muted/30",
        "hover:bg-muted/50",
        row.getIsSelected() && "bg-muted/60",
        onRowClicked !== undefined && "cursor-pointer",
      )}
      onClick={
        onRowClicked === undefined ? undefined : () => onRowClicked(original)
      }
    >
      {editable && (
        <td className="w-8 px-2 py-1">
          <input
            type="checkbox"
            aria-label={`Select row ${row.id}`}
            checked={row.getIsSelected()}
            onChange={() => row.toggleSelected()}
            className="size-3.5"
          />
        </td>
      )}
      {columns.map((column) => {
        const cellKey = `${row.id}:${column.id}`;
        const isEditing = editable && editingCell === cellKey;
        const rawValue =
          column.accessor !== undefined ? column.accessor(original) : undefined;
        const value =
          rawValue === null || rawValue === undefined ? "" : String(rawValue);
        return (
          <td
            key={column.id}
            className={cn(
              "px-2 py-1 align-middle",
              column.width === "sm" && "max-w-28",
              column.width === "lg" && "min-w-48",
              editable && column.edit !== undefined && "cursor-pointer",
            )}
            {...(editable &&
            column.edit !== undefined
              ? {
                  // §12.7zw-next: the in-place editor opens from a
                  // DOUBLE-CLICK on the cell — the per-cell pencil retired
                  // (the user's 2026-12-25 call: too many pencils on each
                  // row; the row-end Edit button is the prominent
                  // affordance). A single click stays free for selection /
                  // row handlers.
                  onDoubleClick: () => setEditingCell(cellKey),
                }
              : {})}
          >
            {isEditing && column.edit !== undefined ? (
              <CellEditor
                column={column}
                value={value}
                onCommit={(next) => void commitCell(original, column, next)}
                onCancel={() => setEditingCell(null)}
              />
            ) : (
              <div className="flex items-center gap-1">
                {/* §12.7zoo-next (the 2026-12-30 follow-up): the cell's
                    DATA clamps to ONE line — the header fix (db6c511)
                    stopped the COLUMNS wrapping but every row's text still
                    broke into 2–3 lines ("AUTOPAY CAPITAL ONE"). The
                    wrapper truncates (ellipsis) with the full value on
                    hover for the plain-text cells; the custom renderers
                    (the Account select, Set-goes-to, the badges) manage
                    their own layout inside the same clamp. ``overflow-hidden``
                    makes the clamp REAL — without it table-auto lets a
                    long cell (the w-36 select) inflate the column instead
                    of clamping, and the row still wraps. */}
                <div className="min-w-0 flex-1 overflow-hidden truncate">
                  {column.cell !== undefined ? (
                    column.cell(original)
                  ) : (
                    <span
                      title={value || undefined}
                      className={
                        value === "" ? "text-muted-foreground" : undefined
                      }
                    >
                      {value === "" ? "—" : value}
                    </span>
                  )}
                </div>
              </div>
            )}
          </td>
        );
      })}
      {onRowEdit !== undefined && (
        <td className="px-2 py-1 text-right">
          {/* §12.7zw-next: the row-end Edit button — the prominent
              affordance the user asked for ("a big red button that says
              edit at the end of the row"), beside the per-cell
              double-click. */}
          <Button
            type="button"
            size="sm"
            variant="destructive"
            onClick={() => onRowEdit(original)}
          >
            Edit
          </Button>
        </td>
      )}
    </tr>
  );
}

/**
 * §12.7zzz6: one group header row — the sticky label row over a group's
 * rows: the group's label + its row count + a collapse toggle (the
 * collapsed state hides the group's rows, keeping the header so the user
 * can re-expand). Spans the full table width (one ``td`` with the
 * column-count colspan).
 */
function GroupHeaderRow({
  group,
  columnCount,
  collapsed,
  onToggle,
}: {
  group: { key: string; label: string; rows: Row<DataTableFeatures, InternalRow>[] };
  columnCount: number;
  collapsed: boolean;
  onToggle: () => void;
}) {
  return (
    <tr className="border-t bg-muted/70" data-group-key={group.key}>
      <td
        colSpan={columnCount}
        className="sticky left-0 px-2 py-1.5 text-xs font-semibold"
      >
        <button
          type="button"
          aria-expanded={!collapsed}
          aria-label={`${collapsed ? "Expand" : "Collapse"} ${group.label} (${group.rows.length} ${group.rows.length === 1 ? "row" : "rows"})`}
          className="inline-flex items-center gap-1.5 hover:text-foreground"
          onClick={onToggle}
        >
          <span aria-hidden className="text-[10px]">
            {collapsed ? "▸" : "▾"}
          </span>
          {group.label}
          <span className="font-normal text-muted-foreground">
            · {group.rows.length}{" "}
            {group.rows.length === 1 ? "row" : "rows"}
          </span>
        </button>
      </td>
    </tr>
  );
}

/* -------------------------------------------------------------------------- */
/* The component                                                               */
/* -------------------------------------------------------------------------- */

export function DataTable<T extends RowData>({
  data,
  columns,
  getRowId,
  height = 460,
  loading = false,
  emptyMessage = "No records found.",
  pageSizes,
  editable = false,
  onBulkApply,
  onCellEdit,
  onRowClicked,
  onSelectionChange,
  onRowEdit,
  grouping,
  className,
}: DataTableProps<T>) {
  const sizes =
    pageSizes !== undefined && pageSizes.length > 0
      ? pageSizes
      : DEFAULT_PAGE_SIZES;
  const [pageIndex, setPageIndex] = useState(0);
  const [pageSize, setPageSize] = useState<number>(sizes[0] ?? 10);
  const [globalFilter, setGlobalFilter] = useState("");
  // §12.7zzz17: the per-column filters ride the grid header cells — one
  // {id, value} entry per filtered column (the value is the typed string;
  // the includesString filterFn narrows case-insensitively).
  const [columnFilters, setColumnFilters] = useState<
    { id: string; value: unknown }[]
  >([]);
  const [rowSelection, setRowSelection] = useState<Record<string, true>>({});
  const [sorting, setSorting] = useState<{ id: string; desc: boolean }[]>([]);
  const [editingCell, setEditingCell] = useState<string | null>(null);

  const internal = useMemo(() => internalColumns(columns, data), [columns, data]);

  const table = useTable({
    features: dataTableFeatures,
    data: data as InternalRow[],
    columns: internal as readonly ColumnDef<DataTableFeatures, InternalRow, any>[],
    getRowId: (row: InternalRow) => getRowId(row as T),
    state: {
      pagination: { pageIndex, pageSize },
      columnFilters,
      globalFilter,
      rowSelection,
      sorting,
    },
    onPaginationChange: (updater) => {
      const next =
        typeof updater === "function"
          ? updater({ pageIndex, pageSize })
          : updater;
      setPageIndex(next.pageIndex);
      setPageSize(next.pageSize);
    },
    onColumnFiltersChange: (updater) => {
      setColumnFilters(
        typeof updater === "function" ? updater(columnFilters) : updater,
      );
    },
    onGlobalFilterChange: setGlobalFilter,
    onRowSelectionChange: (updater) => {
      setRowSelection(
        typeof updater === "function" ? updater(rowSelection) : updater,
      );
    },
    onSortingChange: (updater) => {
      setSorting(
        typeof updater === "function" ? updater(sorting) : updater,
      );
    },
  });

  const rows = table.getRowModel().rows;
  /**
   * §12.7zzz6: the in-view grouping — the rows' current (sorted/filtered)
   * order KEPT, bucketed by the grouping's ``keyOf``: one entry per group
   * key in FIRST-APPEARANCE order, each carrying its label + count. The
   * collapsed state is a per-key set (a collapsed group renders its header
   * only). ``null`` when the grid runs ungrouped (the default — every
   * consumer's rows render exactly as before).
   */
  const groups = useMemo(() => {
    if (grouping === undefined) return null;
    const ordered: {
      key: string;
      label: string;
      rows: Row<DataTableFeatures, InternalRow>[];
    }[] = [];
    const byKey = new Map<string, number>();
    for (const row of rows) {
      const { key, label } = grouping.keyOf(row.original as T);
      const index = byKey.get(key);
      if (index === undefined) {
        byKey.set(key, ordered.length);
        ordered.push({ key, label, rows: [row] });
      } else {
        ordered[index].rows.push(row);
      }
    }
    return ordered;
  }, [rows, grouping]);
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(
    () => new Set(grouping?.collapsed === true ? [] : []),
  );
  // Re-seed the collapsed set when the grouping identity changes (a new
  // grouping prop starts from its own ``collapsed`` default).
  const groupingRef = useRef(grouping);
  if (groupingRef.current !== grouping) {
    groupingRef.current = grouping;
    setCollapsedGroups(new Set(grouping?.collapsed === true ? [] : []));
  }
  function toggleGroup(key: string) {
    setCollapsedGroups((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }
  const selectedRows = table
    .getFilteredSelectedRowModel()
    .rows.map((row) => row.original as T);
  /** §12.7zp: the last reported selection's row ids (see the effect). */
  const selectionIdsRef = useRef<string[]>([]);
  const allSelected =
    rows.length > 0 &&
    rows.every((row) => row.getIsSelected());
  const someSelected = rows.some((row) => row.getIsSelected());
  const pageCount = Math.max(1, table.getPageCount());

  /** §12.7zp: report the selection to the parent on every change (the
   *  processed grid's "Edit Selected" dialog feeds off it). The effect
   *  compares the selected ids so a no-op state update never fires a
   *  redundant call. */
  useEffect(() => {
    if (onSelectionChange === undefined) return;
    const currentIds = selectedRows.map((row) =>
      getRowId(row),
    );
    const previousIds = selectionIdsRef.current;
    const same =
      currentIds.length === previousIds.length &&
      currentIds.every((id, index) => id === previousIds[index]);
    if (!same) {
      selectionIdsRef.current = currentIds;
      onSelectionChange(selectedRows);
    }
    // The ref holds the last reported ids; the effect keys off the
    // derived selection, not the rows (the rows' identities are stable
    // through getRowId).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedRows, onSelectionChange]);

  async function commitCell(row: T, column: DataTableColumn<T>, value: string) {
    setEditingCell(null);
    if (column.edit?.onCommit !== undefined) {
      await column.edit.onCommit(row, value);
      return;
    }
    if (onCellEdit !== undefined) await onCellEdit(row, column.id, value);
  }

  async function applyBulk(columnId: string, value: string) {
    if (onBulkApply === undefined || selectedRows.length === 0) return;
    await onBulkApply(selectedRows, columnId, value);
    setRowSelection({});
  }

  const bulkColumns = columns.filter(
    (column) => column.edit !== undefined && column.edit.kind === "select",
  );
  /**
   * 2026-12-30: any active narrowing — the global search OR one of the
   * per-column filters — turns the search line's "Clear" button on; the
   * button resets BOTH (the user's ask: one affordance that clears the
   * filtering). The bulk-apply bar's own "Clear" (selection reset) only
   * appears once a row is selected, so the two never collide.
   */
  const filtering = globalFilter !== "" || columnFilters.length > 0;

  return (
    <div className={cn("w-full space-y-1.5", className)}>
      {loading && (
        <p className="px-1 text-sm text-muted-foreground" role="status">
          Loading…
        </p>
      )}
      {!loading && (
        <>
          {/* Search + bulk-action line — the GLOBAL search is the ONLY
              filter (§12.7zs: the per-column filters are gone — with a
              search present they were redundant). The bulk bar appears
              only once a row is selected (user, 2026-12-24: the
              always-on bar ate the box). */}
          <div className="flex flex-wrap items-center gap-1.5">
            <div className="min-w-36 flex-1">
              <Input
                aria-label="Search all columns"
                placeholder="Search…"
                value={globalFilter}
                onChange={(event) => setGlobalFilter(event.target.value)}
                className="h-7"
              />
            </div>
            {filtering && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7"
                onClick={() => {
                  setGlobalFilter("");
                  setColumnFilters([]);
                }}
              >
                Clear
              </Button>
            )}
            {editable && selectedRows.length > 0 && (
              <>
                <span className="text-xs text-muted-foreground">
                  {selectedRows.length} of {rows.length} selected
                </span>
                {bulkColumns.map((column) => (
                  <Select
                    key={column.id}
                    value=""
                    onValueChange={(value) => void applyBulk(column.id, value)}
                  >
                    <SelectTrigger
                      className="h-7 w-40"
                      aria-label={`Apply ${column.header} to selected`}
                    >
                      <SelectValue placeholder={`Apply ${column.header}…`} />
                    </SelectTrigger>
                    <SelectContent>
                      {(column.edit?.options ?? []).map((option) => (
                        <SelectItem key={option.value} value={option.value}>
                          {option.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                ))}
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-7"
                  onClick={() => setRowSelection({})}
                >
                  Clear
                </Button>
              </>
            )}
          </div>

          {/* The grid body — scrolls inside the fixed height. §12.7zr: the
              chrome (headers + search + pagination) stays rendered when the
              SEARCH matches zero rows — only the body swaps to the empty
              message — so a search that hides every row never takes the
              search box (and its Clear affordance) with it. The chrome
              disappears entirely ONLY when the data itself is empty. */}
          <div
            className="overflow-auto rounded-md border"
            style={{ maxHeight: height }}
          >
            <table className="w-full table-auto border-collapse text-xs">
              <thead className="sticky top-0 bg-muted/60">
                <tr>
                  {editable && (
                    <SelectionCell
                      table={table}
                      allSelected={allSelected}
                      someSelected={someSelected}
                      onToggleAll={() =>
                        setRowSelection(
                          allSelected
                            ? {}
                            : Object.fromEntries(
                                rows.map((row) => [row.id, true as const]),
                              ),
                        )
                      }
                    />
                  )}
                  {columns.map((column) => {
                    const filterable =
                      column.filterable ?? column.accessor !== undefined;
                    if (!filterable) {
                      return (
                        <SortableHeader
                          key={column.id}
                          column={column}
                          table={table}
                          filterInput={null}
                        />
                      );
                    }
                    const values = distinctValues(data, column);
                    const current =
                      columnFilters.find(
                        (filter) => filter.id === column.id,
                      )?.value ?? "";
                    return (
                      <SortableHeader
                        key={column.id}
                        column={column}
                        table={table}
                        filterInput={
                          <>
                            <Input
                              aria-label={`Filter ${column.header}`}
                              placeholder={column.header}
                              value={String(current)}
                              list={values.length > 0 ? `dtl-${column.id}` : undefined}
                              onChange={(event) => {
                                const next = event.target.value;
                                setColumnFilters((prev) => {
                                  const rest = prev.filter(
                                    (filter) => filter.id !== column.id,
                                  );
                                  return next === ""
                                    ? rest
                                    : [...rest, { id: column.id, value: next }];
                                });
                              }}
                              className="h-7 w-24"
                            />
                            {values.length > 0 && (
                              <datalist id={`dtl-${column.id}`}>
                                {values.map((value) => (
                                  <option key={value} value={value} />
                                ))}
                              </datalist>
                            )}
                          </>
                        }
                      />
                    );
                  })}
                  {onRowEdit !== undefined && <th scope="col" className="w-px" />}
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 ? (
                  <tr>
                    <td
                      colSpan={
                        columns.length +
                        (editable ? 1 : 0) +
                        (onRowEdit !== undefined ? 1 : 0)
                      }
                      className="px-2 py-6 text-center text-sm text-muted-foreground"
                    >
                      {emptyMessage}
                    </td>
                  </tr>
                ) : (
                  /* §12.7zzz6: the grouped render — one header row per group
                     (sticky, with the row count + a collapse toggle), then the
                     group's rows (zebra striping keys off the row's position
                     WITHIN its group so the alternation reads per section).
                     Ungrouped (``groups === null``): the flat row list
                     exactly as before. */
                  (groups === null
                    ? rows.map((row, rowIndex) => (
                        <DataTableRow
                          key={row.id}
                          row={row}
                          rowIndex={rowIndex}
                          columns={columns}
                          editable={editable}
                          editingCell={editingCell}
                          setEditingCell={setEditingCell}
                          commitCell={commitCell}
                          onRowClicked={onRowClicked}
                          onRowEdit={onRowEdit}
                        />
                      ))
                    : groups.flatMap((group) => [
                        <GroupHeaderRow
                          key={`group:${group.key}`}
                          group={group}
                          columnCount={
                            columns.length +
                            (editable ? 1 : 0) +
                            (onRowEdit !== undefined ? 1 : 0)
                          }
                          collapsed={collapsedGroups.has(group.key)}
                          onToggle={() => toggleGroup(group.key)}
                        />,
                        ...(collapsedGroups.has(group.key)
                          ? []
                          : group.rows.map((row, rowIndex) => (
                              <DataTableRow
                                key={row.id}
                                row={row}
                                rowIndex={rowIndex}
                                columns={columns}
                                editable={editable}
                                editingCell={editingCell}
                                setEditingCell={setEditingCell}
                                commitCell={commitCell}
                                onRowClicked={onRowClicked}
                                onRowEdit={onRowEdit}
                              />
                            ))),
                      ])
                  )
                )}
              </tbody>
            </table>
          </div>

          {/* Pagination footer — rendered while the grid has chrome (even a
              filtered-empty body keeps it, so the search box stays
              reachable). */}
          <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
            <span>
              {rows.length} of {data.length} rows · page {pageIndex + 1} of{" "}
              {pageCount}
            </span>
            <div className="flex items-center gap-1">
              <Select
                value={String(pageSize)}
                onValueChange={(value) => {
                  setPageSize(Number(value));
                  setPageIndex(0);
                }}
              >
                <SelectTrigger className="h-7 w-24" aria-label="Rows per page">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {sizes.map((size) => (
                    <SelectItem key={size} value={String(size)}>
                      {size} / page
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7"
                disabled={pageIndex === 0}
                onClick={() => setPageIndex((prev) => Math.max(0, prev - 1))}
              >
                Previous
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7"
                disabled={pageIndex >= pageCount - 1}
                onClick={() =>
                  setPageIndex((prev) => Math.min(pageCount - 1, prev + 1))
                }
              >
                Next
              </Button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

/** Re-export for call sites that want the badge pattern in a cell. */
export { Badge };