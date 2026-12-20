/**
 * Pure helpers for the §11.9 mortgage payoff planner: summary copy, grid
 * rows and input validation. Money stays a decimal string end to end.
 */

import type { MortgagePlannerResponse } from "@/types";

export interface PlannerSummaryCopy {
  /** Headline line: the payoff month or the not-paid-off verdict. */
  headline: string;
  /** True when the loan paid off within the horizon. */
  paidOff: boolean;
}

/**
 * Headline copy for the planner result: a paid-off loan names its payoff
 * month; an unfinished horizon says so explicitly (the card renders the
 * truncated schedule plus a warning banner in that case).
 */
export function plannerSummaryCopy(
  result: MortgagePlannerResponse,
): PlannerSummaryCopy {
  if (result.paid_off && result.payoff_month !== null) {
    return {
      headline: `Paid off in ${result.payoff_month} (${result.points.length} month(s)).`,
      paidOff: true,
    };
  }
  return {
    headline: `Not paid off within the ${result.months}-month horizon.`,
    paidOff: false,
  };
}

export interface PlannerPointRow {
  month: string;
  interest: string;
  principal: string;
  extra: string;
  balance: string;
}

/** Flatten the planner points into grid rows (already month-ordered). */
export function plannerPointRows(
  result: MortgagePlannerResponse,
): PlannerPointRow[] {
  return result.points.map((point) => ({
    month: point.month,
    interest: point.interest,
    principal: point.principal,
    extra: point.extra,
    balance: point.balance,
  }));
}

/**
 * Validate the extra-principal input: an empty string means "no extra"
 * (valid, treated as 0); otherwise a non-negative decimal with up to 2
 * decimal places.
 */
export function isValidExtraPrincipal(raw: string): boolean {
  const trimmed = raw.trim();
  if (trimmed === "") return true;
  return /^(0|[1-9]\d*)(\.\d{1,2})?$/.test(trimmed);
}