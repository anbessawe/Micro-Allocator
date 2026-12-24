import { useState } from "react";
import type { ColDef } from "ag-grid-community";
import {
  Lightbulb,
  Pause,
  Play,
  RefreshCw,
  ShieldAlert,
  TrendingUp,
} from "lucide-react";
import { Link } from "react-router-dom";
import { toast } from "sonner";

import { PerformanceChart } from "@/components/charts/PerformanceChart";
import { MultiLineChart } from "@/components/charts/MultiLineChart";
import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { StatCard } from "@/components/common/StatCard";
import { DataGrid } from "@/components/grid/DataGrid";
import { InvestAdviceCard } from "@/components/investments/InvestAdviceCard";
import {
  moneyFormatter,
  quantityFormatter,
  signedMoneyFormatter,
  textFormatter,
  dateTimeFormatter,
} from "@/components/grid/renderers";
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
import { api } from "@/lib/api";
import { addMoneyStrings, formatMoney, isNegativeMoneyString, safeErrorMessage } from "@/lib/format";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  DashboardData,
  EngineBalance,
  LedgerEntry,
  PositionView,
  ScorecardPoint,
  WashLock,
  WatchlistSuggestionResponse,
  WatchlistSuggestionApplyResponse,
} from "@/types";

const scorecardColumns: ColDef<ScorecardPoint>[] = [
  { field: "month", headerName: "Month", maxWidth: 130 },
  { field: "principal_floor", headerName: "Principal floor", valueFormatter: moneyFormatter },
  { field: "expected_target", headerName: "10% target", valueFormatter: moneyFormatter },
  { field: "blind_voo", headerName: "Blind VOO", valueFormatter: moneyFormatter },
  {
    field: "actual_after_tax_net",
    headerName: "Actual after-tax net",
    valueFormatter: moneyFormatter,
  },
];

const positionColumns: ColDef<PositionView>[] = [
  { field: "ticker", headerName: "Ticker", maxWidth: 110 },
  { field: "engine", headerName: "Engine", maxWidth: 110 },
  { field: "shares", headerName: "Shares", valueFormatter: quantityFormatter },
  { field: "basis", headerName: "Cost basis", valueFormatter: moneyFormatter },
  { field: "stop_price", headerName: "Stop price", valueFormatter: moneyFormatter },
  { field: "price", headerName: "Price", valueFormatter: moneyFormatter },
  { field: "current_value", headerName: "Market value", valueFormatter: moneyFormatter },
  { field: "unrealized", headerName: "Unrealized", valueFormatter: moneyFormatter },
];

const engineColumns: ColDef<EngineBalance>[] = [
  { field: "engine", headerName: "Engine" },
  { field: "cash", headerName: "Cash", valueFormatter: moneyFormatter },
];

const washColumns: ColDef<WashLock>[] = [
  { field: "ticker", headerName: "Ticker", maxWidth: 130 },
  { field: "unlock_date", headerName: "Unlock date", maxWidth: 170 },
  {
    field: "active",
    headerName: "Status",
    maxWidth: 140,
    valueFormatter: (params) => (params.value ? "Locked" : "Expired"),
  },
];

const ledgerColumns: ColDef<LedgerEntry>[] = [
  { field: "ts", headerName: "Timestamp", valueFormatter: dateTimeFormatter },
  { field: "kind", headerName: "Kind", maxWidth: 140 },
  { field: "ticker", headerName: "Ticker", maxWidth: 100, valueFormatter: textFormatter },
  { field: "engine", headerName: "Engine", maxWidth: 100, valueFormatter: textFormatter },
  { field: "usd", headerName: "USD", valueFormatter: moneyFormatter },
  { field: "shares", headerName: "Shares", valueFormatter: quantityFormatter },
  { field: "pnl", headerName: "P&L", valueFormatter: signedMoneyFormatter },
];

function formatPercentString(value: string): string {
  const parsed = Number.parseFloat(value);
  if (!Number.isFinite(parsed)) return "—";
  const sign = parsed > 0 ? "+" : "";
  return `${sign}${parsed.toFixed(1)}%`;
}

function formatScore(value: string): string {
  const parsed = Number.parseFloat(value);
  if (!Number.isFinite(parsed)) return "—";
  return parsed.toFixed(0);
}

function formatScanDate(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

/**
 * "Engine suggestions" card: the scanner's ranked watchlist proposal with
 * Apply / Dismiss actions. Read-only report convention — display plus
 * approve/dismiss only; all editing forms live in Settings.
 */
function WatchlistSuggestionCard({
  reportReload,
}: {
  reportReload: () => void;
}) {
  const state = useAsyncData(
    () => api.get<WatchlistSuggestionResponse>("/api/investments/watchlist-suggestion"),
    [],
  );
  const [busy, setBusy] = useState(false);

  if (state.loading && !state.data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Lightbulb className="size-4" />
            Engine suggestions
          </CardTitle>
          <CardDescription>
            Ranked watchlist candidates from the daily scanner.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <LoadingState label="Loading engine suggestions…" />
        </CardContent>
      </Card>
    );
  }
  if (state.error && !state.data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Lightbulb className="size-4" />
            Engine suggestions
          </CardTitle>
        </CardHeader>
        <CardContent>
          <ErrorState message={state.error} onRetry={state.reload} />
        </CardContent>
      </Card>
    );
  }

  const payload = state.data;
  if (!payload) return null;
  const { suggestion } = payload;

  const mutate = async (action: "apply" | "dismiss") => {
    setBusy(true);
    try {
      if (action === "apply") {
        const result = await api.post<WatchlistSuggestionApplyResponse>(
          "/api/investments/watchlist-suggestion/apply",
        );
        toast.success(`Applied ${result.watchlist.length} tickers to the watchlist.`);
        reportReload();
      } else {
        await api.post<WatchlistSuggestionResponse>(
          "/api/investments/watchlist-suggestion/dismiss",
        );
        toast.success("Suggestion dismissed until the next scan.");
      }
      state.reload();
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-2">
        <div>
          <CardTitle className="flex items-center gap-2">
            <Lightbulb className="size-4" />
            Engine suggestions
          </CardTitle>
          <CardDescription>
            {suggestion
              ? `Ranked by momentum and volatility across ${suggestion.universe_size} candidates${
                  suggestion.generated_at
                    ? ` · scanned ${formatScanDate(suggestion.generated_at)}`
                    : ""
                }. Auto-applied to the effective watchlist until you dismiss.`
              : payload.suppressed_reason
                ? `Next scan waiting: ${payload.suppressed_reason}.`
                : "No suggestion yet — the scanner proposes one on its next trading run (at most every 14 days)."}
          </CardDescription>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={state.reload}
            disabled={state.loading}
          >
            <RefreshCw className={cn("size-3.5", state.loading && "animate-spin")} />
          </Button>
          {suggestion && !payload.applied && (
            <>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void mutate("dismiss")}
                disabled={busy}
              >
                Dismiss
              </Button>
              <Button type="button" size="sm" onClick={() => void mutate("apply")} disabled={busy}>
                Apply
              </Button>
            </>
          )}
          {payload.applied && <Badge variant="success">Applied</Badge>}
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {suggestion && suggestion.scores.length > 0 ? (
          <>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {suggestion.scores.map((item) => (
                <div
                  key={item.ticker}
                  className="flex items-center justify-between rounded-lg border p-3"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-semibold">{item.ticker}</span>
                      <Badge variant="outline">Score {formatScore(item.score)}</Badge>
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      6mo {formatPercentString(item.mom_6m)} · 3mo{" "}
                      {formatPercentString(item.mom_3m)} · 1d{" "}
                      {formatPercentString(item.mom_1d)} · vol{" "}
                      {item.vol_3m}%
                    </p>
                  </div>
                </div>
              ))}
            </div>
            {suggestion.notes && (
              <p className="text-xs text-muted-foreground">{suggestion.notes}</p>
            )}
          </>
        ) : (
          <EmptyState
            title="No candidates yet"
            description="The scanner needs price history for at least 20 trading days per ticker; it will populate after the next run with market data."
          />
        )}
      </CardContent>
    </Card>
  );
}

export function InvestmentsReportTab() {
  const report = useAsyncData(
    () => api.get<DashboardData>("/api/investments/report"),
    [],
  );
  const data = report.data;

  if (report.loading && !data) return <LoadingState label="Loading portfolio…" />;
  if (report.error && !data) {
    return <ErrorState message={report.error} onRetry={report.reload} />;
  }
  if (!data) return null;

  const { buckets, scorecard } = data;
  const netValue = addMoneyStrings(
    buckets.principal,
    buckets.unrealized,
    buckets.safe_to_pocket,
  );
  const verdictTone =
    scorecard.verdict === "GREEN LIGHT"
      ? "success"
      : scorecard.verdict === "RED LIGHT"
        ? "destructive"
        : "warning";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={verdictTone}>{scorecard.verdict}</Badge>
          {scorecard.exit_signal && (
            <Badge variant="outline">Signal: {scorecard.exit_signal}</Badge>
          )}
          <Badge variant="outline">Regime: {data.regime}</Badge>
          <Badge variant="outline">Mode: {data.mode}</Badge>
        </div>
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-2">
            {data.paused ? (
              <Pause className="size-4 text-amber-600" />
            ) : (
              <Play className="size-4 text-emerald-600" />
            )}
            <span className="text-sm">
              {data.paused ? "New buys paused" : "Trading active"}
            </span>
          </div>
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

      {report.error && <ErrorState message={report.error} onRetry={report.reload} />}
      {data.paused && (
        <Alert variant="warning">
          <ShieldAlert className="size-4" />
          <AlertTitle>Trading is paused</AlertTitle>
          <AlertDescription>
            New buys are blocked while paused. Deposits and payouts remain
            subject to ledger rules.
          </AlertDescription>
        </Alert>
      )}
      {data.price_warnings.length > 0 && (
        <Alert variant="warning">
          <ShieldAlert className="size-4" />
          <AlertTitle>Price data warnings</AlertTitle>
          <AlertDescription>
            {data.price_warnings.map((warning) => (
              <span key={warning} className="block">
                {warning}
              </span>
            ))}
          </AlertDescription>
        </Alert>
      )}

      <WatchlistSuggestionCard reportReload={report.reload} />

      <InvestAdviceCard />

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <StatCard
          label="Investment net value"
          value={formatMoney(netValue)}
          hint="Principal + unrealized + safe to pocket"
          icon={<TrendingUp className="size-4" />}
        />
        <StatCard
          label="Principal"
          value={formatMoney(buckets.principal)}
          hint="Total deposits recorded"
        />
        <StatCard
          label="Unrealized"
          value={formatMoney(buckets.unrealized)}
          hint="Market value minus cost basis"
          tone={isNegativeMoneyString(buckets.unrealized) ? "negative" : "neutral"}
        />
        <StatCard
          label="Safe to pocket"
          value={formatMoney(buckets.safe_to_pocket)}
          hint={`Net taxable ${formatMoney(buckets.net_taxable)}`}
        />
        <StatCard
          label="Tax escrow"
          value={formatMoney(buckets.tax_escrow)}
          hint="Reserved for federal + Georgia tax"
        />
        <StatCard
          label="Scorecard actual net"
          value={formatMoney(scorecard.actual_net)}
          hint={`Blind VOO ${formatMoney(scorecard.blind_voo)}`}
        />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Net worth history</CardTitle>
          <CardDescription>
            The after-tax net worth curve over time — how the money has
            grown month by month (the scorecard's actual-net series).
          </CardDescription>
        </CardHeader>
        <CardContent>
          {scorecard.monthly.length > 0 ? (
            <MultiLineChart
              series={[
                {
                  key: "net_worth",
                  label: "Actual after-tax net",
                  values: scorecard.monthly.map(
                    (point) => point.actual_after_tax_net,
                  ),
                },
              ]}
              horizonMonths={scorecard.monthly.length}
              xLabels={scorecard.monthly.map((point) => point.month.slice(2))}
              ariaLabel="Net worth history"
            />
          ) : (
            <EmptyState
              title="No net-worth history yet"
              description="Record a deposit or ledger activity to start building the curve."
            />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Monthly scorecard</CardTitle>
          <CardDescription>
            Actual after-tax net compared with the 10% target and a blind VOO
            control.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {scorecard.monthly.length > 0 ? (
            <>
              <PerformanceChart data={scorecard.monthly} />
              <DataGrid<ScorecardPoint>
                rowData={scorecard.monthly}
                columnDefs={scorecardColumns}
                height={340}
              />
            </>
          ) : (
            <EmptyState
              title="No monthly scorecard data yet"
              description="Record a deposit or ledger activity to start building the monthly series."
            />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-row items-center justify-between gap-2">
          <div>
            <CardTitle>Positions</CardTitle>
            <CardDescription>
              Holdings by engine with quantity, basis, price and unrealized P&L.
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent>
          <DataGrid<PositionView>
            rowData={data.positions}
            columnDefs={positionColumns}
            height={340}
            emptyMessage="No open positions."
          />
        </CardContent>
      </Card>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Engine cash</CardTitle>
            <CardDescription>Available cash by engine.</CardDescription>
          </CardHeader>
          <CardContent>
            <DataGrid<EngineBalance>
              rowData={data.engine_balances}
              columnDefs={engineColumns}
              height={200}
            />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Wash-sale locks</CardTitle>
            <CardDescription>
              A realized loss locks that ticker for 31 days.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <DataGrid<WashLock>
              rowData={data.wash_locks}
              columnDefs={washColumns}
              height={200}
              emptyMessage="No wash-sale locks."
            />
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="flex-row items-center justify-between gap-2">
          <div>
            <CardTitle>Recent ledger</CardTitle>
            <CardDescription>
              Latest 25 recorded ledger entries, newest first.
            </CardDescription>
          </div>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" asChild>
              <Link to="/investments/forecast">Open forecast</Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link to="/investments/settings">Edit strategy</Link>
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          <DataGrid<LedgerEntry>
            rowData={data.recent_ledger}
            columnDefs={ledgerColumns}
            height={380}
            emptyMessage="No ledger entries yet."
          />
        </CardContent>
      </Card>
    </div>
  );
}
