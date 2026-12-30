import { formatDate, isNegativeMoneyString } from "@/lib/format";
import type { CashFlowCalendarResponse } from "@/types";

/**
 * Pure display helpers for the Overall cash-flow calendar card. Every
 * function is deterministic — no DOM, no clock reads beyond the window
 * the caller passes.
 */

/**
 * Human description of the lowest-balance statistic. When the low-water
 * mark never dipped below the starting cash, ``lowest_balance_date`` is
 * null and the description says so explicitly instead of showing a date.
 */
export function describeLowestBalance(data: CashFlowCalendarResponse): string {
  if (data.lowest_balance_date === null) {
    return "Lowest point: the starting balance (never dipped below it)";
  }
  return `Lowest point: ${formatDate(data.lowest_balance_date)}`;
}

/**
 * Warning copy for the balance-dip alert, or ``null`` when the projected
 * balance never goes below zero. The alert only fires on a negative
 * low-water mark; dates are rendered in a readable format.
 */
export function lowestBalanceAlert(
  data: CashFlowCalendarResponse,
): string | null {
  if (!isNegativeMoneyString(data.lowest_balance)) return null;
  const where =
    data.lowest_balance_date !== null
      ? ` on ${formatDate(data.lowest_balance_date)}`
      : " at the start";
  return `Projected cash dips below zero${where}. Increase starting cash or trim scheduled payments to keep the runway positive.`;
}

/**
 * Human summary of the calendar horizon, used as the card description so
 * users can see exactly which schedules and months are included.
 */
export function describeCalendarScope(data: CashFlowCalendarResponse): string {
  return `Next ${data.months} month${data.months === 1 ? "" : "s"} · ${data.entries.length} scheduled entr${data.entries.length === 1 ? "y" : "ies"} · running balance from starting cash`;
}