/**
 * §12.7zn — the ONE table template for every table in the app.
 *
 * A headless TanStack Table v9 grid rendered with the app's own shadcn-style
 * primitives: a select-all/row-checkbox selection column, a filter row (per
 * column + a global search, with enum columns offering the DISTINCT values
 * present in the data), sortable headers, client-side pagination (10/25/50),
 * and — on `editable` grids — in-place cell editing (click a cell → a dropdown
 * of the column's options) plus a bulk-apply action bar ("{n} selected ·
 * [Apply …] · Clear").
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
  sortFns: { text: sortFn_text },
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

export interface DataTableColumn<T extends RowData> {
  id: string;
  header: string;
  /** Accessor for a data field; omit for computed/action columns. */
  accessor?: (row: T) => unknown;
  /** Render override — formatters (money/date/percent) and action cells. */
  cell?: (row: T) => React.ReactNode;
  /**
   * In-place editor. A `select` cell renders a dropdown of `options` on
   * click; committing calls the column's `onCommit` (or the grid's
   * `onCellEdit`). Money cells stay read-only displays.
   */
  edit?: {
    kind: "select" | "text";
    options?: DataTableSelectOption[];
    onCommit?: (row: T, value: string) => void | Promise<void>;
  };
  /** Column-level default sort direction (the header toggle flips it). */
  sortDesc?: boolean;
  /** Hide from the filter row (action columns etc.). Default: true when no accessor. */
  filterable?: boolean;
  /** Widen this column's cell (a rough flex weight; the grid is table-auto). */
  width?: "sm" | "md" | "lg";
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
  className?: string;
}

/* -------------------------------------------------------------------------- */
/* Internals                                                                   */
/* -------------------------------------------------------------------------- */

const PAGE_SIZES = [10, 25, 50] as const;

/**
 * Build the internal v9 column defs from our contract. Accessor columns get
 * `helper.accessor` (so the filter/sort machinery reads their values); cells
 * with a `cell` renderer or no accessor become display columns. The helper's
 * variadic `columns()` preserves each column's inferred type.
 */
function internalColumns<T extends RowData>(
  columns: DataTableColumn<T>[],
): ColumnDef<DataTableFeatures, InternalRow, any>[] {
  const helper = createColumnHelper<DataTableFeatures, InternalRow>();
  return helper.columns(
    columns.map((column) => {
      const accessor = column.accessor;
      const cell = column.cell;
      if (accessor !== undefined) {
        return helper.accessor(
          (row: InternalRow) => accessor(row as T),
          {
            id: column.id,
            header: column.header,
            sortFn: "text",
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

/** The distinct values present in the data for an enum-ish column. */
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

/** One sortable header cell — the toggle handler lives on the column. */
function SortableHeader<T extends RowData>({
  column,
  table,
}: {
  column: DataTableColumn<T>;
  table: TanStackTable<DataTableFeatures, InternalRow>;
}) {
  const internal = table.getColumn(column.id);
  const sorted = internal?.getIsSorted() ?? false;
  const canSort = internal?.getCanSort() ?? false;
  const handler = internal?.getToggleSortingHandler();
  return (
    <th
      scope="col"
      className="px-2 py-1.5 text-left text-xs font-semibold text-muted-foreground"
      aria-sort={
        sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : "none"
      }
    >
      {canSort && handler !== undefined ? (
        <button
          type="button"
          className="inline-flex items-center gap-1 hover:text-foreground"
          onClick={handler}
        >
          {column.header}
          <span aria-hidden className="text-[10px]">
            {sorted === "asc" ? "▲" : sorted === "desc" ? "▼" : "⇅"}
          </span>
        </button>
      ) : (
        column.header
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
    return (
      <Select
        value={value}
        onValueChange={(next) => {
          onCommit(next);
        }}
        open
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
/* The component                                                               */
/* -------------------------------------------------------------------------- */

export function DataTable<T extends RowData>({
  data,
  columns,
  getRowId,
  height = 460,
  loading = false,
  emptyMessage = "No records found.",
  editable = false,
  onBulkApply,
  onCellEdit,
  onRowClicked,
  onSelectionChange,
  className,
}: DataTableProps<T>) {
  const [pageIndex, setPageIndex] = useState(0);
  const [pageSize, setPageSize] = useState<number>(10);
  const [columnFilters, setColumnFilters] = useState<
    { id: string; value: unknown }[]
  >([]);
  const [globalFilter, setGlobalFilter] = useState("");
  const [rowSelection, setRowSelection] = useState<Record<string, true>>({});
  const [sorting, setSorting] = useState<{ id: string; desc: boolean }[]>([]);
  const [editingCell, setEditingCell] = useState<string | null>(null);

  const internal = useMemo(() => internalColumns(columns), [columns]);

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

  const filterableColumns = columns.filter(
    (column) => (column.filterable ?? column.accessor !== undefined),
  );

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

  return (
    <div className={cn("w-full space-y-1.5", className)}>
      {loading && (
        <p className="px-1 text-sm text-muted-foreground" role="status">
          Loading…
        </p>
      )}
      {!loading && rows.length === 0 && (
        <p className="px-1 py-6 text-center text-sm text-muted-foreground">
          {emptyMessage}
        </p>
      )}
      {!loading && rows.length > 0 && (
        <>
          {/* Filter row: global search + per-column inputs / enum selects —
              ONE compact line (h-7 inputs) so the rows keep the box. */}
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
            {filterableColumns.map((column) => {
              const values = distinctValues(data, column);
              const current =
                columnFilters.find((filter) => filter.id === column.id)?.value ?? "";
              return (
                <div key={column.id} className="w-32">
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
                    className="h-7"
                  />
                  {values.length > 0 && (
                    <datalist id={`dtl-${column.id}`}>
                      {values.map((value) => (
                        <option key={value} value={value} />
                      ))}
                    </datalist>
                  )}
                </div>
              );
            })}
          </div>

          {/* Bulk action bar (editable grids only) — appears ONLY once a
              row is selected, so an untouched grid spends zero vertical
              space on it (user, 2026-12-24: the always-on bar ate the box). */}
          {editable && selectedRows.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 rounded-md border bg-muted/40 px-2 py-1">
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
            </div>
          )}

          {/* The grid body — scrolls inside the fixed height. */}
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
                  {columns.map((column) => (
                    <SortableHeader key={column.id} column={column} table={table} />
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row, rowIndex) => {
                  const original = row.original as T;
                  return (
                    <tr
                      key={row.id}
                      className={cn(
                        "border-t",
                        // Zebra striping + hover — the AG Grid theme's
                        // reading aid (user, 2026-12-24: the table's
                        // background should match the grid's).
                        rowIndex % 2 === 1 && "bg-muted/30",
                        "hover:bg-muted/50",
                        row.getIsSelected() && "bg-muted/60",
                        onRowClicked !== undefined && "cursor-pointer",
                      )}
                      onClick={
                        onRowClicked === undefined
                          ? undefined
                          : () => onRowClicked(original)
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
                          column.accessor !== undefined
                            ? column.accessor(original)
                            : undefined;
                        const value =
                          rawValue === null || rawValue === undefined
                            ? ""
                            : String(rawValue);
                        return (
                          <td
                            key={column.id}
                            className={cn(
                              "px-2 py-1 align-middle",
                              column.width === "sm" && "max-w-28",
                              column.width === "lg" && "min-w-48",
                            )}
                            onClick={
                              column.edit !== undefined && !isEditing
                                ? () => setEditingCell(cellKey)
                                : undefined
                            }
                          >
                            {isEditing && column.edit !== undefined ? (
                              <CellEditor
                                column={column}
                                value={value}
                                onCommit={(next) => void commitCell(original, column, next)}
                                onCancel={() => setEditingCell(null)}
                              />
                            ) : column.cell !== undefined ? (
                              column.cell(original)
                            ) : (
                              <span className={value === "" ? "text-muted-foreground" : undefined}>
                                {value === "" ? "—" : value}
                              </span>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Pagination footer. */}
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
                  {PAGE_SIZES.map((size) => (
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