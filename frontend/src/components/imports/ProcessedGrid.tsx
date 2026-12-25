import { useState } from "react";

import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import { ProcessedEditDialog } from "@/components/imports/ProcessedEditDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { TriangleAlert } from "lucide-react";
import { formatDate, formatSignedMoney } from "@/lib/format";
import {
  categorySourceBadgeVariant,
  categorySourceLabel,
} from "@/lib/imports";
import { accountDisplayName } from "@/lib/accounts";
import type { Account, IncomeSource, ProcessedRow } from "@/types";

/** The Edit-Selected choice the grid hands the parent (row keys → values). */
export interface ProcessedSelection {
  rows: ProcessedRow[];
}

export interface ProcessedGridProps {
  /** The plan rows (the POST /api/imports|documents/process result). */
  rows: ProcessedRow[];
  /** The plan's summary counts + warnings (the response's own fields). */
  importable: number;
  duplicates: number;
  transfersCreated: number;
  warnings: string[];
  /** The accounts for the Edit-Selected dialog's re-link Select. */
  accounts: Account[];
  /** The category names for the dialog's Category Select. */
  categories: string[];
  /** The income sources for the dialog's Source Select. */
  sources: IncomeSource[];
  /** Apply the dialog's choice (the parent re-sends the rows to
   *  processing so the plan refreshes). */
  onEdit: (
    rowKeys: number[],
    choice: {
      category: string | null;
      accountId: number | null;
      sourceId: number | null;
      leg: "outflow" | "inflow" | "transfer" | null;
    },
  ) => void;
  /** The per-row keys the grid's row checkboxes key on (the parent's
   *  override maps key these). */
  rowKeyOf: (row: ProcessedRow) => number;
  /** The grid's height (the body scrolls). */
  height?: number;
}

function legLabel(leg: ProcessedRow["leg"]): string | null {
  if (leg === "outflow") return "Outflow";
  if (leg === "inflow") return "Inflow";
  if (leg === "transfer") return "Transfer (unpaired)";
  return null;
}

/**
 * §12.7zp: the processed review grid — the dry-run plan's rows with their
 * FINAL derived shape (bucket, account, transfer legs), the plan's
 * summary counts and the multi-select "Edit Selected" dialog. Selection +
 * the dialog are shared by both pipelines (CSV and bank statement); the
 * parent owns the plan's lifecycle (re-sending on an applied edit).
 */
export function ProcessedGrid({
  rows,
  importable,
  duplicates,
  transfersCreated,
  warnings,
  accounts,
  categories,
  sources,
  onEdit,
  rowKeyOf,
  height = 420,
}: ProcessedGridProps) {
  const [selectedKeys, setSelectedKeys] = useState<number[]>([]);
  const selectedRows = rows.filter((row) => selectedKeys.includes(rowKeyOf(row)));

  const columns: DataTableColumn<ProcessedRow>[] = [
    {
      id: "line",
      header: "Line",
      accessor: (row) => row.line,
      width: "sm",
    },
    {
      id: "date",
      header: "Date",
      accessor: (row) => row.date,
      cell: (row) => formatDate(row.date),
      width: "sm",
    },
    {
      id: "description",
      header: "Description",
      accessor: (row) => row.description,
    },
    {
      id: "amount",
      header: "Amount",
      accessor: (row) => row.amount,
      cell: (row) => formatSignedMoney(row.amount),
      width: "sm",
    },
    {
      id: "category",
      header: "Category",
      accessor: (row) => row.category ?? "",
      width: "sm",
    },
    {
      id: "category_source",
      header: "Category source",
      filterable: false,
      width: "sm",
      cell: (row) => (
        <Badge variant={categorySourceBadgeVariant(row.category_source)}>
          {categorySourceLabel(row.category_source)}
        </Badge>
      ),
    },
    {
      id: "bucket",
      header: "Bucket",
      accessor: (row) => row.bucket ?? "",
      filterable: false,
      width: "sm",
      cell: (row) =>
        row.bucket === null ? (
          <span className="text-muted-foreground">untagged</span>
        ) : (
          <Badge variant="secondary">{row.bucket}</Badge>
        ),
    },
    {
      id: "account",
      header: "Account",
      accessor: (row) => row.account?.label ?? "",
      filterable: false,
      width: "sm",
      cell: (row) =>
        row.account === null ? (
          <span className="text-muted-foreground">unbound</span>
        ) : (
          accountDisplayName(row.account)
        ),
    },
    {
      id: "leg",
      header: "Leg",
      accessor: (row) => legLabel(row.leg) ?? "",
      filterable: false,
      width: "sm",
      cell: (row) => {
        const label = legLabel(row.leg);
        if (label === null) {
          return row.leg_partner_line !== null
            ? `↔ line ${row.leg_partner_line}`
            : "—";
        }
        return (
          <Badge variant={row.leg === "transfer" ? "warning" : "outline"}>
            {label}
          </Badge>
        );
      },
    },
    {
      id: "status",
      header: "Status",
      filterable: false,
      width: "sm",
      cell: (row) => {
        if (row.errors.length > 0) {
          return (
            <Badge variant="destructive">
              {row.errors[0]}
            </Badge>
          );
        }
        if (row.duplicate) return <Badge variant="secondary">Duplicate</Badge>;
        return <Badge variant="outline">Ready</Badge>;
      },
    },
  ];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="outline">{importable} importable</Badge>
        {duplicates > 0 && (
          <Badge variant="secondary">{duplicates} duplicate</Badge>
        )}
        {transfersCreated > 0 && (
          <Badge variant="outline">
            {transfersCreated} transfer pair{transfersCreated === 1 ? "" : "s"}
          </Badge>
        )}
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() =>
            setSelectedKeys(
              selectedRows.map((row) => rowKeyOf(row)),
            )
          }
          disabled={selectedRows.length === 0}
        >
          Edit selected{selectedRows.length > 0 ? ` (${selectedRows.length})` : ""}
        </Button>
        {selectedRows.length > 0 && (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={() => setSelectedKeys([])}
          >
            Clear selection
          </Button>
        )}
      </div>

      {warnings.length > 0 && (
        <Alert variant="warning">
          <TriangleAlert className="size-4" />
          <AlertTitle>Processing warnings</AlertTitle>
          <AlertDescription>
            <ul className="list-disc space-y-1 pl-4">
              {warnings.map((warning, index) => (
                <li key={`${index}-${warning}`}>{warning}</li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}

      <DataTable<ProcessedRow>
        data={rows}
        columns={columns}
        height={height}
        editable
        getRowId={(row) => String(rowKeyOf(row))}
        onSelectionChange={(selected) =>
          setSelectedKeys(selected.map((row) => rowKeyOf(row)))
        }
      />

      {selectedRows.length > 0 && (
        <ProcessedEditDialog
          rows={selectedRows}
          accounts={accounts}
          categories={categories}
          sources={sources}
          onApply={(choice) => {
            onEdit(selectedRows.map((row) => rowKeyOf(row)), choice);
            setSelectedKeys([]);
          }}
          onCancel={() => setSelectedKeys([])}
        />
      )}
    </div>
  );
}