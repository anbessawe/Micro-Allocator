import { useEffect, useState, type FormEvent } from "react";
import { X } from "lucide-react";

import { Field } from "@/components/forms/Field";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api";
import { accountDisplayName } from "@/lib/accounts";
import { isIsoDateString, safeErrorMessage } from "@/lib/format";
import type { Account } from "@/types";

/** The money pattern the backend's strict decimal accepts (optionally signed). */
const MONEY_PATTERN = /^-?\d+(\.\d{1,2})?$/;

/**
 * The manual balance override dialog (Slice A / §12.7l): records or clears
 * one account's stored balance. Pre-filled from the account row; submits
 * ``PUT /api/accounts/{id}`` with ``balance`` + ``balance_as_of`` (a blank
 * date defaults the backend to today). A blank balance field clears the
 * stored pair.
 *
 * Escape or the backdrop closes the dialog; the backend 400 detail
 * (float money, bad date) surfaces inside the dialog.
 */
export function BalanceEditDialog({
  account,
  onCancel,
  onSaved,
}: {
  account: Account;
  onCancel: () => void;
  onSaved: () => void;
}) {
  const [balance, setBalance] = useState(account.balance ?? "");
  const [asOf, setAsOf] = useState(account.balance_as_of ?? "");
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    function handleKey(event: KeyboardEvent) {
      if (event.key === "Escape") onCancel();
    }
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [onCancel]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = balance.trim();
    const dateInput = asOf.trim();
    if (trimmed !== "") {
      if (!MONEY_PATTERN.test(trimmed)) {
        setFormError("Balance must be a number with up to 2 decimals.");
        return;
      }
      if (dateInput !== "" && !isIsoDateString(dateInput)) {
        setFormError("As-of date must be YYYY-MM-DD.");
        return;
      }
    }
    setBusy(true);
    setFormError(null);
    try {
      await api.put<Account>(`/api/accounts/${account.id}`, {
        balance: trimmed === "" ? null : trimmed,
        balance_as_of: trimmed === "" ? null : dateInput === "" ? null : dateInput,
      });
      onSaved();
    } catch (err) {
      setFormError(safeErrorMessage(err));
    } finally {
      setBusy(false);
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
        aria-label={`Record balance for ${accountDisplayName(account)}`}
        className="w-full max-w-md rounded-lg border bg-background p-4 shadow-lg sm:p-6"
      >
        <div className="mb-4 flex items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold">Record balance</h2>
            <p className="text-sm text-muted-foreground">
              {accountDisplayName(account)} — the latest known balance. A
              statement import overwrites it only when its statement is
              newer.
            </p>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 w-7 p-0"
            aria-label="Close the balance dialog"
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
          <Field
            label="Balance"
            htmlFor="balance-input"
            hint="Decimal, up to 2 decimals. Leave blank to clear."
          >
            <Input
              id="balance-input"
              inputMode="decimal"
              value={balance}
              onChange={(event) => setBalance(event.target.value)}
              placeholder="1234.56"
              disabled={busy}
            />
          </Field>
          <Field
            label="As of"
            htmlFor="balance-asof-input"
            hint="YYYY-MM-DD. Blank defaults to today."
          >
            <Input
              id="balance-asof-input"
              value={asOf}
              onChange={(event) => setAsOf(event.target.value)}
              placeholder="2026-12-01"
              disabled={busy}
            />
          </Field>
          <div className="flex justify-end gap-2 sm:col-span-2">
            <Button type="button" variant="outline" onClick={onCancel} disabled={busy}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy}>
              {busy ? "Saving…" : "Save balance"}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}