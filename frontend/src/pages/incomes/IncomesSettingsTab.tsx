import { useEffect, useState, type FormEvent } from "react";
import { Info } from "lucide-react";
import { toast } from "sonner";

import { ErrorState, LoadingState } from "@/components/common/States";
import { Field } from "@/components/forms/Field";
import { BankImportCard } from "@/components/imports/BankImportCard";
import { BankCategoryAliasesCard } from "@/components/imports/BankCategoryAliasesCard";
import { ImportHistoryCard } from "@/components/imports/ImportHistoryCard";
import {
  DocumentUploadCard,
  TaxDocumentsHistoryCard,
} from "@/components/imports/DocumentUploadCard";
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
  isDecimalInRange,
  isIntegerInRange,
  isIsoDateString,
  isNonNegativeDecimal,
  safeErrorMessage,
  todayIsoDate,
  toIsoDateTime,
  validatePositiveAmount,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type { Category, IncomesSettings, Transaction } from "@/types";

const DEFAULT_INCOMES_SETTINGS: IncomesSettings = {
  forecast_months: 12,
  history_months: 6,
  monthly_growth_percent: "0.00",
  recurring_monthly_income: "0.00",
};

export function IncomesSettingsTab() {
  const state = useAsyncData(
    () => api.get<IncomesSettings>("/api/incomes/settings"),
    [],
  );
  const categories = useAsyncData(
    () => api.get<Category[]>("/api/tracker/categories"),
    [],
  );
  // Bumping this remounts the W-2 history card, refreshing it after each
  // committed document upload (the upload card's onCommitted callback).
  const [documentsNonce, setDocumentsNonce] = useState(0);
  // Bumping this remounts the import-history card, refreshing it after each
  // CSV commit, bank-statement commit or batch revert.
  const [importsNonce, setImportsNonce] = useState(0);
  // Bumping this reloads the bank-category aliases card after a mapping.
  const [aliasesNonce, setAliasesNonce] = useState(0);
  const incomeCategories = (categories.data ?? []).filter(
    (category) => category.is_income,
  );
  const categoryNames = incomeCategories.map((category) => category.name);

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
    if (form.category === "" && incomeCategories.length > 0) {
      setForm((prev) => ({ ...prev, category: incomeCategories[0].name }));
    }
  }, [incomeCategories, form.category]);

  async function submitIncome(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form.description.trim()) {
      setFormError("Description is required.");
      return;
    }
    const amount = validatePositiveAmount(form.amount);
    if (amount === null) {
      setFormError("Amount must be positive with up to 2 decimals.");
      return;
    }
    if (!form.category) {
      setFormError("Select an income category.");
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
        amount,
        category: form.category,
        subcategory: form.subcategory.trim(),
        notes: form.notes.trim(),
        source: "Manual",
      });
      toast.success("Income recorded");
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
    return <LoadingState label="Loading income settings…" />;
  }
  if (state.error && !state.data) {
    return <ErrorState message={state.error} onRetry={state.reload} />;
  }
  if (!state.data) return null;
  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle>Add income</CardTitle>
          <CardDescription>
            Record a one-time income transaction. Recurring income belongs in
            the Recurring schedules card below this form.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {formError && (
            <Alert variant="destructive" className="mb-4">
              <AlertTitle>Could not add income</AlertTitle>
              <AlertDescription>{formError}</AlertDescription>
            </Alert>
          )}
          <form onSubmit={submitIncome} className="grid gap-4 sm:grid-cols-2">
            <Field label="Date" htmlFor="income-date">
              <Input
                id="income-date"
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
            <Field label="Amount (USD)" htmlFor="income-amount">
              <Input
                id="income-amount"
                inputMode="decimal"
                placeholder="5000.00"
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
              htmlFor="income-description"
              className="sm:col-span-2"
            >
              <Input
                id="income-description"
                placeholder="Salary"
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
            <Field label="Category" htmlFor="income-category">
              <Select
                value={form.category}
                onValueChange={(value) =>
                  setForm((prev) => ({ ...prev, category: value }))
                }
                disabled={formBusy || categoryNames.length === 0}
              >
                <SelectTrigger id="income-category">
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
            <Field label="Subcategory (optional)" htmlFor="income-subcategory">
              <Input
                id="income-subcategory"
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
              htmlFor="income-notes"
              className="sm:col-span-2"
            >
              <Textarea
                id="income-notes"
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
              <Button type="submit" disabled={formBusy || categoryNames.length === 0}>
                {formBusy ? "Recording…" : "Add income"}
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

      <DocumentUploadCard
        kind="w2"
        title="Import W-2 (PDF or text)"
        description="Upload a W-2 with a text layer (or paste the statement text) to extract employer, EIN, tax year and the money boxes, review the preview, then commit it to the tax documents."
        onCommitted={() => setDocumentsNonce((value) => value + 1)}
      />

      <DocumentUploadCard
        kind="tax_1099"
        title="Import 1099-INT / 1099-DIV (PDF or text)"
        description="Upload a Form 1099-INT or 1099-DIV with a text layer (or paste the statement text) to extract the payer, TIN, tax year and the interest/dividend money boxes, review the preview, then commit it to the tax documents."
        onCommitted={() => setDocumentsNonce((value) => value + 1)}
      />

      <TaxDocumentsHistoryCard key={documentsNonce} />

      <RecurringSchedulesCard
        kind="income"
        categoryOptions={categoryNames}
      />

      <IncomesSettingsForm
        initial={state.data}
        onSaved={(updated) => state.setData(updated)}
      />
    </div>
  );
}

function IncomesSettingsForm({
  initial,
  onSaved,
}: {
  initial: IncomesSettings;
  onSaved: (settings: IncomesSettings) => void;
}) {
  const [form, setForm] = useState({
    forecast_months: String(initial.forecast_months),
    history_months: String(initial.history_months),
    monthly_growth_percent: initial.monthly_growth_percent,
    recurring_monthly_income: initial.recurring_monthly_income,
  });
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
    if (!isDecimalInRange(form.monthly_growth_percent, "-100", "100")) {
      setError("Monthly growth % must be between -100 and 100.");
      return;
    }
    if (!isNonNegativeDecimal(form.recurring_monthly_income, 2)) {
      setError(
        "Recurring monthly income must be a non-negative amount with up to 2 decimals.",
      );
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const updated = await api.put<IncomesSettings>("/api/incomes/settings", {
        forecast_months: Number.parseInt(form.forecast_months, 10),
        history_months: Number.parseInt(form.history_months, 10),
        monthly_growth_percent: form.monthly_growth_percent.trim(),
        recurring_monthly_income: form.recurring_monthly_income.trim(),
      });
      onSaved(updated);
      toast.success("Income settings saved");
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
        <AlertTitle>Income forecast assumptions</AlertTitle>
        <AlertDescription>
          Saved values drive income forecasts and combined Overall projections.
          Recurring schedules are managed in the Incomes Schedules card above;
          when any schedule exists it takes precedence over the recurring
          monthly override.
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
            Trailing history window, growth, and optional recurring override.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2">
          <Field
            label="Forecast horizon (months)"
            htmlFor="income-set-months"
            hint="1 to 120 months"
          >
            <Input
              id="income-set-months"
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
            htmlFor="income-set-history"
            hint="1 to 60 months"
          >
            <Input
              id="income-set-history"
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
            label="Monthly growth (%)"
            htmlFor="income-set-growth"
            hint="-100 to 100 (e.g. 0.50)"
          >
            <Input
              id="income-set-growth"
              inputMode="decimal"
              value={form.monthly_growth_percent}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  monthly_growth_percent: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Recurring monthly income override (USD)"
            htmlFor="income-set-recurring"
            hint="Used when no recurring schedules exist"
          >
            <Input
              id="income-set-recurring"
              inputMode="decimal"
              value={form.recurring_monthly_income}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  recurring_monthly_income: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
        </CardContent>
      </Card>

      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save income settings"}
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={() =>
            setForm({
              forecast_months: String(DEFAULT_INCOMES_SETTINGS.forecast_months),
              history_months: String(DEFAULT_INCOMES_SETTINGS.history_months),
              monthly_growth_percent:
                DEFAULT_INCOMES_SETTINGS.monthly_growth_percent,
              recurring_monthly_income:
                DEFAULT_INCOMES_SETTINGS.recurring_monthly_income,
            })
          }
          disabled={busy}
        >
          Reset to defaults
        </Button>
      </div>
    </form>
  );
}