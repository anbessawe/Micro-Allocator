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

export function DeleteActionCell(params: ICellRendererParams) {
  const context = (params.context ?? {}) as GridActionContext;
  const row = params.data as { id?: number } | null | undefined;
  if (!row || typeof row.id !== "number" || !context.onDelete) return null;
  const busy = context.busyIds?.includes(row.id) ?? false;
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className="h-7 px-2 text-destructive hover:text-destructive"
      disabled={busy}
      aria-label={`Delete record ${row.id}`}
      onClick={() => context.onDelete?.(row.id as number)}
    >
      <Trash2 className="size-3.5" />
      {busy ? "…" : "Delete"}
    </Button>
  );
}

/**
 * Edit action for transaction rows: opens the edit dialog with the row's
 * values pre-filled. Renders nothing (null) when the parent did not wire
 * ``onEdit`` into the grid context — the Payments/Incomes grids do, the
 * read-only grids (monthly series etc.) do not.
 */
export function EditActionCell(params: ICellRendererParams) {
  const context = (params.context ?? {}) as GridActionContext;
  const row = params.data as GridRow | null | undefined;
  if (!row || typeof row.id !== "number" || !context.onEdit) return null;
  const busy = context.busyIds?.includes(row.id) ?? false;
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className="h-7 px-2"
      disabled={busy}
      aria-label={`Edit record ${row.id}`}
      onClick={() => context.onEdit?.(row)}
    >
      <Pencil className="size-3.5" />
      {busy ? "…" : "Edit"}
    </Button>
  );
}

/**
 * Edit action for transfer-ledger rows: opens the transfer edit dialog
 * (sides, legs, note, amount). Renders nothing when the parent did not
 * wire ``onEditTransfer`` into the grid context.
 */
export function EditTransferActionCell(params: ICellRendererParams) {
  const context = (params.context ?? {}) as GridActionContext;
  const row = params.data as GridRow | null | undefined;
  if (!row || typeof row.id !== "number" || !context.onEditTransfer) return null;
  const busy = context.busyIds?.includes(row.id) ?? false;
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className="h-7 px-2"
      disabled={busy}
      aria-label={`Edit transfer ${row.id}`}
      onClick={() => context.onEditTransfer?.(row)}
    >
      <Pencil className="size-3.5" />
      {busy ? "…" : "Edit"}
    </Button>
  );
}
