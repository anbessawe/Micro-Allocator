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
import { ACCOUNT_KIND_ORDER, accountDisplayName, accountKindLabel } from "@/lib/accounts";
import { safeErrorMessage } from "@/lib/format";
import type { Account, AccountKind } from "@/types";

/**
 * The account edit dialog: fix an existing account's institution, type,
 * account number, label and display name (the user's chosen name that
 * transfers and reports show — e.g. "Capital One"). Pre-filled from the
 * account row; submits ``PUT /api/accounts/{id}``. A blank display name
 * clears it (the label shows again). Escape or the backdrop closes the
 * dialog; the backend detail (blank institution/label, 409 re-key)
 * surfaces inside the dialog.
 */
export function AccountEditDialog({
  account,
  onCancel,
  onSaved,
}: {
  account: Account;
  onCancel: () => void;
  onSaved: () => void;
}) {
  const [institution, setInstitution] = useState(account.institution);
  const [kind, setKind] = useState<AccountKind>(account.kind);
  const [accountNumber, setAccountNumber] = useState(account.account_number);
  const [label, setLabel] = useState(account.label);
  const [displayName, setDisplayName] = useState(account.display_name ?? "");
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
    if (institution.trim() === "") {
      setFormError("Institution is required.");
      return;
    }
    if (label.trim() === "") {
      setFormError("Label is required.");
      return;
    }
    setBusy(true);
    setFormError(null);
    try {
      await api.put<Account>(`/api/accounts/${account.id}`, {
        institution: institution.trim(),
        kind,
        account_number: accountNumber.trim(),
        label: label.trim(),
        display_name: displayName.trim(),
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
      onClick={onCancel}
      role="presentation"
    >
      <div
        className="w-full max-w-lg rounded-lg border bg-background p-6 shadow-lg"
        role="dialog"
        aria-modal="true"
        aria-label={`Edit ${accountDisplayName(account)}`}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="mb-4 flex items-start justify-between gap-2">
          <div>
            <h2 className="text-lg font-semibold">Edit account</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              {accountDisplayName(account)} — the display name is what
              transfers and reports show (e.g. "Capital One → Navy Federal").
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
          <Field label="Institution" htmlFor="account-edit-institution">
            <Input
              id="account-edit-institution"
              value={institution}
              onChange={(event) => setInstitution(event.target.value)}
              disabled={busy}
            />
          </Field>
          <Field label="Type" htmlFor="account-edit-kind">
            <Select value={kind} onValueChange={(value) => setKind(value as AccountKind)}>
              <SelectTrigger id="account-edit-kind">
                <SelectValue placeholder="Account type" />
              </SelectTrigger>
              <SelectContent>
                {ACCOUNT_KIND_ORDER.map((value) => (
                  <SelectItem key={value} value={value}>
                    {accountKindLabel(value)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          <Field
            label="Account number"
            htmlFor="account-edit-number"
            hint="Digits only; formatting does not matter."
          >
            <Input
              id="account-edit-number"
              inputMode="numeric"
              value={accountNumber}
              onChange={(event) => setAccountNumber(event.target.value)}
              disabled={busy}
            />
          </Field>
          <Field label="Label" htmlFor="account-edit-label">
            <Input
              id="account-edit-label"
              value={label}
              onChange={(event) => setLabel(event.target.value)}
              disabled={busy}
            />
          </Field>
          <Field
            label="Display name"
            htmlFor="account-edit-display-name"
            hint="Optional — the name transfers and reports show. Blank clears it."
          >
            <Input
              id="account-edit-display-name"
              placeholder="Capital One"
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
              disabled={busy}
            />
          </Field>
          <div className="flex justify-end gap-2 sm:col-span-2">
            <Button type="button" variant="outline" onClick={onCancel} disabled={busy}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy}>
              {busy ? "Saving…" : "Save changes"}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}