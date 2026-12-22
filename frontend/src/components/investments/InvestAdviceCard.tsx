import { useState } from "react";
import { Landmark, RefreshCw, Wallet } from "lucide-react";
import { toast } from "sonner";

import { Field } from "@/components/forms/Field";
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
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api";
import { formatMoney, isNonNegativeDecimal, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type { AccountsResponse, InvestAdvice, InvestTransferResult } from "@/types";

/**
 * The investable-cash advisor (slice B / §12.7n): the projected
 * month-end cash across the recorded asset accounts plus the net scheduled
 * flow, minus the emergency-reserve floor. The AI gate (omlx) may approve,
 * restate or veto the move; the "Invest" button then performs the
 * one-click transfer-to-Alpaca — the bank→brokerage transfer pair AND the
 * ledger deposit recorded together.
 */
export function InvestAdviceCard() {
  const advice = useAsyncData<InvestAdvice>(
    () => api.get<InvestAdvice>("/api/investments/invest-advice"),
    [],
  );
  const accounts = useAsyncData<AccountsResponse>(
    () => api.get<AccountsResponse>("/api/accounts"),
    [],
  );
  const data = advice.data;

  const [fromAccountId, setFromAccountId] = useState<string>("");
  const [amount, setAmount] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [investError, setInvestError] = useState<string | null>(null);

  const cashAccounts = (accounts.data?.accounts ?? []).filter(
    (account) => account.is_asset && account.kind !== "investment",
  );
  const recommended = data?.recommended_amount ?? "0.00";
  const effectiveAmount = amount.trim() === "" ? recommended : amount.trim();

  async function submitInvest() {
    if (!fromAccountId) {
      setInvestError("Pick the bank account the money leaves.");
      return;
    }
    if (!isNonNegativeDecimal(effectiveAmount, 2) || effectiveAmount === "0.00") {
      setInvestError("Enter a positive amount with up to 2 decimals.");
      return;
    }
    setBusy(true);
    setInvestError(null);
    try {
      const result = await api.post<InvestTransferResult>("/api/investments/invest", {
        amount: effectiveAmount,
        from_account_id: Number.parseInt(fromAccountId, 10),
      });
      toast.success(
        `${result.message} — ${formatMoney(result.amount)} moved to the investment account.`,
      );
      setAmount("");
      advice.reload();
      accounts.reload();
    } catch (err) {
      setInvestError(safeErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <Wallet className="size-4" />
            Investable cash
          </CardTitle>
          <CardDescription>
            Projected month-end cash across your recorded accounts minus the
            emergency-reserve floor. One click moves the surplus to the
            investment account and records the ledger deposit.
          </CardDescription>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={advice.reload}
          disabled={advice.loading}
        >
          <RefreshCw
            className={cn("size-3.5", advice.loading && "animate-spin")}
          />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        {advice.loading && !data && <LoadingState label="Loading invest advice…" />}
        {advice.error && !data && (
          <ErrorState message={advice.error} onRetry={advice.reload} />
        )}

        {data && data.balances.length === 0 && (
          <EmptyState
            title="No balances recorded"
            description="Import a bank statement or record an account balance in Banking settings — the advisor projects next month's cash from the recorded balances plus your recurring schedules."
          />
        )}

        {data && data.balances.length > 0 && (
          <>
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
              <StatCard
                label="Recorded cash"
                value={formatMoney(data.current_cash)}
                icon={<Landmark className="size-4" />}
                hint={`${data.balances.length} asset accounts`}
              />
              <StatCard
                label={`Scheduled net · ${data.projection_month}`}
                value={formatMoney(data.scheduled_net)}
                hint="Recurring income and payments next month"
              />
              <StatCard
                label="Projected month-end cash"
                value={formatMoney(data.projected_month_end_cash)}
                hint={`Reserve floor ${formatMoney(data.emergency_reserve)}`}
              />
              <StatCard
                label="Investable surplus"
                value={formatMoney(data.surplus)}
                tone={data.surplus.startsWith("-") ? "negative" : "positive"}
                hint="Projected cash minus the emergency reserve"
              />
            </div>

            {data.surplus === "0.00" ? (
              <Alert>
                <AlertTitle>Nothing to invest yet</AlertTitle>
                <AlertDescription>
                  The projection stays at or below the{" "}
                  {formatMoney(data.emergency_reserve)} emergency reserve — the
                  surplus only grows when balances or scheduled income grow.
                </AlertDescription>
              </Alert>
            ) : (
              <>
                {data.ai_approved ? (
                  <Alert>
                    <AlertTitle>AI gate approved</AlertTitle>
                    <AlertDescription>
                      {data.ai_reason ||
                        "The gate sanctioned this month's move."}
                      {data.recommended_amount !== data.surplus && (
                        <span className="mt-1 block">
                          Recommended amount:{" "}
                          {formatMoney(data.recommended_amount)} (the gate
                          restated the surplus).
                        </span>
                      )}
                    </AlertDescription>
                  </Alert>
                ) : (
                  <Alert variant="warning">
                    <AlertTitle>AI gate did not approve</AlertTitle>
                    <AlertDescription>
                      {data.ai_reason ||
                        "The gate vetoed or never ran; the deterministic surplus stands for display."}
                    </AlertDescription>
                  </Alert>
                )}

                <div className="grid gap-4 sm:grid-cols-2">
                  <Field
                    label="From account"
                    htmlFor="invest-from-account"
                    hint="The bank account the money leaves"
                  >
                    <select
                      id="invest-from-account"
                      className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 py-1 text-sm shadow-sm"
                      value={fromAccountId}
                      disabled={busy || cashAccounts.length === 0}
                      onChange={(event) => setFromAccountId(event.target.value)}
                    >
                      <option value="">Select an account…</option>
                      {cashAccounts.map((account) => (
                        <option key={account.id} value={account.id}>
                          {account.display_name !== undefined && account.display_name !== ""
                            ? account.display_name
                            : `${account.label} · ${account.institution}`}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field
                    label="Amount (USD)"
                    htmlFor="invest-amount"
                    hint={`Blank uses the recommendation (${formatMoney(recommended)})`}
                  >
                    <Input
                      id="invest-amount"
                      inputMode="decimal"
                      placeholder={recommended}
                      value={amount}
                      disabled={busy}
                      onChange={(event) => setAmount(event.target.value)}
                    />
                  </Field>
                </div>

                {investError && (
                  <Alert variant="destructive">
                    <AlertTitle>Investment not recorded</AlertTitle>
                    <AlertDescription>{investError}</AlertDescription>
                  </Alert>
                )}

                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    onClick={() => void submitInvest()}
                    disabled={busy || cashAccounts.length === 0}
                  >
                    {busy ? "Investing…" : "Invest now"}
                  </Button>
                  <Badge variant="outline">
                    Transfers to the investment account + ledger deposit
                  </Badge>
                </div>
              </>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}