import { Landmark, RefreshCw } from "lucide-react";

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
import { accountKindLabel } from "@/lib/accounts";
import { balanceAsOfCopy, recordedBalanceCount } from "@/lib/banking";
import { formatDate, formatMoney } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type { CashPositionResponse } from "@/types";

/**
 * The true cash view (Slice A / §12.7l): one row per asset account with
 * its stored balance (statement-derived or manually recorded), the total
 * across the recorded balances, and the suggested starting cash the
 * Overall settings can adopt. Read-only — recording balances happens in
 * Banking settings and through statement imports.
 */
export function CashPositionCard() {
  const cash = useAsyncData<CashPositionResponse>(
    () => api.get<CashPositionResponse>("/api/accounts/cash"),
    [],
  );
  const data = cash.data;

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <Landmark className="size-4" />
            Cash position
          </CardTitle>
          <CardDescription>
            What&apos;s actually in the bank: each asset account&apos;s stored
            balance from the latest statement import or a manual entry. Record
            balances in Banking settings.
          </CardDescription>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={cash.reload}
          disabled={cash.loading}
        >
          <RefreshCw
            className={cn("size-3.5", cash.loading && "animate-spin")}
          />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        {cash.loading && !data && <LoadingState label="Loading cash position…" />}
        {cash.error && !data && (
          <ErrorState message={cash.error} onRetry={cash.reload} />
        )}

        {data && data.rows.length === 0 && (
          <EmptyState
            title="No asset accounts yet"
            description="Create accounts in Banking settings, or import a bank statement — the commit stores each statement's ending balance automatically."
          />
        )}

        {data && data.rows.length > 0 && (
          <>
            <div className="grid gap-4 sm:grid-cols-3">
              <StatCard
                label="Recorded cash"
                value={formatMoney(data.total)}
                icon={<Landmark className="size-4" />}
                tone={data.total.startsWith("-") ? "negative" : "positive"}
                hint={`${recordedBalanceCount(data.rows)} of ${data.rows.length} asset accounts`}
              />
              <StatCard
                label="Suggested starting cash"
                value={formatMoney(data.suggested_starting_cash)}
                hint="Adopt it in Overall settings so the calendar starts from real money"
              />
              <StatCard
                label="Unrecorded"
                value={String(
                  data.rows.length - recordedBalanceCount(data.rows),
                )}
                tone={
                  data.rows.length - recordedBalanceCount(data.rows) > 0
                    ? "warning"
                    : "neutral"
                }
                hint="Accounts with no statement or manual balance yet"
              />
            </div>

            <ul className="grid gap-3 sm:grid-cols-2">
              {data.rows.map((row) => (
                <li
                  key={row.account_id}
                  className="rounded-lg border bg-muted/30 p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-sm font-semibold">
                      {row.display_name !== undefined && row.display_name !== ""
                        ? row.display_name
                        : `${row.label} · ${row.institution}`}
                    </p>
                    <Badge variant="outline">
                      {accountKindLabel(row.kind)}
                    </Badge>
                  </div>
                  <dl className="mt-2 space-y-1 text-sm">
                    <div className="flex items-baseline justify-between gap-3">
                      <dt className="text-muted-foreground">Balance</dt>
                      <dd className="font-medium">
                        {row.balance === null
                          ? "Not recorded"
                          : formatMoney(row.balance)}
                      </dd>
                    </div>
                    {row.balance_as_of !== null && (
                      <div className="flex items-baseline justify-between gap-3">
                        <dt className="text-muted-foreground">As of</dt>
                        <dd className="font-medium">
                          {formatDate(row.balance_as_of)}
                        </dd>
                      </div>
                    )}
                    {row.balance !== null && (
                      <p className="text-xs text-muted-foreground">
                        {balanceAsOfCopy(row.balance, row.balance_as_of)}
                      </p>
                    )}
                  </dl>
                </li>
              ))}
            </ul>

            {recordedBalanceCount(data.rows) === 0 && (
              <Alert>
                <AlertTitle>No balances recorded</AlertTitle>
                <AlertDescription>
                  Import a bank statement or record a balance per account in
                  Banking settings — then the total above replaces the 0.00
                  starting-cash default.
                </AlertDescription>
              </Alert>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}