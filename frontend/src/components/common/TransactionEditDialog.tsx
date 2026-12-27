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
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { accountDisplayName } from "@/lib/accounts";
import { isIsoDateString, safeErrorMessage, toIsoDateTime } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type {
  AccountsResponse,
  Category,
  IncomeSourcesResponse,
  Transaction,
  TransactionUpdate,
} from "@/types";

/**
 * Inline edit dialog for one transaction row (Payments/Incomes grids).
 * Pre-filled from the row; submits ``PUT /api/tracker/transactions/{id}``
 * with the full editable surface. The category Select lists every known
 * category — the backend validates the sign rule (payment rows stay
 * negative unless the target category is transfer/sign-agnostic) and any
 * 400 detail surfaces inside the dialog.
 *
 * §12.7zm: the dialog also carries the account binding — an Account Select
 * with an "Unbound" item; the backend validates the id and ``null``
 * unbinds. The accounts list loads INSIDE the dialog (both grid callers
 * stay prop-free); the binding never blocks a save — a failed fetch just
 * leaves the row's existing binding untouched.
 *
 * Escape or the backdrop closes the dialog; focus lands on the first
 * field on open.
 */
export interface EditableTransactionRow {
  id: number;
  date: string;
  description: string;
  amount: string;
  category: string;
  subcategory: string;
  is_child_support: boolean;
  source: string;
  notes: string;
  source_id?: number | null;
  account_id?: number | null;
  /** §12.7zxk: the direction bucket tag (null = untagged). */
  bucket?: "deposit" | "payment" | "loan" | null;
}

export function TransactionEditDialog({
  row,
  categories,
  categoriesLoading,
  categoriesError,
  onRetryCategories,
  onCancel,
  onSaved,
}: {
  row: EditableTransactionRow;
  categories: Category[];
  categoriesLoading: boolean;
  categoriesError: string | null;
  onRetryCategories: () => void;
  onCancel: () => void;
  onSaved: () => void;
}) {
  const [form, setForm] = useState(() => draftFromRow(row));
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  /** Income sources for the optional S4 binding select. */
  const sources = useAsyncData<IncomeSourcesResponse>(
    () => api.get<IncomeSourcesResponse>("/api/incomes/sources"),
    [],
  );

  /** §12.7zm: accounts for the account-binding select (§3.4 R4). */
  const accounts = useAsyncData<AccountsResponse>(
    () => api.get<AccountsResponse>("/api/accounts"),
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
    if (!form.description.trim()) {
      setFormError("Description is required.");
      return;
    }
    if (!form.amount.trim()) {
      setFormError("Amount is required.");
      return;
    }
    if (!form.category) {
      setFormError("Select a category.");
      return;
    }
    if (!isIsoDateString(form.date)) {
      setFormError("Enter a valid date (YYYY-MM-DD).");
      return;
    }
    setBusy(true);
    setFormError(null);
    try {
      const payload: TransactionUpdate = {
        date: toIsoDateTime(form.date),
        description: form.description.trim(),
        amount: form.amount.trim(),
        category: form.category,
        subcategory: form.subcategory.trim(),
        is_child_support: form.is_child_support,
        source: form.source.trim() || "Manual",
        notes: form.notes.trim(),
        account_id: form.account_id,
        source_id: form.source_id,
        bucket: form.bucket,
      };
      await api.put<Transaction>(`/api/tracker/transactions/${row.id}`, payload);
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
        aria-label="Edit transaction"
        className="w-full max-w-lg rounded-lg border bg-background p-4 shadow-lg sm:p-6"
      >
        <div className="mb-4 flex items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold">Edit transaction</h2>
            <p className="text-sm text-muted-foreground">
              Correct a mis-filed row in place — the reports re-aggregate
              immediately.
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
          <Field label="Date" htmlFor="edit-tx-date">
            <Input
              id="edit-tx-date"
              type="date"
              value={form.date}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, date: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field label="Amount (signed)" htmlFor="edit-tx-amount">
            <Input
              id="edit-tx-amount"
              type="text"
              inputMode="decimal"
              value={form.amount}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, amount: event.target.value }))
              }
              disabled={busy}
              aria-describedby="edit-tx-amount-hint"
            />
            <p id="edit-tx-amount-hint" className="text-xs text-muted-foreground">
              Negative for payments, positive for income; transfer and Refund
              categories accept either sign.
            </p>
          </Field>
          <Field label="Description" htmlFor="edit-tx-description" className="sm:col-span-2">
            <Input
              id="edit-tx-description"
              type="text"
              value={form.description}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, description: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field label="Category" htmlFor="edit-tx-category">
            {categoriesLoading ? (
              <p className="text-sm text-muted-foreground">Loading categories…</p>
            ) : categoriesError !== null ? (
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                <span>Categories failed to load.</span>
                <Button type="button" variant="outline" size="sm" onClick={onRetryCategories}>
                  Retry
                </Button>
              </div>
            ) : (
              <Select
                value={form.category}
                onValueChange={(value) =>
                  setForm((prev) => ({ ...prev, category: value }))
                }
                disabled={busy}
              >
                <SelectTrigger id="edit-tx-category" aria-label="Category">
                  <SelectValue placeholder="Select a category" />
                </SelectTrigger>
                <SelectContent>
                  {categories.map((category) => (
                    <SelectItem key={category.id} value={category.name}>
                      {category.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          </Field>
          <Field label="Subcategory" htmlFor="edit-tx-subcategory">
            <Input
              id="edit-tx-subcategory"
              type="text"
              value={form.subcategory}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, subcategory: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field label="Source label" htmlFor="edit-tx-source">
            <Input
              id="edit-tx-source"
              type="text"
              value={form.source}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, source: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field label="Income source" htmlFor="edit-tx-source-id" hint="Where the deposit came from (income rows only).">
            {sources.loading && sources.data === null ? (
              <p className="text-sm text-muted-foreground">Loading sources…</p>
            ) : (
              <Select
                value={form.source_id === null ? "none" : String(form.source_id)}
                onValueChange={(value) =>
                  setForm((prev) => ({
                    ...prev,
                    source_id: value === "none" ? null : Number(value),
                  }))
                }
                disabled={busy}
              >
                <SelectTrigger id="edit-tx-source-id" aria-label="Income source">
                  <SelectValue placeholder="Unassigned" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">Unassigned</SelectItem>
                  {(sources.data?.sources ?? []).map((source) => (
                    <SelectItem key={source.id} value={String(source.id)}>
                      {source.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          </Field>
          <Field
            label="Bucket"
            htmlFor="edit-tx-bucket"
            hint="Which world this row belongs to — deposit in, payment out, loan servicing."
          >
            <Select
              value={form.bucket === null ? "none" : form.bucket}
              onValueChange={(value) =>
                setForm((prev) => ({
                  ...prev,
                  bucket:
                    value === "none"
                      ? null
                      : (value as NonNullable<typeof form.bucket>),
                }))
              }
              disabled={busy}
            >
              <SelectTrigger id="edit-tx-bucket" aria-label="Bucket">
                <SelectValue placeholder="None" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="deposit">Deposit</SelectItem>
                <SelectItem value="payment">Payment</SelectItem>
                <SelectItem value="loan">Loan</SelectItem>
                <SelectItem value="none">— none — (untagged)</SelectItem>
              </SelectContent>
            </Select>
          </Field>
          <Field label="Notes" htmlFor="edit-tx-notes" className="sm:col-span-2">
            <Textarea
              id="edit-tx-notes"
              value={form.notes}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, notes: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field label="Account" htmlFor="edit-tx-account-id" hint="Which banking account this row belongs to.">
            {accounts.loading && accounts.data === null ? (
              <p className="text-sm text-muted-foreground">Loading accounts…</p>
            ) : accounts.error !== null ? (
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                <span>Accounts failed to load.</span>
                <Button type="button" variant="outline" size="sm" onClick={accounts.reload}>
                  Retry
                </Button>
              </div>
            ) : (
              <Select
                value={form.account_id === null ? "none" : String(form.account_id)}
                onValueChange={(value) =>
                  setForm((prev) => ({
                    ...prev,
                    account_id: value === "none" ? null : Number(value),
                  }))
                }
                disabled={busy}
              >
                <SelectTrigger id="edit-tx-account-id" aria-label="Account">
                  <SelectValue placeholder="Unbound" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">Unbound</SelectItem>
                  {(accounts.data?.accounts ?? []).map((account) => (
                    <SelectItem key={account.id} value={String(account.id)}>
                      {accountDisplayName(account)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          </Field>
          <div className="flex items-center gap-2 sm:col-span-2">
            <input
              id="edit-tx-child-support"
              type="checkbox"
              checked={form.is_child_support}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  is_child_support: event.target.checked,
                }))
              }
              disabled={busy}
              className="size-4"
            />
            <label htmlFor="edit-tx-child-support" className="text-sm">
              Count as child support
            </label>
          </div>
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

function draftFromRow(row: EditableTransactionRow) {
  return {
    date: row.date.slice(0, 10),
    description: row.description,
    amount: row.amount,
    category: row.category,
    subcategory: row.subcategory,
    is_child_support: row.is_child_support,
    source: row.source,
    notes: row.notes,
    source_id: row.source_id ?? null,
    account_id: row.account_id ?? null,
    bucket: row.bucket ?? null,
  };
}