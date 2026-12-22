import { useState, type FormEvent } from "react";
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  Pause,
  Play,
  Power,
  ShieldAlert,
} from "lucide-react";
import { toast } from "sonner";

import { ErrorState, LoadingState } from "@/components/common/States";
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
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import { api } from "@/lib/api";
import {
  isDecimalInRange,
  isIntegerInRange,
  isNonNegativeDecimal,
  isPositiveDecimal,
  safeErrorMessage,
  scaledSumEqualsOne,
  validatePositiveAmount,
} from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import type { DashboardData, InvestmentsSettings, TradingModeResponse } from "@/types";

const DEFAULT_INVESTMENT_SETTINGS: InvestmentsSettings = {
  expected_annual_return: "0.10",
  monthly_deposit: "100.00",
  tax_rate: "0.27",
  dividend_yield: "0.00",
  dividend_tax_rate: "0.15",
  return_convention: "nominal",
  min_order: "10.00",
  forecast_months: 12,
  contribution_months: 0,
  splits: { core: "0.60", radar: "0.20", shield: "0.10", income: "0.10" },
  core_weights: { VOO: "0.75", QQQ: "0.25" },
  shield_ticker: "SGOV",
  watchlist: [],
  radar_etf: "",
  income_ticker: "",
  bear_core_dip: false,
  core_rotation: false,
  rotation_floor: "0.25",
  emergency_reserve: "5000.00",
};

interface WeightRow {
  ticker: string;
  weight: string;
}

export function InvestmentsSettingsTab() {
  const state = useAsyncData(
    () => api.get<InvestmentsSettings>("/api/investments/settings"),
    [],
  );
  const report = useAsyncData(
    () => api.get<DashboardData>("/api/investments/report"),
    [],
  );
  if (state.loading && !state.data) {
    return <LoadingState label="Loading investment settings…" />;
  }
  if (state.error && !state.data) {
    return <ErrorState message={state.error} onRetry={state.reload} />;
  }
  if (!state.data) return null;
  return (
    <div className="space-y-6">
      <InvestmentsTradingModeCard
        mode={report.data?.mode ?? "paper"}
        ready={report.data !== null}
        onMutated={report.reload}
      />
      <InvestmentsLedgerActions
        paused={report.data?.paused ?? false}
        pausedReady={report.data !== null}
        onMutated={report.reload}
      />
      <InvestmentsSettingsForm
        initial={state.data}
        onSaved={(updated) => state.setData(updated)}
      />
    </div>
  );
}

/** Paper/Live/Off trading-mode control with password confirmation for Live. */
function InvestmentsTradingModeCard({
  mode,
  ready,
  onMutated,
}: {
  mode: "paper" | "live" | "off";
  ready: boolean;
  onMutated: () => void;
}) {
  const [password, setPassword] = useState("");
  const [pendingLive, setPendingLive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function switchMode(next: "paper" | "live" | "off") {
    if (next === mode) return;
    if (next === "live") {
      setPendingLive(true);
      setError(null);
      return;
    }
    if (
      next === "off" &&
      !window.confirm(
        "Switch to Off? This zeroes the ledger, positions and engine cash.",
      )
    ) {
      return;
    }
    await sendMode(next);
  }

  async function sendMode(next: "paper" | "live" | "off") {
    setBusy(true);
    setError(null);
    try {
      await api.put<TradingModeResponse>("/api/trading-mode", {
        mode: next,
        password,
      });
      toast.success(
        next === "off"
          ? "Engine off — ledger reset to zero"
          : next === "live"
            ? "Live trading enabled"
            : "Paper trading enabled",
      );
      setPassword("");
      setPendingLive(false);
      onMutated();
    } catch (err) {
      setError(safeErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const MODE_COPY: Record<string, string> = {
    paper: "Paper trading: simulated fills, buys capped by virtual capital.",
    live: "Live trading: real Alpaca orders, real money.",
    off: "Engine off: trading stopped and the ledger zeroed out.",
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Power className="size-4" />
          Trading mode
        </CardTitle>
        <CardDescription>
          Paper simulates with virtual capital; Live trades real money on
          Alpaca; Off zeroes everything.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {error && (
          <Alert variant="destructive">
            <AlertTitle>Mode not changed</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        <div className="flex flex-wrap items-center gap-2">
          {(["paper", "live", "off"] as const).map((value) => (
            <Button
              key={value}
              type="button"
              variant={mode === value ? "default" : "outline"}
              size="sm"
              disabled={busy || !ready}
              onClick={() => void switchMode(value)}
            >
              {busy ? "Switching…" : value === "paper" ? "Paper" : value === "live" ? "Live" : "Off"}
            </Button>
          ))}
          <Badge
            variant={
              mode === "live" ? "warning" : mode === "off" ? "outline" : "secondary"
            }
          >
            {MODE_COPY[mode]}
          </Badge>
        </div>
        {pendingLive && (
          <div className="flex flex-wrap items-end gap-3">
            <Field
              label="Password"
              htmlFor="trading-mode-password"
              hint="Required to switch to Live trading."
              className="w-full max-w-xs"
            >
              <Input
                id="trading-mode-password"
                type="password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                disabled={busy}
                autoComplete="current-password"
              />
            </Field>
            <Button
              type="button"
              disabled={busy}
              onClick={() => void sendMode("live")}
            >
              {busy ? "Switching…" : "Confirm Live"}
            </Button>
            <Button
              type="button"
              variant="ghost"
              disabled={busy}
              onClick={() => {
                setPendingLive(false);
                setPassword("");
              }}
            >
              Cancel
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

/** Deposit/payout entry forms and the pause switch, moved out of the Report tab. */
function InvestmentsLedgerActions({
  paused,
  pausedReady,
  onMutated,
}: {
  paused: boolean;
  pausedReady: boolean;
  onMutated: () => void;
}) {
  const [pauseBusy, setPauseBusy] = useState(false);
  const [depositForm, setDepositForm] = useState({ amount: "", vooPrice: "" });
  const [depositBusy, setDepositBusy] = useState(false);
  const [depositError, setDepositError] = useState<string | null>(null);
  const [payoutForm, setPayoutForm] = useState({ amount: "" });
  const [payoutBusy, setPayoutBusy] = useState(false);
  const [payoutError, setPayoutError] = useState<string | null>(null);

  async function togglePause(next: boolean) {
    setPauseBusy(true);
    try {
      await api.put("/api/pause", { paused: next });
      toast.success(next ? "New buys paused" : "Trading resumed");
      onMutated();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setPauseBusy(false);
    }
  }

  async function submitDeposit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const amount = validatePositiveAmount(depositForm.amount);
    if (!amount) {
      setDepositError("Enter a positive amount with up to 2 decimals.");
      return;
    }
    const rawPrice = depositForm.vooPrice.trim();
    if (rawPrice && !isPositiveDecimal(rawPrice, 4)) {
      setDepositError("VOO price must be a positive decimal (up to 4 decimals).");
      return;
    }
    setDepositBusy(true);
    setDepositError(null);
    try {
      await api.post("/api/deposit", {
        amount,
        voo_price: rawPrice || null,
      });
      toast.success("Deposit recorded");
      setDepositForm({ amount: "", vooPrice: "" });
      onMutated();
    } catch (err) {
      setDepositError(safeErrorMessage(err));
    } finally {
      setDepositBusy(false);
    }
  }

  async function submitPayout(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const amount = validatePositiveAmount(payoutForm.amount);
    if (!amount) {
      setPayoutError("Enter a positive amount with up to 2 decimals.");
      return;
    }
    setPayoutBusy(true);
    setPayoutError(null);
    try {
      await api.post("/api/payout", { amount });
      toast.success("Payout recorded");
      setPayoutForm({ amount: "" });
      onMutated();
    } catch (err) {
      setPayoutError(safeErrorMessage(err));
    } finally {
      setPayoutBusy(false);
    }
  }

  return (
    <div className="grid gap-6 xl:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ArrowDownToLine className="size-4" />
            Record deposit
          </CardTitle>
          <CardDescription>
            Splits across engines using your saved split settings.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {depositError && (
            <Alert variant="destructive" className="mb-4">
              <AlertTitle>Deposit not recorded</AlertTitle>
              <AlertDescription>{depositError}</AlertDescription>
            </Alert>
          )}
          <form onSubmit={submitDeposit} className="grid gap-4 sm:grid-cols-2">
            <Field label="Amount (USD)" htmlFor="deposit-amount">
              <Input
                id="deposit-amount"
                inputMode="decimal"
                placeholder="100.00"
                value={depositForm.amount}
                onChange={(event) =>
                  setDepositForm((prev) => ({
                    ...prev,
                    amount: event.target.value,
                  }))
                }
                disabled={depositBusy}
              />
            </Field>
            <Field
              label="VOO price (optional)"
              htmlFor="deposit-voo-price"
              hint="Leave blank to fetch the current price."
            >
              <Input
                id="deposit-voo-price"
                inputMode="decimal"
                placeholder="e.g. 540.25"
                value={depositForm.vooPrice}
                onChange={(event) =>
                  setDepositForm((prev) => ({
                    ...prev,
                    vooPrice: event.target.value,
                  }))
                }
                disabled={depositBusy}
              />
            </Field>
            <div className="sm:col-span-2">
              <Button type="submit" disabled={depositBusy}>
                {depositBusy ? "Recording…" : "Record deposit"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ArrowUpFromLine className="size-4" />
            Record payout
          </CardTitle>
          <CardDescription>
            Payouts are limited to current safe-to-pocket funds.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-6">
          {payoutError && (
            <Alert variant="destructive" className="mb-4">
              <AlertTitle>Payout not recorded</AlertTitle>
              <AlertDescription>{payoutError}</AlertDescription>
            </Alert>
          )}
          <form onSubmit={submitPayout} className="space-y-4">
            <Field label="Amount (USD)" htmlFor="payout-amount">
              <Input
                id="payout-amount"
                inputMode="decimal"
                placeholder="25.00"
                value={payoutForm.amount}
                onChange={(event) =>
                  setPayoutForm({ amount: event.target.value })
                }
                disabled={payoutBusy}
              />
            </Field>
            <Button type="submit" variant="outline" disabled={payoutBusy}>
              {payoutBusy ? "Recording…" : "Record payout"}
            </Button>
          </form>

          <div className="flex items-center gap-2 border-t pt-4">
            <div className="flex items-center gap-2">
              {paused ? (
                <Pause className="size-4 text-amber-600" />
              ) : (
                <Play className="size-4 text-emerald-600" />
              )}
              <Label htmlFor="pause-switch" className="text-sm">
                Pause new buys
              </Label>
              <Switch
                id="pause-switch"
                checked={paused}
                disabled={pauseBusy || !pausedReady}
                onCheckedChange={(checked) => void togglePause(checked)}
              />
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

function InvestmentsSettingsForm({
  initial,
  onSaved,
}: {
  initial: InvestmentsSettings;
  onSaved: (settings: InvestmentsSettings) => void;
}) {
  const [form, setForm] = useState({
    expected_annual_return: initial.expected_annual_return,
    monthly_deposit: initial.monthly_deposit,
    tax_rate: initial.tax_rate,
    dividend_yield: initial.dividend_yield ?? "0.00",
    dividend_tax_rate: initial.dividend_tax_rate ?? "0.15",
    return_convention: initial.return_convention ?? "nominal",
    min_order: initial.min_order,
    forecast_months: String(initial.forecast_months),
    contribution_months: String(initial.contribution_months),
    shield_ticker: initial.shield_ticker,
    watchlist: initial.watchlist.join(", "),
    radar_etf: initial.radar_etf ?? "",
    income_ticker: initial.income_ticker ?? "",
    bear_core_dip: initial.bear_core_dip ?? false,
    core_rotation: initial.core_rotation ?? false,
    rotation_floor: initial.rotation_floor ?? "0.25",
    emergency_reserve: initial.emergency_reserve ?? "5000.00",
    splits: {
      core: initial.splits.core ?? "0.65",
      radar: initial.splits.radar ?? "0.20",
      shield: initial.splits.shield ?? "0.15",
      income: initial.splits.income ?? "0.00",
    },
  });
  const [weights, setWeights] = useState<WeightRow[]>(() =>
    Object.entries(initial.core_weights).map(([ticker, weight]) => ({
      ticker,
      weight,
    })),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function validate(): string | null {
    if (!isDecimalInRange(form.expected_annual_return, "0", "1")) {
      return "Expected annual return must be between 0 and 1.";
    }
    if (!isNonNegativeDecimal(form.monthly_deposit, 2)) {
      return "Monthly deposit must be a non-negative money amount.";
    }
    if (!isDecimalInRange(form.tax_rate, "0", "1")) {
      return "Tax rate must be between 0 and 1.";
    }
    if (!isDecimalInRange(form.dividend_yield, "0", "1")) {
      return "Dividend yield must be between 0 and 1.";
    }
    if (!isDecimalInRange(form.dividend_tax_rate, "0", "1")) {
      return "Dividend tax rate must be between 0 and 1.";
    }
    if (!isNonNegativeDecimal(form.min_order, 2)) {
      return "Minimum order must be a non-negative money amount.";
    }
    if (!isIntegerInRange(form.forecast_months, 1, 120)) {
      return "Forecast horizon must be between 1 and 120 months.";
    }
    if (!isIntegerInRange(form.contribution_months, 0, 600)) {
      return "Contribution duration must be 0 or up to 600 months.";
    }
    if (!scaledSumEqualsOne(Object.values(form.splits))) {
      return "Engine splits (core, radar, shield, income) must sum to 1.0.";
    }
    if (weights.length === 0) {
      return "Add at least one core weight.";
    }
    const tickers = weights.map((row) => row.ticker.trim().toUpperCase());
    if (tickers.some((ticker) => !ticker)) {
      return "Core weight tickers must not be empty.";
    }
    if (new Set(tickers).size !== tickers.length) {
      return "Core weight tickers must be unique.";
    }
    if (
      !scaledSumEqualsOne(weights.map((row) => row.weight)) ||
      weights.some((row) => !isNonNegativeDecimal(row.weight, 4))
    ) {
      return "Core weights must be non-negative and sum to 1.0.";
    }
    if (!form.shield_ticker.trim()) {
      return "Shield ticker is required.";
    }
    if (
      form.rotation_floor.trim() &&
      !isDecimalInRange(form.rotation_floor, "0", "1")
    ) {
      return "Rotation floor must be between 0 and 1.";
    }
    if (!isNonNegativeDecimal(form.emergency_reserve, 2)) {
      return "Emergency reserve must be a non-negative money amount.";
    }
    const tickerPattern = /^[A-Z0-9.\-]{1,16}$/;
    if (
      form.radar_etf.trim() &&
      !tickerPattern.test(form.radar_etf.trim().toUpperCase())
    ) {
      return "Radar ETF must be a valid ticker (e.g. QQQ).";
    }
    if (
      form.income_ticker.trim() &&
      !tickerPattern.test(form.income_ticker.trim().toUpperCase())
    ) {
      return "Income ticker must be a valid ticker (e.g. JEPQ).";
    }
    return null;
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const validation = validate();
    if (validation) {
      setError(validation);
      return;
    }
    setBusy(true);
    setError(null);
    const watchlist = form.watchlist
      .split(",")
      .map((item) => item.trim().toUpperCase())
      .filter((item) => item.length > 0);
    const core_weights: Record<string, string> = {};
    for (const row of weights) {
      core_weights[row.ticker.trim().toUpperCase()] = row.weight.trim();
    }
    try {
      const updated = await api.put<InvestmentsSettings>(
        "/api/investments/settings",
        {
          expected_annual_return: form.expected_annual_return.trim(),
          monthly_deposit: form.monthly_deposit.trim(),
          tax_rate: form.tax_rate.trim(),
          dividend_yield: form.dividend_yield.trim(),
          dividend_tax_rate: form.dividend_tax_rate.trim(),
          return_convention: form.return_convention,
          min_order: form.min_order.trim(),
          forecast_months: Number.parseInt(form.forecast_months, 10),
          contribution_months: Number.parseInt(form.contribution_months, 10),
          splits: {
            core: form.splits.core.trim(),
            radar: form.splits.radar.trim(),
            shield: form.splits.shield.trim(),
            income: (form.splits.income ?? "0").trim(),
          },
          core_weights,
          shield_ticker: form.shield_ticker.trim().toUpperCase(),
          watchlist,
          radar_etf: form.radar_etf.trim().toUpperCase(),
          income_ticker: form.income_ticker.trim().toUpperCase(),
          bear_core_dip: form.bear_core_dip,
          core_rotation: form.core_rotation,
          rotation_floor: form.rotation_floor.trim() || "0.25",
          emergency_reserve: form.emergency_reserve.trim() || "0.00",
        },
      );
      onSaved(updated);
      toast.success("Investment settings saved");
    } catch (err) {
      setError(safeErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  function resetDefaults() {
    setForm({
      expected_annual_return: DEFAULT_INVESTMENT_SETTINGS.expected_annual_return,
      monthly_deposit: DEFAULT_INVESTMENT_SETTINGS.monthly_deposit,
      tax_rate: DEFAULT_INVESTMENT_SETTINGS.tax_rate,
      dividend_yield: DEFAULT_INVESTMENT_SETTINGS.dividend_yield,
      dividend_tax_rate: DEFAULT_INVESTMENT_SETTINGS.dividend_tax_rate,
      return_convention: DEFAULT_INVESTMENT_SETTINGS.return_convention,
      min_order: DEFAULT_INVESTMENT_SETTINGS.min_order,
      forecast_months: String(DEFAULT_INVESTMENT_SETTINGS.forecast_months),
      contribution_months: String(
        DEFAULT_INVESTMENT_SETTINGS.contribution_months,
      ),
      shield_ticker: DEFAULT_INVESTMENT_SETTINGS.shield_ticker,
      watchlist: DEFAULT_INVESTMENT_SETTINGS.watchlist.join(", "),
      radar_etf: DEFAULT_INVESTMENT_SETTINGS.radar_etf,
      income_ticker: DEFAULT_INVESTMENT_SETTINGS.income_ticker,
      bear_core_dip: DEFAULT_INVESTMENT_SETTINGS.bear_core_dip,
      core_rotation: DEFAULT_INVESTMENT_SETTINGS.core_rotation,
      rotation_floor: DEFAULT_INVESTMENT_SETTINGS.rotation_floor,
      emergency_reserve: DEFAULT_INVESTMENT_SETTINGS.emergency_reserve,
      splits: {
        core: DEFAULT_INVESTMENT_SETTINGS.splits.core ?? "0.60",
        radar: DEFAULT_INVESTMENT_SETTINGS.splits.radar ?? "0.20",
        shield: DEFAULT_INVESTMENT_SETTINGS.splits.shield ?? "0.10",
        income: DEFAULT_INVESTMENT_SETTINGS.splits.income ?? "0.10",
      },
    });
    setWeights(
      Object.entries(DEFAULT_INVESTMENT_SETTINGS.core_weights).map(
        ([ticker, weight]) => ({ ticker, weight }),
      ),
    );
  }

  return (
    <form onSubmit={submit} className="space-y-6">
      <Alert>
        <ShieldAlert className="size-4" />
        <AlertTitle>These settings drive the live application</AlertTitle>
        <AlertDescription>
          Saved values override config.yaml for reports, deposits, payouts and
          forecasts. Engine splits must sum to 1.0 and core weights must sum to
          1.0.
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
          <CardTitle>Forecast & ledger assumptions</CardTitle>
          <CardDescription>
            Numeric strategy assumptions applied across the Investments section.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          <Field
            label="Expected annual return"
            htmlFor="set-return"
            hint="Decimal from 0 to 1 (e.g. 0.10)"
          >
            <Input
              id="set-return"
              inputMode="decimal"
              value={form.expected_annual_return}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  expected_annual_return: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field label="Monthly deposit (USD)" htmlFor="set-deposit">
            <Input
              id="set-deposit"
              inputMode="decimal"
              value={form.monthly_deposit}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  monthly_deposit: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Tax rate"
            htmlFor="set-tax"
            hint="Decimal from 0 to 1 (e.g. 0.27)"
          >
            <Input
              id="set-tax"
              inputMode="decimal"
              value={form.tax_rate}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, tax_rate: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Dividend yield"
            htmlFor="set-dividend-yield"
            hint="Decimal from 0 to 1 (e.g. 0.015); taxed like income"
          >
            <Input
              id="set-dividend-yield"
              inputMode="decimal"
              value={form.dividend_yield}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  dividend_yield: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Dividend tax rate"
            htmlFor="set-dividend-tax"
            hint="Decimal from 0 to 1 (e.g. 0.15)"
          >
            <Input
              id="set-dividend-tax"
              inputMode="decimal"
              value={form.dividend_tax_rate}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  dividend_tax_rate: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Return convention"
            htmlFor="set-return-convention"
            hint="Nominal = APR compounded monthly; effective = effective annual rate"
          >
            <Select
              value={form.return_convention}
              onValueChange={(value) =>
                setForm((prev) => ({
                  ...prev,
                  return_convention: value as "nominal" | "effective",
                }))
              }
              disabled={busy}
            >
              <SelectTrigger id="set-return-convention">
                <SelectValue placeholder="Select convention" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="nominal">
                  Nominal (APR / 12 monthly)
                </SelectItem>
                <SelectItem value="effective">
                  Effective annual
                </SelectItem>
              </SelectContent>
            </Select>
          </Field>
          <Field label="Minimum order (USD)" htmlFor="set-min-order">
            <Input
              id="set-min-order"
              inputMode="decimal"
              value={form.min_order}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, min_order: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Emergency reserve (USD)"
            htmlFor="set-emergency-reserve"
            hint="Month-end cash the invest advisor keeps out of the market"
          >
            <Input
              id="set-emergency-reserve"
              inputMode="decimal"
              value={form.emergency_reserve}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  emergency_reserve: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field label="Forecast horizon (months)" htmlFor="set-horizon">
            <Input
              id="set-horizon"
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
            label="Contribution duration (months)"
            htmlFor="set-duration"
            hint="0 = every month in the horizon"
          >
            <Input
              id="set-duration"
              inputMode="numeric"
              value={form.contribution_months}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  contribution_months: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field label="Shield ticker" htmlFor="set-shield">
            <Input
              id="set-shield"
              value={form.shield_ticker}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  shield_ticker: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Watchlist"
            htmlFor="set-watchlist"
            hint="Comma-separated tickers"
            className="sm:col-span-2"
          >
            <Input
              id="set-watchlist"
              placeholder="VOO, QQQ"
              value={form.watchlist}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, watchlist: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Strategy sleeves</CardTitle>
          <CardDescription>
            Diversified radar ETF, income (dividend) sleeve ticker, and the
            BEAR buy-the-dip and core-rotation toggles. All optional; empty
            tickers disable the sleeve.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          <Field
            label="Radar diversified ETF"
            htmlFor="set-radar-etf"
            hint="e.g. QQQ — half of radar cash"
          >
            <Input
              id="set-radar-etf"
              placeholder="QQQ"
              value={form.radar_etf}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, radar_etf: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Income sleeve ticker"
            htmlFor="set-income"
            hint="e.g. JEPQ or SCHD — dividend holding"
          >
            <Input
              id="set-income"
              placeholder="JEPQ"
              value={form.income_ticker}
              onChange={(event) =>
                setForm((prev) => ({ ...prev, income_ticker: event.target.value }))
              }
              disabled={busy}
            />
          </Field>
          <Field
            label="Rotation floor"
            htmlFor="set-rotation-floor"
            hint="Minimum core weight per holding when rotation is on (0-1)"
          >
            <Input
              id="set-rotation-floor"
              inputMode="decimal"
              value={form.rotation_floor}
              onChange={(event) =>
                setForm((prev) => ({
                  ...prev,
                  rotation_floor: event.target.value,
                }))
              }
              disabled={busy}
            />
          </Field>
          <div className="flex items-center gap-2 sm:col-span-2">
            <Switch
              id="set-bear-dip"
              checked={form.bear_core_dip}
              disabled={busy}
              onCheckedChange={(checked) =>
                setForm((prev) => ({ ...prev, bear_core_dip: checked }))
              }
            />
            <Label htmlFor="set-bear-dip" className="text-sm">
              BEAR buy-the-dip: route half of core cash into core weights
              instead of all to the shield ticker
            </Label>
          </div>
          <div className="flex items-center gap-2 sm:col-span-2">
            <Switch
              id="set-core-rotation"
              checked={form.core_rotation}
              disabled={busy}
              onCheckedChange={(checked) =>
                setForm((prev) => ({ ...prev, core_rotation: checked }))
              }
            />
            <Label htmlFor="set-core-rotation" className="text-sm">
              Core rotation: tilt core weights toward 6-month momentum
              (relative strength) instead of fixed weights
            </Label>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Engine splits</CardTitle>
          <CardDescription>
            Share of each deposit routed to core, radar, shield and income
            engines. Must sum to 1.0.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-4">
          {(["core", "radar", "shield", "income"] as const).map((engine) => (
            <Field
              key={engine}
              label={`${engine[0].toUpperCase()}${engine.slice(1)} weight`}
              htmlFor={`split-${engine}`}
            >
              <Input
                id={`split-${engine}`}
                inputMode="decimal"
                value={form.splits[engine] ?? "0"}
                onChange={(event) =>
                  setForm((prev) => ({
                    ...prev,
                    splits: { ...prev.splits, [engine]: event.target.value },
                  }))
                }
                disabled={busy}
              />
            </Field>
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-row items-start justify-between gap-3">
          <div>
            <CardTitle>Core weights</CardTitle>
            <CardDescription>
              Target allocation within the core engine. Must sum to 1.0.
            </CardDescription>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() =>
              setWeights((prev) => [...prev, { ticker: "", weight: "0.00" }])
            }
            disabled={busy}
          >
            Add ticker
          </Button>
        </CardHeader>
        <CardContent className="space-y-3">
          {weights.map((row, index) => (
            <div
              key={`weight-${index}`}
              className="grid gap-3 sm:grid-cols-[1fr_1fr_auto]"
            >
              <div className="space-y-1.5">
                <Label htmlFor={`weight-ticker-${index}`}>Ticker</Label>
                <Input
                  id={`weight-ticker-${index}`}
                  placeholder="VOO"
                  value={row.ticker}
                  onChange={(event) =>
                    setWeights((prev) =>
                      prev.map((item, itemIndex) =>
                        itemIndex === index
                          ? { ...item, ticker: event.target.value }
                          : item,
                      ),
                    )
                  }
                  disabled={busy}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor={`weight-value-${index}`}>Weight</Label>
                <Input
                  id={`weight-value-${index}`}
                  inputMode="decimal"
                  value={row.weight}
                  onChange={(event) =>
                    setWeights((prev) =>
                      prev.map((item, itemIndex) =>
                        itemIndex === index
                          ? { ...item, weight: event.target.value }
                          : item,
                      ),
                    )
                  }
                  disabled={busy}
                />
              </div>
              <div className="flex items-end">
                <Button
                  type="button"
                  variant="ghost"
                  className="text-destructive"
                  onClick={() =>
                    setWeights((prev) =>
                      prev.filter((_, itemIndex) => itemIndex !== index),
                    )
                  }
                  disabled={busy || weights.length <= 1}
                >
                  Remove
                </Button>
              </div>
            </div>
          ))}
        </CardContent>
      </Card>

      <Separator />

      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : "Save investment settings"}
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={resetDefaults}
          disabled={busy}
        >
          Reset to defaults
        </Button>
      </div>
    </form>
  );
}
