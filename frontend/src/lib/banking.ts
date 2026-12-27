import type {
  BankingForecastCurve,
  CashPositionRow,
  DebtLoanRow,
  DebtSummaryResponse,
} from "@/types";

/**
 * S5 banking-forecast helpers (architecturalnotes.md §5.5, D6/D13). Pure
 * functions only — the Banking forecast tab composes them with the API
 * layer. Money stays a decimal string end to end.
 */

/** One series fed to the balance-curve chart. */
export interface BalanceCurveSeries {
  key: string;
  label: string;
  /** History months (``YYYY-MM``), ascending. */
  months: string[];
  /** Historical balances, aligned with ``months``. */
  history: string[];
  /** Projected balances, aligned with the projection months. */
  projection: string[];
  /** Projection month labels (``YYYY-MM``), ascending. */
  projectionMonths: string[];
}

/**
 * Flatten the forecast response into chart series: one series per account
 * with a combined month axis (history + projection). Accounts keep their
 * server order; empty curves are omitted.
 */
export function balanceCurveSeries(
  curves: BankingForecastCurve[],
): BalanceCurveSeries[] {
  return curves
    .filter((curve) => curve.history.length > 0 || curve.projection.length > 0)
    .map((curve) => ({
      key: `account_${curve.account.id}`,
      label: curve.account.label,
      months: curve.history.map((point) => point.month),
      history: curve.history.map((point) => point.balance),
      projection: curve.projection.map((point) => point.balance),
      projectionMonths: curve.projection.map((point) => point.month),
    }));
}

/**
 * The combined month axis for the chart: the history months followed by
 * the projection months (the longest curve wins; shorter curves pad with
 * empty strings so the SVG paths stay aligned).
 */
export function combinedMonthAxis(
  series: BalanceCurveSeries[],
): { months: string[]; historyLength: number } {
  const months: string[] = [];
  let historyLength = 0;
  for (const item of series) {
    if (item.months.length > historyLength) {
      historyLength = item.months.length;
    }
    for (const month of item.months) {
      if (!months.includes(month)) months.push(month);
    }
    for (const month of item.projectionMonths) {
      if (!months.includes(month)) months.push(month);
    }
  }
  // Sort the union chronologically (YYYY-MM labels sort lexically).
  months.sort();
  return { months, historyLength };
}

/**
 * Per-series padded value arrays over the combined axis: history values
 * padded with "" before the history window, projection values padded with
 * "" after. The chart renders "" as a gap (no point).
 */
export function paddedSeriesValues(
  series: BalanceCurveSeries[],
  axis: { months: string[]; historyLength: number },
): { key: string; label: string; values: (string | null)[] }[] {
  const indexByMonth = new Map(axis.months.map((month, index) => [month, index]));
  return series.map((item) => {
    const values: (string | null)[] = axis.months.map(() => null);
    item.months.forEach((month, index) => {
      const axisIndex = indexByMonth.get(month);
      if (axisIndex !== undefined) values[axisIndex] = item.history[index];
    });
    item.projectionMonths.forEach((month, index) => {
      const axisIndex = indexByMonth.get(month);
      if (axisIndex !== undefined) values[axisIndex] = item.projection[index];
    });
    return { key: item.key, label: item.label, values };
  });
}

/**
 * Debt-summary display copy (D13): the combined totals line. Returns ""
 * when there are no loans.
 */
export function debtSummaryCopy(summary: DebtSummaryResponse): string {
  if (summary.loan_count === 0) return "";
  const loans = summary.loan_count === 1 ? "1 loan" : `${summary.loan_count} loans`;
  return `${loans} · ${summary.total_balance} remaining · ${summary.total_monthly_payment}/mo`;
}

/**
 * Slice C — the paid-to-date line for one loan. Returns "" when the loan
 * has no statement history (a single statement carries no paydown data).
 * With history: ``"<principal> principal · <interest> interest paid ·
 * <percent>% of <original> original"``.
 */
export function paidToDateCopy(loan: DebtLoanRow): string {
  if (loan.statements_on_record < 2) return "";
  const percent =
    loan.percent_paid !== null ? ` · ${loan.percent_paid}% of ${loan.original_balance ?? "—"}` : "";
  return `${loan.paid_to_date_principal} principal · ${loan.paid_to_date_interest} interest paid${percent}`;
}

/**
 * Slice C — the payoff estimate line for one loan, or "" when the planner
 * could not run (no rate / no positive balance or payment).
 */
export function payoffEstimateCopy(loan: DebtLoanRow): string {
  if (loan.payoff_month === null || loan.interest_remaining === null) return "";
  return `On track to pay off ${loan.payoff_month} · ${loan.interest_remaining} interest remaining`;
}

/**
 * The per-loan display label (D13): ``"<lender> <loan_number>"`` trimmed,
 * falling back to "Mortgage" when both are blank. §12.7zpq (slice B):
 * an optional ``loanType`` names the loan family — a non-mortgage loan
 * whose lender/number are both blank reads as its family ("Auto Loan")
 * instead of mislabeling as a mortgage.
 */
export function loanLabel(
  lender: string,
  loanNumber: string,
  loanType?: string,
): string {
  const parts = [lender.trim(), loanNumber.trim()].filter((part) => part !== "");
  if (parts.length > 0) return parts.join(" ");
  const family: Record<string, string> = {
    auto: "Auto Loan",
    student: "Student Loan",
    card: "Card Loan",
  };
  return family[loanType ?? "mortgage"] ?? "Mortgage";
}
/**
 * Slice A (§12.7l) balance helpers — pure functions for the cash view.
 *
 * ``balanceAsOfCopy`` turns a stored ``(balance, balance_as_of)`` pair into
 * the per-account caption; ``recordedBalanceCount`` counts the rows that
 * actually carry a balance. Money stays a decimal string end to end.
 */

/** The caption for one account's stored balance, or "" when unrecorded. */
export function balanceAsOfCopy(
  balance: string | null,
  balanceAsOf: string | null,
): string {
  if (balance === null) return "";
  if (balanceAsOf === null) return `Balance ${balance} · no date recorded`;
  return `Balance ${balance} · as of ${balanceAsOf}`;
}

/** How many cash-position rows carry a recorded balance. */
export function recordedBalanceCount(rows: CashPositionRow[]): number {
  return rows.filter((row) => row.balance !== null).length;
}
