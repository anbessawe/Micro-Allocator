import { useState } from "react";

import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import { ProcessedEditDialog } from "@/components/imports/ProcessedEditDialog";
import { ProcessedSuggestionsPanel } from "@/components/imports/ProcessedSuggestionsPanel";
import { RowEditDialog } from "@/components/imports/RowEditDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Pencil, TriangleAlert } from "lucide-react";
import { formatDate, formatSignedMoney } from "@/lib/format";
import {
  categorySourceBadgeVariant,
  categorySourceLabel,
  legLabel,
} from "@/lib/imports";
import { accountDisplayName } from "@/lib/accounts";
import type {
  Account,
  AiCategorySuggestion,
  IncomeSource,
  ProcessedRow,
} from "@/types";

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
  /** §12.7zv: the Enrich half's validated proposals (empty on a fail-safe
   *  error or ``enrich=false``). */
  suggestions?: AiCategorySuggestion[];
  /** §12.7zv: the enrichment's fail-safe error string ("" when clean). */
  suggestError?: string;
  /** §12.7zv: seed one accepted proposal — the parent re-processes after. */
  onAcceptSuggestion?: (suggestion: AiCategorySuggestion) => void;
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

/**
 * §12.7zp: the processed review grid — the dry-run plan's rows with their
 * FINAL derived shape (bucket, account, transfer legs), the plan's
 * summary counts and the multi-select "Edit Selected" dialog. Selection +
 * the dialog are shared by both pipelines (CSV and bank statement); the
 * parent owns the plan's lifecycle (re-sending on an applied edit).
 *
 * §12.7zv adds three review surfaces on top of the plan:
 * - the **Enrich panel** (``ProcessedSuggestionsPanel``) — the process
 *   response's validated category-rule proposals with per-proposal Accept;
 * - the **suggested marker** — a row whose category is a *suggestion*
 *   (``category_source`` ``new``/``fallback``) shows an amber "Suggested"
 *   marker on its Category cell, so the user can spot the unruled rows at a
 *   glance;
 * - the per-row **"Edit row"** action — the row-end Edit button opens the
 *   full-context ``RowEditDialog`` for that one row (the in-cell dropdowns
 *   stay the fast path for single-field changes).
 */
export function ProcessedGrid({
  rows,
  importable,
  duplicates,
  transfersCreated,
  warnings,
  suggestions,
  suggestError,
  onAcceptSuggestion,
  accounts,
  categories,
  sources,
  onEdit,
  rowKeyOf,
  height = 420,
}: ProcessedGridProps) {
  const [selectedKeys, setSelectedKeys] = useState<number[]>([]);
  /** §12.7zv: the row whose full-context Edit dialog is open (null = closed). */
  const [editingRow, setEditingRow] = useState<ProcessedRow | null>(null);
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
      // §12.7zv: the Category cell carries the suggested-vs-resolved
      // marker — a ``new``/``fallback`` source is a SUGGESTION (amber
      // "Suggested" marker); ``bank``/``mapped``/``rule`` are resolved
      // (the provenance badge alone, no marker).
      id: "category",
      header: "Category",
      accessor: (row) => row.category ?? "",
      width: "sm",
      cell: (row) => {
        const suggested =
          row.category_source === "new" || row.category_source === "fallback";
        return (
          <span className="inline-flex items-center gap-1">
            <span>{row.category ?? ""}</span>
            {suggested && (
              <Badge variant={categorySourceBadgeVariant(row.category_source)}>
                Suggested
              </Badge>
            )}
          </span>
        );
      },
    },
    {
      id: "category_source",
      header: "Category source",
      width: "sm",
      cell: (row) => (
        <Badge variant={categorySourceBadgeVariant(row.category_source)}>
          {categorySourceLabel(row.category_source)}
        </Badge>
      ),
    },
    {
      id: "source",
      header: "Source",
      width: "sm",
      cell: (row) =>
        row.source_name === null || row.source_name === undefined || row.source_name === "" ? (
          <span className="text-muted-foreground">—</span>
        ) : (
          row.source_name
        ),
    },
    {
      id: "bucket",
      header: "Bucket",
      accessor: (row) => row.bucket ?? "",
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
    {
      // §12.7zv: the per-row full-context edit action — the row-end Edit
      // button opens the RowEditDialog for this one row.
      id: "edit",
      header: "",
      width: "sm",
      cell: (row) => (
        <Button
          type="button"
          size="sm"
          variant="ghost"
          aria-label={`Edit row ${row.line}`}
          onClick={() => setEditingRow(row)}
        >
          <Pencil className="size-3.5" />
        </Button>
      ),
    },
  ];

  return (
    <div className="space-y-3">
      {(suggestions !== undefined && suggestions.length > 0) ||
      (suggestError !== undefined && suggestError !== "") ||
      onAcceptSuggestion !== undefined ? (
        <ProcessedSuggestionsPanel
          suggestions={suggestions ?? []}
          suggestError={suggestError ?? ""}
          busy={false}
          onAccept={async (suggestion) => {
            onAcceptSuggestion?.(suggestion);
          }}
        />
      ) : null}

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

      {editingRow !== null && (
        <RowEditDialog
          row={editingRow}
          accounts={accounts}
          categories={categories}
          sources={sources}
          onApply={(choice) => {
            onEdit([rowKeyOf(editingRow)], choice);
            setEditingRow(null);
          }}
          onCancel={() => setEditingRow(null)}
        />
      )}
    </div>
  );
}