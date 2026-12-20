/**
 * Pure helpers for the §11.8 budget-targets slice: display copy for the
 * budget-vs-actual rows and the settings editor's target list. Money stays
 * a decimal string end to end; formatting happens only here and in
 * `@/lib/format`.
 */

import { formatMoney } from "@/lib/format";
import type { BudgetStatusRow } from "@/types";

export interface BudgetRowCopy {
  category: string;
  target: string;
  actual: string;
  /** Signed delta copy, e.g. "+$166.67" / "-$100.00". */
  delta: string;
  over: boolean;
}

/**
 * Display copy for one budget row: the delta is signed so an overrun reads
 * "+$166.67" and an under-budget row "-$100.00" (the raw delta is already
 * a decimal string; the sign comes from its leading character).
 */
export function budgetRowCopy(row: BudgetStatusRow): BudgetRowCopy {
  const delta = row.delta.startsWith("-")
    ? `-${formatMoney(row.delta.slice(1))}`
    : `+${formatMoney(row.delta)}`;
  return {
    category: row.category,
    target: formatMoney(row.target),
    actual: formatMoney(row.actual),
    delta,
    over: row.over,
  };
}

/** Badge copy for the over/under indicator. */
export function budgetOverBadge(over: boolean): string {
  return over ? "Over budget" : "On track";
}

/**
 * Normalise the settings editor's target list: trim keys/values, drop empty
 * entries, and keep insertion order. Used before PUTting the settings so
 * the stored JSON never carries blank keys or stray whitespace.
 */
export function normalizeBudgetTargets(
  targets: Record<string, string>,
): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [rawKey, rawValue] of Object.entries(targets)) {
    const key = rawKey.trim();
    const value = rawValue.trim();
    if (key === "" || value === "") continue;
    out[key] = value;
  }
  return out;
}