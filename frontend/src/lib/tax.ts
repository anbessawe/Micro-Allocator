/**
 * Pure helpers for the §11.6 tax-hub slice: safe-harbor status copy and
 * the wash-sale calendar's week grouping. Money stays a decimal string end
 * to end; formatting happens only here and in `@/lib/format`.
 */

import type {
  TaxSafeHarbor,
  TaxWashCalendar,
} from "@/types";

export interface SafeHarborStatusBadge {
  /** Badge copy shown on the safe-harbor card. */
  label: string;
  /** Shared ``Badge`` variant for the status. */
  variant: "success" | "warning";
}

/**
 * Map the backend's safe-harbor status to badge copy + variant. ``on_track``
 * reads as a success badge; ``short`` as a warning (the shortfall number is
 * rendered separately by the card).
 */
export function safeHarborStatusBadge(
  status: TaxSafeHarbor["status"],
): SafeHarborStatusBadge {
  return status === "on_track"
    ? { label: "On track", variant: "success" }
    : { label: "Short", variant: "warning" };
}

export interface WashWeekCopy {
  /** Human label for the week (its Monday-anchored start date). */
  label: string;
  lockCount: number;
  activeCount: number;
}

/**
 * Group the calendar's weeks into display copy: one entry per week with the
 * lock counts (active locks are the ones still blocking a repurchase).
 * The backend already sorts weeks ascending, so no re-sorting happens here.
 */
export function washCalendarWeeks(
  data: TaxWashCalendar,
): WashWeekCopy[] {
  return data.weeks.map((week) => ({
    label: `Week of ${week.week_start}`,
    lockCount: week.locks.length,
    activeCount: week.locks.filter((lock) => lock.active).length,
  }));
}