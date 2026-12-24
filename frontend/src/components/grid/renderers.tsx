import { Pencil, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";

/**
 * §12.7zn stage 2: the grid action cells — the ONLY thing this file keeps
 * after the sweep. Every call site renders the TanStack ``DataTable`` now,
 * so the cells take EXPLICIT props (``row``/``busy``/handlers) only; the
 * AG Grid dual signature (``ICellRendererParams`` + ``GridActionContext``)
 * and the ``valueFormatter`` library were deleted with the last
 * ``DataGrid``/``ag-grid-*`` call sites.
 */

/** One renderable grid row: an ``id`` plus arbitrary fields for editing. */
type GridRow = Record<string, unknown>;

/** A grid row known to carry a numeric ``id`` (the action cells require it). */
type GridRowWithId = GridRow & { id: number };

/**
 * The explicit props the TanStack DataTable passes to the action cells.
 * ``row`` may be null/undefined for rows without a numeric ``id``.
 */
export interface ActionCellProps {
  row?: GridRow | null;
  busy?: boolean;
  onDelete?: (id: number) => void;
  onEdit?: (row: GridRowWithId) => void;
  onEditTransfer?: (row: GridRowWithId) => void;
}

/** The shared body of the action cells — both call sites render this. */
function ActionCellBody({
  row,
  busy,
  onEdit,
  onDelete,
  onEditTransfer,
  variant,
  ariaPrefix,
}: ActionCellProps & {
  variant: "edit" | "delete";
  ariaPrefix: string;
}) {
  const rawId = row?.id;
  const rowId = typeof rawId === "number" ? rawId : undefined;
  const editHandler =
    variant === "edit" ? (onEdit !== undefined ? onEdit : onEditTransfer) : undefined;
  const deleteHandler = variant === "delete" ? onDelete : undefined;
  if (rowId === undefined) return null;
  if (variant === "edit" && editHandler === undefined) return null;
  if (variant === "delete" && deleteHandler === undefined) return null;
  const withId = row as GridRowWithId;
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className={
        variant === "delete"
          ? "h-7 px-2 text-destructive hover:text-destructive"
          : "h-7 px-2"
      }
      disabled={busy ?? false}
      aria-label={`${ariaPrefix} ${rowId}`}
      onClick={() => {
        if (editHandler !== undefined) editHandler(withId);
        else if (deleteHandler !== undefined) deleteHandler(withId.id);
      }}
    >
      {variant === "edit" ? (
        <Pencil className="size-3.5" />
      ) : (
        <Trash2 className="size-3.5" />
      )}
      {busy ? "…" : variant === "edit" ? "Edit" : "Delete"}
    </Button>
  );
}

/**
 * Delete action for transaction rows.
 */
export function DeleteActionCell(props: ActionCellProps): React.ReactElement | null {
  const { row, busy, onDelete } = props;
  return (
    <ActionCellBody
      row={row}
      busy={busy}
      onDelete={onDelete}
      variant="delete"
      ariaPrefix="Delete record"
    />
  );
}

/**
 * Edit action for transaction rows: opens the edit dialog with the row's
 * values pre-filled. Renders nothing when no edit handler is wired — the
 * Payments/Incomes grids do, the read-only grids (monthly series etc.) do not.
 */
export function EditActionCell(props: ActionCellProps): React.ReactElement | null {
  const { row, busy, onEdit } = props;
  return (
    <ActionCellBody
      row={row}
      busy={busy}
      onEdit={onEdit}
      variant="edit"
      ariaPrefix="Edit record"
    />
  );
}

/**
 * Edit action for transfer-ledger rows: opens the transfer edit dialog
 * (sides, legs, note, amount). Renders nothing when no handler is wired.
 */
export function EditTransferActionCell(props: ActionCellProps): React.ReactElement | null {
  const { row, busy, onEditTransfer } = props;
  return (
    <ActionCellBody
      row={row}
      busy={busy}
      onEditTransfer={onEditTransfer}
      variant="edit"
      ariaPrefix="Edit transfer"
    />
  );
}