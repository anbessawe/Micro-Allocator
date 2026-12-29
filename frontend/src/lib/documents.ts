/**
 * Pure helpers for the §8.2 document-extraction slice: file reading,
 * label mapping, per-kind display rows, and commit-result copy.
 *
 * Money arrives from the API as decimal strings and is only formatted at
 * display time via `@/lib/format` helpers — never parsed to a float here.
 */

import { addMoneyStrings, formatDate, formatMoney } from "@/lib/format";
import type { DocumentCommitResult, DocumentKind, MortgageSuggestion } from "@/types";

/** Largest accepted raw upload size in bytes (10 MB), matching the backend. */
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
/** Largest accepted document text length in characters, matching the backend. */
export const MAX_DOCUMENT_TEXT_CHARS = 400_000;

const KIND_LABELS: Record<DocumentKind, string> = {
  w2: "W-2",
  tax_1099: "1099-INT/DIV",
  mortgage: "Mortgage statement",
  bank_statement: "Bank statement",
};

/**
 * Every document kind in UI order — the hub's kind selector offers these
 * (the backend sniffs the kind when it is omitted).
 */
export const DOCUMENT_KINDS: DocumentKind[] = [
  "w2",
  "tax_1099",
  "mortgage",
  "bank_statement",
];

/** Human label for a document kind. */
export function kindLabel(kind: DocumentKind): string {
  return KIND_LABELS[kind];
}

/**
 * Read a file as base64 (the PDF upload path): `FileReader.readAsDataURL`
 * resolves with a `data:*;base64,` prefix that is stripped before returning,
 * so the backend receives a pure base64 string.
 */
export function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = reader.result;
      if (typeof result !== "string") {
        reject(new Error("Could not read the file as base64."));
        return;
      }
      const comma = result.indexOf(",");
      resolve(comma === -1 ? result : result.slice(comma + 1));
    };
    reader.onerror = () => reject(reader.error ?? new Error("Could not read the file."));
    reader.readAsDataURL(file);
  });
}

/** Read a field value as a trimmed string, or "" when absent/non-string. */
function textValue(fields: Record<string, unknown>, key: string): string {
  const value = fields[key];
  return typeof value === "string" ? value.trim() : "";
}

/**
 * Read a money box as a decimal string, or null when absent/null.
 * Numbers are accepted defensively (the LLM boundary) via String(); the
 * value is never parsed for math — `addMoneyStrings` does that in BigInt.
 */
function moneyValue(fields: Record<string, unknown>, key: string): string | null {
  const value = fields[key];
  if (typeof value === "string") return value.trim() === "" ? null : value.trim();
  if (typeof value === "number") return String(value);
  return null;
}

/** Read a whole-number field as a string, or null when absent. */
function intValue(fields: Record<string, unknown>, key: string): string | null {
  const value = fields[key];
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  if (typeof value === "string" && /^\d+$/.test(value.trim())) return value.trim();
  return null;
}

/**
 * Read a nullable text value from a nested record: a trimmed non-empty
 * string wins, empty/absent → null; numbers pass through ``String()``
 * (the LLM boundary — display only, never parsed for math).
 */
function nullableTextValue(
  record: Record<string, unknown>,
  key: string,
): string | null {
  const value = record[key];
  if (typeof value === "string") return value.trim() === "" ? null : value.trim();
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return null;
}

export interface FieldRow {
  label: string;
  value: string;
}

export interface BankRow {
  date: string;
  description: string;
  amount: string;
  /** Effective account label: the row's own (combined statements) or the
   * statement-level account when the row carries none. */
  account: string;
  /** Per-row duplicate flag from the preview's imports-bridge status. */
  duplicate: boolean;
  /** Per-row parse/validation errors from the preview's imports-bridge status. */
  errors: string[];
  /** §12.7zw-next: the bridge's DERIVED category (the rule-chain's resolved
   *  suggestion — the grid shows it instead of a placeholder); null when
   *  nothing could be derived. */
  category: string | null;
  /** §12.7zw-next: the derived category's source (the provenance vocabulary
   *  ``bank``/``mapped``/``new``/``rule``/``fallback``); null when no
   *  category was derived. */
  categorySource: string | null;
  /** §12.7zs: the derive stage's bucket tag (null = untagged). */
  bucket: string | null;
  /** §12.7zs: the derive stage's transfer leg (null = no leg). */
  leg: "outflow" | "inflow" | "transfer" | null;
  /** §12.7zs: the partner line of this row's transfer pair (null = unpaired). */
  legPartnerLine: number | null;
  /** §12.7zzz: the bridge's per-cell flag map (the staged table's fix
   *  prompts — ``account``/``category``/``bucket``/``leg``/``source`` →
   *  the human fix wording); empty when nothing flags. */
  flags: Record<string, string>;
  /** §12.7zu: the income source the derive stage would bind the row to
   *  (null = Unassigned). A duplicate row echoes the original commit's
   *  source. */
  sourceId: number | null;
}

/** W-2 display rows: Employer, EIN, Tax year, State, Box 1 … Box 17. */
export function w2FieldRows(fields: Record<string, unknown>): FieldRow[] {
  const year = intValue(fields, "tax_year");
  const stateWages = moneyValue(fields, "box16_state_wages");
  const stateTax = moneyValue(fields, "box17_state_tax");
  const stateTaxRow: FieldRow | null =
    stateWages !== null || stateTax !== null
      ? {
          label: "State tax (Box 17)",
          value: stateTax !== null ? formatMoney(stateTax) : "—",
        }
      : null;
  const rows: FieldRow[] = [
    { label: "Employer", value: textValue(fields, "employer") || "—" },
    { label: "EIN", value: textValue(fields, "ein") || "—" },
    { label: "Tax year", value: year ?? "—" },
    { label: "State", value: textValue(fields, "state") || "—" },
    { label: "Box 1 Wages", value: formatMoney(moneyValue(fields, "box1_wages")) },
    {
      label: "Box 2 Federal withheld",
      value: formatMoney(moneyValue(fields, "box2_federal_withheld")),
    },
    {
      label: "Box 3 SS wages",
      value: formatMoney(moneyValue(fields, "box3_ss_wages")),
    },
    { label: "Box 4 SS tax", value: formatMoney(moneyValue(fields, "box4_ss_tax")) },
    {
      label: "Box 5 Medicare wages",
      value: formatMoney(moneyValue(fields, "box5_medicare_wages")),
    },
    {
      label: "Box 6 Medicare tax",
      value: formatMoney(moneyValue(fields, "box6_medicare_tax")),
    },
    {
      label: "Box 16 State wages",
      value: formatMoney(stateWages),
    },
  ];
  if (stateTaxRow !== null) rows.push(stateTaxRow);
  return rows;
}

/**
 * 1099-INT / 1099-DIV display rows: Form, Payer, TIN, Tax year, plus only
 * the money boxes relevant to the form (INT: interest income + federal
 * withheld; DIV: ordinary dividends, qualified dividends + federal
 * withheld). Null boxes show an em-dash when their row is rendered.
 */
export function tax1099FieldRows(fields: Record<string, unknown>): FieldRow[] {
  const form = textValue(fields, "form");
  const isInt = form === "1099-INT";
  const year = intValue(fields, "tax_year");
  const rows: FieldRow[] = [
    { label: "Form", value: form || "—" },
    { label: "Payer", value: textValue(fields, "payer") || "—" },
    { label: "TIN", value: textValue(fields, "tin") || "—" },
    { label: "Tax year", value: year ?? "—" },
  ];
  if (isInt) {
    rows.push({
      label: "Interest income",
      value: formatMoney(moneyValue(fields, "interest_income")),
    });
  } else {
    rows.push({
      label: "Ordinary dividends",
      value: formatMoney(moneyValue(fields, "ordinary_dividends")),
    });
    rows.push({
      label: "Qualified dividends",
      value: formatMoney(moneyValue(fields, "qualified_dividends")),
    });
  }
  rows.push({
    label: "Federal tax withheld",
    value: formatMoney(moneyValue(fields, "federal_withheld")),
  });
  return rows;
}

/** Mortgage display rows: lender, loan number, dates, and the money split. */
export function mortgageFieldRows(fields: Record<string, unknown>): FieldRow[] {
  const rawDate = textValue(fields, "statement_date");
  // A bare ISO date ("2026-11-01") parses as UTC midnight and can shift a
  // day in local timezones; pin it to local midnight so the display is
  // stable. formatDate handles full ISO datetimes unchanged.
  const statementDate = /^\d{4}-\d{2}-\d{2}$/.test(rawDate)
    ? `${rawDate}T00:00:00`
    : rawDate;
  const dueDay = intValue(fields, "due_day");
  return [
    { label: "Lender", value: textValue(fields, "lender") || "—" },
    { label: "Loan number", value: textValue(fields, "loan_number") || "—" },
    {
      label: "Statement date",
      value: statementDate ? formatDate(statementDate) : "—",
    },
    { label: "Due day", value: dueDay ?? "—" },
    {
      label: "Total payment",
      value: formatMoney(moneyValue(fields, "total_payment")),
    },
    { label: "Principal", value: formatMoney(moneyValue(fields, "principal")) },
    { label: "Interest", value: formatMoney(moneyValue(fields, "interest")) },
    { label: "Escrow", value: formatMoney(moneyValue(fields, "escrow")) },
    {
      label: "Remaining balance",
      value: formatMoney(moneyValue(fields, "remaining_balance")),
    },
    {
      label: "Interest rate",
      value: (() => {
        const rate = moneyValue(fields, "interest_rate_percent");
        return rate === null ? "—" : `${rate}%`;
      })(),
    },
    {
      // §12.7zxn: the loan's maturity date (Account Information section).
      label: "Maturity date",
      value: (() => {
        const raw = textValue(fields, "maturity_date");
        const iso = /^\d{4}-\d{2}-\d{2}$/.test(raw)
          ? `${raw}T00:00:00`
          : raw;
        return iso ? formatDate(iso) : "—";
      })(),
    },
  ];
}

/**
 * §12.7zxn: the statement's **Amount due** section — the regular monthly
 * payment and its split (the Payment Summary / "Amount Due" figures). A
 * labelled row group so the mortgage views render the due fields as one
 * section (the user: "the mortgage should have amount due the regular
 * amount that is due").
 */
export function mortgageAmountDueRows(fields: Record<string, unknown>): FieldRow[] {
  return [
    {
      label: "Total payment",
      value: formatMoney(moneyValue(fields, "total_payment")),
    },
    { label: "Principal", value: formatMoney(moneyValue(fields, "principal")) },
    { label: "Interest", value: formatMoney(moneyValue(fields, "interest")) },
    { label: "Escrow", value: formatMoney(moneyValue(fields, "escrow")) },
  ];
}

/**
 * §12.7zxn: the statement's **Account information** section — the loan
 * identity + balance facts (Account Information / Account Summary).
 */
export function mortgageAccountInfoRows(
  fields: Record<string, unknown>,
): FieldRow[] {
  return [
    { label: "Lender", value: textValue(fields, "lender") || "—" },
    { label: "Loan number", value: textValue(fields, "loan_number") || "—" },
    {
      label: "Statement date",
      value: (() => {
        const raw = textValue(fields, "statement_date");
        const iso = /^\d{4}-\d{2}-\d{2}$/.test(raw)
          ? `${raw}T00:00:00`
          : raw;
        return iso ? formatDate(iso) : "—";
      })(),
    },
    {
      label: "Due day",
      value: (() => {
        const day = intValue(fields, "due_day");
        return day ?? "—";
      })(),
    },
    {
      label: "Remaining balance",
      value: formatMoney(moneyValue(fields, "remaining_balance")),
    },
    {
      label: "Interest rate",
      value: (() => {
        const rate = moneyValue(fields, "interest_rate_percent");
        return rate === null ? "—" : `${rate}%`;
      })(),
    },
    {
      label: "Maturity date",
      value: (() => {
        const raw = textValue(fields, "maturity_date");
        const iso = /^\d{4}-\d{2}-\d{2}$/.test(raw)
          ? `${raw}T00:00:00`
          : raw;
        return iso ? formatDate(iso) : "—";
      })(),
    },
  ];
}

/**
 * One past-payment row of a mortgage statement's ``payment_history``
 * (mirrors the backend's ``PaymentHistoryRow`` via the preview's
 * ``fields`` payload — Decimals serialize as decimal strings, nulls stay
 * null). Display-only: money is never parsed here.
 */
export interface MortgagePaymentRow {
  payment_date: string | null;
  /** §12.7zvw: the last-month Principal leg (renamed from
   *  ``principal_and_interest``, which always held it). */
  principal: string | null;
  /** §12.7zvw: the last-month Interest leg (renamed from
   *  ``ytd_interest``, which the extraction always filled with it). */
  interest: string | null;
  escrow: string | null;
  total: string | null;
  /** §12.7zvw: the "Paid Year to Date" Interest figure (NEW — the YTD
   *  column's interest leg). */
  ytd_interest: string | null;
  /**
   * §12.7zxn: the breakdown's "Paid Year to Date" column figures.
   * Optional — rows captured before the slice carry no YTD data and the
   * table renders "—" for them.
   */
  ytd_principal?: string | null;
  ytd_escrow?: string | null;
  ytd_total?: string | null;
}

/** One Transaction Activity line of a mortgage statement's
 * ``activity_rows`` (§12.7zxn — mirrors the backend's ``ActivityRow``). */
export interface MortgageActivityRow {
  date: string | null;
  description: string;
  charges: string | null;
  payments: string | null;
}

/**
 * Read a mortgage statement's past-payments history (``fields
 * .payment_history``) as display rows. A missing/wrong-typed payload or an
 * empty array yields ``[]``; non-object entries are skipped (the LLM
 * boundary — same defensive contract as ``bankRows``). The preview's
 * payload is ``model_dump(mode="json")`` so every cell arrives as a
 * decimal string or null; numbers are accepted defensively via ``String()``
 * (never parsed for math — the ``formatMoney`` display helpers do the
 * formatting). Dates stay raw strings for the caller — a full-ISO date is
 * pinned to local midnight before ``formatDate`` the same way
 * ``mortgageFieldRows`` does for ``statement_date``.
 */
export function mortgagePaymentRows(
  fields: Record<string, unknown>,
): MortgagePaymentRow[] {
  const raw = fields["payment_history"];
  if (!Array.isArray(raw)) return [];
  const rows: MortgagePaymentRow[] = [];
  for (const item of raw) {
    if (typeof item !== "object" || item === null) continue;
    const record = item as Record<string, unknown>;
    rows.push({
      payment_date: nullableTextValue(record, "payment_date"),
      principal: moneyValue(record, "principal"),
      interest: moneyValue(record, "interest"),
      escrow: moneyValue(record, "escrow"),
      total: moneyValue(record, "total"),
      ytd_interest: moneyValue(record, "ytd_interest"),
      ytd_principal: moneyValue(record, "ytd_principal"),
      ytd_escrow: moneyValue(record, "ytd_escrow"),
      ytd_total: moneyValue(record, "ytd_total"),
    });
  }
  return rows;
}

/**
 * Read a mortgage statement's Transaction Activity lines (``fields
 * .activity_rows``) as display rows (§12.7zxn). Same defensive contract
 * as ``mortgagePaymentRows`` — a missing/wrong-typed payload yields
 * ``[]``; non-object entries are skipped.
 */
export function mortgageActivityRows(
  fields: Record<string, unknown>,
): MortgageActivityRow[] {
  const raw = fields["activity_rows"];
  if (!Array.isArray(raw)) return [];
  const rows: MortgageActivityRow[] = [];
  for (const item of raw) {
    if (typeof item !== "object" || item === null) continue;
    const record = item as Record<string, unknown>;
    rows.push({
      date: nullableTextValue(record, "date"),
      description: textValue(record, "description"),
      charges: moneyValue(record, "charges"),
      payments: moneyValue(record, "payments"),
    });
  }
  return rows;
}

/** The subset of mortgage display rows shown on the Payments summary card
 * (everything except the loan number and due day, which the upload preview
 * already shows in full). Built from the same helper so labels can never
 * drift out of sync.
 */
export function mortgageSummaryRows(fields: Record<string, unknown>): FieldRow[] {
  const skip = new Set(["Loan number", "Due day"]);
  return mortgageFieldRows(fields).filter((row) => !skip.has(row.label));
}

/**
 * Bank-statement display rows. The three documented fields
 * (date, description, amount) plus the effective account label (the row's
 * own label on a combined multi-account statement, else the statement-level
 * ``fields.account``) and the per-row preview status (``duplicate`` /
 * ``errors``) that rides alongside the rows in ``fields.rows_status``,
 * aligned 1:1 by index. Missing/wrong-typed rows are skipped; amounts stay
 * decimal strings for the grid formatters. When the payload lacks the
 * status (older responses), every row defaults to ``duplicate: false`` /
 * ``errors: []`` — backward compatible.
 */
export function bankRows(fields: Record<string, unknown>): BankRow[] {
  const raw = fields["rows"];
  if (!Array.isArray(raw)) return [];
  const rawStatus = fields["rows_status"];
  const statuses = Array.isArray(rawStatus) ? rawStatus : [];
  const statementAccount = textValue(fields, "account");
  const rows: BankRow[] = [];
  for (const [rawIndex, item] of raw.entries()) {
    if (typeof item !== "object" || item === null) continue;
    const record = item as Record<string, unknown>;
    const date = textValue(record, "date");
    const description = textValue(record, "description");
    const amount = moneyValue(record, "amount");
    if (date === "" && description === "" && amount === null) continue;
    const rowAccount = textValue(record, "account");
    // rows_status aligns 1:1 with the raw rows array by index (skipped
    // malformed rows keep the alignment intact — it indexes the payload,
    // not the display list).
    const status = statuses[rawIndex];
    const statusRecord =
      typeof status === "object" && status !== null
        ? (status as Record<string, unknown>)
        : undefined;
    const duplicate =
      statusRecord !== undefined && statusRecord["duplicate"] === true;
    const errors =
      statusRecord !== undefined && Array.isArray(statusRecord["errors"])
        ? statusRecord["errors"].filter(
            (error): error is string => typeof error === "string",
          )
        : [];
    // §12.7zw-next: the bridge's derived category + its source ride the
    // status — the preview grid shows the suggestion (e.g. "Rent" with a
    // "Suggested" marker) instead of an empty "— suggested —" placeholder.
    const category =
      statusRecord !== undefined &&
      typeof statusRecord["category"] === "string" &&
      statusRecord["category"] !== ""
        ? statusRecord["category"]
        : null;
    const categorySource =
      statusRecord !== undefined &&
      typeof statusRecord["category_source"] === "string" &&
      statusRecord["category_source"] !== ""
        ? statusRecord["category_source"]
        : null;
    // §12.7zs: the derive stage's per-row tags ride the bridge status —
    // the preview grid shows the derived bucket + transfer leg before the
    // commit.
    const bucket =
      statusRecord !== undefined &&
      typeof statusRecord["bucket"] === "string" &&
      statusRecord["bucket"] !== ""
        ? statusRecord["bucket"]
        : null;
    const leg =
      statusRecord !== undefined &&
      (statusRecord["leg"] === "outflow" ||
        statusRecord["leg"] === "inflow" ||
        statusRecord["leg"] === "transfer")
        ? statusRecord["leg"]
        : null;
    const legPartnerLine =
      statusRecord !== undefined &&
      typeof statusRecord["leg_partner_line"] === "number"
        ? statusRecord["leg_partner_line"]
        : null;
    // §12.7zu: the derive stage's source match rides the bridge status
    // (a duplicate row echoes the original commit's source).
    const sourceId =
      statusRecord !== undefined &&
      typeof statusRecord["source_id"] === "number"
        ? statusRecord["source_id"]
        : null;
    // §12.7zzz: the staged table's per-cell flag map rides the bridge
    // status too (each flag's value IS the human fix wording). Missing /
    // malformed status → the empty map (the grid renders no flags).
    let flags: Record<string, string> = {};
    if (statusRecord !== undefined) {
      const rawFlags = statusRecord["flags"];
      if (typeof rawFlags === "object" && rawFlags !== null) {
        const parsed: Record<string, string> = {};
        for (const [key, value] of Object.entries(
          rawFlags as Record<string, unknown>,
        )) {
          if (typeof value === "string") parsed[key] = value;
        }
        flags = parsed;
      }
    }
    rows.push({
      date: date || "—",
      description: description || "—",
      amount: amount ?? "—",
      account: rowAccount || statementAccount || "—",
      duplicate,
      errors,
      category,
      categorySource,
      bucket,
      leg,
      legPartnerLine,
      flags,
      sourceId,
    });
  }
  return rows;
}

/**
 * Toast copy for a committed document upload. Bank statements report the
 * committed/skipped transaction counts; W-2s and mortgage statements report
 * the persisted tax/loan record.
 */
export function describeCommit(
  kind: DocumentKind,
  result: DocumentCommitResult,
): string {
  if (kind === "bank_statement") {
    const parts = [`Imported ${result.imported} transaction(s).`];
    if (result.skipped_duplicates > 0) {
      parts.push(`Skipped ${result.skipped_duplicates} duplicate(s).`);
    }
    return parts.join(" ");
  }
  if (kind === "mortgage") return "Saved mortgage statement.";
  return "Saved to tax documents.";
}

/**
 * Map a mortgage-schedule suggestion to the POST /api/tracker/recurring
 * body shape. Straight passthrough with trim guards on the text fields —
 * money stays a decimal string and the shape keeps the summary card dumb.
 */
export function mortgageScheduleSeed(
  suggestion: MortgageSuggestion,
): {
  description: string;
  category: string;
  amount: string;
  start_date: string;
  duration_months: number;
  cadence: string;
  notes: string;
} {
  return {
    description: suggestion.description.trim(),
    category: suggestion.category.trim(),
    amount: suggestion.amount.trim(),
    start_date: suggestion.start_date.trim(),
    duration_months: suggestion.duration_months,
    cadence: suggestion.cadence.trim(),
    notes: suggestion.notes.trim(),
  };
}

/**
 * Total withholding for one W-2: Box 2 federal withheld + Box 17 state tax,
 * summed exactly in BigInt cents. Null when neither box is present.
 */
export function totalWithholding(
  box2FederalWithheld: string | null,
  box17StateTax: string | null,
): string | null {
  if (box2FederalWithheld === null && box17StateTax === null) return null;
  return addMoneyStrings(box2FederalWithheld, box17StateTax);
}

// ---------------------------------------------------------------------------
// §11.5a — editable fields before commit
// ---------------------------------------------------------------------------

/**
 * Fields the backend accepts per kind, in preview order. The commit
 * ``fields`` object must carry every key of the kind's model; the edit form
 * builds exactly these keys so a required-key omission cannot slip through.
 */
const EDITABLE_FIELD_KEYS: Record<Exclude<DocumentKind, "bank_statement">, string[]> = {
  w2: [
    "employer",
    "ein",
    "tax_year",
    "state",
    "box1_wages",
    "box2_federal_withheld",
    "box3_ss_wages",
    "box4_ss_tax",
    "box5_medicare_wages",
    "box6_medicare_tax",
    "box16_state_wages",
    "box17_state_tax",
  ],
  tax_1099: [
    "form",
    "payer",
    "tin",
    "tax_year",
    "interest_income",
    "federal_withheld",
    "ordinary_dividends",
    "qualified_dividends",
  ],
  mortgage: [
    "lender",
    "loan_number",
    "statement_date",
    "due_day",
    "total_payment",
    "principal",
    "interest",
    "escrow",
    "remaining_balance",
    "interest_rate_percent",
  ],
};

/** The editable keys for one kind (bank statements expose ``account`` only). */
export function editableKeysFor(kind: DocumentKind): string[] {
  if (kind === "bank_statement") return ["account"];
  return EDITABLE_FIELD_KEYS[kind];
}

/**
 * Display labels for every editable field key, reusing the display-row
 * labels where they exist so the edit form and the read-only field lists
 * never drift. Unknown keys fall back to the raw key.
 */
export const EDITABLE_FIELD_LABELS: Record<string, string> = {
  employer: "Employer",
  ein: "EIN",
  tax_year: "Tax year",
  state: "State",
  box1_wages: "Box 1 Wages",
  box2_federal_withheld: "Box 2 Federal withheld",
  box3_ss_wages: "Box 3 SS wages",
  box4_ss_tax: "Box 4 SS tax",
  box5_medicare_wages: "Box 5 Medicare wages",
  box6_medicare_tax: "Box 6 Medicare tax",
  box16_state_wages: "Box 16 State wages",
  box17_state_tax: "State tax (Box 17)",
  form: "Form",
  payer: "Payer",
  tin: "TIN",
  interest_income: "Interest income",
  federal_withheld: "Federal tax withheld",
  ordinary_dividends: "Ordinary dividends",
  qualified_dividends: "Qualified dividends",
  lender: "Lender",
  loan_number: "Loan number",
  statement_date: "Statement date",
  due_day: "Due day",
  total_payment: "Total payment",
  principal: "Principal",
  interest: "Interest",
  escrow: "Escrow",
  remaining_balance: "Remaining balance",
  interest_rate_percent: "Interest rate",
  account: "Account",
};

/** Label for one editable key (falls back to the raw key). */
export function editableFieldLabel(key: string): string {
  return EDITABLE_FIELD_LABELS[key] ?? key;
}

/**
 * Flatten a preview ``fields`` payload into the edit form's string state:
 * every editable key maps to its raw value as a string (``null``/absent →
 * `""`; numbers via `String()` — display only, never parsed for math here).
 */
export function editableFieldsFor(
  kind: DocumentKind,
  fields: Record<string, unknown>,
): Record<string, string> {
  const out: Record<string, string> = {};
  for (const key of editableKeysFor(kind)) {
    const value = fields[key];
    if (value === null || value === undefined) {
      out[key] = "";
    } else if (typeof value === "string") {
      out[key] = value;
    } else {
      out[key] = String(value);
    }
  }
  return out;
}

/**
 * Rebuild the commit ``fields`` object from the edit state. Strings are
 * trimmed; `""` becomes `null` (the backend models treat null as absent);
 * whole-number fields (`tax_year`, `due_day`) become numbers; every other
 * non-empty value is sent as a trimmed decimal string (the backend's
 * Decimal boundary validates it — an invalid value there surfaces as a
 * commit error). Returns `null` when a whole-number field is not a plain
 * integer (the caller blocks the commit and shows an inline error).
 *
 * Bank statements additionally carry the preview's ``rows`` array verbatim
 * (``previewFields`` — read from the item's ``preview.fields``): only
 * ``account`` is editable in the review form, and the backend's edited-
 * fields contract requires the rows inside ``fields`` — omitting them
 * commits an empty row list and imports nothing. ``rowOverrides`` (§12.7v)
 * patches each row's ``category`` by its ``date|description`` key: a
 * chosen category rides the rows through the commit's imports bridge
 * (the backend's bank-category channel outranks merchant rules/fallback);
 * an absent entry leaves the row's own category untouched. ``sourceOverrides``
 * (§12.7zo) does the same for ``source_id`` (null clears the choice).
 *
 * The preview's remaining non-row bank fields (``rows_status``, and §12.7ze's
 * ``ending_balance``/``ending_balance_date``/``account_type``) ride verbatim
 * too: a UI commit that drops them makes the backend treat the ending-balance
 * field as absent, so a BOA statement (balance only in its summary block)
 * stores NO balance on the account.
 */
export function commitFieldsFor(
  kind: DocumentKind,
  edited: Record<string, string>,
  previewFields: Record<string, unknown> = {},
  rowOverrides: Record<string, string> = {},
  sourceOverrides: Record<string, number | null> = {},
  accountOverrides: Record<string, number | null> = {},
  legOverrides: Record<string, "outflow" | "inflow" | "transfer" | null> = {},
  bucketOverrides: Record<string, "deposit" | "payment" | "loan" | null> = {},
): Record<string, unknown> | null {
  const out: Record<string, unknown> = {};
  const integerKeys = new Set(["tax_year", "due_day"]);
  for (const key of editableKeysFor(kind)) {
    const raw = (edited[key] ?? "").trim();
    if (raw === "") {
      out[key] = null;
      continue;
    }
    if (integerKeys.has(key)) {
      if (!/^\d+$/.test(raw)) return null;
      out[key] = Number(raw);
      continue;
    }
    out[key] = raw;
  }
  if (kind === "mortgage") {
    // The mortgage's past-payments history (``payment_history``) is NOT
    // editable in the review form — carry the preview's array verbatim so
    // the commit's fields contract keeps it (dropping it would commit a
    // statement with no history). Same non-editable carry as the bank
    // branch's ``rows_status``/``ending_balance``/etc. — no per-row
    // overrides exist for this array. §12.7zxn: ``activity_rows`` rides
    // the same verbatim carry (the Transaction Activity lines).
    const history = previewFields["payment_history"];
    if (Array.isArray(history)) {
      out["payment_history"] = history;
    }
    const activity = previewFields["activity_rows"];
    if (Array.isArray(activity)) {
      out["activity_rows"] = activity;
    }
  }
  if (kind === "bank_statement") {
    for (const key of ["rows_status", "ending_balance", "ending_balance_date", "account_type"]) {
      const value = previewFields[key];
      if (value !== null && value !== undefined) {
        out[key] = value;
      }
    }
    const rows = previewFields["rows"];
    if (Array.isArray(rows)) {
      out["rows"] = rows.map((rawRow) => {
        if (typeof rawRow !== "object" || rawRow === null) return rawRow;
        const record = rawRow as Record<string, unknown>;
        const date = textValue(record, "date");
        const description = textValue(record, "description");
        const key = `${date}|${description}`;
        let patched = record;
        if (Object.prototype.hasOwnProperty.call(rowOverrides, key)) {
          patched = { ...patched, category: rowOverrides[key] };
        }
        if (Object.prototype.hasOwnProperty.call(sourceOverrides, key)) {
          patched = { ...patched, source_id: sourceOverrides[key] };
        }
        // §12.7zp: the Edit Selected dialog's per-row account re-link.
        if (Object.prototype.hasOwnProperty.call(accountOverrides, key)) {
          patched = { ...patched, account_id: accountOverrides[key] };
        }
        // §12.7zr: the Edit Selected dialog's per-row transfer-leg override.
        if (Object.prototype.hasOwnProperty.call(legOverrides, key)) {
          patched = { ...patched, leg: legOverrides[key] };
        }
        // §12.7zzz16: the edit dialogs' per-row bucket override — the
        // bridge's commit rows carry it so the plan and the commit stamp
        // the same user-chosen bucket.
        if (Object.prototype.hasOwnProperty.call(bucketOverrides, key)) {
          patched = { ...patched, bucket: bucketOverrides[key] };
        }
        return patched;
      });
    }
  }
  return out;
}

// ---------------------------------------------------------------------------
// §11.5b — TIN/EIN masking (display only; stored values are untouched)
// ---------------------------------------------------------------------------

/**
 * Mask a TIN/EIN for display: show only the last 4 characters (e.g.
 * ``12-3456789`` → ``•••••789``). Values of 4 characters or fewer are
 * already fully masked-equivalent and pass through; empty → `"—"`.
 */
export function maskTin(value: string): string {
  const trimmed = value.trim();
  if (trimmed === "") return "—";
  if (trimmed.length <= 4) return trimmed;
  return "•".repeat(trimmed.length - 4) + trimmed.slice(-4);
}