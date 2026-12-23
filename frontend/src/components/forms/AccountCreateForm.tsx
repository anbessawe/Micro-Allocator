import { useState } from "react";

import { Field } from "@/components/forms/Field";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ACCOUNT_KIND_ORDER, accountKindLabel } from "@/lib/accounts";
import type { Account, AccountKind } from "@/types";

/** One create-account draft's fields (the statement/CSV create-new flows). */
export interface AccountDraft {
  institution: string;
  kind: AccountKind;
  account_number: string;
  label: string;
  display_name: string;
}

/** The commit payload for a created account — the API's account surface. */
export type AccountCreatePayload = Omit<Account, "id" | "transaction_count" | "created_at" | "updated_at" | "balance" | "balance_as_of">;

/** An empty draft with a pre-filled identity (the label parser's split). */
export function emptyAccountDraft(overrides: Partial<AccountDraft> = {}): AccountDraft {
  return {
    institution: "",
    kind: "checking",
    account_number: "",
    label: "",
    display_name: "",
    ...overrides,
  };
}

/**
 * The shared create-account form (statement preview + CSV missing-account
 * flows): institution, type, account number, label and the optional
 * display name — the three fields stay distinct (number → the account
 * number; name → the display name). Validation is client-side only; the
 * backend re-validates on POST.
 */
export function AccountCreateForm({
  idPrefix,
  draft,
  onChange,
  onSubmit,
  onCancel,
  busy = false,
  labelHint,
  submitLabel = "Create account",
}: {
  /** Prefix for the field ids (one form per statement label / CSV item). */
  idPrefix: string;
  draft: AccountDraft;
  onChange: (draft: AccountDraft) => void;
  onSubmit: (draft: AccountDraft) => void;
  onCancel: () => void;
  busy?: boolean;
  /** The Label field's hint (e.g. "Defaults to the CSV's account label"). */
  labelHint?: string;
  /** The submit button's text (the statement flow commits too). */
  submitLabel?: string;
}) {
  const [error, setError] = useState<string | null>(null);

  function submit() {
    if (draft.institution.trim() === "") {
      setError("Institution is required.");
      return;
    }
    setError(null);
    onSubmit(draft);
  }

  return (
    <div className="space-y-3">
      {error !== null && <p className="text-xs text-destructive">{error}</p>}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Institution" htmlFor={`${idPrefix}-institution`}>
          <Input
            id={`${idPrefix}-institution`}
            placeholder="Capital One"
            value={draft.institution}
            onChange={(event) => onChange({ ...draft, institution: event.target.value })}
            disabled={busy}
          />
        </Field>
        <Field label="Type" htmlFor={`${idPrefix}-kind`}>
          <Select
            value={draft.kind}
            onValueChange={(value) => onChange({ ...draft, kind: value as AccountKind })}
          >
            <SelectTrigger id={`${idPrefix}-kind`}>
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
          htmlFor={`${idPrefix}-number`}
          hint="Digits only; formatting does not matter."
        >
          <Input
            id={`${idPrefix}-number`}
            inputMode="numeric"
            placeholder="3097190072"
            value={draft.account_number}
            onChange={(event) =>
              onChange({ ...draft, account_number: event.target.value })
            }
            disabled={busy}
          />
        </Field>
        <Field label="Label" htmlFor={`${idPrefix}-label`} hint={labelHint}>
          <Input
            id={`${idPrefix}-label`}
            value={draft.label}
            onChange={(event) => onChange({ ...draft, label: event.target.value })}
            disabled={busy}
          />
        </Field>
        <Field
          label="Display name"
          htmlFor={`${idPrefix}-display-name`}
          hint="Optional — the name transfers and reports show."
        >
          <Input
            id={`${idPrefix}-display-name`}
            placeholder="Capital One"
            value={draft.display_name}
            onChange={(event) =>
              onChange({ ...draft, display_name: event.target.value })
            }
            disabled={busy}
          />
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" size="sm" onClick={submit} disabled={busy}>
          {submitLabel}
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel} disabled={busy}>
          Cancel
        </Button>
      </div>
    </div>
  );
}