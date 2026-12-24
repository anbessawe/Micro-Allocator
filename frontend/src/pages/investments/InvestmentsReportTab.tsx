import { useState } from "react";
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
import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";
import { InvestAdviceCard } from "@/components/investments/InvestAdviceCard";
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
import {
  addMoneyStrings,
  formatDateTime,
  formatMoney,
  formatQuantity,
  formatSignedMoney,
  isNegativeMoneyString,
  safeErrorMessage,
} from "@/lib/format";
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

const scorecardColumns: DataTableColumn<ScorecardPoint>[] = [
  { id: "month", header: "Month", accessor: (row) => row.month, width: "sm" },
  { id: "principal_floor", header: "Principal floor", accessor: (row) => row.principal_floor, cell: (row) => formatMoney(row.principal_floor), width: "sm" },
  { id: "expected_target", header: "10% target", accessor: (row) => row.expected_target, cell: (row) => formatMoney(row.expected_target), width: "sm" },
  { id: "blind_voo", header: "Blind VOO", accessor: (row) => row.blind_voo, cell: (row) => formatMoney(row.blind_voo), width: "sm" },
  {
    id: "actual_after_tax_net",
    header: "Actual after-tax net",
    accessor: (row) => row.actual_after_tax_net,
    cell: (row) => formatMoney(row.actual_after_tax_net),
    width: "sm",
  },
];

const positionColumns: DataTableColumn<PositionView>[] = [
  { id: "ticker", header: "Ticker", accessor: (row) => row.ticker, width: "sm" },
  { id: "engine", header: "Engine", accessor: (row) => row.engine, width: "sm" },
  { id: "shares", header: "Shares", accessor: (row) => row.shares, cell: (row) => formatQuantity(row.shares), width: "sm" },
  { id: "basis", header: "Cost basis", accessor: (row) => row.basis, cell: (row) => formatMoney(row.basis), width: "sm" },
  { id: "stop_price", header: "Stop price", accessor: (row) => row.stop_price, cell: (row) => formatMoney(row.stop_price), width: "sm" },
  { id: "price", header: "Price", accessor: (row) => row.price, cell: (row) => formatMoney(row.price), width: "sm" },
  { id: "current_value", header: "Market value", accessor: (row) => row.current_value, cell: (row) => formatMoney(row.current_value), width: "sm" },
  { id: "unrealized", header: "Unrealized", accessor: (row) => row.unrealized, cell: (row) => formatMoney(row.unrealized), width: "sm" },
];

const engineColumns: DataTableColumn<EngineBalance>[] = [
  { id: "engine", header: "Engine", accessor: (row) => row.engine },
  { id: "cash", header: "Cash", accessor: (row) => row.cash, cell: (row) => formatMoney(row.cash), width: "sm" },
];

const washColumns: DataTableColumn<WashLock>[] = [
  { id: "ticker", header: "Ticker", accessor: (row) => row.ticker, width: "sm" },
  { id: "unlock_date", header: "Unlock date", accessor: (row) => row.unlock_date, width: "sm" },
  {
    id: "active",
    header: "Status",
    accessor: (row) => (row.active ? "Locked" : "Expired"),
    width: "sm",
  },
];

const ledgerColumns: DataTableColumn<LedgerEntry>[] = [
  { id: "ts", header: "Timestamp", accessor: (row) => row.ts, cell: (row) => formatDateTime(row.ts), width: "sm" },
  { id: "kind", header: "Kind", accessor: (row) => row.kind, width: "sm" },
  { id: "ticker", header: "Ticker", accessor: (row) => row.ticker, width: "sm" },
  { id: "engine", header: "Engine", accessor: (row) => row.engine, width: "sm" },
  { id: "usd", header: "USD", accessor: (row) => row.usd, cell: (row) => formatMoney(row.usd), width: "sm" },
  { id: "shares", header: "Shares", accessor: (row) => row.shares, cell: (row) => formatQuantity(row.shares), width: "sm" },
  { id: "pnl", header: "P&L", accessor: (row) => row.pnl, cell: (row) => formatSignedMoney(row.pnl), width: "sm" },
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
              <DataTable<ScorecardPoint>
                data={scorecard.monthly}
                columns={scorecardColumns}
                height={340}
                getRowId={(row) => row.month}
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
          <DataTable<PositionView>
            data={data.positions}
            columns={positionColumns}
            height={340}
            emptyMessage="No open positions."
            getRowId={(row) => `${row.engine}-${row.ticker}`}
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
            <DataTable<EngineBalance>
              data={data.engine_balances}
              columns={engineColumns}
              height={200}
              getRowId={(row) => row.engine}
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
            <DataTable<WashLock>
              data={data.wash_locks}
              columns={washColumns}
              height={200}
              emptyMessage="No wash-sale locks."
              getRowId={(row) => `${row.ticker}-${row.unlock_date}`}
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
          <DataTable<LedgerEntry>
            data={data.recent_ledger}
            columns={ledgerColumns}
            height={380}
            emptyMessage="No ledger entries yet."
            getRowId={(row) => `${row.id ?? row.ts}`}
          />
        </CardContent>
      </Card>
    </div>
  );
}
