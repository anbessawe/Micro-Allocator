import { CalendarDays, Home, RefreshCw, Trash2, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { MortgagePaymentHistoryTable } from "@/components/mortgage/MortgagePaymentHistoryTable";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { api } from "@/lib/api";
import {
  mortgageScheduleSeed,
  mortgageSummaryRows,
} from "@/lib/documents";
import { formatDateTime, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  MortgageStatement,
  MortgageSuggestion,
  RecurringEntry,
} from "@/types";

/**
 * Latest mortgage statement summary for the Loans settings tab (§12.7zo):
 * the committed statement's money split as a definition list plus its audit
 * row with delete, and a "Seed monthly schedule" button that turns the
 * latest statement into a monthly Mortgage recurring schedule. Empty state
 * when nothing has been imported yet.
 */
export function MortgageSummaryCard({
  onScheduleSeeded,
}: {
  onScheduleSeeded?: () => void;
}) {
  const statements = useAsyncData(
    () => api.get<MortgageStatement[]>("/api/documents/mortgage-statements"),
    [],
  );
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [seedBusy, setSeedBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  async function deleteStatement(target: MortgageStatement) {
    setDeleteBusy(true);
    setActionError(null);
    try {
      // §12.7zg: delete the statement row itself — the audit-row DELETE
      // kept the insert-only table alive forever, so a stale statement
      // could never leave the Payments views.
      await api.delete<{ deleted: boolean }>(
        `/api/documents/mortgage-statements/${target.id}`,
      );
      toast.success("Mortgage statement deleted");
      statements.reload();
    } catch (err) {
      setActionError(safeErrorMessage(err));
    } finally {
      setDeleteBusy(false);
    }
  }

  async function seedMonthlySchedule(target: MortgageStatement) {
    setSeedBusy(true);
    setActionError(null);
    try {
      const suggestion = await api.get<MortgageSuggestion>(
        `/api/documents/mortgage-statements/${target.id}/schedule-suggestion`,
      );
      await api.post<RecurringEntry>("/api/tracker/recurring", {
        kind: suggestion.kind,
        ...mortgageScheduleSeed(suggestion),
      });
      toast.success("Mortgage schedule seeded — edit it in Recurring schedules.");
      onScheduleSeeded?.();
    } catch (err) {
      setActionError(safeErrorMessage(err));
    } finally {
      setSeedBusy(false);
    }
  }

  const latest = (statements.data ?? [])[0] ?? null;
  const summaryRows =
    latest !== null
      ? mortgageSummaryRows({
          lender: latest.lender,
          loan_number: latest.loan_number,
          statement_date: latest.statement_date,
          due_day: latest.due_day,
          total_payment: latest.total_payment,
          principal: latest.principal,
          interest: latest.interest,
          escrow: latest.escrow,
          remaining_balance: latest.remaining_balance,
          interest_rate_percent: latest.interest_rate_percent,
        })
      : [];

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <Home className="size-4" />
            Latest mortgage statement
          </CardTitle>
          <CardDescription>
            The most recently committed statement's payment split and balance,
            straight from extraction.
          </CardDescription>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={statements.reload}
          disabled={statements.loading}
        >
          <RefreshCw
            className={cn("size-3.5", statements.loading && "animate-spin")}
          />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        {statements.loading && !statements.data && (
          <LoadingState label="Loading mortgage statements…" />
        )}
        {statements.error && !statements.data && (
          <ErrorState message={statements.error} onRetry={statements.reload} />
        )}

        {!statements.loading && statements.data && latest === null && (
          <EmptyState
            title="No mortgage statements yet"
            description="Import a mortgage statement in the Imports section and its summary will appear here."
          />
        )}

        {latest !== null && (
          <>
            <dl className="grid gap-x-6 gap-y-1.5 rounded-lg border bg-muted/30 p-3 text-sm sm:grid-cols-2">
              {summaryRows.map((row) => (
                <div
                  key={row.label}
                  className="flex items-baseline justify-between gap-3"
                >
                  <dt className="text-muted-foreground">{row.label}</dt>
                  <dd className="text-right font-medium">{row.value}</dd>
                </div>
              ))}
            </dl>

            {/* §12.7zxk: the committed statement's past-payment history — the
          payment-history breakdown both mortgage statements captured (§slice
          A) but nothing in the mortgage data views rendered. Empty when the
          statement carries none (older commits, or a statement that prints
          no history). */}
      {latest !== null && (
        <MortgagePaymentHistoryTable rows={latest.payments ?? []} />
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/30 p-2">
              <p className="text-xs text-muted-foreground">
                Audit row · {formatDateTime(latest.created_at)} ·{" "}
                <span className="font-mono">
                  {latest.source_sha256.slice(0, 8)}…
                </span>
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void seedMonthlySchedule(latest)}
                  disabled={seedBusy}
                >
                  <CalendarDays className="size-3.5" />
                  {seedBusy ? "Seeding…" : "Seed monthly schedule"}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="text-destructive hover:text-destructive"
                  onClick={() => void deleteStatement(latest)}
                  disabled={deleteBusy}
                >
                  <Trash2 className="size-3.5" />
                  {deleteBusy ? "Deleting…" : "Delete"}
                </Button>
              </div>
            </div>
          </>
        )}

        {actionError && (
          <Alert variant="destructive">
            <TriangleAlert className="size-4" />
            <AlertTitle>Action failed</AlertTitle>
            <AlertDescription>{actionError}</AlertDescription>
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}