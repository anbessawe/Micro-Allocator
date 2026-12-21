import {
  AllCommunityModule,
  ModuleRegistry,
  colorSchemeDark,
  themeQuartz,
  type ColDef,
} from "ag-grid-community";
import { AgGridReact } from "ag-grid-react";

import { cn } from "@/lib/utils";

ModuleRegistry.registerModules([AllCommunityModule]);

const gridTheme = (
  document.documentElement.classList.contains("dark")
    ? themeQuartz.withPart(colorSchemeDark)
    : themeQuartz
).withParams({
  accentColor: "#4f46e5",
  borderRadius: "10px",
  fontFamily: "inherit",
  fontSize: "13px",
});

export interface DataGridProps<T extends object> {
  rowData: T[];
  columnDefs: ColDef<T>[];
  height?: number;
  loading?: boolean;
  emptyMessage?: string;
  className?: string;
  context?: unknown;
  getRowId?: (params: { data: T }, rowIndex?: number) => string;
  onRowClicked?: (params: { data: T }) => void;
}

export function DataGrid<T extends object>({
  rowData,
  columnDefs,
  height = 380,
  loading = false,
  emptyMessage = "No records found.",
  className,
  context,
  getRowId,
  onRowClicked,
}: DataGridProps<T>) {
  return (
    <div
      className={cn("ag-grid-host w-full", className)}
      style={{ height }}
    >
      <AgGridReact<T>
        theme={gridTheme}
        rowData={rowData}
        columnDefs={columnDefs}
        loading={loading}
        context={context}
        getRowId={getRowId}
        onRowClicked={
          onRowClicked === undefined
            ? undefined
            : (event) => {
                if (event.data !== undefined) {
                  onRowClicked({ data: event.data });
                }
              }
        }
        defaultColDef={{
          flex: 1,
          minWidth: 110,
          sortable: true,
          filter: true,
          resizable: true,
        }}
        rowHeight={40}
        pagination
        paginationPageSize={10}
        paginationPageSizeSelector={[10, 25, 50]}
        animateRows
        overlayNoRowsTemplate={`<span class="text-sm text-slate-500">${emptyMessage}</span>`}
        overlayLoadingTemplate={
          '<span class="text-sm text-slate-500">Loading data…</span>'
        }
      />
    </div>
  );
}
