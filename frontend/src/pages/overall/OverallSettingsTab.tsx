import { useState, type FormEvent } from "react";
import { PiggyBank } from "lucide-react";
import { Link } from "react-router-dom";
import { toast } from "sonner";

import { ErrorState, LoadingState } from "@/components/common/States";
import { Field } from "@/components/forms/Field";
import { Label } from "@/components/ui/label";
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
import { Switch } from "@/components/ui/switch";
import { api } from "@/lib/api";
import { isDecimalInRange, isIntegerInRange, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type { OverallSettings } from "@/types";

const DEFAULT_OVERALL_SETTINGS: OverallSettings = {
  forecast_months: 12,
  savings_target_percent: "20.00",
  starting_cash: "0.00",
  sweep_surplus: false,
};

export function OverallSettingsTab() {
  const state = useAsyncData(
    () => api.get<OverallSettings>("/api/overall/settings"),
    [],
  );
  if (state.loading && !state.data) {
    return <LoadingState label="Loading overall settings…" />;
  }
  if (state.error && !state.data) {
    return <ErrorState message={state.error} onRetry={state.reload} />;
  }
  if (!state.data) return null;
  return (
    <OverallSettingsForm
      initial={state.data}
      onSaved={(updated) => state.setData(updated)}
    />
  );
}

function OverallSettingsForm({
  initial,
  onSaved,
}: {
  initial: OverallSettings;
  onSaved: (settings: OverallSettings) => void;
}) {
  const [form, setForm] = useState({
    forecast_months: String(initial.forecast_months),
    savings_target_percent: initial.savings_target_percent,
    starting_cash: initial.starting_cash,
    sweep_surplus: initial.sweep_surplus,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isIntegerInRange(form.forecast_months, 1, 120)) {
      setError("Forecast horizon must be between 1 and 120 months.");
      return;
    }
    if (!isDecimalInRange(form.savings_target_percent, "0", "100")) {
      setError("Savings target must be a decimal between 0 and 100.");
      return;
    }
    if (!isDecimalInRange(form.starting_cash, "-1000000000", "1000000000")) {
      setError("Starting cash must be a decimal amount.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const updated = await api.put<OverallSettings>("/api/overall/settings", {
        forecast_months: Number.parseInt(form.forecast_months, 10),
        savings_target_percent: form.savings_target_percent.trim(),
        starting_cash: form.starting_cash.trim(),
        sweep_surplus: form.sweep_surplus,
      });
      onSaved(updated);
      toast.success("Overall settings saved");
    } catch (err) {
      setError(safeErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-6">
      <Alert>
        <PiggyBank className="size-4" />
        <AlertTitle>Overall targets</AlertTitle>
        <AlertDescription>
          These settings control the Overall section&apos;s default projection
          horizon, savings-rate target and starting cash runway. Investment,
          income and payment assumptions live in their own Settings tabs.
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
          <CardTitle>Planning assumptions</CardTitle>
          <CardDescription>
            Used by the Overall report and combined forecast.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2">
          <Field
            label="Forecast horizon (months)"
            htmlFor="overall-set-months"
            hint="1 to 120 months"
          >
            <Input
              id="overall-set-months"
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
            label="Savings target (%)"
            htmlFor="overall-set-target"
            hint="Decimal between 0 and 100 (e.g. 20.00)"
          >
            <Input
              id="overall-set-target"
              inputMode="decimal"
              value={form.savings_target_percent}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  savings_target_percent: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Starting cash (USD)"
            htmlFor="overall-set-cash"
            hint="Liquid cash the projection starts from (e.g. 5000.00)"
          >
            <Input
              id="overall-set-cash"
              inputMode="decimal"
              value={form.starting_cash}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, starting_cash: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <div className="flex items-center gap-2 self-end pb-1">
            <Label htmlFor="overall-set-sweep" className="text-sm">
              Sweep monthly surplus into investments
            </Label>
            <Switch
              id="overall-set-sweep"
              checked={form.sweep_surplus}
              disabled={busy}
              onCheckedChange={(checked) =>
                setForm((prev) => ({ ...prev, sweep_surplus: checked }))
              }
            />
          </div>
          <p className="text-xs text-muted-foreground sm:col-span-2">
            When enabled, each month&apos;s income minus payments surplus is
            invested at the expected annual return instead of sitting at 0% in
            the cash balance. The swept total is reported on the Overall
            forecast.
          </p>
        </CardContent>
      </Card>

      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save overall settings"}
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={() =>
            setForm({
              forecast_months: String(DEFAULT_OVERALL_SETTINGS.forecast_months),
              savings_target_percent:
                DEFAULT_OVERALL_SETTINGS.savings_target_percent,
              starting_cash: DEFAULT_OVERALL_SETTINGS.starting_cash,
              sweep_surplus: DEFAULT_OVERALL_SETTINGS.sweep_surplus,
            })
          }
          disabled={busy}
        >
          Reset to defaults
        </Button>
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Investments assumptions</CardTitle>
            <CardDescription>
              Returns, deposits, tax rate, splits and allocations.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Button variant="outline" size="sm" asChild>
              <Link to="/investments/settings">Open investments settings</Link>
            </Button>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Income assumptions</CardTitle>
            <CardDescription>
              Growth rate, history window and recurring schedules.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Button variant="outline" size="sm" asChild>
              <Link to="/incomes/settings">Open incomes settings</Link>
            </Button>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Payment assumptions</CardTitle>
            <CardDescription>
              Inflation rate, history window and recurring schedules.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Button variant="outline" size="sm" asChild>
              <Link to="/payments/settings">Open payments settings</Link>
            </Button>
          </CardContent>
        </Card>
      </div>
    </form>
  );
}