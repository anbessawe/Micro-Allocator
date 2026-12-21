import { HandCoins, RefreshCw, TriangleAlert } from "lucide-react";

import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { StatCard } from "@/components/common/StatCard";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { api } from "@/lib/api";
import { debtSummaryCopy, loanLabel } from "@/lib/banking";
import { formatMoney, formatPercent } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type { DebtLoanRow, DebtSummaryResponse } from "@/types";

/**
 * The D13 combined debt summary for the Banking report: one row per loan
 * (the latest committed statement per ``(lender, loan_number)``) plus the
 * combined balance/payment totals. Per-loan payoff planning stays in the
 * Payments section's mortgage planner (§11.9); this card is read-only.
 */
export function DebtSummaryCard() {
  const summary = useAsyncData(
    () => api.get<DebtSummaryResponse>("/api/accounts/debt-summary"),
    [],
  );

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <HandCoins className="size-4" />
            Debt summary
          </CardTitle>
          <CardDescription>
            The latest committed statement per loan, plus the combined balance
            and payment across every loan (D13). Payoff scenarios live in the
            Payments mortgage planner.
          </CardDescription>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={summary.reload}
          disabled={summary.loading}
        >
          <RefreshCw
            className={cn("size-3.5", summary.loading && "animate-spin")}
          />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        {summary.loading && !summary.data && (
          <LoadingState label="Loading debt summary…" />
        )}
        {summary.error && !summary.data && (
          <ErrorState message={summary.error} onRetry={summary.reload} />
        )}

        {summary.data && summary.data.loans.length === 0 && (
          <EmptyState
            title="No loans yet"
            description="Import mortgage statements in the Imports section and the combined debt summary will appear here."
          />
        )}

        {summary.data && summary.data.loans.length > 0 && (
          <DebtSummaryBody summary={summary.data} />
        )}
      </CardContent>
    </Card>
  );
}

function DebtSummaryBody({ summary }: { summary: DebtSummaryResponse }) {
  const copy = debtSummaryCopy(summary);
  return (
    <>
      <div className="grid gap-4 sm:grid-cols-3">
        <StatCard
          label="Total remaining"
          value={formatMoney(summary.total_balance)}
        />
        <StatCard
          label="Monthly payment"
          value={formatMoney(summary.total_monthly_payment)}
          hint="Across every loan"
        />
        <StatCard label="Loans" value={String(summary.loan_count)} />
      </div>

      {copy !== "" && (
        <Alert>
          <TriangleAlert className="size-4" />
          <AlertTitle>Combined view</AlertTitle>
          <AlertDescription>{copy}</AlertDescription>
        </Alert>
      )}

      <ul className="grid gap-3 sm:grid-cols-2">
        {summary.loans.map((loan) => (
          <DebtLoanCard key={loan.statement.id} loan={loan} />
        ))}
      </ul>
    </>
  );
}

function DebtLoanCard({ loan }: { loan: DebtLoanRow }) {
  const label = loanLabel(
    loan.statement.lender,
    loan.statement.loan_number,
  );
  const missing =
    loan.remaining_balance === null && loan.monthly_payment === null;
  return (
    <li className="rounded-lg border bg-muted/30 p-3">
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm font-semibold">{label}</p>
        {missing ? (
          <Badge variant="secondary">Incomplete</Badge>
        ) : (
          <Badge variant="outline">
            Statement {loan.statement.statement_date ?? loan.statement.created_at.slice(0, 10)}
          </Badge>
        )}
      </div>
      <dl className="mt-2 space-y-1 text-sm">
        <div className="flex items-baseline justify-between gap-3">
          <dt className="text-muted-foreground">Remaining balance</dt>
          <dd className="font-medium">
            {loan.remaining_balance === null
              ? "Unknown"
              : formatMoney(loan.remaining_balance)}
          </dd>
        </div>
        <div className="flex items-baseline justify-between gap-3">
          <dt className="text-muted-foreground">Monthly payment</dt>
          <dd className="font-medium">
            {loan.monthly_payment === null
              ? "Unknown"
              : formatMoney(loan.monthly_payment)}
          </dd>
        </div>
        <div className="flex items-baseline justify-between gap-3">
          <dt className="text-muted-foreground">Interest rate</dt>
          <dd className="font-medium">
            {loan.interest_rate_percent === null
              ? "Unknown"
              : formatPercent(loan.interest_rate_percent)}
          </dd>
        </div>
      </dl>
    </li>
  );
}