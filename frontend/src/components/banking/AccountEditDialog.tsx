import { useEffect, useState, type FormEvent } from "react";
import { X } from "lucide-react";

import { Field } from "@/components/forms/Field";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { api } from "@/lib/api";
import { ACCOUNT_KIND_ORDER, accountDisplayName, accountKindLabel } from "@/lib/accounts";
import { isNonNegativeDecimal, safeErrorMessage } from "@/lib/format";
import type { Account, AccountKind } from "@/types";

/** §12.7v: the full editable identity of one account — the dialog holds
 *  exactly this and submits every field (``AccountUpdate`` is a partial
 *  patch, but a partial body would silently drop the untouched fields). */
interface AccountDraft {
  institution: string;
  kind: AccountKind;
  account_number: string;
  label: string;
  display_name: string;
  is_asset: boolean;
  /** Decimal string as typed; "" = clear the stored rate. */
  interest_rate_percent: string;
  lender: string;
  loan_number: string;
  notes: string;
}

/**
 * The account edit dialog: fix an existing account's institution, type,
 * account number, label, display name, asset flag and optional loan/notes
 * fields (the user's chosen name that transfers and reports show — e.g.
 * "Capital One"). Pre-filled from the account row; submits the FULL
 * identity via ``PUT /api/accounts/{id}`` (``AccountUpdate`` is a partial
 * patch — every field travels so re-types and asset flips stick). A blank
 * display name clears it (the label shows again). Escape or the backdrop
 * closes the dialog; the backend detail (blank institution/label, 409
 * re-key) surfaces inside the dialog.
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
  /** §12.7v: the whole editable identity — one draft object so Save
   *  submits everything (a partial patch would silently drop the rest). */
  const [draft, setDraft] = useState<AccountDraft>(() => ({
    institution: account.institution,
    kind: account.kind,
    account_number: account.account_number,
    label: account.label,
    display_name: account.display_name ?? "",
    is_asset: account.is_asset,
    interest_rate_percent:
      account.interest_rate_percent === null
        ? ""
        : String(account.interest_rate_percent),
    lender: account.lender,
    loan_number: account.loan_number,
    notes: account.notes,
  }));
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    function handleKey(event: KeyboardEvent) {
      if (event.key === "Escape") onCancel();
    }
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [onCancel]);

  function patch(partial: Partial<AccountDraft>) {
    setDraft((prev) => ({ ...prev, ...partial }));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (draft.institution.trim() === "") {
      setFormError("Institution is required.");
      return;
    }
    if (draft.label.trim() === "") {
      setFormError("Label is required.");
      return;
    }
    const rate = draft.interest_rate_percent.trim();
    if (rate !== "" && !isNonNegativeDecimal(rate)) {
      setFormError("Interest rate must be a number (e.g. 4.7500).");
      return;
    }
    setBusy(true);
    setFormError(null);
    try {
      await api.put<Account>(`/api/accounts/${account.id}`, {
        institution: draft.institution.trim(),
        kind: draft.kind,
        account_number: draft.account_number.trim(),
        label: draft.label.trim(),
        display_name: draft.display_name.trim(),
        is_asset: draft.is_asset,
        interest_rate_percent: rate === "" ? null : rate,
        lender: draft.lender.trim(),
        loan_number: draft.loan_number.trim(),
        notes: draft.notes.trim(),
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
              value={draft.institution}
              onChange={(event) => patch({ institution: event.target.value })}
              disabled={busy}
            />
          </Field>
          <Field label="Type" htmlFor="account-edit-kind">
            <Select
              value={draft.kind}
              onValueChange={(value) => patch({ kind: value as AccountKind })}
            >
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
              value={draft.account_number}
              onChange={(event) =>
                patch({ account_number: event.target.value })
              }
              disabled={busy}
            />
          </Field>
          <Field label="Label" htmlFor="account-edit-label">
            <Input
              id="account-edit-label"
              value={draft.label}
              onChange={(event) => patch({ label: event.target.value })}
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
              value={draft.display_name}
              onChange={(event) =>
                patch({ display_name: event.target.value })
              }
              disabled={busy}
            />
          </Field>
          <Field label="Counts as asset" htmlFor="account-edit-asset">
            <div className="flex h-9 items-center gap-2">
              <Switch
                id="account-edit-asset"
                checked={draft.is_asset}
                onCheckedChange={(checked) => patch({ is_asset: checked })}
                disabled={busy}
              />
              <span className="text-sm text-muted-foreground">
                {draft.is_asset
                  ? "Asset (counts toward net worth)"
                  : "Liability (loan side)"}
              </span>
            </div>
          </Field>
          <Field
            label="Interest rate %"
            htmlFor="account-edit-rate"
            hint="Mortgage/loan accounts only. Blank clears it."
          >
            <Input
              id="account-edit-rate"
              inputMode="decimal"
              placeholder="4.7500"
              value={draft.interest_rate_percent}
              onChange={(event) =>
                patch({ interest_rate_percent: event.target.value })
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Lender"
            htmlFor="account-edit-lender"
            hint="Optional — mortgage/loan accounts."
          >
            <Input
              id="account-edit-lender"
              value={draft.lender}
              onChange={(event) => patch({ lender: event.target.value })}
              disabled={busy}
            />
          </Field>
          <Field
            label="Loan number"
            htmlFor="account-edit-loan-number"
            hint="Optional."
          >
            <Input
              id="account-edit-loan-number"
              value={draft.loan_number}
              onChange={(event) => patch({ loan_number: event.target.value })}
              disabled={busy}
            />
          </Field>
          <Field label="Notes" htmlFor="account-edit-notes" className="sm:col-span-2">
            <Textarea
              id="account-edit-notes"
              value={draft.notes}
              onChange={(event) => patch({ notes: event.target.value })}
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