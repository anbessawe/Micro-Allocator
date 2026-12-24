import { useMemo, useState } from "react";
import { Home, RefreshCw } from "lucide-react";

import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { StatCard } from "@/components/common/StatCard";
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
import { Field } from "@/components/forms/Field";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { api } from "@/lib/api";
import {
  isValidExtraPrincipal,
  plannerPointRows,
  plannerSummaryCopy,
} from "@/lib/mortgage";
import { formatMoney } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  MortgagePlannerResponse,
  MortgageStatement,
} from "@/types";

type PlannerRow = {
  month: string;
  interest: string;
  principal: string;
  extra: string;
  balance: string;
};

const plannerColumns: DataTableColumn<PlannerRow>[] = [
  { id: "month", header: "Month", accessor: (row) => row.month, width: "sm" },
  { id: "interest", header: "Interest", accessor: (row) => row.interest, cell: (row) => formatMoney(row.interest), width: "sm" },
  { id: "principal", header: "Principal", accessor: (row) => row.principal, cell: (row) => formatMoney(row.principal), width: "sm" },
  { id: "extra", header: "Extra", accessor: (row) => row.extra, cell: (row) => formatMoney(row.extra), width: "sm" },
  { id: "balance", header: "Balance", accessor: (row) => row.balance, cell: (row) => formatMoney(row.balance), width: "sm" },
];

/**
 * §11.9: deterministic mortgage payoff planner — pick a committed statement,
 * add an optional extra-principal what-if and a horizon, then read the
 * month-by-month amortization. Nothing is persisted; the schedule-suggestion
 * seed (MortgageSummaryCard) covers the recurring-schedule side.
 */
export function MortgagePlannerCard() {
  const statements = useAsyncData(
    () => api.get<MortgageStatement[]>("/api/documents/mortgage-statements"),
    [],
  );
  const [statementId, setStatementId] = useState<string>("");
  const [extraDraft, setExtraDraft] = useState("");
  const [monthsDraft, setMonthsDraft] = useState("360");
  const [applied, setApplied] = useState<{
    statementId: string;
    extra: string;
    months: number;
  } | null>(null);
  const [inputError, setInputError] = useState<string | null>(null);

  const plan = useAsyncData(
    () =>
      applied
        ? api.get<MortgagePlannerResponse>(
            `/api/documents/payments/mortgage-planner?statement_id=${applied.statementId}` +
              `&extra_principal=${encodeURIComponent(applied.extra)}&months=${applied.months}`,
          )
        : Promise.resolve(null),
    [applied],
  );

  const rows = useMemo(
    () => (plan.data ? plannerPointRows(plan.data) : []),
    [plan.data],
  );

  function applyPlan() {
    if (statementId === "") {
      setInputError("Pick a mortgage statement to plan from.");
      return;
    }
    if (!isValidExtraPrincipal(extraDraft)) {
      setInputError(
        "Extra principal must be a non-negative amount with up to 2 decimals.",
      );
      return;
    }
    const months = Number.parseInt(monthsDraft, 10);
    if (!Number.isFinite(months) || months < 1 || months > 600) {
      setInputError("Horizon must be a whole number of months between 1 and 600.");
      return;
    }
    setInputError(null);
    setApplied({ statementId, extra: extraDraft.trim(), months });
  }

  const data = statements.data;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Home className="size-4" />
          Payoff planner
        </CardTitle>
        <CardDescription>
          Month-by-month amortization of a committed statement with an optional
          extra-principal what-if. Deterministic Decimal math; nothing is saved.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {statements.loading && !data && (
          <LoadingState label="Loading mortgage statements…" />
        )}
        {statements.error !== null && !data && (
          <ErrorState message={statements.error} onRetry={statements.reload} />
        )}
        {data !== null && data.length === 0 && (
          <EmptyState
            title="No mortgage statements committed"
            description="Import a mortgage statement above and the payoff planner will work from its balance, rate and payment."
          />
        )}
        {data !== null && data.length > 0 && (
          <>
            <div className="flex flex-wrap items-end gap-3">
              <div className="space-y-1">
                <label
                  htmlFor="planner-statement"
                  className="text-xs text-muted-foreground"
                >
                  Statement
                </label>
                <Select
                  value={statementId}
                  onValueChange={setStatementId}
                  disabled={statements.loading}
                >
                  <SelectTrigger
                    id="planner-statement"
                    className="h-9 w-64"
                  >
                    <SelectValue placeholder="Pick a statement" />
                  </SelectTrigger>
                  <SelectContent>
                    {data.map((statement) => (
                      <SelectItem
                        key={statement.id}
                        value={String(statement.id)}
                      >
                        {statement.lender}
                        {statement.loan_number
                          ? ` · ${statement.loan_number}`
                          : ""}
                        {statement.remaining_balance
                          ? ` · ${formatMoney(statement.remaining_balance)} left`
                          : ""}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <Field
                label="Extra principal / month (USD)"
                htmlFor="planner-extra"
                hint="Optional what-if (e.g. 200.00)"
              >
                <Input
                  id="planner-extra"
                  className="h-9 w-40"
                  inputMode="decimal"
                  value={extraDraft}
                  onChange={(event) => setExtraDraft(event.target.value)}
                  disabled={statements.loading}
                />
              </Field>
              <Field
                label="Horizon (months)"
                htmlFor="planner-months"
                hint="1 to 600 (default 360)"
              >
                <Input
                  id="planner-months"
                  className="h-9 w-28"
                  inputMode="numeric"
                  value={monthsDraft}
                  onChange={(event) => setMonthsDraft(event.target.value)}
                  disabled={statements.loading}
                />
              </Field>
              <Button
                type="button"
                onClick={applyPlan}
                disabled={statements.loading || (plan.loading && applied !== null)}
              >
                {plan.loading && applied !== null ? "Planning…" : "Plan payoff"}
              </Button>
              <Button
                type="button"
                variant="outline"
                onClick={statements.reload}
                disabled={statements.loading}
              >
                <RefreshCw
                  className={cn("size-3.5", statements.loading && "animate-spin")}
                />
                Refresh
              </Button>
            </div>

            {inputError !== null && (
              <Alert variant="warning">
                <AlertTitle>Check the inputs</AlertTitle>
                <AlertDescription>{inputError}</AlertDescription>
              </Alert>
            )}

            {applied !== null && plan.loading && plan.data === null && (
              <LoadingState label="Computing the payoff schedule…" />
            )}
            {applied !== null && plan.error !== null && plan.data === null && (
              <ErrorState message={plan.error} onRetry={plan.reload} />
            )}

            {plan.data !== null && (
              <PlannerResult plan={plan.data} rows={rows} />
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}

function PlannerResult({
  plan,
  rows,
}: {
  plan: MortgagePlannerResponse;
  rows: ReturnType<typeof plannerPointRows>;
}) {
  const summary = plannerSummaryCopy(plan);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={summary.paidOff ? "success" : "warning"}>
          {plan.statement.lender}
        </Badge>
        <span className="text-sm text-muted-foreground">{summary.headline}</span>
      </div>
      {plan.warnings.length > 0 && (
        <Alert variant="warning">
          <AlertTitle>Planner warnings</AlertTitle>
          <AlertDescription>
            {plan.warnings.map((warning) => (
              <span key={warning} className="block">
                {warning}
              </span>
            ))}
          </AlertDescription>
        </Alert>
      )}
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Payoff month"
          value={plan.payoff_month ?? "—"}
          hint={
            plan.paid_off
              ? "Paid off within the horizon"
              : `Not paid off within ${plan.months} month(s)`
          }
          tone={plan.paid_off ? "positive" : "warning"}
        />
        <StatCard
          label="Total interest"
          value={formatMoney(plan.total_interest)}
          hint={`Monthly rate ${plan.monthly_rate_percent}%`}
        />
        <StatCard
          label="Total principal"
          value={formatMoney(plan.total_principal)}
          hint={
            plan.extra_principal === "0.00"
              ? "Scheduled payments only"
              : `Includes ${formatMoney(plan.extra_principal)}/month extra`
          }
        />
        <StatCard
          label="Scheduled payment"
          value={formatMoney(plan.scheduled_payment)}
          hint="Per month from the statement"
        />
      </div>
      <DataTable<PlannerRow>
        data={rows}
        columns={plannerColumns}
        height={Math.min(
          420,
          Math.max(160, 80 + rows.length * 40),
        )}
        getRowId={(row) => row.month}
        emptyMessage="No schedule points."
      />
    </div>
  );
}