import { useState } from "react";
import type { ColDef, ICellRendererParams } from "ag-grid-community";
import {
  CalendarClock,
  Calculator,
  Download,
  Package,
  RefreshCw,
} from "lucide-react";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingState } from "@/components/common/States";
import { StatCard } from "@/components/common/StatCard";
import { DataGrid } from "@/components/grid/DataGrid";
import {
  dateFormatter,
  moneyFormatter,
  signedMoneyFormatter,
  textFormatter,
} from "@/components/grid/renderers";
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
import { formatDate, formatMoney, formatSignedMoney, isNegativeMoneyString, safeErrorMessage, todayIsoDate } from "@/lib/format";
import { totalWithholding } from "@/lib/documents";
import { safeHarborStatusBadge, washCalendarWeeks } from "@/lib/tax";
import { useAsyncData } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import type {
  InvestmentsTax,
  TaxDocument,
  TaxQuarterSummary,
  TaxSafeHarbor,
  TaxWashCalendar,
  TaxWashLockCalendarEntry,
  TaxWashLockView,
  TaxYearSummary,
} from "@/types";

/** Render a decimal-string rate (0..1) as a percent label without any float
 * math on money values: 0.27 → "27%". Decimal-string shift by two places. */
function rateToPercentLabel(rate: string): string {
  const trimmed = rate.trim();
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(trimmed);
  if (!match) return "—";
  const [, sign, whole, fraction = ""] = match;
  const digits = whole + fraction;
  const point = whole.length + 2; // decimal point after a ×100 shift
  const integerPart =
    (point >= digits.length ? digits : digits.slice(0, point)).replace(
      /^0+(?=\d)/,
      "",
    ) || "0";
  const decimalPart = (point < digits.length ? digits.slice(point) : "").replace(
    /0+$/,
    "",
  );
  const fractionLabel = decimalPart ? `.${decimalPart}` : "";
  return `${sign === "-" ? "-" : ""}${integerPart}${fractionLabel}%`;
}

/** Earliest due date that is today or in the future; null when none remain. */
function nextDueDate(quarters: TaxQuarterSummary[]): string | null {
  const today = todayIsoDate();
  const upcoming = quarters
    .filter((quarter) => quarter.due_date >= today)
    .sort((left, right) => left.due_date.localeCompare(right.due_date));
  return upcoming.length > 0 ? upcoming[0].due_date : null;
}

/** True when a decimal money string represents zero ("0", "0.00", "-0.0"). */
function isZeroMoney(value: string): boolean {
  return /^[+-]?0+(?:\.0+)?$/.test(value.trim());
}

/** True when a tax-document row is one of the 1099 forms (INT or DIV). */
function isTax1099Form(formType: string): boolean {
  return formType === "1099-INT" || formType === "1099-DIV";
}

export function TaxTab() {
  const tax = useAsyncData(() => api.get<InvestmentsTax>("/api/investments/tax"), []);
  const w2s = useAsyncData(() => api.get<TaxDocument[]>("/api/documents/tax-documents"), []);
  /** §11.6a: safe-harbor tracker for the current tax year. */
  const safeHarbor = useAsyncData(
    () => api.get<TaxSafeHarbor>("/api/tax/safe-harbor"),
    [],
  );
  /** §11.6b: wash-sale locks grouped by unlock week. */
  const washCalendar = useAsyncData(
    () => api.get<TaxWashCalendar>("/api/tax/wash-calendar"),
    [],
  );
  const [exportBusy, setExportBusy] = useState(false);
  /** §11.6c: tax-package CSV download busy state. */
  const [packageBusy, setPackageBusy] = useState(false);
  const data = tax.data;

  async function exportCsv() {
    setExportBusy(true);
    try {
      await api.download(
        "/api/investments/tax/export.csv",
        "micro-allocator-tax-summary.csv",
      );
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setExportBusy(false);
    }
  }

  /** §11.6c: one filing-season CSV reconciling tax documents + ledger totals. */
  async function exportPackage() {
    setPackageBusy(true);
    try {
      await api.download(
        "/api/tax/package.csv",
        "micro-allocator-tax-package.csv",
      );
    } catch (err) {
      toast.error(safeErrorMessage(err));
    } finally {
      setPackageBusy(false);
    }
  }

  if (tax.loading && !data) return <LoadingState label="Loading tax center…" />;
  if (tax.error && !data) {
    return <ErrorState message={tax.error} onRetry={tax.reload} />;
  }
  if (!data) return null;

  const rateLabel = rateToPercentLabel(data.tax_rate);
  const realizedNegative = isNegativeMoneyString(data.realized_pnl_total);
  const nextDue = nextDueDate(data.quarters);
  const yearlyActivity = data.years.some(
    (year) =>
      !isZeroMoney(year.realized_pnl) ||
      !isZeroMoney(year.dividends) ||
      !isZeroMoney(year.payouts),
  );
  const hasActivity =
    yearlyActivity ||
    data.wash_locks.length > 0 ||
    !isZeroMoney(data.escrow_swept);

  const quarterColumns: ColDef<TaxQuarterSummary>[] = [
    {
      field: "quarter",
      headerName: "Quarter",
      maxWidth: 120,
      valueFormatter: (params) => `Q${String(params.value)}`,
    },
    { field: "due_date", headerName: "Due date", valueFormatter: dateFormatter },
    {
      field: "net_taxable",
      headerName: "Net taxable",
      valueFormatter: moneyFormatter,
    },
    {
      field: "estimated_tax",
      headerName: "Estimated tax",
      valueFormatter: moneyFormatter,
    },
    {
      colId: "next",
      headerName: "",
      maxWidth: 110,
      sortable: false,
      filter: false,
      resizable: false,
      cellRenderer: (params: ICellRendererParams<TaxQuarterSummary>) =>
        nextDue && params.data?.due_date === nextDue ? (
          <Badge variant="outline">Next</Badge>
        ) : null,
    },
  ];

  const yearColumns: ColDef<TaxYearSummary>[] = [
    { field: "year", headerName: "Year", maxWidth: 110 },
    { field: "realized_pnl", headerName: "Realized P&L", valueFormatter: signedMoneyFormatter },
    { field: "dividends", headerName: "Dividends", valueFormatter: moneyFormatter },
    { field: "net_taxable", headerName: "Net taxable", valueFormatter: moneyFormatter },
    { field: "estimated_tax", headerName: "Estimated tax", valueFormatter: moneyFormatter },
    { field: "payouts", headerName: "Payouts", valueFormatter: moneyFormatter },
  ];

  const washColumns: ColDef<TaxWashLockView>[] = [
    { field: "ticker", headerName: "Ticker", maxWidth: 130 },
    { field: "unlock_date", headerName: "Unlock date", valueFormatter: dateFormatter },
    {
      field: "days_remaining",
      headerName: "Days remaining",
      maxWidth: 160,
      valueFormatter: (params) =>
        typeof params.value === "number" ? `${params.value} day(s)` : "—",
    },
    {
      field: "active",
      headerName: "Status",
      maxWidth: 140,
      cellRenderer: (params: ICellRendererParams<TaxWashLockView>) =>
        params.data?.active ? (
          <Badge variant="warning">Locked</Badge>
        ) : (
          <Badge variant="secondary">Expired</Badge>
        ),
    },
  ];

  /** §11.6b: the wash-calendar grid shares the flat lock columns (same shape). */
  const washCalendarColumns: ColDef<TaxWashLockCalendarEntry>[] = washColumns;

  const taxDocColumns: ColDef<TaxDocument>[] = [
    {
      field: "form_type",
      headerName: "Form",
      maxWidth: 110,
      valueFormatter: textFormatter,
    },
    { field: "tax_year", headerName: "Tax year", maxWidth: 110 },
    { field: "issuer", headerName: "Issuer", minWidth: 160 },
    { field: "ein", headerName: "EIN", maxWidth: 130, valueFormatter: textFormatter },
    { field: "state", headerName: "State", maxWidth: 90, valueFormatter: textFormatter },
    {
      // One grid for W-2 and 1099 rows: the 1099 money reuses the W-2 box
      // columns (INT interest / DIV ordinary dividends live in Box 1), so the
      // header becomes generic instead of a second grid.
      field: "box1_wages",
      headerName: "Box 1 / interest / ordinary dividends",
      valueFormatter: moneyFormatter,
    },
    {
      field: "box2_federal_withheld",
      headerName: "Box 2 federal withheld / federal withheld",
      valueFormatter: moneyFormatter,
    },
    {
      field: "box16_state_wages",
      headerName: "Box 16 state wages",
      valueFormatter: moneyFormatter,
    },
    {
      field: "box17_state_tax",
      headerName: "Box 17 state tax",
      valueFormatter: moneyFormatter,
    },
    {
      colId: "total_withholding",
      headerName: "Total withholding",
      valueFormatter: (params) =>
        params.data
          ? formatMoney(
              // 1099 rows carry no state boxes: withholding is the federal
              // box alone; W-2 rows sum Box 2 federal + Box 17 state tax.
              totalWithholding(
                params.data.box2_federal_withheld,
                isTax1099Form(params.data.form_type) ? null : params.data.box17_state_tax,
              ),
            )
          : "—",
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">
          As of {formatDate(data.as_of)} · escrow reserved at {rateLabel}
        </p>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={tax.reload}
            disabled={tax.loading}
          >
            <RefreshCw className={cn("size-3.5", tax.loading && "animate-spin")} />
            Refresh
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void exportCsv()}
            disabled={exportBusy}
            aria-label="Export tax summary as CSV"
          >
            <Download className="size-3.5" />
            {exportBusy ? "Exporting…" : "Export CSV"}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void exportPackage()}
            disabled={packageBusy}
            aria-label="Download the tax-time package CSV"
          >
            <Package className="size-3.5" />
            {packageBusy ? "Packaging…" : "Tax package"}
          </Button>
        </div>
      </div>

      {tax.error && <ErrorState message={tax.error} onRetry={tax.reload} />}

      {!hasActivity && (
        <EmptyState
          title="No tax activity yet"
          description="Record sales or dividends in the ledger and quarterly estimated tax, escrow, and wash-sale lockouts will appear here."
        />
      )}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <StatCard
          label="Realized P&L"
          value={formatSignedMoney(data.realized_pnl_total)}
          hint="Cumulative gains and losses from sells"
          tone={realizedNegative ? "negative" : "positive"}
        />
        <StatCard
          label="Dividends"
          value={formatMoney(data.dividend_total)}
          hint="Cumulative dividends received"
        />
        <StatCard
          label="Net taxable"
          value={formatMoney(data.net_taxable_total)}
          hint="Realized P&L plus dividends"
        />
        <StatCard
          label="Estimated tax"
          value={formatMoney(data.estimated_tax_total)}
          hint={`Federal + Georgia at ${rateLabel}`}
          icon={<Calculator className="size-4" />}
        />
        <StatCard
          label="Escrow swept"
          value={formatMoney(data.escrow_swept)}
          hint="Basis already moved into tax escrow"
        />
        <StatCard
          label="Escrow unswept"
          value={formatMoney(data.escrow_unswept)}
          hint="Estimated tax still outside escrow"
          tone={!isZeroMoney(data.escrow_unswept) ? "warning" : "neutral"}
        />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Estimated tax by quarter</CardTitle>
          <CardDescription>
            Quarterly estimated payments for {data.quarters[0]?.year ?? data.as_of.slice(0, 4)} with
            due dates; the next upcoming due date is flagged.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {data.quarters.length > 0 ? (
            <DataGrid<TaxQuarterSummary>
              rowData={data.quarters}
              columnDefs={quarterColumns}
              height={260}
              getRowId={({ data: row }) => `${row.year}-Q${row.quarter}`}
              emptyMessage="No quarterly estimates yet."
            />
          ) : (
            <EmptyState
              title="No quarterly estimates"
              description="Quarterly due dates appear once tax activity exists for the current year."
            />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>By tax year</CardTitle>
          <CardDescription>
            Realized P&L, dividends, payouts, and estimated tax per calendar year.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <DataGrid<TaxYearSummary>
            rowData={data.years}
            columnDefs={yearColumns}
            height={260}
            getRowId={({ data: row }) => String(row.year)}
            emptyMessage="No tax years recorded yet."
          />
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <CardTitle className="flex items-center gap-2">
              <CalendarClock className="size-4" />
              Wash-sale calendar
            </CardTitle>
            <CardDescription>
              The same lockouts grouped by unlock week (Monday-anchored,
              earliest week first). A lock stays active through its unlock
              date.
            </CardDescription>
          </div>
          <div className="flex items-center gap-2">
            {washCalendar.data?.next_unlock && (
              <Badge variant="outline">
                Next: {washCalendar.data.next_unlock.ticker} unlocks{" "}
                {formatDate(washCalendar.data.next_unlock.unlock_date)}
              </Badge>
            )}
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={washCalendar.reload}
              disabled={washCalendar.loading}
            >
              <RefreshCw
                className={cn("size-3.5", washCalendar.loading && "animate-spin")}
              />
              Refresh
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {washCalendar.loading && !washCalendar.data && (
            <LoadingState label="Loading wash-sale calendar…" />
          )}
          {washCalendar.error && !washCalendar.data && (
            <ErrorState
              message={washCalendar.error}
              onRetry={washCalendar.reload}
            />
          )}
          {washCalendar.data && washCalendar.data.weeks.length === 0 && (
            <EmptyState
              title="No wash-sale locks"
              description="Nothing is blocked from repurchase — locks appear here after a realized loss."
            />
          )}
          {washCalendar.data &&
            washCalendar.data.weeks.length > 0 &&
            washCalendar.data.weeks.map((week) => {
              const copy = washCalendarWeeks({ ...washCalendar.data!, weeks: [week] })[0];
              return (
                <div key={week.week_start} className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2 text-sm">
                    <span className="font-medium">{copy.label}</span>
                    <Badge variant={copy.activeCount > 0 ? "warning" : "secondary"}>
                      {copy.lockCount} lock(s)
                      {copy.activeCount > 0 ? ` · ${copy.activeCount} active` : ""}
                    </Badge>
                  </div>
                  <DataGrid<TaxWashLockCalendarEntry>
                    rowData={week.locks}
                    columnDefs={washCalendarColumns}
                    height={Math.min(320, Math.max(120, 60 + week.locks.length * 40))}
                    getRowId={({ data: row }) =>
                      `${row.ticker}-${row.unlock_date}`
                    }
                    emptyMessage="No locks this week."
                  />
                </div>
              );
            })}
        </CardContent>
      </Card>

      <SafeHarborCard state={safeHarbor} />

      <Card>
        <CardHeader className="flex-row items-start justify-between gap-3">
          <div className="space-y-1">
            <CardTitle>Employment income &amp; withholding</CardTitle>
            <CardDescription>
              Read-only W-2 and 1099-INT/DIV records extracted from uploads
              (newest tax year first). Total withholding is Box 2 federal +
              Box 17 state tax for W-2 rows, and the federal box alone for
              1099 rows.
            </CardDescription>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={w2s.reload}
            disabled={w2s.loading}
          >
            <RefreshCw className={cn("size-3.5", w2s.loading && "animate-spin")} />
            Refresh
          </Button>
        </CardHeader>
        <CardContent className="space-y-3">
          {w2s.loading && !w2s.data && (
            <LoadingState label="Loading tax documents…" />
          )}
          {w2s.error && !w2s.data && (
            <ErrorState message={w2s.error} onRetry={w2s.reload} />
          )}

          {!w2s.loading && w2s.data && w2s.data.length === 0 && (
            <EmptyState
              title="No tax documents uploaded yet"
              description="Add a W-2 or 1099 in Incomes Settings and it will appear here."
            />
          )}

          {w2s.data && w2s.data.length > 0 && (
            <DataGrid<TaxDocument>
              rowData={w2s.data}
              columnDefs={taxDocColumns}
              height={260}
              getRowId={({ data: row }) => String(row.id)}
              emptyMessage="No tax documents yet."
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}

/**
 * §11.6a: the safe-harbor tracker card — withheld + passed-quarter estimates
 * against the 90%-of-current-year target, with a status badge and the
 * shortfall. Loading/empty/error states included.
 */
function SafeHarborCard({
  state,
}: {
  state: ReturnType<typeof useAsyncData<TaxSafeHarbor>>;
}) {
  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <Calculator className="size-4" />
            Safe harbor
          </CardTitle>
          <CardDescription>
            Withholding (W-2 Box 2 + 1099 federal boxes) plus the estimated
            tax of every quarter whose due date has passed, against 90% of
            this year's estimated investment tax.
          </CardDescription>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={state.reload}
          disabled={state.loading}
        >
          <RefreshCw
            className={cn("size-3.5", state.loading && "animate-spin")}
          />
          Refresh
        </Button>
      </CardHeader>
      <CardContent className="space-y-3">
        {state.loading && state.data === null && (
          <LoadingState label="Loading safe-harbor status…" />
        )}
        {state.error !== null && state.data === null && (
          <ErrorState message={state.error} onRetry={state.reload} />
        )}
        {state.data !== null && (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <Badge
                variant={safeHarborStatusBadge(state.data.status).variant}
              >
                {safeHarborStatusBadge(state.data.status).label}
              </Badge>
              <span className="text-sm text-muted-foreground">
                Tax year {state.data.year}
                {state.data.status === "short"
                  ? ` · shortfall ${formatMoney(state.data.shortfall)}`
                  : ""}
              </span>
            </div>
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
              <StatCard
                label="Withheld"
                value={formatMoney(state.data.withheld_total)}
                hint="Box 2 federal withheld across the year's documents"
              />
              <StatCard
                label="Paid to date"
                value={formatMoney(state.data.paid_to_date)}
                hint="Withholding + past-due quarterly estimates"
              />
              <StatCard
                label="Safe-harbor target"
                value={formatMoney(state.data.safe_harbor_target)}
                hint="90% of this year's estimated tax"
              />
              <StatCard
                label="Estimated tax"
                value={formatMoney(state.data.estimated_tax_total)}
                hint="Full-year estimate at the configured rate"
                tone={state.data.status === "short" ? "warning" : "neutral"}
              />
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}