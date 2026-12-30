import { useEffect, useMemo, useState, type FormEvent } from "react";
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
import { batchDisplayName } from "@/lib/imports";
import { formatDateTime, isIsoDateString, safeErrorMessage, toIsoDateTime } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import {
  counterpartAccount,
  deriveAccountNumberLabel,
  deriveAccountTypeLabel,
  deriveBoundLabel,
  deriveDirectionLabel,
  deriveGoesToLabel,
  deriveInstitutionLabel,
  deriveLegLabel,
  deriveTransferTypeLabel,
} from "@/lib/transactions";
import type {
  Account,
  AccountsResponse,
  Category,
  FinancialInstitution,
  FinancialInstitutionsResponse,
  IncomeSourcesResponse,
  ImportBatch,
  Transaction,
  TransactionUpdate,
  TransferRow,
  TransfersResponse,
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
 * §12.7zxy: the Row-details block — the user's 2026-12-27 ask ("the edit
 * dialog should carry the full column set of the transaction table"):
 * the read-only identity columns the grid derives (ID, Account type,
 * Account #, Financial institution, Leg, Bound, Transfer type, Direction,
 * Imported from, Audit, Goes to) render through the SAME shared
 * derivations (``@/lib/transactions``) the grid uses, so the dialog can
 * never disagree with the row it edits. The lookups the derivations need
 * (institutions / batches / the transfers ledger) load INSIDE the dialog
 * like the accounts list; each failed fetch degrades its columns to the
 * derivations' fallback values, never an error state. The row type is the
 * FULL ``Transaction`` — every caller already casts a complete grid row.
 *
 * Escape or the backdrop closes the dialog; focus lands on the first
 * field on open.
 */
export interface EditableTransactionRow extends Transaction {}

/** §12.7zxy: the Row-details block's derived values — every label the
 *  block renders comes from the SHARED derivation module (one rule, the
 *  grid's and the dialog's columns can never disagree). */
interface RowDetails {
  id: string;
  accountType: string;
  accountNumber: string;
  institution: string;
  leg: string;
  bound: string;
  transferType: string;
  direction: string;
  importedFrom: string;
  audit: string;
  /** §12.7zzy: the "Goes to" detail — the bound-ACCOUNT NAME (the same
   *  rule as the grid's column: ``deriveAccountNameLabel``). */
  destination: string;
}

/** The optional lookup inputs the Row-details derivations resolve
 *  through (undefined when the corresponding fetch failed/loaded). */
interface DetailLookups {
  accounts?: Account[];
  institutions?: FinancialInstitution[];
  batches?: ImportBatch[];
  transfers?: TransferRow[];
  categories: Category[];
}

/**
 * Derive the Row-details labels for one row — the same pure functions the
 * all-transactions grid's columns call, wired over the dialog's own
 * lookups. Missing data degrades through each derivation's own fallback
 * (a failed fetch leaves the block alive: "Unbound"/"—"/"Unpaired").
 */
function deriveRowDetails(
  row: EditableTransactionRow,
  lookups: DetailLookups,
): RowDetails {
  const accountById = new Map(
    (lookups.accounts ?? []).map((account) => [account.id, account]),
  );
  const institutionById = new Map(
    (lookups.institutions ?? []).map((institution) => [
      institution.id,
      institution.canonical_name,
    ]),
  );
  const batchById = new Map(
    (lookups.batches ?? []).map((batch) => [batch.id, batch]),
  );
  const transferById = new Map(
    (lookups.transfers ?? []).map((transfer) => [transfer.id, transfer]),
  );
  const transferNames = new Set(
    lookups.categories.filter((category) => category.is_transfer).map((category) => category.name),
  );
  const account =
    row.account_id != null ? accountById.get(row.account_id) : undefined;
  const batch =
    row.import_batch_id != null ? batchById.get(row.import_batch_id) : undefined;
  const transfer =
    row.transfer_pair_id != null
      ? transferById.get(row.transfer_pair_id)
      : undefined;
  // §12.7zoo-next (the 2026-12-30 model): the counterpart's kind decides
  // a paired row's transfer PURPOSE — the same rule the grid's column
  // reads through the shared derivation.
  const counterpart = counterpartAccount(row, transfer, accountById);
  return {
    id: String(row.id),
    accountType: deriveAccountTypeLabel(account),
    accountNumber: deriveAccountNumberLabel(account),
    institution: deriveInstitutionLabel(
      row.financial_institution_id,
      institutionById,
      account?.institution,
    ),
    leg: deriveLegLabel(row, transferNames),
    bound: deriveBoundLabel(row, transferNames, transfer, accountById),
    transferType: deriveTransferTypeLabel(
      row,
      transferNames,
      account?.kind,
      counterpart?.kind,
    ),
    direction: deriveDirectionLabel(row, account?.kind),
    importedFrom:
      row.import_batch_id == null
        ? ""
        : batch !== undefined
          ? batchDisplayName(batch)
          : `batch ${row.import_batch_id}`,
    audit: row.created_at == null ? "—" : formatAudit(row),
    // §12.7zoo-next (the 2026-12-30 model): the "Goes to" detail is the
    // row's DESTINATION — the same rule as the grid's Goes-to column
    // (the counterpart for a transfer row, the filed account otherwise).
    destination: deriveGoesToLabel(row, transferNames, transfer, accountById),
  };
}

/** The Audit column's wording — "Imported <created_at>", plus " · edited
 *  <updated_at>" once the row was edited (the grid's shared copy). */
function formatAudit(row: EditableTransactionRow): string {
  if (row.created_at == null) return "—";
  const imported = `Imported ${formatDateTime(row.created_at)}`;
  return row.updated_at != null
    ? `${imported} · edited ${formatDateTime(row.updated_at)}`
    : imported;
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

  /** §12.7zxy: the lookups the Row-details derivations need — the
   *  financial-institution tier (the Financial-institution column), the
   *  import batches (the Imported-from column) and the transfers ledger
   *  (the Bound column). Each fetch degrades on failure: the derivation's
   *  own fallback values ("—"/"Unbound"/"Unpaired") render instead. */
  const institutions = useAsyncData<FinancialInstitutionsResponse>(
    () => api.get<FinancialInstitutionsResponse>("/api/accounts/institutions"),
    [],
  );
  const batches = useAsyncData<ImportBatch[]>(
    () => api.get<ImportBatch[]>("/api/imports/batches"),
    [],
  );
  const transfers = useAsyncData<TransfersResponse>(
    () => api.get<TransfersResponse>("/api/accounts/transfers"),
    [],
  );

  const detail = useMemo(
    () =>
      deriveRowDetails(row, {
        accounts: accounts.data?.accounts ?? undefined,
        institutions: institutions.data?.institutions ?? undefined,
        batches: batches.data ?? undefined,
        transfers: transfers.data?.transfers ?? undefined,
        categories,
      }),
    [row, accounts.data, institutions.data, batches.data, transfers.data, categories],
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

        {/* §12.7zxy: the Row-details block — the read-only identity
          columns the all-transactions grid derives (the user's
          2026-12-27 ask: the dialog carries the table's full column
          set). The labels come from the SHARED derivation module, so the
          block never disagrees with the grid; loading lookups render
          "…", a failed fetch degrades to the derivation's fallback
          value ("—"/"Unbound"/"Unpaired") — never an error state. */}
        <div className="mt-4 border-t pt-3">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Row details
          </h3>
          <dl className="mt-2 grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
            <DetailTerm label="ID" value={detail.id} />
            <DetailTerm
              label="Account type"
              value={detail.accountType}
              loading={accounts.loading && accounts.data === null}
              fallback="Unbound"
            />
            <DetailTerm
              label="Account #"
              value={detail.accountNumber === "" ? "—" : detail.accountNumber}
              loading={accounts.loading && accounts.data === null}
            />
            <DetailTerm
              label="Financial institution"
              value={detail.institution}
              loading={institutions.loading && institutions.data === null}
              fallback="—"
            />
            <DetailTerm
              label="Leg"
              value={detail.leg}
              loading={batches.loading && batches.data === null}
              fallback="—"
            />
            <DetailTerm
              label="Bound"
              value={detail.bound}
              loading={transfers.loading && transfers.data === null}
              fallback="Unpaired"
            />
            <DetailTerm
              label="Transfer type"
              value={detail.transferType}
              loading={transfers.loading && transfers.data === null}
              fallback="Payment"
            />
            <DetailTerm label="Direction" value={detail.direction} />
            <DetailTerm
              label="Imported from"
              value={detail.importedFrom === "" ? "— manual —" : detail.importedFrom}
              loading={batches.loading && batches.data === null}
              fallback="— manual —"
            />
            <DetailTerm label="Audit" value={detail.audit} />
            <DetailTerm
              label="Goes to"
              value={detail.destination}
              loading={accounts.loading && accounts.data === null}
              fallback="Payments"
            />
          </dl>
        </div>
      </div>
    </div>
  );
}

/** One read-only Row-details entry: the term + its derived value (the
 *  grid's wording); a still-loading lookup renders "…" so the block never
 *  flashes a wrong label. */
function DetailTerm({
  label,
  value,
  loading = false,
  fallback,
}: {
  label: string;
  value: string;
  loading?: boolean;
  /** The value a failed fetch degrades to (the derivation's own
   *  fallback — the block stays alive on a lookup error). */
  fallback?: string;
}) {
  return (
    <div className="flex items-baseline justify-between gap-3 sm:border-b sm:border-dotted">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="text-right">
        {loading ? (
          <span className="text-muted-foreground">…</span>
        ) : value === "" ? (
          <span className="text-muted-foreground">{fallback ?? "—"}</span>
        ) : (
          value
        )}
      </dd>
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