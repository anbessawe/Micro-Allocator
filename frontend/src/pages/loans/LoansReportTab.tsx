import { DebtSummaryCard } from "@/components/banking/DebtSummaryCard";

/**
 * The Loans report tab (§12.7zo): the D13 combined debt summary — one row
 * per loan (the latest committed statement per ``(lender, loan_number)``)
 * plus the combined balance/payment totals (moved from the Banking report's
 * mount). Read-only; per-loan payoff planning lives in the Forecast tab and
 * statement management in Settings.
 */
export function LoansReportTab() {
  return <DebtSummaryCard />;
}