import { useMemo, useState } from "react";
import { CalendarDays } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

/** An ISO ``YYYY-MM-DD`` date string (the native date input's value shape). */
export type IsoDate = string;

/** The picker's resolved selection: either a preset or an explicit range. */
export type PeriodRange =
  | { kind: "preset"; days: number }
  | { kind: "range"; start: IsoDate; end: IsoDate };

/** The trailing-day presets (the old PeriodSelect's options + This month). */
const PRESETS = [
  { value: "30", label: "Last 30 days" },
  { value: "90", label: "Last 90 days" },
  { value: "180", label: "Last 6 months" },
  { value: "365", label: "Last 12 months" },
] as const;

const MONTH_LABELS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
] as const;

/** How many past years the Year select offers (current year + 3 back). */
const YEAR_SPAN = 4;

function isoToday(): IsoDate {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${day}`;
}

function isoMonthStart(year: number, month: number): IsoDate {
  return `${year}-${String(month).padStart(2, "0")}-01`;
}

function isoMonthEnd(year: number, month: number): IsoDate {
  const last = new Date(year, month, 0).getDate();
  return `${year}-${String(month).padStart(2, "0")}-${String(last).padStart(2, "0")}`;
}

function daysBetween(start: IsoDate, end: IsoDate): number {
  const startMs = Date.parse(`${start}T00:00:00`);
  const endMs = Date.parse(`${end}T00:00:00`);
  return Math.round((endMs - startMs) / 86_400_000) + 1;
}

/**
 * The report period picker (user request, 2026-12-21): a superset of the
 * old day-count ``PeriodSelect``.
 *
 * - **Presets** keep the trailing windows (30/90/180/365 days).
 * - **Custom range…** is the DEFAULT dropdown entry (the value is an
 *   explicit range): picking it — or leaving it at the default
 *   month-start → today selection — shows the custom controls (Year +
 *   Month selects and From/To date inputs). Year+month alone selects that
 *   whole calendar month; From/To select an arbitrary range or a
 *   particular date (start === end). Picking a preset hides the controls.
 *
 * The parent owns the query string: ``RangeQuery`` renders the exact
 * ``?start=…&end=…`` / ``?days=…`` suffix the report endpoints expect.
 */
export function PeriodPicker({
  value,
  onChange,
}: {
  value: PeriodRange;
  onChange: (range: PeriodRange) => void;
}) {
  const today = useMemo(isoToday, []);
  const currentYear = Number(today.slice(0, 4));
  const currentMonth = Number(today.slice(5, 7));
  const [custom, setCustom] = useState(false);

  const presetValue =
    value.kind === "preset" ? String(value.days) : "custom";
  const years = useMemo(() => {
    const list: number[] = [];
    for (let offset = 0; offset < YEAR_SPAN; offset += 1) {
      list.push(currentYear - offset);
    }
    return list;
  }, [currentYear]);

  /** The custom-mode year/month currently in effect (defaults: this month). */
  const customYear =
    value.kind === "range" ? Number(value.start.slice(0, 4)) : currentYear;
  const customMonth =
    value.kind === "range" ? Number(value.start.slice(5, 7)) : currentMonth;

  function applyPreset(next: string) {
    if (next === "custom") {
      // "Custom range…": reveal the controls. With no explicit range yet
      // (a preset was active), start from the month-to-date window.
      setCustom(true);
      if (value.kind === "preset") {
        onChange({
          kind: "range",
          start: isoMonthStart(currentYear, currentMonth),
          end: today,
        });
      }
      return;
    }
    setCustom(false);
    onChange({ kind: "preset", days: Number(next) });
  }

  function applyCustomYear(year: number) {
    onChange({
      kind: "range",
      start: isoMonthStart(year, customMonth),
      end: isoMonthEnd(year, customMonth),
    });
    setCustom(true);
  }

  function applyCustomMonth(month: number) {
    onChange({
      kind: "range",
      start: isoMonthStart(customYear, month),
      end: isoMonthEnd(customYear, month),
    });
    setCustom(true);
  }

  function applyCustomRange(start: IsoDate, end: IsoDate) {
    if (start === "" || end === "") return;
    if (start > end) return;
    onChange({ kind: "range", start, end });
    setCustom(true);
  }

  const rangeStart = value.kind === "range" ? value.start : "";
  const rangeEnd = value.kind === "range" ? value.end : "";

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Select value={presetValue} onValueChange={applyPreset}>
        <SelectTrigger className="w-[170px]" aria-label="Report period">
          <SelectValue placeholder="Select period" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="custom">Custom range…</SelectItem>
          {PRESETS.map((option) => (
            <SelectItem key={option.value} value={option.value}>
              {option.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>

      {(custom || value.kind === "range") && (
        <div className="flex flex-wrap items-center gap-2">
          <Select
            value={String(customYear)}
            onValueChange={(next) => applyCustomYear(Number(next))}
          >
            <SelectTrigger className="w-[110px]" aria-label="Report year">
              <SelectValue placeholder="Year" />
            </SelectTrigger>
            <SelectContent>
              {years.map((year) => (
                <SelectItem key={year} value={String(year)}>
                  {year}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select
            value={String(customMonth)}
            onValueChange={(next) => applyCustomMonth(Number(next))}
          >
            <SelectTrigger className="w-[140px]" aria-label="Report month">
              <SelectValue placeholder="Month" />
            </SelectTrigger>
            <SelectContent>
              {MONTH_LABELS.map((label, index) => (
                <SelectItem key={label} value={String(index + 1)}>
                  {label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <div className="flex items-center gap-1">
            <input
              type="date"
              className="h-9 rounded-md border border-input bg-background px-2 text-sm"
              aria-label="Range start"
              value={rangeStart}
              max={rangeEnd || today}
              onChange={(event) => applyCustomRange(event.target.value, rangeEnd)}
            />
            <span className="text-xs text-muted-foreground">to</span>
            <input
              type="date"
              className="h-9 rounded-md border border-input bg-background px-2 text-sm"
              aria-label="Range end"
              value={rangeEnd}
              min={rangeStart || undefined}
              max={today}
              onChange={(event) => applyCustomRange(rangeStart, event.target.value)}
            />
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
              setCustom(false);
              onChange({
                kind: "range",
                start: isoMonthStart(currentYear, currentMonth),
                end: today,
              });
            }}
            aria-label="Reset to this month"
          >
            <CalendarDays className="size-3.5" />
            This month
          </Button>
        </div>
      )}
    </div>
  );
}

/**
 * The DEFAULT selection (user request, 2026-12-21): the current calendar
 * month from its 1st through today. Shared by the report tabs so the
 * default lives in exactly one place.
 */
export function thisMonthRange(): PeriodRange {
  const now = new Date();
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return { kind: "range", start: `${year}-${month}-01`, end: `${year}-${month}-${day}` };
}

/**
 * The query-string suffix the report endpoints expect for a selection:
 * ``?start=…&end=…`` for an explicit range, ``?days=…`` for a preset.
 * Exported so the report tabs build their fetch URL in one place.
 */
export function rangeQuery(range: PeriodRange): string {
  if (range.kind === "preset") return `?days=${range.days}`;
  return `?start=${range.start}&end=${range.end}`;
}

/** A human label for the selection (the "N days" hint under the picker). */
export function rangeLabel(range: PeriodRange): string {
  if (range.kind === "preset") {
    return range.days === 30
      ? "Last 30 days"
      : range.days === 90
        ? "Last 90 days"
        : range.days === 180
          ? "Last 6 months"
          : `Last ${range.days} days`;
  }
  if (range.start === range.end) return range.start;
  return `${range.start} → ${range.end}`;
}

/** ``true`` when the range spans exactly the current calendar month-to-date. */
export function isThisMonthRange(range: PeriodRange, today: IsoDate): boolean {
  if (range.kind !== "range") return false;
  return (
    range.start ===
      isoMonthStart(Number(today.slice(0, 4)), Number(today.slice(5, 7))) &&
    range.end === today
  );
}

export { daysBetween };