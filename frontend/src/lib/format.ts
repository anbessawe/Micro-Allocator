const MONEY_PATTERN = /^[+-]?\d+(\.\d+)?$/;
const POSITIVE_MONEY_PATTERN = /^\d+(\.\d{1,2})?$/;

function groupThousands(integerPart: string): string {
  return integerPart.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

/** Format a decimal string as currency without converting money to a JS float. */
export function formatMoney(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const raw = String(value).trim();
  if (!MONEY_PATTERN.test(raw)) return raw;
  const negative = raw.startsWith("-");
  const unsigned = raw.replace(/^[+-]/, "");
  const [whole, fraction = ""] = unsigned.split(".");
  const cents = (fraction + "00").slice(0, 2);
  return `${negative ? "-" : ""}$${groupThousands(whole)}.${cents}`;
}

export function formatSignedMoney(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const raw = String(value).trim();
  if (!MONEY_PATTERN.test(raw)) return raw;
  if (raw.startsWith("-")) return formatMoney(raw);
  if (raw.startsWith("+")) return `+${formatMoney(raw.slice(1))}`;
  return formatMoney(raw);
}

export function formatQuantity(
  value: string | null | undefined,
  maxDecimals = 6,
): string {
  if (value === null || value === undefined || value === "") return "—";
  const raw = String(value).trim();
  if (!MONEY_PATTERN.test(raw)) return raw;
  const negative = raw.startsWith("-");
  const unsigned = raw.replace(/^[+-]/, "");
  const [whole, fraction = ""] = unsigned.split(".");
  const trimmed = fraction.slice(0, maxDecimals).replace(/0+$/, "");
  return `${negative ? "-" : ""}${groupThousands(whole)}${trimmed ? `.${trimmed}` : ""}`;
}

/**
 * Format a percentage for display. String inputs go through the existing
 * truncating money-style path; number inputs (e.g. OCR confidences on the
 * tesseract 0-100 scale) round to one decimal — confidence is a percentage,
 * not money, so it never picks up the currency formatting. Non-finite
 * numbers degrade to an em-dash rather than showing "NaN%".
 */
export function formatPercent(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "number") {
    return Number.isFinite(value) ? `${value.toFixed(1)}%` : "—";
  }
  const raw = value.trim();
  if (!MONEY_PATTERN.test(raw)) return raw;
  const [whole, fraction = ""] = raw.replace(/^[+-]/, "").split(".");
  const decimals = fraction.slice(0, 2);
  const sign = raw.startsWith("-") ? "-" : "";
  return `${sign}${groupThousands(whole)}${decimals ? `.${decimals}` : ".00"}%`;
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  // Date-only strings ("YYYY-MM-DD") parse as UTC midnight, which shifts the
  // calendar day backwards in negative-offset timezones; parse them as
  // local dates so the displayed day matches the stored day.
  const date = /^\d{4}-\d{2}-\d{2}$/.test(value)
    ? new Date(`${value}T00:00:00`)
    : new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
  });
}

export function todayIsoDate(): string {
  const now = new Date();
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

/**
 * Validate a user-entered positive amount as a decimal string with at most
 * two decimal places. Returns null when invalid; no float math is performed.
 */
export function validatePositiveAmount(raw: string): string | null {
  const value = raw.trim();
  if (!POSITIVE_MONEY_PATTERN.test(value)) return null;
  const digits = value.replace(".", "").replace(/^0+/, "");
  if (!digits || /^0*$/.test(digits)) return null;
  return value;
}

export function safeErrorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  return "Something went wrong. Please try again.";
}

function parseMoneyParts(raw: string): {
  negative: boolean;
  whole: bigint;
  cents: bigint;
} {
  const negative = raw.startsWith("-");
  const unsigned = raw.replace(/^[+-]/, "");
  const [whole = "0", fraction = ""] = unsigned.split(".");
  const cents = (fraction + "00").slice(0, 2);
  return {
    negative,
    whole: BigInt(whole || "0"),
    cents: BigInt(cents || "0"),
  };
}

/** Sum signed money strings exactly using BigInt cents (never JS floats). */
export function addMoneyStrings(...values: Array<string | null | undefined>): string {
  let total = BigInt(0);
  for (const value of values) {
    if (value === null || value === undefined) continue;
    const raw = String(value).trim();
    if (!MONEY_PATTERN.test(raw)) continue;
    const parsed = parseMoneyParts(raw);
    const magnitude = parsed.whole * BigInt(100) + parsed.cents;
    total += parsed.negative ? -magnitude : magnitude;
  }
  const negative = total < BigInt(0);
  const absolute = negative ? -total : total;
  const dollars = absolute / BigInt(100);
  const cents = String(absolute % BigInt(100)).padStart(2, "0");
  return `${negative ? "-" : ""}${dollars}.${cents}`;
}

/** A full ISO-8601 dateTIME (``YYYY-MM-DDTHH:MM:SS`` + optional zone):
 *  §12.7zxs — ``toIsoDateTime`` must NOT append ``T12:00:00`` to these. */
const ISO_DATETIME_PATTERN = /^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}/;

/**
 * §12.7zxs: idempotent — an input that already IS a full ISO datetime
 * (the API's ``TransactionResponse.date`` shape, e.g.
 * ``2026-12-18T12:00:00Z``) passes through unchanged instead of getting
 * ``T12:00:00`` appended a second time (the 422 on every bulk PUT:
 * ``2026-12-18T12:00:00ZT12:00:00``). Date-only inputs keep the existing
 * noon-stamp / today-stamp behavior.
 */
export function toIsoDateTime(dateValue: string): string {
  const date = dateValue.trim();
  if (ISO_DATETIME_PATTERN.test(date)) return date;
  if (date === todayIsoDate()) {
    const now = new Date();
    const hours = String(now.getHours()).padStart(2, "0");
    const minutes = String(now.getMinutes()).padStart(2, "0");
    const seconds = String(now.getSeconds()).padStart(2, "0");
    return `${date}T${hours}:${minutes}:${seconds}`;
  }
  return `${date}T12:00:00`;
}

const DECIMAL_PATTERN = /^-?\d+(\.\d+)?$/;

/** Parse a decimal string into a scaled BigInt, returning null when invalid. */
export function decimalToScaled(
  raw: string,
  decimals = 6,
): bigint | null {
  const value = raw.trim();
  if (!DECIMAL_PATTERN.test(value)) return null;
  const negative = value.startsWith("-");
  const unsigned = value.replace(/^[+-]/, "");
  const [whole = "0", fraction = ""] = unsigned.split(".");
  if (fraction.length > decimals) return null;
  const scale = BigInt(10) ** BigInt(decimals);
  const padded = (fraction + "0".repeat(decimals)).slice(0, decimals);
  const magnitude = BigInt(whole || "0") * scale + BigInt(padded || "0");
  return negative ? -magnitude : magnitude;
}

export function scaledSumEqualsOne(values: string[]): boolean {
  let total = BigInt(0);
  for (const value of values) {
    const scaled = decimalToScaled(value, 4);
    if (scaled === null || scaled < BigInt(0)) return false;
    total += scaled;
  }
  return total === BigInt(10000);
}

export function isNonNegativeDecimal(raw: string, maxDecimals = 6): boolean {
  const scaled = decimalToScaled(raw, maxDecimals);
  return scaled !== null && scaled >= BigInt(0);
}

export function isPositiveDecimal(raw: string, maxDecimals = 6): boolean {
  const scaled = decimalToScaled(raw, maxDecimals);
  return scaled !== null && scaled > BigInt(0);
}

export function isDecimalInRange(
  raw: string,
  min: string,
  max: string,
): boolean {
  const value = decimalToScaled(raw, 6);
  const lower = decimalToScaled(min, 6);
  const upper = decimalToScaled(max, 6);
  if (value === null || lower === null || upper === null) return false;
  return value >= lower && value <= upper;
}

export function isIsoDateString(raw: string): boolean {
  const value = raw.trim();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parts = value.split("-").map((part) => Number.parseInt(part, 10));
  const [year, month, day] = parts;
  const parsed = new Date(Date.UTC(year, month - 1, day));
  return (
    parsed.getUTCFullYear() === year &&
    parsed.getUTCMonth() === month - 1 &&
    parsed.getUTCDate() === day
  );
}

/** Validate a positive money string and return its negated form for payment rows. */
export function negatePositiveAmount(raw: string): string | null {
  const amount = validatePositiveAmount(raw);
  return amount === null ? null : `-${amount}`;
}

export function isIntegerInRange(raw: string, min: number, max: number): boolean {
  if (!/^\d+$/.test(raw.trim())) return false;
  const value = Number.parseInt(raw.trim(), 10);
  return value >= min && value <= max;
}

/** Recurring schedule cadences, matching the backend ``CADENCE_VALUES``. */
export const CADENCE_VALUES = ["monthly", "quarterly", "annual", "one_time"] as const;

export type CadenceValue = (typeof CADENCE_VALUES)[number];

export const CADENCE_LABELS: Record<CadenceValue, string> = {
  monthly: "Monthly",
  quarterly: "Quarterly",
  annual: "Annual",
  one_time: "One-time",
};

export function isCadenceValue(raw: string): raw is CadenceValue {
  return (CADENCE_VALUES as readonly string[]).includes(raw);
}

/** True when a money string parses to a value strictly below zero. */
export function isNegativeMoneyString(
  raw: string | null | undefined,
): boolean {
  if (typeof raw !== "string") return false;
  const scaled = decimalToScaled(raw, 2);
  return scaled !== null && scaled < BigInt(0);
}

/* --------------------- Calibration (forecast-vs-actual) ------------------ */

export const CALIBRATION_SECTIONS = [
  "overall",
  "incomes",
  "payments",
] as const;

export type CalibrationSectionValue = (typeof CALIBRATION_SECTIONS)[number];

/** Labels for the calibration section selector. */
export const CALIBRATION_SECTION_LABELS: Record<
  CalibrationSectionValue,
  string
> = {
  overall: "Net worth",
  incomes: "Income",
  payments: "Payments",
};

export function isCalibrationSection(raw: string): raw is CalibrationSectionValue {
  return (CALIBRATION_SECTIONS as readonly string[]).includes(raw);
}

/**
 * Signed error percent from a projected/actual pair, quantized to two
 * decimals with ROUND_HALF_UP. Returns null when either input is invalid
 * or the projection is zero (division guard). Computed at 6-decimal
 * precision — no pre-rounding — so sub-cent actuals keep their accuracy.
 */
export function calibrationErrorPercent(
  projected: string,
  actual: string,
): string | null {
  const projFine = decimalToScaled(projected, 6);
  const actFine = decimalToScaled(actual, 6);
  if (projFine === null || actFine === null) return null;
  if (projFine === BigInt(0)) return null;
  const diff = actFine - projFine;
  const magnitude = diff < BigInt(0) ? -diff : diff;
  const denominator = projFine < BigInt(0) ? -projFine : projFine;
  // Both operands are ×10^6, so (magnitude × 10,000) / denominator is the
  // percent at two decimals (×100); the final divide-by-100 splits
  // dollars/cents.
  const numerator = magnitude * BigInt(10_000);
  const quotient = numerator / denominator;
  const remainder = numerator % denominator;
  // ROUND_HALF_UP on the remainder: ≥ half denominator rounds up.
  const rounded = remainder * BigInt(2) >= denominator ? quotient + BigInt(1) : quotient;
  const sign = diff < BigInt(0) ? "-" : "";
  const dollars = rounded / BigInt(100);
  const cents = String(rounded % BigInt(100)).padStart(2, "0");
  return `${sign}${dollars}.${cents}`;
}

/** Direction word for a signed error percent (positive = forecast high). */
export function calibrationDirection(errorPercent: string): string {
  const scaled = decimalToScaled(errorPercent, 2);
  if (scaled === null || scaled === BigInt(0)) return "on target";
  return scaled > BigInt(0) ? "high" : "low";
}
