import { useState } from "react";

import { HandCoins, Link2, RefreshCw } from "lucide-react";

import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { api } from "@/lib/api";
import { formatMoney, safeErrorMessage } from "@/lib/format";
import { toast } from "sonner";
import { cn } from "@/lib/utils";
import type { LoanReconciliationRow, ReconciliationResponse } from "@/types";

/** §12.7zo: the loan reconciliation grid (moved from the Banking report's
 *  Reconciliation card — the Loans section owns it now). */
const loanColumns: DataTableColumn<LoanReconciliationRow>[] = [
  { id: "description", header: "Schedule", accessor: (row) => row.description },
  { id: "account_label", header: "Account", accessor: (row) => row.account_label },
  { id: "expected_monthly", header: "Expected/mo", accessor: (row) => row.expected_monthly, cell: (row) => formatMoney(row.expected_monthly), width: "sm" },
  { id: "matched", header: "Matched", accessor: (row) => row.matched, width: "sm" },
  { id: "mismatched", header: "Mismatched", accessor: (row) => row.mismatched, width: "sm" },
  { id: "unscheduled", header: "Unscheduled", accessor: (row) => row.unscheduled, width: "sm" },
];

interface LoansReconciliationCardProps {
  /** The shared reconciliation fetch (the Banking report still runs the same
   *  endpoint for deposits/transfers); only the loans section renders here. */
  reconciliation: {
    data: ReconciliationResponse | null | undefined;
    loading: boolean;
    error: string | null;
    reload: () => void;
  };
}

/**
 * The Loans section's reconciliation card (§12.7zo): each payment
 * schedule ASSIGNED to an account, reconciled against that account's
 * transactions over the last 24 months — the schedule's expected
 * amounts, matched/mismatched/unscheduled counts, deterministic (no
 * LLM). The vocabulary contract: "assigned" is the schedule's account
 * STATE (the account it reconciles against); "bind" is the ACTION on
 * imported rows (Banking settings); "Goes to" is a transaction's
 * destination.
 *
 * §12.7zxh: the Auto reconcile button pairs the leftover equal-amount
 * transfer legs the import left unpaired (the checking card payment whose
 * inflow lands on the card's own statement) — a deterministic post-commit
 * match, never an import-time control.
 */
export function LoansReconciliationCard({
  reconciliation,
}: LoansReconciliationCardProps) {
  const data = reconciliation.data;
  /** §12.7zxh: the auto-match request is in flight (the button disables
   *  with it and the toast reports the paired count after). */
  const [autoBusy, setAutoBusy] = useState(false);

  async function autoReconcile() {
    setAutoBusy(true);
    try {
      const result = await api.post<{ paired: number }>(
        "/api/accounts/reconciliation/auto",
      );
      if (result.paired > 0) {
        toast.success(
          `Auto-reconciled ${result.paired} transfer pair${
            result.paired === 1 ? "" : "s"
          }`,
        );
      } else {
        toast("No unpaired legs with matching amounts across accounts.");
      }
      reconciliation.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setAutoBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <HandCoins className="size-4" />
            Loan reconciliation
          </CardTitle>
          <CardDescription>
            Each payment schedule ASSIGNED to an account, reconciled
            against that account's transactions over the last 24 months —
            the schedule's expected amounts vs the account's actual
            outflows, deterministically (no LLM). Matched months landed
            as expected; mismatched months differ; unscheduled months had
            an outflow no schedule predicted. Auto reconcile pairs the
            leftover equal-amount transfer legs across accounts (a card
            payment's outflow with the card statement's inflow).
          </CardDescription>
        </div>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            size="sm"
            onClick={() => void autoReconcile()}
            disabled={autoBusy}
          >
            <Link2 className="size-3.5" />
            {autoBusy ? "Reconciling…" : "Auto reconcile"}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={reconciliation.reload}
            disabled={reconciliation.loading}
          >
            <RefreshCw
              className={cn(
                "size-3.5",
                reconciliation.loading && "animate-spin",
              )}
            />
            Refresh
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {reconciliation.loading && !data && (
          <LoadingState label="Loading loan reconciliation…" />
        )}
        {reconciliation.error && !data && (
          <ErrorState message={reconciliation.error} onRetry={reconciliation.reload} />
        )}
        {data && data.loans.length === 0 && (
          <EmptyState
            title="No payment schedules assigned yet"
            description="Assign a payment schedule to an account in Payments settings to reconcile its months."
          />
        )}
        {data && data.loans.length > 0 && (
          <DataTable<LoanReconciliationRow>
            data={data.loans}
            columns={loanColumns}
            height={Math.min(
              280,
              Math.max(140, 92 + data.loans.length * 40),
            )}
            getRowId={(row) => `${row.account_label}-${row.description}`}
          />
        )}
      </CardContent>
    </Card>
  );
}