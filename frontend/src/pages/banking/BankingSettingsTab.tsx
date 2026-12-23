import { useState, type FormEvent } from "react";
import { Landmark, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { ErrorState, LoadingState } from "@/components/common/States";
import { AccountEditDialog } from "@/components/banking/AccountEditDialog";
import { BindBatchesCard } from "@/components/banking/BindBatchesCard";
import { BalanceEditDialog } from "@/components/banking/BalanceEditDialog";
import { Field } from "@/components/forms/Field";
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { api } from "@/lib/api";
import { MerchantRulesSummaryCard } from "@/pages/imports/ImportsRulesTab";
import {
  ACCOUNT_KIND_ORDER,
  accountDisplayName,
  accountKindLabel,
} from "@/lib/accounts";
import { safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type { Account, AccountKind } from "@/types";

const KIND_VALUES = ACCOUNT_KIND_ORDER;

interface AccountForm {
  institution: string;
  kind: AccountKind;
  account_number: string;
  label: string;
  display_name: string;
  is_asset: boolean;
  interest_rate_percent: string;
  lender: string;
  loan_number: string;
  notes: string;
}

const EMPTY_FORM: AccountForm = {
  institution: "",
  kind: "checking",
  account_number: "",
  label: "",
  display_name: "",
  is_asset: true,
  interest_rate_percent: "",
  lender: "",
  loan_number: "",
  notes: "",
};

export function BankingSettingsTab() {
  const accounts = useAsyncData(
    () => api.get<{ accounts: Account[] }>("/api/accounts"),
    [],
  );
  const [form, setForm] = useState<AccountForm>(EMPTY_FORM);
  const [formError, setFormError] = useState<string | null>(null);
  const [formBusy, setFormBusy] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);

  async function submitAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form.institution.trim()) {
      setFormError("Institution is required.");
      return;
    }
    if (!form.label.trim()) {
      setFormError("Label is required.");
      return;
    }
    if (
      form.interest_rate_percent.trim() !== "" &&
      !/^\d+(\.\d{1,4})?$/.test(form.interest_rate_percent.trim())
    ) {
      setFormError("Interest rate must be a number with up to 4 decimals.");
      return;
    }
    setFormBusy(true);
    setFormError(null);
    try {
      await api.post<Account>("/api/accounts", {
        institution: form.institution.trim(),
        kind: form.kind,
        account_number: form.account_number.trim(),
        label: form.label.trim(),
        display_name: form.display_name.trim(),
        is_asset: form.is_asset,
        interest_rate_percent:
          form.interest_rate_percent.trim() === ""
            ? null
            : form.interest_rate_percent.trim(),
        lender: form.lender.trim(),
        loan_number: form.loan_number.trim(),
        notes: form.notes.trim(),
      });
      toast.success("Account created");
      setForm(EMPTY_FORM);
      accounts.reload();
    } catch (err) {
      setFormError(safeErrorMessage(err));
    } finally {
      setFormBusy(false);
    }
  }

  async function deleteAccount(account: Account) {
    setBusyId(account.id);
    try {
      await api.delete<void>(`/api/accounts/${account.id}`);
      toast.success(`Deleted ${accountDisplayName(account)}`);
      accounts.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setBusyId(null);
    }
  }

  /** Slice A (§12.7l): the account whose balance dialog is open. */
  const [balanceAccount, setBalanceAccount] = useState<Account | null>(null);
  /** The account whose edit dialog is open (display name + identity fields). */
  const [editAccount, setEditAccount] = useState<Account | null>(null);

  const data = accounts.data;

  return (
    <div className="space-y-6">
      <BindBatchesCard />

      <Card>
        <CardHeader>
          <CardTitle>Add account</CardTitle>
          <CardDescription>
            Banks, credit cards, mortgages, investments and payroll sources.
            The account number is normalized to digits — formatting (spaces,
            dashes) does not matter.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {formError && (
            <Alert variant="destructive" className="mb-4">
              <AlertTitle>Could not add account</AlertTitle>
              <AlertDescription>{formError}</AlertDescription>
            </Alert>
          )}
          <form onSubmit={submitAccount} className="grid gap-4 sm:grid-cols-2">
            <Field label="Institution" htmlFor="account-institution">
              <Input
                id="account-institution"
                placeholder="Navy Federal Credit Union"
                value={form.institution}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    institution: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field label="Label" htmlFor="account-label">
              <Input
                id="account-label"
                placeholder="NFCU Checking"
                value={form.label}
                onChange={(event) =>
                  setForm((prev) => ({ ...prev, label: event.target.value }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field
              label="Display name"
              htmlFor="account-display-name"
              hint='Optional — the name transfers and reports show, e.g. "Capital One".'
            >
              <Input
                id="account-display-name"
                placeholder="Capital One"
                value={form.display_name}
                onChange={(event) =>
                  setForm((prev) => ({ ...prev, display_name: event.target.value }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field label="Type" htmlFor="account-kind">
              <Select
                value={form.kind}
                onValueChange={(value) =>
                  setForm((prev) => ({
                    ...prev,
                    kind: value as AccountKind,
                  }))
                }
              >
                <SelectTrigger id="account-kind">
                  <SelectValue placeholder="Account type" />
                </SelectTrigger>
                <SelectContent>
                  {KIND_VALUES.map((value) => (
                    <SelectItem key={value} value={value}>
                      {accountKindLabel(value)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field
              label="Account number"
              htmlFor="account-number"
              hint="Parsed automatically from statements and CSV card columns; digits only."
            >
              <Input
                id="account-number"
                inputMode="numeric"
                placeholder="7077096985"
                value={form.account_number}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    account_number: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field label="Counts as asset" htmlFor="account-asset">
              <div className="flex h-9 items-center gap-2">
                <Switch
                  id="account-asset"
                  checked={form.is_asset}
                  onCheckedChange={(checked) =>
                    setForm((prev) => ({ ...prev, is_asset: checked }))
                  }
                  disabled={formBusy}
                />
                <span className="text-sm text-muted-foreground">
                  {form.is_asset
                    ? "Asset (counts toward net worth)"
                    : "Liability (loan side)"}
                </span>
              </div>
            </Field>
            <Field
              label="Interest rate %"
              htmlFor="account-rate"
              hint="Mortgage/loan accounts only."
            >
              <Input
                id="account-rate"
                inputMode="decimal"
                placeholder="4.7500"
                value={form.interest_rate_percent}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    interest_rate_percent: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field label="Lender" htmlFor="account-lender">
              <Input
                id="account-lender"
                value={form.lender}
                onChange={(event) =>
                  setForm((prev) => ({ ...prev, lender: event.target.value }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field label="Loan number" htmlFor="account-loan">
              <Input
                id="account-loan"
                value={form.loan_number}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    loan_number: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <div className="sm:col-span-2">
              <Button type="submit" disabled={formBusy}>
                <Plus className="size-3.5" />
                {formBusy ? "Adding…" : "Add account"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Accounts</CardTitle>
          <CardDescription>
            {data === undefined || data === null
              ? "Loading accounts…"
              : data.accounts.length === 0
                ? "No accounts yet."
                : `${data.accounts.length} account(s).`}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {accounts.loading && !data && (
            <LoadingState label="Loading accounts…" />
          )}
          {accounts.error && (
            <ErrorState message={accounts.error} onRetry={accounts.reload} />
          )}
          {data && data.accounts.length === 0 && (
            <p className="text-sm text-muted-foreground">
              Add your first account above, or import a statement/CSV from the
              Imports inbox.
            </p>
          )}
          {data?.accounts.map((account) => (
            <div
              key={account.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3"
            >
              <div className="flex items-center gap-2">
                <Landmark className="size-4 text-muted-foreground" />
                <div>
                  <p className="text-sm font-medium">
                    {accountDisplayName(account)}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {accountKindLabel(account.kind)}
                    {account.account_number !== ""
                      ? ` · ${account.account_number}`
                      : ""}
                    {account.transaction_count > 0
                      ? ` · ${account.transaction_count} transactions`
                      : ""}
                  </p>
                </div>
              </div>
              <Badge variant={account.is_asset ? "secondary" : "outline"}>
                {account.is_asset ? "Asset" : "Liability"}
              </Badge>
              {account.is_asset && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setBalanceAccount(account)}
                  aria-label={`Record balance for ${accountDisplayName(account)}`}
                >
                  {account.balance === null
                    ? "Record balance"
                    : `Balance ${account.balance}`}
                </Button>
              )}
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setEditAccount(account)}
                aria-label={`Edit ${accountDisplayName(account)}`}
              >
                Edit
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => void deleteAccount(account)}
                disabled={busyId === account.id}
                aria-label={`Delete ${accountDisplayName(account)}`}
              >
                <Trash2 className="size-3.5" />
              </Button>
            </div>
          ))}
        </CardContent>
      </Card>

      {/* §12.7zh: rule authoring lives in Imports → Rules; Banking only
          reports the rule set's size and links there. */}
      <MerchantRulesSummaryCard />

      {balanceAccount !== null && (
        <BalanceEditDialog
          account={balanceAccount}
          onCancel={() => setBalanceAccount(null)}
          onSaved={() => {
            setBalanceAccount(null);
            toast.success("Balance recorded");
            accounts.reload();
          }}
        />
      )}

      {editAccount !== null && (
        <AccountEditDialog
          account={editAccount}
          onCancel={() => setEditAccount(null)}
          onSaved={() => {
            setEditAccount(null);
            toast.success("Account updated");
            accounts.reload();
          }}
        />
      )}
    </div>
  );
}