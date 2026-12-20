import { useEffect, useState, type FormEvent } from "react";
import { Info, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { ErrorState, LoadingState } from "@/components/common/States";
import { Field } from "@/components/forms/Field";
import { BankImportCard } from "@/components/imports/BankImportCard";
import { BankCategoryAliasesCard } from "@/components/imports/BankCategoryAliasesCard";
import { ImportHistoryCard } from "@/components/imports/ImportHistoryCard";
import {
  DocumentUploadCard,
  MortgageSummaryCard,
} from "@/components/imports/DocumentUploadCard";
import { MortgagePlannerCard } from "@/components/mortgage/MortgagePlannerCard";
import { RecurringSchedulesCard } from "@/components/recurring/RecurringSchedulesCard";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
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
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import {
  normalizeBudgetTargets,
} from "@/lib/budget";
import {
  isDecimalInRange,
  isIntegerInRange,
  isIsoDateString,
  isNonNegativeDecimal,
  negatePositiveAmount,
  safeErrorMessage,
  todayIsoDate,
  toIsoDateTime,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type {
  Category,
  PaymentsSettings,
  Transaction,
} from "@/types";

const DEFAULT_PAYMENTS_SETTINGS: PaymentsSettings = {
  forecast_months: 12,
  history_months: 6,
  monthly_inflation_percent: "0.00",
  recurring_monthly_payments: "0.00",
  budget_targets: {},
};

export function PaymentsSettingsTab() {
  const state = useAsyncData(
    () => api.get<PaymentsSettings>("/api/payments/settings"),
    [],
  );
  const categories = useAsyncData(
    () => api.get<Category[]>("/api/tracker/categories"),
    [],
  );
  const paymentCategories = (categories.data ?? []).filter(
    (category) => !category.is_income,
  );
  const categoryNames = paymentCategories.map((category) => category.name);
  // Bumping this remounts the mortgage summary card, refreshing it after
  // each committed document upload (the upload card's onCommitted callback).
  const [documentsNonce, setDocumentsNonce] = useState(0);
  // Bumping this remounts the import-history card, refreshing it after each
  // CSV commit, bank-statement commit or batch revert.
  const [importsNonce, setImportsNonce] = useState(0);
  // Bumping this reloads the bank-category aliases card after a mapping.
  const [aliasesNonce, setAliasesNonce] = useState(0);

  const [form, setForm] = useState({
    date: todayIsoDate(),
    description: "",
    amount: "",
    category: "",
    subcategory: "",
    notes: "",
  });
  const [formError, setFormError] = useState<string | null>(null);
  const [formBusy, setFormBusy] = useState(false);

  useEffect(() => {
    if (form.category === "" && paymentCategories.length > 0) {
      setForm((prev) => ({ ...prev, category: paymentCategories[0].name }));
    }
  }, [paymentCategories, form.category]);

  async function submitPayment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form.description.trim()) {
      setFormError("Description is required.");
      return;
    }
    const signedAmount = negatePositiveAmount(form.amount);
    if (signedAmount === null) {
      setFormError("Amount must be positive with up to 2 decimals.");
      return;
    }
    if (!form.category) {
      setFormError("Select a payment category.");
      return;
    }
    if (!isIsoDateString(form.date)) {
      setFormError("Enter a valid date.");
      return;
    }
    setFormBusy(true);
    setFormError(null);
    try {
      await api.post<Transaction>("/api/tracker/transactions", {
        date: toIsoDateTime(form.date),
        description: form.description.trim(),
        amount: signedAmount,
        category: form.category,
        subcategory: form.subcategory.trim(),
        is_child_support: form.category === "Child Support",
        notes: form.notes.trim(),
        source: "Manual",
      });
      toast.success("Payment recorded");
      setForm((prev) => ({
        ...prev,
        description: "",
        amount: "",
        subcategory: "",
        notes: "",
      }));
    } catch (err) {
      setFormError(safeErrorMessage(err));
    } finally {
      setFormBusy(false);
    }
  }

  if (state.loading && !state.data) {
    return <LoadingState label="Loading payment settings…" />;
  }
  if (state.error && !state.data) {
    return <ErrorState message={state.error} onRetry={state.reload} />;
  }
  if (!state.data) return null;
  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle>Add payment</CardTitle>
          <CardDescription>
            Record a one-time payment outflow. It is stored as a negative
            ledger transaction.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {formError && (
            <Alert variant="destructive" className="mb-4">
              <AlertTitle>Could not add payment</AlertTitle>
              <AlertDescription>{formError}</AlertDescription>
            </Alert>
          )}
          <form onSubmit={submitPayment} className="grid gap-4 sm:grid-cols-2">
            <Field label="Date" htmlFor="payment-date">
              <Input
                id="payment-date"
                type="date"
                value={form.date}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    date: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field label="Amount (USD)" htmlFor="payment-amount">
              <Input
                id="payment-amount"
                inputMode="decimal"
                placeholder="1500.00"
                value={form.amount}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    amount: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field
              label="Description"
              htmlFor="payment-description"
              className="sm:col-span-2"
            >
              <Input
                id="payment-description"
                placeholder="Mortgage payment"
                value={form.description}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    description: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field label="Category" htmlFor="payment-category">
              <Select
                value={form.category}
                onValueChange={(value) =>
                  setForm((prev) => ({ ...prev, category: value }))
                }
                disabled={formBusy || categoryNames.length === 0}
              >
                <SelectTrigger id="payment-category">
                  <SelectValue placeholder="Select category" />
                </SelectTrigger>
                <SelectContent>
                  {categoryNames.map((name) => (
                    <SelectItem key={name} value={name}>
                      {name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field
              label="Subcategory (optional)"
              htmlFor="payment-subcategory"
            >
              <Input
                id="payment-subcategory"
                value={form.subcategory}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    subcategory: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <Field
              label="Notes (optional)"
              htmlFor="payment-notes"
              className="sm:col-span-2"
            >
              <Textarea
                id="payment-notes"
                rows={2}
                value={form.notes}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    notes: event.target.value,
                  }))
                }
                disabled={formBusy}
              />
            </Field>
            <div className="sm:col-span-2">
              <Button
                type="submit"
                disabled={formBusy || categoryNames.length === 0}
              >
                {formBusy ? "Recording…" : "Add payment"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <BankImportCard
        categories={categories.data ?? []}
        onImported={() => setImportsNonce((value) => value + 1)}
        onAliasChanged={() => setAliasesNonce((value) => value + 1)}
      />

      <BankCategoryAliasesCard reloadNonce={aliasesNonce} />

      <ImportHistoryCard key={importsNonce} />

      <DocumentUploadCard
        kind="bank_statement"
        title="Import bank statement (PDF or text)"
        description="Upload a bank statement PDF (or paste its text) to extract transactions, review the preview with suggested categories and duplicate flags, then commit them to the ledger."
        onCommitted={() => {
          setDocumentsNonce((value) => value + 1);
          setImportsNonce((value) => value + 1);
        }}
      />

      <MortgageSummaryCard
        key={documentsNonce}
        onScheduleSeeded={() => setDocumentsNonce((value) => value + 1)}
      />

      <MortgagePlannerCard key={`planner-${documentsNonce}`} />

      <DocumentUploadCard
        kind="mortgage"
        title="Import mortgage statement"
        description="Upload a mortgage statement with a text layer (or paste the statement text) to extract the lender, payment split and remaining balance, review the preview, then commit it."
        onCommitted={() => setDocumentsNonce((value) => value + 1)}
      />

      <RecurringSchedulesCard
        kind="payment"
        categoryOptions={categoryNames}
      />

      <PaymentsSettingsForm
        initial={state.data}
        onSaved={(updated) => state.setData(updated)}
        categoryOptions={categoryNames}
      />
    </div>
  );
}

function PaymentsSettingsForm({
  initial,
  onSaved,
  categoryOptions,
}: {
  initial: PaymentsSettings;
  onSaved: (settings: PaymentsSettings) => void;
  categoryOptions: string[];
}) {
  const [form, setForm] = useState({
    forecast_months: String(initial.forecast_months),
    history_months: String(initial.history_months),
    monthly_inflation_percent: initial.monthly_inflation_percent,
    recurring_monthly_payments: initial.recurring_monthly_payments,
  });
  /** §11.8: budget target rows (category → monthly target string). */
  const [budgetRows, setBudgetRows] = useState<{ category: string; target: string }[]>(
    Object.entries(initial.budget_targets ?? {}).map(([category, target]) => ({
      category,
      target,
    })),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isIntegerInRange(form.forecast_months, 1, 120)) {
      setError("Forecast horizon must be between 1 and 120 months.");
      return;
    }
    if (!isIntegerInRange(form.history_months, 1, 60)) {
      setError("History window must be between 1 and 60 months.");
      return;
    }
    if (!isDecimalInRange(form.monthly_inflation_percent, "-100", "100")) {
      setError("Monthly inflation % must be between -100 and 100.");
      return;
    }
    if (!isNonNegativeDecimal(form.recurring_monthly_payments, 2)) {
      setError(
        "Recurring monthly payments must be a non-negative amount with up to 2 decimals.",
      );
      return;
    }
    // §11.8: validate + normalize the budget target rows before saving.
    const targetMap = normalizeBudgetTargets(
      Object.fromEntries(
        budgetRows.map((row) => [row.category, row.target]),
      ),
    );
    for (const [category, target] of Object.entries(targetMap)) {
      if (!isNonNegativeDecimal(target, 2)) {
        setError(
          `Budget target for "${category}" must be a non-negative amount with up to 2 decimals.`,
        );
        return;
      }
    }
    setBusy(true);
    setError(null);
    try {
      const updated = await api.put<PaymentsSettings>("/api/payments/settings", {
        forecast_months: Number.parseInt(form.forecast_months, 10),
        history_months: Number.parseInt(form.history_months, 10),
        monthly_inflation_percent: form.monthly_inflation_percent.trim(),
        recurring_monthly_payments: form.recurring_monthly_payments.trim(),
        budget_targets: targetMap,
      });
      onSaved(updated);
      toast.success("Payment settings saved");
    } catch (err) {
      setError(safeErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-6">
      <Alert>
        <Info className="size-4" />
        <AlertTitle>Payment forecast assumptions</AlertTitle>
        <AlertDescription>
          Saved values drive payment forecasts and combined Overall
          projections. Recurring schedules are managed in the Payments
          Schedules card above; when any schedule exists it takes precedence
          over the recurring monthly override.
        </AlertDescription>
      </Alert>

      {error && (
        <Alert variant="destructive">
          <AlertTitle>Could not save settings</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Forecast assumptions</CardTitle>
          <CardDescription>
            Trailing history window, inflation, and optional recurring override.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2">
          <Field
            label="Forecast horizon (months)"
            htmlFor="payment-set-months"
            hint="1 to 120 months"
          >
            <Input
              id="payment-set-months"
              inputMode="numeric"
              value={form.forecast_months}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  forecast_months: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="History window (months)"
            htmlFor="payment-set-history"
            hint="1 to 60 months"
          >
            <Input
              id="payment-set-history"
              inputMode="numeric"
              value={form.history_months}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  history_months: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Monthly inflation (%)"
            htmlFor="payment-set-inflation"
            hint="-100 to 100 (e.g. 0.25)"
          >
            <Input
              id="payment-set-inflation"
              inputMode="decimal"
              value={form.monthly_inflation_percent}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  monthly_inflation_percent: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Recurring monthly payments override (USD)"
            htmlFor="payment-set-recurring"
            hint="Used when no recurring schedules exist"
          >
            <Input
              id="payment-set-recurring"
              inputMode="decimal"
              value={form.recurring_monthly_payments}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  recurring_monthly_payments: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Budget targets</CardTitle>
          <CardDescription>
            Monthly target per payment category. The Payments report compares
            each target against the trailing 3-month average spend.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {budgetRows.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No budget targets yet. Add one to start tracking a category.
            </p>
          ) : (
            budgetRows.map((row, index) => (
              <div key={index} className="flex flex-wrap items-end gap-2">
                <div className="space-y-1">
                  <label
                    htmlFor={`budget-category-${index}`}
                    className="text-xs text-muted-foreground"
                  >
                    Category
                  </label>
                  <Select
                    value={row.category}
                    onValueChange={(value) =>
                      setBudgetRows((prev) =>
                        prev.map((item, itemIndex) =>
                          itemIndex === index
                            ? { ...item, category: value }
                            : item,
                        ),
                      )
                    }
                    disabled={busy}
                  >
                    <SelectTrigger
                      id={`budget-category-${index}`}
                      className="h-9 w-52"
                    >
                      <SelectValue placeholder="Pick a category" />
                    </SelectTrigger>
                    <SelectContent>
                      {categoryOptions.map((name) => (
                        <SelectItem key={name} value={name}>
                          {name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1">
                  <label
                    htmlFor={`budget-target-${index}`}
                    className="text-xs text-muted-foreground"
                  >
                    Monthly target (USD)
                  </label>
                  <Input
                    id={`budget-target-${index}`}
                    className="h-9 w-40"
                    inputMode="decimal"
                    value={row.target}
                    onChange={(event) =>
                      setBudgetRows((prev) =>
                        prev.map((item, itemIndex) =>
                          itemIndex === index
                            ? { ...item, target: event.target.value }
                            : item,
                        ),
                      )
                    }
                    disabled={busy}
                  />
                </div>
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  aria-label={`Remove budget target for ${row.category || "row"}`}
                  disabled={busy}
                  onClick={() =>
                    setBudgetRows((prev) =>
                      prev.filter((_item, itemIndex) => itemIndex !== index),
                    )
                  }
                >
                  <Trash2 className="size-4" />
                </Button>
              </div>
            ))
          )}
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() =>
              setBudgetRows((prev) => [
                ...prev,
                {
                  category: categoryOptions[0] ?? "",
                  target: "",
                },
              ])
            }
          >
            <Plus className="size-3.5" />
            Add target
          </Button>
        </CardContent>
      </Card>

      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save payment settings"}
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={() => {
            setForm({
              forecast_months: String(
                DEFAULT_PAYMENTS_SETTINGS.forecast_months,
              ),
              history_months: String(DEFAULT_PAYMENTS_SETTINGS.history_months),
              monthly_inflation_percent:
                DEFAULT_PAYMENTS_SETTINGS.monthly_inflation_percent,
              recurring_monthly_payments:
                DEFAULT_PAYMENTS_SETTINGS.recurring_monthly_payments,
            });
            setBudgetRows([]);
          }}
          disabled={busy}
        >
          Reset to defaults
        </Button>
      </div>
    </form>
  );
}
