import { ChevronDown, ChevronRight, HandCoins, RefreshCw, TriangleAlert } from "lucide-react";
import { useState } from "react";

import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { StatCard } from "@/components/common/StatCard";
import { MortgageActivityTable } from "@/components/mortgage/MortgageActivityTable";
import { MortgagePaymentHistoryTable } from "@/components/mortgage/MortgagePaymentHistoryTable";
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
import { debtSummaryCopy, loanLabel, paidToDateCopy, payoffEstimateCopy } from "@/lib/banking";
import { formatMoney, formatPercent } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type { DebtLoanRow, DebtSummaryResponse, MortgageActivityResponse } from "@/types";

/**
 * The D13 combined debt summary (now mounted by the Loans section's report
 * tab, §12.7zo): one row per loan (the latest committed statement per
 * ``(lender, loan_number)``) plus the combined balance/payment totals.
 * Per-loan payoff planning stays in the Loans section's mortgage planner
 * (§11.9); this card is read-only.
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
            Loans payoff planner.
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
    loan.statement.loan_type,
  );
  const missing =
    loan.remaining_balance === null && loan.monthly_payment === null;
  const paidCopy = paidToDateCopy(loan);
  const payoffCopy = payoffEstimateCopy(loan);
  const percent =
    loan.percent_paid !== null ? Number(loan.percent_paid) : null;
  // §12.7zxl: the loan's latest statement's past-payment history — the
  // shared table renders nothing on an empty list (an older commit, or a
  // statement that prints no history section).
  const paymentHistory = loan.payments ?? [];
  // §12.7zxn/zxo: the click-to-expand detail (the user's 2026-12-27 ask:
  // the breakdown table is NOT shown inline — clicking the loan row opens
  // the detailed view: the statement's past-payment breakdown + the
  // Transaction Activity ledger).
  const [expanded, setExpanded] = useState(false);
  const hasDetail = paymentHistory.length > 0;
  // The activity lines ride the loan dict (the backend's debt-summary
  // payload); the statement's own ``activity`` is the preview fallback.
  const activityRows: MortgageActivityResponse[] = loan.activity ?? [];
  return (
    <li className="rounded-lg border bg-muted/30 p-3">
      <button
        type="button"
        className="flex w-full items-center justify-between gap-2 text-left"
        aria-expanded={expanded}
        data-testid={`loan-toggle-${loan.statement.id}`}
        onClick={() => setExpanded((open) => !open)}
      >
        <span className="flex items-center gap-1.5 text-sm font-semibold">
          {expanded ? (
            <ChevronDown className="size-3.5 shrink-0" />
          ) : (
            <ChevronRight className="size-3.5 shrink-0" />
          )}
          {label}
        </span>
        {missing ? (
          <Badge variant="secondary">Incomplete</Badge>
        ) : (
          <Badge variant="outline">
            Statement {loan.statement.statement_date ?? loan.statement.created_at.slice(0, 10)}
          </Badge>
        )}
      </button>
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

      {/* §12.7zxn/zxo: the EXPANDED detail — the statement's past-payment
        breakdown (the same table the mortgage data views render, so the
        two can never drift) + the Transaction Activity ledger. The card
        stays collapsed until the user clicks the loan row. */}
      {expanded && hasDetail && (
        <div className="mt-3 space-y-3" data-testid={`loan-detail-${loan.statement.id}`}>
          <MortgagePaymentHistoryTable rows={paymentHistory} />
          <MortgageActivityTable rows={activityRows} />
        </div>
      )}

      {loan.statements_on_record >= 2 && (
        <div className="mt-3 border-t pt-2" data-testid={`paid-to-date-${loan.statement.id}`}>
          <p className="text-xs font-medium text-muted-foreground">
            Paid to date ({loan.statements_on_record} statements)
          </p>
          {percent !== null && (
            <div
              className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-muted"
              role="progressbar"
              aria-label={`Principal paid on ${label}`}
              aria-valuenow={percent}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <div
                className="h-full rounded-full bg-primary"
                style={{ width: `${Math.min(100, Math.max(0, percent))}%` }}
              />
            </div>
          )}
          <dl className="mt-1.5 space-y-1 text-xs">
            <div className="flex items-baseline justify-between gap-3">
              <dt className="text-muted-foreground">Principal paid</dt>
              <dd className="font-medium">{formatMoney(loan.paid_to_date_principal)}</dd>
            </div>
            <div className="flex items-baseline justify-between gap-3">
              <dt className="text-muted-foreground">Interest paid</dt>
              <dd className="font-medium">{formatMoney(loan.paid_to_date_interest)}</dd>
            </div>
            {loan.original_balance !== null && (
              <div className="flex items-baseline justify-between gap-3">
                <dt className="text-muted-foreground">Original balance</dt>
                <dd className="font-medium">{formatMoney(loan.original_balance)}</dd>
              </div>
            )}
          </dl>
          {paidCopy !== "" && (
            <p className="mt-1.5 text-xs text-muted-foreground">{paidCopy}</p>
          )}
          {payoffCopy !== "" && (
            <p className="mt-1 text-xs text-muted-foreground">{payoffCopy}</p>
          )}
          {payoffCopy === "" && loan.remaining_balance !== null && (
            <p className="mt-1 text-xs text-muted-foreground">
              Payoff estimate needs the interest rate.
            </p>
          )}
        </div>
      )}
    </li>
  );
}