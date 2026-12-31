import { useEffect, useState, type FormEvent } from "react";
import { X } from "lucide-react";

import { Field } from "@/components/forms/Field";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { api } from "@/lib/api";
import { accountDisplayName } from "@/lib/accounts";
import { isIsoDateString, safeErrorMessage, toIsoDateTime } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type {
  Account,
  TransferRow,
  TransferUpdate,
  Transaction,
} from "@/types";

/**
 * Inline edit dialog for one transfer-ledger row (the Banking report's
 * Transfers card and the reconciliation's Transfer-leg-accounting grid).
 * Pre-filled from the row; submits ``PUT /api/accounts/transfers/{id}``
 * with the partial edit surface (date, amount, from/to accounts, note,
 * and the two leg transactions).
 *
 * The leg Selects list the transfer-category transactions so the user
 * can re-pair the legs of a flagged transfer (e.g. the surplus leg the
 * importer left unpaired); the amount field is disabled while a leg is
 * selected because the backend re-derives it from the outflow leg.
 *
 * Escape or the backdrop closes the dialog; the backend 400 detail
 * (leg collision, amount mismatch) surfaces inside the dialog.
 */
export function TransferEditDialog({
  row,
  accounts,
  accountsLoading,
  accountsError,
  onRetryAccounts,
  onCancel,
  onSaved,
  onDeleted,
}: {
  row: TransferRow;
  accounts: readonly Account[];
  accountsLoading: boolean;
  accountsError: string | null;
  onRetryAccounts: () => void;
  onCancel: () => void;
  onSaved: () => void;
  onDeleted: () => void;
}) {
  const [form, setForm] = useState(() => draftFromRow(row));
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState(false);

  /** Every transfer-category transaction — the leg re-link candidates. */
  const legs = useAsyncData<Transaction[]>(
    () => api.get<Transaction[]>("/api/tracker/transactions?category=Transfers"),
    [],
  );

  useEffect(() => {
    function handleKey(event: KeyboardEvent) {
      if (event.key === "Escape") onCancel();
    }
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [onCancel]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isIsoDateString(form.date)) {
      setFormError("Enter a valid date (YYYY-MM-DD).");
      return;
    }
    const hasLeg = form.outflowLegId !== null || form.inflowLegId !== null;
    if (!hasLeg && form.amount.trim() === "") {
      setFormError("Amount is required.");
      return;
    }
    setBusy(true);
    setFormError(null);
    try {
      const payload: TransferUpdate = {};
      if (!hasLeg) payload.amount = form.amount.trim();
      payload.transfer_date = toIsoDateTime(form.date);
      payload.note = form.note;
      payload.from_account_id = form.fromAccountId;
      payload.to_account_id = form.toAccountId;
      if (form.outflowLegId !== null) payload.outflow_leg_id = form.outflowLegId;
      if (form.inflowLegId !== null) payload.inflow_leg_id = form.inflowLegId;
      await api.put<TransferRow>(`/api/accounts/transfers/${row.id}`, payload);
      onSaved();
    } catch (err) {
      setFormError(safeErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    setDeleting(true);
    setFormError(null);
    try {
      await api.delete<void>(`/api/accounts/transfers/${row.id}`);
      onDeleted();
    } catch (err) {
      setFormError(safeErrorMessage(err));
      setDeleting(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-foreground/40 p-4 sm:items-center"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onCancel();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Edit transfer"
        className="w-full max-w-lg rounded-lg border bg-background p-4 shadow-lg sm:p-6"
      >
        <div className="mb-4 flex items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold">Edit transfer</h2>
            <p className="text-sm text-muted-foreground">
              Fix a flagged transfer: re-link its legs, bind the account
              sides, or correct the note and amount.
            </p>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 w-7 p-0"
            aria-label="Close the edit dialog"
            onClick={onCancel}
          >
            <X className="size-4" />
          </Button>
        </div>

        {formError !== null && (
          <Alert variant="destructive" className="mb-4">
            <AlertTitle>Could not save</AlertTitle>
            <AlertDescription>{formError}</AlertDescription>
          </Alert>
        )}

        <form onSubmit={submit} className="grid gap-4 sm:grid-cols-2">
          <Field label="Date" htmlFor="edit-transfer-date">
            <Input
              id="edit-transfer-date"
              type="date"
              value={form.date}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, date: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Amount"
            htmlFor="edit-transfer-amount"
            hint={
              form.outflowLegId !== null || form.inflowLegId !== null
                ? "Re-derived from the outflow leg when a leg is selected."
                : "The magnitude of the move (positive)."
            }
          >
            <Input
              id="edit-transfer-amount"
              type="text"
              inputMode="decimal"
              value={form.amount}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, amount: event.target.value }))
              }
              disabled={busy || form.outflowLegId !== null || form.inflowLegId !== null}
            />
          </Field>
          <Field label="From account" htmlFor="edit-transfer-from" hint="Money leaves this account.">
            {accountsLoading ? (
              <p className="text-sm text-muted-foreground">Loading accounts…</p>
            ) : accountsError !== null ? (
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                <span>Accounts failed to load.</span>
                <Button type="button" variant="outline" size="sm" onClick={onRetryAccounts}>
                  Retry
                </Button>
              </div>
            ) : (
              <Select
                value={form.fromAccountId === null ? "none" : String(form.fromAccountId)}
                onValueChange={(value) =>
                  setForm((prev) => ({
                    ...prev,
                    fromAccountId: value === "none" ? null : Number(value),
                  }))
                }
                disabled={busy}
              >
                <SelectTrigger id="edit-transfer-from" aria-label="From account">
                  <SelectValue placeholder="Unassigned" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">Unassigned</SelectItem>
                  {accounts.map((account) => (
                    <SelectItem key={account.id} value={String(account.id)}>
                      {accountDisplayName(account)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          </Field>
          <Field label="To account" htmlFor="edit-transfer-to" hint="Money arrives at this account.">
            {accountsLoading ? (
              <p className="text-sm text-muted-foreground">Loading accounts…</p>
            ) : accountsError !== null ? (
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                <span>Accounts failed to load.</span>
                <Button type="button" variant="outline" size="sm" onClick={onRetryAccounts}>
                  Retry
                </Button>
              </div>
            ) : (
              <Select
                value={form.toAccountId === null ? "none" : String(form.toAccountId)}
                onValueChange={(value) =>
                  setForm((prev) => ({
                    ...prev,
                    toAccountId: value === "none" ? null : Number(value),
                  }))
                }
                disabled={busy}
              >
                <SelectTrigger id="edit-transfer-to" aria-label="To account">
                  <SelectValue placeholder="Unassigned" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">Unassigned</SelectItem>
                  {accounts.map((account) => (
                    <SelectItem key={account.id} value={String(account.id)}>
                      {accountDisplayName(account)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          </Field>
          <Field
            label="Outflow leg"
            htmlFor="edit-transfer-outflow"
            hint="The negative transaction the money leaves (re-links this pair)."
            className="sm:col-span-2"
          >
            <LegSelect
              id="edit-transfer-outflow"
              legs={legs.data}
              loading={legs.loading && legs.data === null}
              error={legs.error}
              onRetry={legs.reload}
              value={form.outflowLegId}
              disabled={busy}
              onChange={(value) =>
                setForm((prev) => ({ ...prev, outflowLegId: value }))
              }
            />
          </Field>
          <Field
            label="Inflow leg"
            htmlFor="edit-transfer-inflow"
            hint="The positive transaction the money arrives at (re-links this pair)."
            className="sm:col-span-2"
          >
            <LegSelect
              id="edit-transfer-inflow"
              legs={legs.data}
              loading={legs.loading && legs.data === null}
              error={legs.error}
              onRetry={legs.reload}
              value={form.inflowLegId}
              disabled={busy}
              onChange={(value) =>
                setForm((prev) => ({ ...prev, inflowLegId: value }))
              }
            />
          </Field>
          <Field label="Note" htmlFor="edit-transfer-note" className="sm:col-span-2">
            <Input
              id="edit-transfer-note"
              type="text"
              value={form.note}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, note: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <div className="flex justify-between gap-2 sm:col-span-2">
            <Button
              type="button"
              variant="outline"
              className="text-destructive hover:text-destructive"
              onClick={() => void remove()}
              disabled={busy || deleting}
            >
              {deleting ? "Deleting…" : "Delete transfer"}
            </Button>
            <div className="flex gap-2">
              <Button type="button" variant="outline" onClick={onCancel} disabled={busy}>
                Cancel
              </Button>
              <Button type="submit" disabled={busy}>
                {busy ? "Saving…" : "Save changes"}
              </Button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}

function LegSelect({
  id,
  legs,
  loading,
  error,
  onRetry,
  value,
  disabled,
  onChange,
}: {
  id: string;
  legs: Transaction[] | null | undefined;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  value: number | null;
  disabled: boolean;
  onChange: (value: number | null) => void;
}) {
  if (loading) {
    return <p className="text-sm text-muted-foreground">Loading legs…</p>;
  }
  if (error !== null) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground">
        <span>Legs failed to load.</span>
        <Button type="button" variant="outline" size="sm" onClick={onRetry}>
          Retry
        </Button>
      </div>
    );
  }
  return (
    <Select
      value={value === null ? "none" : String(value)}
      onValueChange={(next) => onChange(next === "none" ? null : Number(next))}
      disabled={disabled}
    >
      <SelectTrigger id={id} aria-label="Leg transaction">
        <SelectValue placeholder="Leave unpaired" />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value="none">Leave unpaired</SelectItem>
        {(legs ?? []).map((leg) => (
          <SelectItem key={leg.id} value={String(leg.id)}>
            {leg.date.slice(0, 10)} · {leg.description} · {leg.amount}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

interface TransferDraft {
  date: string;
  amount: string;
  fromAccountId: number | null;
  toAccountId: number | null;
  note: string;
  outflowLegId: number | null;
  inflowLegId: number | null;
}

function draftFromRow(row: TransferRow): TransferDraft {
  return {
    date: row.transfer_date.slice(0, 10),
    amount: row.amount,
    fromAccountId: row.from_account_id,
    toAccountId: row.to_account_id,
    note: row.note,
    outflowLegId: null,
    inflowLegId: null,
  };
}