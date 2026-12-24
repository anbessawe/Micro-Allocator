import type { ICellRendererParams, ValueFormatterParams } from "ag-grid-community";
import { Pencil, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  formatDate,
  formatDateTime,
  formatMoney,
  formatPercent,
  formatQuantity,
  formatSignedMoney,
} from "@/lib/format";

export const moneyFormatter = (params: ValueFormatterParams): string =>
  formatMoney(params.value as string | null);

export const signedMoneyFormatter = (params: ValueFormatterParams): string =>
  formatSignedMoney(params.value as string | null);

export const quantityFormatter = (params: ValueFormatterParams): string =>
  formatQuantity(params.value as string | null);

export const percentFormatter = (params: ValueFormatterParams): string =>
  formatPercent(params.value as string | null);

export const dateFormatter = (params: ValueFormatterParams): string =>
  formatDate(params.value as string | null);

export const dateTimeFormatter = (params: ValueFormatterParams): string =>
  formatDateTime(params.value as string | null);

export const textFormatter = (params: ValueFormatterParams): string => {
  const value = params.value;
  if (value === null || value === undefined || value === "") return "—";
  return String(value);
};

export interface GridActionContext {
  onDelete?: (id: number) => void;
  /** Open the inline edit dialog for the row (Payments/Incomes grids). */
  onEdit?: (row: Record<string, unknown>) => void;
  /** Open the transfer edit dialog (Banking transfer grids). */
  onEditTransfer?: (row: Record<string, unknown>) => void;
  busyIds?: number[];
}

/** One renderable grid row: an ``id`` plus arbitrary fields for editing. */
type GridRow = Record<string, unknown>;

/** A grid row known to carry a numeric ``id`` (the action cells require it). */
type GridRowWithId = GridRow & { id: number };

/**
 * The explicit props the TanStack DataTable passes to the action cells —
 * the same handlers the AG Grid ``context`` carried, one cell at a time.
 * ``row`` may be null/undefined for rows without a numeric ``id``.
 */
export interface ActionCellProps {
  row?: GridRow | null;
  busy?: boolean;
  onDelete?: (id: number) => void;
  onEdit?: (row: GridRowWithId) => void;
  onEditTransfer?: (row: GridRowWithId) => void;
}

/** The shared body of the action cells — both call signatures render this. */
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
 * Delete action for transaction rows. Dual signature: the AG Grid call
 * sites pass ``ICellRendererParams`` (context + data); the TanStack
 * DataTable passes explicit ``ActionCellProps`` (row/busy/onDelete).
 */
export function DeleteActionCell(
  props: ICellRendererParams | ActionCellProps,
): React.ReactElement | null {
  const { row, busy, onDelete } = actionPropsFrom(props);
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
export function EditActionCell(
  props: ICellRendererParams | ActionCellProps,
): React.ReactElement | null {
  const { row, busy, onEdit } = actionPropsFrom(props);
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
export function EditTransferActionCell(
  props: ICellRendererParams | ActionCellProps,
): React.ReactElement | null {
  const { row, busy, onEditTransfer } = actionPropsFrom(props);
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

/** Normalise either call signature into the shared explicit-props shape. */
function actionPropsFrom(
  props: ICellRendererParams | ActionCellProps,
): ActionCellProps {
  if ("context" in props || "data" in props) {
    const params = props as ICellRendererParams;
    const context = ((params.context ?? {}) as GridActionContext) ?? {};
    return {
      row: params.data as GridRow | null | undefined,
      busy:
        typeof (params.data as { id?: number } | null | undefined)?.id ===
          "number" && context.busyIds?.includes(params.data.id as number)
          ? true
          : false,
      onDelete: context.onDelete,
      onEdit: context.onEdit,
      onEditTransfer: context.onEditTransfer,
    };
  }
  return props as ActionCellProps;
}
