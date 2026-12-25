import { TrendingUp } from "lucide-react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { DebtSummaryCard } from "@/components/banking/DebtSummaryCard";
import { MortgagePlannerCard } from "@/components/mortgage/MortgagePlannerCard";

/**
 * The Loans forecast tab (§12.7zo): the D13 combined debt summary and the
 * per-loan payoff planner (both moved from the Banking forecast tab's
 * mounts). Read-only; the summary is the latest committed statement per
 * loan, the planner is the deterministic month-by-month amortization.
 */
export function LoansForecastTab() {
  return (
    <div className="space-y-6">
      <Alert>
        <TrendingUp className="size-4" />
        <AlertTitle>How these loans work</AlertTitle>
        <AlertDescription>
          The debt summary is the latest committed statement per
          (lender, loan number) plus the combined balance and payment across
          every loan. The payoff planner runs deterministic Decimal
          amortization month by month — nothing is saved. Import mortgage
          statements in the Imports section to feed both.
        </AlertDescription>
      </Alert>

      <DebtSummaryCard />

      <MortgagePlannerCard />
    </div>
  );
}