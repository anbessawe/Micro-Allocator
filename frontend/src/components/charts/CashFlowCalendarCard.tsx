import { useMemo, useState } from "react";
import { CalendarClock, RefreshCw } from "lucide-react";

import { StatCard } from "@/components/common/StatCard";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { Field } from "@/components/forms/Field";
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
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
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api";
import {
  describeCalendarScope,
  describeLowestBalance,
  lowestBalanceAlert,
} from "@/lib/cashflow";
import {
  formatMoney,
  formatSignedMoney,
  isNegativeMoneyString,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type { CashFlowCalendarEntry, CashFlowCalendarResponse } from "@/types";

const calendarColumns: DataTableColumn<CashFlowCalendarEntry>[] = [
  { id: "date", header: "Date", accessor: (row) => row.date, width: "sm" },
  { id: "description", header: "Description", accessor: (row) => row.description },
  { id: "category", header: "Category", accessor: (row) => row.category },
  {
    id: "kind",
    header: "Kind",
    accessor: (row) => row.kind,
    width: "sm",
    cell: (row) => (
      <Badge variant={row.kind === "income" ? "secondary" : "outline"}>
        {row.kind}
      </Badge>
    ),
  },
  {
    id: "amount",
    header: "Amount (signed)",
    accessor: (row) => row.amount,
    cell: (row) => formatSignedMoney(row.amount),
    width: "sm",
  },
  {
    id: "balance_after",
    header: "Balance after",
    accessor: (row) => row.balance_after,
    cell: (row) => formatMoney(row.balance_after),
    width: "sm",
  },
];

/**
 * Day-level cash-flow calendar: every scheduled recurring income/payment
 * expanded across the forecast horizon with a running cash balance from the
 * overall starting cash. Scheduled entries only — category baselines and the
 * surplus sweep are intentionally excluded (the monthly forecast includes
 * them), so this card may disagree with the projection by design.
 */
export function CashFlowCalendarCard() {
  const [monthsDraft, setMonthsDraft] = useState("");
  const [appliedMonths, setAppliedMonths] = useState<number | null>(null);
  const [inputError, setInputError] = useState<string | null>(null);

  const calendar = useAsyncData(
    () =>
      api.get<CashFlowCalendarResponse>(
        appliedMonths
          ? `/api/overall/cash-flow-calendar?months=${appliedMonths}`
          : "/api/overall/cash-flow-calendar",
      ),
    [appliedMonths],
  );

  function applyMonths() {
    const parsed = Number.parseInt(monthsDraft, 10);
    if (!Number.isFinite(parsed) || parsed < 1 || parsed > 120) {
      setInputError("Horizon must be a whole number of months between 1 and 120.");
      return;
    }
    setInputError(null);
    setAppliedMonths(parsed);
  }

  const data = calendar.data;
  const dipMessage = useMemo(
    () => (data ? lowestBalanceAlert(data) : null),
    [data],
  );

  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-end justify-between gap-3">
        <div>
          <CardTitle className="flex items-center gap-2">
            <CalendarClock className="size-4" />
            Cash-flow calendar
          </CardTitle>
          <CardDescription>
            {data
              ? describeCalendarScope(data)
              : "Scheduled income and payments with a running cash balance."}
          </CardDescription>
        </div>
        <div className="flex items-end gap-2">
          <Field label="Months" htmlFor="calendar-months">
            <Input
              id="calendar-months"
              inputMode="numeric"
              className="w-24"
              value={monthsDraft}
              onChange={(event) => setMonthsDraft(event.target.value)}
              aria-label="Cash-flow calendar horizon in months"
            />
          </Field>
          <Button
            type="button"
            variant="outline"
            onClick={applyMonths}
            disabled={calendar.loading}
          >
            Apply
          </Button>
          <Button
            type="button"
            variant="outline"
            onClick={calendar.reload}
            disabled={calendar.loading}
          >
            <RefreshCw
              className={cn("size-3.5", calendar.loading && "animate-spin")}
            />
            Refresh
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {inputError && (
          <Alert variant="destructive">
            <AlertTitle>Check horizon</AlertTitle>
            <AlertDescription>{inputError}</AlertDescription>
          </Alert>
        )}

        {calendar.loading && !data && (
          <LoadingState label="Building the cash-flow calendar…" />
        )}
        {calendar.error && !data && (
          <ErrorState message={calendar.error} onRetry={calendar.reload} />
        )}
        {calendar.error && data && (
          <Alert variant="destructive">
            <AlertTitle>Calendar is stale</AlertTitle>
            <AlertDescription>
              {calendar.error} Showing the last successful result.
            </AlertDescription>
          </Alert>
        )}

        {data && data.entries.length === 0 && (
          <EmptyState
            title="No scheduled entries"
            description="Add recurring income or payment schedules in the tracker and they will appear here with their due dates and running balance."
          />
        )}

        {data && data.entries.length > 0 && (
          <>
            {dipMessage && (
              <Alert variant="warning">
                <AlertTitle>Cash dips below zero</AlertTitle>
                <AlertDescription>{dipMessage}</AlertDescription>
              </Alert>
            )}
            <div className="grid gap-4 sm:grid-cols-3">
              <StatCard
                label="Starting cash"
                value={formatMoney(data.starting_cash)}
                hint="Overall settings runway baseline"
              />
              <StatCard
                label="Lowest balance"
                value={formatMoney(data.lowest_balance)}
                hint={describeLowestBalance(data)}
                tone={
                  isNegativeMoneyString(data.lowest_balance)
                    ? "negative"
                    : "positive"
                }
              />
              <StatCard
                label="Ending balance"
                value={formatMoney(data.ending_balance)}
                hint="After the last scheduled entry"
                tone={isNegativeMoneyString(data.ending_balance) ? "negative" : "positive"}
              />
            </div>
            <DataTable<CashFlowCalendarEntry>
              data={data.entries}
              columns={calendarColumns}
              height={320}
              loading={calendar.loading}
              emptyMessage="No scheduled entries."
              getRowId={(row) => `${row.date}-${row.description}-${row.amount}`}
            />
            <p className="text-xs text-muted-foreground">{data.assumptions}</p>
          </>
        )}
      </CardContent>
    </Card>
  );
}