import { useState } from "react";
import { Link2 } from "lucide-react";
import { toast } from "sonner";

import { ErrorState, LoadingState } from "@/components/common/States";
import { Field } from "@/components/forms/Field";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { api } from "@/lib/api";
import { accountDisplayName, accountKindLabel } from "@/lib/accounts";
import { batchDisplayName } from "@/lib/imports";
import { safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type { Account, AccountBindResult, ImportBatch } from "@/types";

/** One batch row's local bind state: the chosen account + the busy flag. */
interface BindRowState {
  accountId: number;
  busy: boolean;
}

/**
 * The bind-batch card (user request, 2026-12-21): every import batch that
 * still has unbound rows gets one row — batch label + unbound count + an
 * account Select — and "Bind" posts ``/api/accounts/bind`` with the batch
 * id, so the whole batch's rows land on one account in one call. Batches
 * with 0 unbound rows (fully bound or reverted) are hidden; an empty list
 * renders the "nothing to bind" state. Reloads both the batch list and the
 * account list after a successful bind (the account counts feed the
 * Banking report).
 */
export function BindBatchesCard() {
  const batches = useAsyncData(() => api.get<ImportBatch[]>("/api/imports/batches"), []);
  const accounts = useAsyncData(
    () => api.get<{ accounts: Account[] }>("/api/accounts"),
    [],
  );
  const [rows, setRows] = useState<Record<number, BindRowState>>({});

  const accountList = accounts.data?.accounts ?? [];
  const visibleBatches = (batches.data ?? []).filter(
    (batch) => batch.reverted_at === null && batch.unbound_count > 0,
  );

  function rowFor(batch: ImportBatch): BindRowState {
    return (
      rows[batch.id] ?? {
        accountId: accountList[0]?.id ?? 0,
        busy: false,
      }
    );
  }

  function setRow(batchId: number, patch: Partial<BindRowState>) {
    setRows((prev) => {
      const current =
        prev[batchId] ?? { accountId: accountList[0]?.id ?? 0, busy: false };
      return { ...prev, [batchId]: { ...current, ...patch } };
    });
  }

  async function bindBatch(batch: ImportBatch) {
    const state = rowFor(batch);
    if (state.accountId === 0) {
      toast.error("Pick an account first.");
      return;
    }
    setRow(batch.id, { busy: true });
    try {
      const result = await api.post<AccountBindResult>("/api/accounts/bind", {
        account_id: state.accountId,
        import_batch_id: batch.id,
      });
      const boundAccount = accountList.find(
        (account) => account.id === state.accountId,
      );
      toast.success(
        `Bound ${result.bound} transaction${result.bound === 1 ? "" : "s"}` +
          (boundAccount === undefined
            ? "."
            : ` to ${accountDisplayName(boundAccount)}.`),
      );
      batches.reload();
      accounts.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setRow(batch.id, { busy: false });
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Link2 className="size-4" />
          Bind imported transactions
        </CardTitle>
        <CardDescription>
          Import batches whose transactions are still unbound. Bind a batch to
          one account to move its rows onto that account's ledger.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {batches.loading && !batches.data && (
          <LoadingState label="Loading import batches…" />
        )}
        {batches.error && (
          <ErrorState message={batches.error} onRetry={batches.reload} />
        )}
        {batches.data && visibleBatches.length === 0 && (
          <p className="text-sm text-muted-foreground">
            Nothing to bind — every imported batch is fully bound or reverted.
          </p>
        )}
        {accounts.data && accountList.length === 0 && visibleBatches.length > 0 && (
          <p className="text-sm text-muted-foreground">
            No accounts yet — add one above (or import a statement) before
            binding batches.
          </p>
        )}
        {visibleBatches.map((batch) => {
          const state = rowFor(batch);
          const disabled = state.busy || accountList.length === 0;
          return (
            <div
              key={batch.id}
              className="flex flex-wrap items-center gap-3 rounded-lg border p-3"
            >
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium">
                  {batchDisplayName(batch)}
                </p>
                <p className="text-xs text-muted-foreground">
                  {batch.source_kind === "statement" ? "Statement" : "CSV"} ·{" "}
                  {batch.unbound_count} unbound transaction
                  {batch.unbound_count === 1 ? "" : "s"}
                </p>
              </div>
              <Field
                label="Bind to"
                htmlFor={`bind-account-${batch.id}`}
                className="w-56"
              >
                <Select
                  value={
                    state.accountId === 0 ? undefined : String(state.accountId)
                  }
                  onValueChange={(value) =>
                    setRow(batch.id, { accountId: Number(value) })
                  }
                >
                  <SelectTrigger id={`bind-account-${batch.id}`}>
                    <SelectValue placeholder="Choose an account" />
                  </SelectTrigger>
                  <SelectContent>
                    {accountList.map((account) => (
                      <SelectItem
                        key={account.id}
                        value={String(account.id)}
                      >
                        {accountDisplayName(account)} ·{" "}
                        {accountKindLabel(account.kind)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void bindBatch(batch)}
                disabled={disabled}
              >
                {state.busy ? "Binding…" : "Bind"}
              </Button>
            </div>
          );
        })}
      </CardContent>
    </Card>
  );
}