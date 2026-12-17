import type { ICellRendererParams, ValueFormatterParams } from "ag-grid-community";
import { Trash2 } from "lucide-react";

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
  busyIds?: number[];
}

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
