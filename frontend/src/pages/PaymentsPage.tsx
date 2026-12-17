import { useEffect, useState, type FormEvent } from "react";
import type { ColDef } from "ag-grid-community";
import {
  CreditCard,
  Download,
  Info,
  RefreshCw,
  TrendingUp,
} from "lucide-react";
import { useParams } from "react-router-dom";
import { toast } from "sonner";

import { CategoryBreakdownCard } from "@/components/common/CategoryBreakdown";
import { PeriodSelect } from "@/components/common/PeriodSelect";
import { StatCard } from "@/components/common/StatCard";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { Field } from "@/components/forms/Field";
import { DataGrid } from "@/components/grid/DataGrid";
import {
  DeleteActionCell,
  dateFormatter,
  dateTimeFormatter,
  moneyFormatter,
  textFormatter,
  type GridActionContext,
} from "@/components/grid/renderers";
import { RecurringSchedulesCard } from "@/components/recurring/RecurringSchedulesCard";
import {
  ScenarioScheduleEditor,
  scenarioFromRecurring,
  scenarioRequestEntries,
  validateScenarioSchedules,
  type ScenarioScheduleDraft,
} from "@/components/recurring/ScenarioScheduleEditor";
import { SectionTabs } from "@/components/section/SectionTabs";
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
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import {
  formatDate,
  formatMoney,
  isDecimalInRange,
  isIntegerInRange,
  isIsoDateString,
  isNonNegativeDecimal,
  isPositiveDecimal,
  negatePositiveAmount,
  safeErrorMessage,
  todayIsoDate,
  toIsoDateTime,
  validatePositiveAmount,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  Category,
  ChildSupportPayment,
  PaymentForecast,
  PaymentForecastPoint,
  PaymentMonthPoint,
  PaymentReport,
  PaymentsSettings,
  RecurringEntry,
  Transaction,
} from "@/types";

const monthColumns: ColDef<PaymentMonthPoint>[] = [
  { field: "month", headerName: "Month", maxWidth: 140 },
  { field: "payments", headerName: "Payments", valueFormatter: moneyFormatter },
];

const childSupportColumns: ColDef<ChildSupportPayment>[] = [
  { field: "date", headerName: "Date", valueFormatter: dateTimeFormatter },
  { field: "amount", headerName: "Amount", valueFormatter: moneyFormatter },
  { field: "payer", headerName: "Payer", valueFormatter: textFormatter },
  { field: "recipient", headerName: "Recipient", valueFormatter: textFormatter },
  {
    field: "case_number",
    headerName: "Case number",
    valueFormatter: textFormatter,
  },
  { field: "notes", headerName: "Notes", valueFormatter: textFormatter },
];

const TABS = ["report", "forecast", "settings"];

export function PaymentsPage() {
  const { tab = "report" } = useParams<{ tab: string }>();
  const active = TABS.includes(tab) ? tab : "report";
  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-sm font-medium text-muted-foreground">Section</p>
          <h1 className="text-3xl font-semibold tracking-tight">Payments</h1>
          <p className="mt-1 max-w-2xl text-sm text-muted-foreground">
            Record outflows — including child support and mortgage — manage
            recurring payment schedules, and explore deterministic projections.
          </p>
        </div>
        <SectionTabs section="payments" tab={active} />
      </div>
      {active === "report" && <PaymentsReportTab />}
      {active === "forecast" && <PaymentsForecastTab />}
      {active === "settings" && <PaymentsSettingsTab />}
    </div>
  );
}

function PaymentsReportTab() {
  const [days, setDays] = useState(90);
  const report = useAsyncData(
    () => api.get<PaymentReport>(`/api/payments/report?days=${days}`),
    [days],
  );
  const categories = useAsyncData(
    () => api.get<Category[]>("/api/tracker/categories"),
    [],
  );
  const paymentCategories = (categories.data ?? []).filter(
    (category) => !category.is_income,
  );
  const categoryNames = paymentCategories.map((category) => category.name);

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

  const [supportForm, setSupportForm] = useState({
    date: todayIsoDate(),
    amount: "",
    payer: "",
    recipient: "",
    caseNumber: "",
    notes: "",
  });
  const [supportError, setSupportError] = useState<string | null>(null);
  const [supportBusy, setSupportBusy] = useState(false);

  const [busyIds, setBusyIds] = useState<number[]>([]);
  const [exportBusy, setExportBusy] = useState(false);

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
      report.reload();
    } catch (err) {
      setFormError(safeErrorMessage(err));
    } finally {
      setFormBusy(false);
    }
  }

  async function submitChildSupport(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const amount = validatePositiveAmount(supportForm.amount);
    if (amount === null) {
      setSupportError("Amount must be positive with up to 2 decimals.");
      return;
    }
    if (!isIsoDateString(supportForm.date)) {
      setSupportError("Enter a valid date.");
      return;
    }
    setSupportBusy(true);
    setSupportError(null);
    try {
      await api.post<ChildSupportPayment>("/api/tracker/child-support", {
        date: toIsoDateTime(supportForm.date),
        amount,
        payer: supportForm.payer.trim(),
        recipient: supportForm.recipient.trim(),
        case_number: supportForm.caseNumber.trim(),
        notes: supportForm.notes.trim(),
      });
      toast.success("Child support payment recorded");
      setSupportForm((prev) => ({
        ...prev,
        amount: "",
        notes: "",
      }));
      report.reload();
    } catch (err) {
      setSupportError(safeErrorMessage(err));
    } finally {
      setSupportBusy(false);
    }
  }

  async function deletePayment(id: number) {
    if (!window.confirm("Delete this payment transaction?")) return;
    setBusyIds((prev) => [...prev, id]);
    try {
      await api.delete(`/api/tracker/transactions/${id}`);
      toast.success("Payment transaction deleted");
      report.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setBusyIds((prev) => prev.filter((item) => item !== id));
    }
  }

  async function exportCsv() {
    setExportBusy(true);
    try {
      await api.download(
        "/api/tracker/export/transactions.csv",
        "transactions.csv",
      );
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setExportBusy(false);
    }
  }

  const data = report.data;
  const transactionColumns: ColDef<Transaction>[] = [
    { field: "date", headerName: "Date", valueFormatter: dateFormatter },
    { field: "description", headerName: "Description", minWidth: 180 },
    { field: "category", headerName: "Category" },
    { field: "subcategory", headerName: "Subcategory", valueFormatter: textFormatter },
    {
      field: "amount",
      headerName: "Amount (signed)",
      valueFormatter: moneyFormatter,
    },
    { field: "notes", headerName: "Notes", valueFormatter: textFormatter },
    {
      colId: "actions",
      headerName: "",
      maxWidth: 110,
      sortable: false,
      filter: false,
      resizable: false,
      cellRenderer: DeleteActionCell,
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <PeriodSelect value={days} onChange={setDays} />
          {data && (
            <span className="text-sm text-muted-foreground">
              {formatDate(data.period_start)} – {formatDate(data.period_end)}
            </span>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void exportCsv()}
            disabled={exportBusy}
          >
            <Download className="size-3.5" />
            {exportBusy ? "Exporting…" : "Export CSV"}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={report.reload}
            disabled={report.loading}
          >
            <RefreshCw
              className={cn("size-3.5", report.loading && "animate-spin")}
            />
            Refresh
          </Button>
        </div>
      </div>

      {report.loading && !data && (
        <LoadingState label="Loading payment report…" />
      )}
      {report.error && <ErrorState message={report.error} onRetry={report.reload} />}

      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="Total payments"
              value={formatMoney(data.total_payments)}
              hint="Negative-amount outflows in period"
              icon={<CreditCard className="size-4" />}
            />
            <StatCard
              label="Child support paid"
              value={formatMoney(data.child_support_paid)}
              hint="Payments category total"
            />
            <StatCard
              label="Mortgage paid"
              value={formatMoney(data.mortgage_paid)}
              hint="Payments category total"
            />
            <StatCard
              label="Payment transactions"
              value={String(data.transactions.length)}
              hint="Recorded outflow entries"
            />
          </div>

          <div className="grid gap-6 xl:grid-cols-[1.1fr_1fr]">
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

            <div className="space-y-6">
              <CategoryBreakdownCard
                title="Payments by category"
                description="Share of total outflows in the selected period."
                amounts={data.payments_by_category}
                percentages={data.payment_percentages}
                emptyMessage="No payments recorded in this period."
              />

              <Card>
                <CardHeader>
                  <CardTitle>Record child support payment</CardTitle>
                  <CardDescription>
                    Stores a structured child support record plus a linked
                    payment transaction in the Child Support category.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {supportError && (
                    <Alert variant="destructive" className="mb-4">
                      <AlertTitle>Could not record child support</AlertTitle>
                      <AlertDescription>{supportError}</AlertDescription>
                    </Alert>
                  )}
                  <form
                    onSubmit={submitChildSupport}
                    className="grid gap-4 sm:grid-cols-2"
                  >
                    <Field label="Date" htmlFor="cs-date">
                      <Input
                        id="cs-date"
                        type="date"
                        value={supportForm.date}
                        onChange={(event) =>
                          setSupportForm((prev) => ({
                            ...prev,
                            date: event.target.value,
                          }))
                        }
                        disabled={supportBusy}
                      />
                    </Field>
                    <Field label="Amount (USD)" htmlFor="cs-amount">
                      <Input
                        id="cs-amount"
                        inputMode="decimal"
                        placeholder="750.00"
                        value={supportForm.amount}
                        onChange={(event) =>
                          setSupportForm((prev) => ({
                            ...prev,
                            amount: event.target.value,
                          }))
                        }
                        disabled={supportBusy}
                      />
                    </Field>
                    <Field label="Payer" htmlFor="cs-payer">
                      <Input
                        id="cs-payer"
                        value={supportForm.payer}
                        onChange={(event) =>
                          setSupportForm((prev) => ({
                            ...prev,
                            payer: event.target.value,
                          }))
                        }
                        disabled={supportBusy}
                      />
                    </Field>
                    <Field label="Recipient" htmlFor="cs-recipient">
                      <Input
                        id="cs-recipient"
                        value={supportForm.recipient}
                        onChange={(event) =>
                          setSupportForm((prev) => ({
                            ...prev,
                            recipient: event.target.value,
                          }))
                        }
                        disabled={supportBusy}
                      />
                    </Field>
                    <Field label="Case number" htmlFor="cs-case">
                      <Input
                        id="cs-case"
                        value={supportForm.caseNumber}
                        onChange={(event) =>
                          setSupportForm((prev) => ({
                            ...prev,
                            caseNumber: event.target.value,
                          }))
                        }
                        disabled={supportBusy}
                      />
                    </Field>
                    <Field label="Notes (optional)" htmlFor="cs-notes">
                      <Textarea
                        id="cs-notes"
                        rows={1}
                        value={supportForm.notes}
                        onChange={(event) =>
                          setSupportForm((prev) => ({
                            ...prev,
                            notes: event.target.value,
                          }))
                        }
                        disabled={supportBusy}
                      />
                    </Field>
                    <div className="sm:col-span-2">
                      <Button type="submit" disabled={supportBusy}>
                        {supportBusy
                          ? "Recording…"
                          : "Record child support payment"}
                      </Button>
                    </div>
                  </form>
                </CardContent>
              </Card>
            </div>
          </div>

          <Card>
            <CardHeader>
              <CardTitle>Monthly payments</CardTitle>
              <CardDescription>
                Recorded outflows by calendar month in the selected period.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {data.monthly.length > 0 ? (
                <DataGrid<PaymentMonthPoint>
                  rowData={data.monthly}
                  columnDefs={monthColumns}
                  height={Math.min(320, Math.max(180, 92 + data.monthly.length * 40))}
                  getRowId={({ data: row }) => row.month}
                />
              ) : (
                <EmptyState
                  title="No monthly payments yet"
                  description="Add a payment transaction to see the monthly series."
                />
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Payment transactions</CardTitle>
              <CardDescription>
                Negative-amount outflows in the selected period, newest first.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <DataGrid<Transaction>
                rowData={data.transactions}
                columnDefs={transactionColumns}
                height={380}
                emptyMessage="No payment transactions in this period."
                context={{ onDelete: (id: number) => void deletePayment(id), busyIds } satisfies GridActionContext}
                getRowId={({ data: row }) => String(row.id)}
              />
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Child support records</CardTitle>
              <CardDescription>
                Structured child support payments in the selected period.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <DataGrid<ChildSupportPayment>
                rowData={data.child_support_payments}
                columnDefs={childSupportColumns}
                height={280}
                emptyMessage="No child support payments in this period."
              />
            </CardContent>
          </Card>
        </>
      )}

      <RecurringSchedulesCard
        kind="payment"
        categoryOptions={categoryNames}
        onChanged={report.reload}
      />
    </div>
  );
}

interface PaymentScenario {
  months: string;
  history_months: string;
  monthly_inflation_percent: string;
  recurring_monthly_payments: string;
  schedules: ScenarioScheduleDraft[];
}

function paymentScenarioFrom(
  settings: PaymentsSettings,
  entries: RecurringEntry[],
): PaymentScenario {
  return {
    months: String(settings.forecast_months),
    history_months: String(settings.history_months),
    monthly_inflation_percent: settings.monthly_inflation_percent,
    recurring_monthly_payments: settings.recurring_monthly_payments,
    schedules: scenarioFromRecurring(entries),
  };
}

function validatePaymentScenario(scenario: PaymentScenario): string | null {
  if (!isIntegerInRange(scenario.months, 1, 120)) {
    return "Forecast horizon must be a whole number of months between 1 and 120.";
  }
  if (!isIntegerInRange(scenario.history_months, 1, 60)) {
    return "History window must be a whole number of months between 1 and 60.";
  }
  if (!isDecimalInRange(scenario.monthly_inflation_percent, "-100", "100")) {
    return "Monthly inflation % must be between -100 and 100.";
  }
  if (!isNonNegativeDecimal(scenario.recurring_monthly_payments, 2)) {
    return "Recurring monthly payments must be a non-negative amount with up to 2 decimals.";
  }
  return validateScenarioSchedules(scenario.schedules);
}

function PaymentsForecastTab() {
  const setup = useAsyncData(
    () =>
      Promise.all([
        api.get<PaymentsSettings>("/api/payments/settings"),
        api.get<RecurringEntry[]>("/api/tracker/recurring?kind=payment"),
      ]),
    [],
  );
  if (setup.loading && !setup.data) {
    return <LoadingState label="Loading payment forecast assumptions…" />;
  }
  if (setup.error && !setup.data) {
    return <ErrorState message={setup.error} onRetry={setup.reload} />;
  }
  if (!setup.data) return null;
  const [savedSettings, savedEntries] = setup.data;
  return (
    <PaymentsForecastContent
      savedSettings={savedSettings}
      savedEntries={savedEntries}
      onSettingsSaved={(updated) => setup.setData([updated, savedEntries])}
    />
  );
}

function PaymentsForecastContent({
  savedSettings,
  savedEntries,
  onSettingsSaved,
}: {
  savedSettings: PaymentsSettings;
  savedEntries: RecurringEntry[];
  onSettingsSaved: (settings: PaymentsSettings) => void;
}) {
  const [scenario, setScenario] = useState<PaymentScenario>(() =>
    paymentScenarioFrom(savedSettings, savedEntries),
  );
  const [forecast, setForecast] = useState<PaymentForecast | null>(null);
  const [loading, setLoading] = useState(true);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [saveBusy, setSaveBusy] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    setScenario(paymentScenarioFrom(savedSettings, savedEntries));
  }, [savedSettings, savedEntries]);

  useEffect(() => {
    const validation = validatePaymentScenario(scenario);
    if (validation) {
      setPreviewError(validation);
      setForecast(null);
      setLoading(false);
      return;
    }
    let active = true;
    setLoading(true);
    const timer = setTimeout(() => {
      api
        .post<PaymentForecast>("/api/payments/forecast/preview", {
          months: Number.parseInt(scenario.months, 10),
          history_months: Number.parseInt(scenario.history_months, 10),
          monthly_inflation_percent: scenario.monthly_inflation_percent.trim(),
          recurring_monthly_payments: scenario.recurring_monthly_payments.trim(),
          recurring_entries: scenarioRequestEntries(scenario.schedules),
        })
        .then((result) => {
          if (!active) return;
          setForecast(result);
          setPreviewError(null);
        })
        .catch((err: unknown) => {
          if (active) {
            setPreviewError(safeErrorMessage(err));
            setForecast(null);
          }
        })
        .finally(() => {
          if (active) setLoading(false);
        });
    }, 300);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [scenario]);

  const isDirty =
    scenario.months !== String(savedSettings.forecast_months) ||
    scenario.history_months !== String(savedSettings.history_months) ||
    scenario.monthly_inflation_percent !==
      savedSettings.monthly_inflation_percent ||
    scenario.recurring_monthly_payments !==
      savedSettings.recurring_monthly_payments;

  async function saveAssumptions() {
    const validation = validatePaymentScenario(scenario);
    if (validation) {
      setSaveError(validation);
      return;
    }
    setSaveBusy(true);
    setSaveError(null);
    try {
      const updated = await api.put<PaymentsSettings>("/api/payments/settings", {
        ...savedSettings,
        forecast_months: Number.parseInt(scenario.months, 10),
        history_months: Number.parseInt(scenario.history_months, 10),
        monthly_inflation_percent: scenario.monthly_inflation_percent.trim(),
        recurring_monthly_payments: scenario.recurring_monthly_payments.trim(),
      });
      onSettingsSaved(updated);
      toast.success("Payment forecast assumptions saved");
    } catch (err) {
      setSaveError(safeErrorMessage(err));
    } finally {
      setSaveBusy(false);
    }
  }

  const lastPoint = forecast?.points[forecast.points.length - 1];

  return (
    <div className="space-y-6">
      <Alert>
        <TrendingUp className="size-4" />
        <AlertTitle>Projection — what-if scenario</AlertTitle>
        <AlertDescription>
          Deterministic estimate, not a guarantee. When recurring schedules
          exist, they drive monthly payments (with inflation applied) and take
          precedence over the recurring monthly override and history average.
          Scenario edits are temporary until saved; saved schedules are managed
          in the Report tab.
        </AlertDescription>
      </Alert>

      <Card>
        <CardHeader>
          <CardTitle>Scenario assumptions</CardTitle>
          <CardDescription>
            Adjust values to see the projected payment effect immediately.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
          {previewError && (
            <Alert variant="destructive">
              <AlertTitle>Check scenario inputs</AlertTitle>
              <AlertDescription>{previewError}</AlertDescription>
            </Alert>
          )}
          {saveError && (
            <Alert variant="destructive">
              <AlertTitle>Could not save assumptions</AlertTitle>
              <AlertDescription>{saveError}</AlertDescription>
            </Alert>
          )}
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
            <Field label="Forecast horizon (months)" htmlFor="pay-months">
              <Input
                id="pay-months"
                inputMode="numeric"
                value={scenario.months}
                onChange={(event) =>
                  setScenario((prev) => ({
                    ...prev,
                    months: event.target.value,
                  }))
                }
              />
            </Field>
            <Field label="History window (months)" htmlFor="pay-history">
              <Input
                id="pay-history"
                inputMode="numeric"
                value={scenario.history_months}
                onChange={(event) =>
                  setScenario((prev) => ({
                    ...prev,
                    history_months: event.target.value,
                  }))
                }
              />
            </Field>
            <Field
              label="Monthly inflation (%)"
              htmlFor="pay-inflation"
              hint="-100 to 100"
            >
              <Input
                id="pay-inflation"
                inputMode="decimal"
                value={scenario.monthly_inflation_percent}
                onChange={(event) =>
                  setScenario((prev) => ({
                    ...prev,
                    monthly_inflation_percent: event.target.value,
                  }))
                }
              />
            </Field>
            <Field
              label="Recurring monthly override (USD)"
              htmlFor="pay-override"
              hint="Used only when no schedules exist"
            >
              <Input
                id="pay-override"
                inputMode="decimal"
                value={scenario.recurring_monthly_payments}
                onChange={(event) =>
                  setScenario((prev) => ({
                    ...prev,
                    recurring_monthly_payments: event.target.value,
                  }))
                }
              />
            </Field>
          </div>

          <div className="space-y-2">
            <div className="flex items-center gap-2 text-sm font-medium">
              <Info className="size-4" />
              Recurring payment schedules (what-if)
            </div>
            <ScenarioScheduleEditor
              rows={scenario.schedules}
              onChange={(schedules) =>
                setScenario((prev) => ({ ...prev, schedules }))
              }
              idPrefix="pay-scenario"
            />
          </div>

          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              onClick={() => void saveAssumptions()}
              disabled={saveBusy || !isDirty}
            >
              {saveBusy ? "Saving…" : "Save assumptions"}
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() =>
                setScenario(paymentScenarioFrom(savedSettings, savedEntries))
              }
            >
              Reset to saved
            </Button>
          </div>
        </CardContent>
      </Card>

      {loading && !forecast && (
        <LoadingState label="Calculating payment projection…" />
      )}
      {forecast && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="History monthly average"
              value={formatMoney(forecast.history_monthly_average)}
              hint={`Trailing ${forecast.assumptions.history_months} months`}
            />
            <StatCard
              label="Projection basis"
              value={
                forecast.recurring_schedule_count > 0
                  ? `${forecast.recurring_schedule_count} schedule(s)`
                  : isPositiveDecimal(
                        forecast.assumptions.recurring_monthly_payments,
                      )
                    ? "Monthly override"
                    : "History average"
              }
              hint={
                forecast.recurring_schedule_count > 0
                  ? "Schedule rows drive the projection"
                  : "No schedules in scenario"
              }
            />
            <StatCard
              label="Projected payments at horizon"
              value={formatMoney(lastPoint?.projected_payments)}
              hint={lastPoint ? `For ${lastPoint.month}` : undefined}
            />
            <StatCard
              label="Cumulative projected payments"
              value={formatMoney(lastPoint?.cumulative_payments)}
              hint={`Over ${forecast.points.length} month(s)`}
              tone="warning"
            />
          </div>

          <Card>
            <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
              <div>
                <CardTitle>Monthly payment projection</CardTitle>
                <CardDescription>
                  Projected monthly payments and cumulative total for each
                  future month.
                </CardDescription>
              </div>
              <Badge variant="outline">
                {forecast.recurring_schedule_count > 0
                  ? "Recurring schedules applied"
                  : "No recurring schedules"}
              </Badge>
            </CardHeader>
            <CardContent>
              <DataGrid<PaymentForecastPoint>
                rowData={forecast.points}
                columnDefs={[
                  { field: "month", headerName: "Month", maxWidth: 130 },
                  {
                    field: "projected_payments",
                    headerName: "Projected payments",
                    valueFormatter: moneyFormatter,
                  },
                  {
                    field: "cumulative_payments",
                    headerName: "Cumulative payments",
                    valueFormatter: moneyFormatter,
                  },
                ]}
                height={400}
                loading={loading}
                emptyMessage="No projection months."
              />
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}

const DEFAULT_PAYMENTS_SETTINGS: PaymentsSettings = {
  forecast_months: 12,
  history_months: 6,
  monthly_inflation_percent: "0.00",
  recurring_monthly_payments: "0.00",
};

function PaymentsSettingsTab() {
  const state = useAsyncData(
    () => api.get<PaymentsSettings>("/api/payments/settings"),
    [],
  );
  if (state.loading && !state.data) {
    return <LoadingState label="Loading payment settings…" />;
  }
  if (state.error && !state.data) {
    return <ErrorState message={state.error} onRetry={state.reload} />;
  }
  if (!state.data) return null;
  return (
    <PaymentsSettingsForm
      initial={state.data}
      onSaved={(updated) => state.setData(updated)}
    />
  );
}

function PaymentsSettingsForm({
  initial,
  onSaved,
}: {
  initial: PaymentsSettings;
  onSaved: (settings: PaymentsSettings) => void;
}) {
  const [form, setForm] = useState({
    forecast_months: String(initial.forecast_months),
    history_months: String(initial.history_months),
    monthly_inflation_percent: initial.monthly_inflation_percent,
    recurring_monthly_payments: initial.recurring_monthly_payments,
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
    setBusy(true);
    setError(null);
    try {
      const updated = await api.put<PaymentsSettings>("/api/payments/settings", {
        forecast_months: Number.parseInt(form.forecast_months, 10),
        history_months: Number.parseInt(form.history_months, 10),
        monthly_inflation_percent: form.monthly_inflation_percent.trim(),
        recurring_monthly_payments: form.recurring_monthly_payments.trim(),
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
          projections. Recurring schedules are managed in the Payments Report
          tab; when any schedule exists it takes precedence over the recurring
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

      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save payment settings"}
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={() =>
            setForm({
              forecast_months: String(
                DEFAULT_PAYMENTS_SETTINGS.forecast_months,
              ),
              history_months: String(DEFAULT_PAYMENTS_SETTINGS.history_months),
              monthly_inflation_percent:
                DEFAULT_PAYMENTS_SETTINGS.monthly_inflation_percent,
              recurring_monthly_payments:
                DEFAULT_PAYMENTS_SETTINGS.recurring_monthly_payments,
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
