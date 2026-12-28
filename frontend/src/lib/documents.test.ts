import { describe, expect, it } from "vitest";

import {
  bankRows,
  commitFieldsFor,
  describeCommit,
  editableFieldsFor,
  editableKeysFor,
  fileToBase64,
  kindLabel,
  maskTin,
  mortgageAccountInfoRows,
  mortgageActivityRows,
  mortgageAmountDueRows,
  mortgageFieldRows,
  mortgagePaymentRows,
  mortgageScheduleSeed,
  mortgageSummaryRows,
  tax1099FieldRows,
  totalWithholding,
  w2FieldRows,
} from "./documents";
import type { DocumentCommitResult } from "@/types";

const W2_FIELDS: Record<string, unknown> = {
  employer: "ACME ROBOTICS INC",
  ein: "12-3456789",
  tax_year: 2025,
  state: "GA",
  box1_wages: "85000.00",
  box2_federal_withheld: "12000.00",
  box3_ss_wages: "85000.00",
  box4_ss_tax: "5270.00",
  box5_medicare_wages: "85000.00",
  box6_medicare_tax: "1232.50",
  box16_state_wages: "85000.00",
  box17_state_tax: "3400.00",
};

const MORTGAGE_FIELDS: Record<string, unknown> = {
  lender: "PIEDMONT MORTGAGE",
  loan_number: "PM-99001",
  statement_date: "2026-11-01",
  due_day: 1,
  total_payment: "1850.00",
  principal: "900.00",
  interest: "650.00",
  escrow: "300.00",
  remaining_balance: "240000.00",
  interest_rate_percent: "6.5000",
};

describe("kindLabel", () => {
  it.each([
    ["w2", "W-2"],
    ["tax_1099", "1099-INT/DIV"],
    ["mortgage", "Mortgage statement"],
    ["bank_statement", "Bank statement"],
  ] as const)("maps %s to %s", (kind, expected) => {
    expect(kindLabel(kind)).toBe(expected);
  });
});

describe("w2FieldRows", () => {
  it("renders every box from a full W-2 payload", () => {
    const rows = w2FieldRows(W2_FIELDS);
    expect(rows).toContainEqual({ label: "Employer", value: "ACME ROBOTICS INC" });
    expect(rows).toContainEqual({ label: "EIN", value: "12-3456789" });
    expect(rows).toContainEqual({ label: "Tax year", value: "2025" });
    expect(rows).toContainEqual({ label: "State", value: "GA" });
    expect(rows).toContainEqual({ label: "Box 1 Wages", value: "$85,000.00" });
    expect(rows).toContainEqual({
      label: "Box 2 Federal withheld",
      value: "$12,000.00",
    });
    expect(rows).toContainEqual({ label: "Box 16 State wages", value: "$85,000.00" });
    expect(rows).toContainEqual({ label: "State tax (Box 17)", value: "$3,400.00" });
  });

  it("shows em-dashes for null/absent boxes and omits state tax entirely", () => {
    const rows = w2FieldRows({
      employer: "ACME ROBOTICS INC",
      ein: "",
      tax_year: 2024,
      state: "",
      box1_wages: "1000.00",
      box2_federal_withheld: null,
      box3_ss_wages: null,
      box4_ss_tax: null,
      box5_medicare_wages: null,
      box6_medicare_tax: null,
      box16_state_wages: null,
      box17_state_tax: null,
    });
    expect(rows).toContainEqual({ label: "EIN", value: "—" });
    expect(rows).toContainEqual({ label: "State", value: "—" });
    expect(rows).toContainEqual({ label: "Box 1 Wages", value: "$1,000.00" });
    expect(rows).toContainEqual({ label: "Box 2 Federal withheld", value: "—" });
    expect(rows.some((row) => row.label === "State tax (Box 17)")).toBe(false);
  });

  it("survives an empty fields object without throwing", () => {
    const rows = w2FieldRows({});
    expect(rows).toContainEqual({ label: "Employer", value: "—" });
    expect(rows).toContainEqual({ label: "Tax year", value: "—" });
    expect(rows).toContainEqual({ label: "Box 1 Wages", value: "—" });
  });
});

describe("tax1099FieldRows", () => {
  it("renders the interest + withheld rows for a 1099-INT payload", () => {
    const rows = tax1099FieldRows({
      form: "1099-INT",
      payer: "PIEDMONT BROKERAGE",
      tin: "98-7654321",
      tax_year: 2025,
      interest_income: "412.50",
      federal_withheld: "62.00",
      ordinary_dividends: null,
      qualified_dividends: null,
    });
    expect(rows).toContainEqual({ label: "Form", value: "1099-INT" });
    expect(rows).toContainEqual({ label: "Payer", value: "PIEDMONT BROKERAGE" });
    expect(rows).toContainEqual({ label: "TIN", value: "98-7654321" });
    expect(rows).toContainEqual({ label: "Tax year", value: "2025" });
    expect(rows).toContainEqual({ label: "Interest income", value: "$412.50" });
    expect(rows).toContainEqual({ label: "Federal tax withheld", value: "$62.00" });
    // DIV-only boxes are not rendered on an INT form.
    expect(rows.some((row) => row.label === "Ordinary dividends")).toBe(false);
    expect(rows.some((row) => row.label === "Qualified dividends")).toBe(false);
  });

  it("renders the ordinary + qualified + withheld rows for a 1099-DIV payload", () => {
    const rows = tax1099FieldRows({
      form: "1099-DIV",
      payer: "PIEDMONT BROKERAGE",
      tin: "",
      tax_year: 2025,
      interest_income: null,
      federal_withheld: "15.00",
      ordinary_dividends: "1234.56",
      qualified_dividends: "900.00",
    });
    expect(rows).toContainEqual({ label: "Form", value: "1099-DIV" });
    expect(rows).toContainEqual({ label: "TIN", value: "—" });
    expect(rows).toContainEqual({ label: "Ordinary dividends", value: "$1,234.56" });
    expect(rows).toContainEqual({ label: "Qualified dividends", value: "$900.00" });
    expect(rows).toContainEqual({ label: "Federal tax withheld", value: "$15.00" });
    // The INT-only box is not rendered on a DIV form.
    expect(rows.some((row) => row.label === "Interest income")).toBe(false);
  });
});

describe("mortgageFieldRows", () => {
  it("renders the full mortgage statement split", () => {
    const rows = mortgageFieldRows(MORTGAGE_FIELDS);
    expect(rows).toContainEqual({ label: "Lender", value: "PIEDMONT MORTGAGE" });
    expect(rows).toContainEqual({ label: "Loan number", value: "PM-99001" });
    // Bare ISO dates are pinned to local midnight, so the display never
    // shifts a day off from the timezone.
    const statementDateRow = rows.find(
      (row) => row.label === "Statement date",
    );
    expect(statementDateRow?.value).toMatch(/2026/);
    expect(statementDateRow?.value).toContain("Nov");
    expect(rows).toContainEqual({ label: "Due day", value: "1" });
    expect(rows).toContainEqual({ label: "Total payment", value: "$1,850.00" });
    expect(rows).toContainEqual({ label: "Principal", value: "$900.00" });
    expect(rows).toContainEqual({ label: "Interest", value: "$650.00" });
    expect(rows).toContainEqual({ label: "Escrow", value: "$300.00" });
    expect(rows).toContainEqual({
      label: "Remaining balance",
      value: "$240,000.00",
    });
    expect(rows).toContainEqual({ label: "Interest rate", value: "6.5000%" });
  });

  it("shows em-dashes for null fields and keeps date parsing display-only", () => {
    const rows = mortgageFieldRows({
      lender: "Piedmont",
      loan_number: "",
      statement_date: null,
      due_day: null,
      total_payment: null,
      principal: null,
      interest: null,
      escrow: null,
      remaining_balance: null,
      interest_rate_percent: null,
    });
    expect(rows).toContainEqual({ label: "Loan number", value: "—" });
    expect(rows).toContainEqual({ label: "Statement date", value: "—" });
    expect(rows).toContainEqual({ label: "Due day", value: "—" });
    expect(rows).toContainEqual({ label: "Total payment", value: "—" });
    expect(rows).toContainEqual({ label: "Interest rate", value: "—" });
  });
});

describe("mortgageSummaryRows", () => {
  it("keeps every money/lender/date row but drops loan number and due day", () => {
    const rows = mortgageSummaryRows(MORTGAGE_FIELDS);
    const labels = rows.map((row) => row.label);
    expect(labels).toContain("Lender");
    expect(labels).toContain("Statement date");
    expect(labels).toContain("Total payment");
    expect(labels).toContain("Principal");
    expect(labels).toContain("Interest");
    expect(labels).toContain("Escrow");
    expect(labels).toContain("Remaining balance");
    expect(labels).toContain("Interest rate");
    expect(labels).not.toContain("Loan number");
    expect(labels).not.toContain("Due day");
    // Values match the full helper exactly (no formatting drift).
    const full = mortgageFieldRows(MORTGAGE_FIELDS);
    for (const row of rows) {
      expect(full).toContainEqual(row);
    }
  });

  it("returns rows for an empty fields object without throwing", () => {
    const rows = mortgageSummaryRows({});
    expect(rows.length).toBe(mortgageFieldRows({}).length - 2);
  });
});

describe("mortgagePaymentRows", () => {
  it("reads the payment_history array into display rows", () => {
    const rows = mortgagePaymentRows({
      payment_history: [
        {
          payment_date: "2026-10-01",
          principal: "1200.00",
          interest: "300.00",
          escrow: "300.00",
          total: "1500.00",
          ytd_interest: "6100.00",
          ytd_principal: "17935.77",
          ytd_escrow: "8112.90",
          ytd_total: "31016.90",
        },
        {
          payment_date: "2026-11-01",
          principal: "1201.00",
          interest: "301.00",
          escrow: "300.00",
          total: "1501.00",
          ytd_interest: "6750.00",
        },
      ],
    });
    expect(rows).toHaveLength(2);
    // §12.7zvw: the last-month legs ride their true names and the YTD
    // interest has a home on the display rows.
    expect(rows[0]).toEqual({
      payment_date: "2026-10-01",
      principal: "1200.00",
      interest: "300.00",
      escrow: "300.00",
      total: "1500.00",
      ytd_interest: "6100.00",
      ytd_principal: "17935.77",
      ytd_escrow: "8112.90",
      ytd_total: "31016.90",
    });
    expect(rows[1]?.payment_date).toBe("2026-11-01");
    // Dates stay raw strings (the caller formats them; a bare ISO date is
    // pinned to local midnight at display time).
    expect(rows[0]?.payment_date).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });

  it("keeps nulls/nulls-as-absent and skips wrong-typed entries", () => {
    const rows = mortgagePaymentRows({
      payment_history: [
        { payment_date: "2026-10-01" },
        "2026-11-01",
        42,
        null,
        { payment_date: "", total: "" },
      ],
    });
    expect(rows).toHaveLength(2);
    expect(rows[0]).toEqual({
      payment_date: "2026-10-01",
      principal: null,
      interest: null,
      escrow: null,
      total: null,
      ytd_interest: null,
      ytd_principal: null,
      ytd_escrow: null,
      ytd_total: null,
    });
    // A null/empty date stays null; empty money strings normalize to null.
    expect(rows[1]).toEqual({
      payment_date: null,
      principal: null,
      interest: null,
      escrow: null,
      total: null,
      ytd_interest: null,
      ytd_principal: null,
      ytd_escrow: null,
      ytd_total: null,
    });
  });

  it("returns [] for a missing, non-array, or empty payment_history", () => {
    expect(mortgagePaymentRows({})).toEqual([]);
    expect(mortgagePaymentRows({ payment_history: null })).toEqual([]);
    expect(mortgagePaymentRows({ payment_history: "nope" })).toEqual([]);
    expect(mortgagePaymentRows({ payment_history: [] })).toEqual([]);
  });

  it("§12.7zxn: reads the activity_rows array into display rows", () => {
    const rows = mortgageActivityRows({
      activity_rows: [
        {
          date: "2026-12-01",
          description: "Regular Payment - (Due 12/1/2026)",
          charges: "0.00",
          payments: "1721.50",
        },
        "bogus",
        null,
      ],
    });
    expect(rows).toEqual([
      {
        date: "2026-12-01",
        description: "Regular Payment - (Due 12/1/2026)",
        charges: "0.00",
        payments: "1721.50",
      },
    ]);
    expect(mortgageActivityRows({})).toEqual([]);
    expect(mortgageActivityRows({ activity_rows: null })).toEqual([]);
  });

  it("§12.7zxn: the amount-due + account-info section helpers", () => {
    const fields = {
      lender: "NEWREZ LLC",
      loan_number: "0580112914",
      statement_date: "2026-12-05",
      due_day: 1,
      total_payment: "1721.52",
      principal: "607.09",
      interest: "384.91",
      escrow: "729.52",
      remaining_balance: "123169.96",
      interest_rate_percent: "3.7500",
      maturity_date: "2049-12-01",
    };
    const due = mortgageAmountDueRows(fields);
    expect(due.map((row) => row.label)).toEqual([
      "Total payment",
      "Principal",
      "Interest",
      "Escrow",
    ]);
    expect(due[0]?.value).toBe("$1,721.52");
    const info = mortgageAccountInfoRows(fields);
    expect(info.map((row) => row.label)).toContain("Maturity date");
    expect(info.find((row) => row.label === "Maturity date")?.value).toMatch(
      /2049/,
    );
    // An empty fields object never throws — every cell degrades to "—".
    expect(mortgageAmountDueRows({})[0]?.value).toBe("—");
    expect(
      mortgageAccountInfoRows({}).find((row) => row.label === "Lender")?.value,
    ).toBe("—");
  });
});

describe("bankRows", () => {
  it("maps well-shaped rows to display rows with default status", () => {
    const rows = bankRows({
      account: "checking",
      rows: [
        { date: "2026-01-15", description: "ACME PAYROLL", amount: "2500.00" },
        { date: "2026-01-16", description: "COFFEE SHOP", amount: "-4.50" },
      ],
    });
    expect(rows).toEqual([
      {
        date: "2026-01-15",
        description: "ACME PAYROLL",
        amount: "2500.00",
        account: "checking",
        duplicate: false,
        errors: [],
        // §12.7zw-next: no rows_status → the derived category defaults to
        // null (the grid falls back to the row's own override/placeholder).
        category: null,
        categorySource: null,
        // §12.7zs: no rows_status → the derive tags default to null.
        bucket: null,
        leg: null,
        legPartnerLine: null,
        // §12.7zzz: no rows_status → the flag map defaults to empty.
        flags: {},
        sourceId: null,
      },
      {
        date: "2026-01-16",
        description: "COFFEE SHOP",
        amount: "-4.50",
        account: "checking",
        duplicate: false,
        errors: [],
        category: null,
        categorySource: null,
        bucket: null,
        leg: null,
        legPartnerLine: null,
        // §12.7zzz: no rows_status → the flag map defaults to empty.
        flags: {},
        sourceId: null,
      },
    ]);
  });

  it("prefers a row's own account label over the statement account", () => {
    const rows = bankRows({
      account: "Navy Federal Checking + Savings",
      rows: [
        {
          date: "2026-01-15",
          description: "Transfer From Shares",
          amount: "6087.02",
          account: "EveryDay Checking - 7077096985",
        },
        { date: "2026-01-15", description: "Deposit", amount: "3519.08" },
      ],
    });
    expect(rows[0].account).toBe("EveryDay Checking - 7077096985");
    expect(rows[1].account).toBe("Navy Federal Checking + Savings");
  });

  it("surfaces duplicate flags and errors from rows_status", () => {
    const rows = bankRows({
      rows: [
        { date: "2026-01-15", description: "ACME PAYROLL", amount: "2500.00" },
        { date: "2026-01-16", description: "BAD ROW", amount: "oops" },
      ],
      rows_status: [
        { duplicate: true, errors: [] },
        { duplicate: false, errors: ["Amount could not be parsed"] },
      ],
    });
    expect(rows[0].duplicate).toBe(true);
    expect(rows[0].errors).toEqual([]);
    expect(rows[1].duplicate).toBe(false);
    expect(rows[1].errors).toEqual(["Amount could not be parsed"]);
  });

  it("surfaces the staged flag map from rows_status (§12.7zzz)", () => {
    const rows = bankRows({
      rows: [
        { date: "2026-01-15", description: "ACME PAYROLL", amount: "2500.00" },
        { date: "2026-01-16", description: "OK", amount: "1.00" },
      ],
      rows_status: [
        {
          duplicate: false,
          errors: [],
          flags: {
            account: "Unbound — pick or create an account",
            source: "Unassigned",
          },
        },
        { duplicate: false, errors: [] },
      ],
    });
    // The flag map rides the status 1:1; a missing/malformed flags value
    // degrades to the empty map (the grid renders no flags).
    expect(rows[0].flags).toEqual({
      account: "Unbound — pick or create an account",
      source: "Unassigned",
    });
    expect(rows[1].flags).toEqual({});

    const malformed = bankRows({
      rows: [{ date: "2026-01-15", description: "OK", amount: "1.00" }],
      rows_status: [{ duplicate: false, errors: [], flags: 42 }],
    });
    expect(malformed[0].flags).toEqual({});
  });

  it("defaults to false/[] when the status payload is absent or malformed", () => {
    const rows = bankRows({
      rows: [{ date: "2026-01-15", description: "OK", amount: "1.00" }],
      rows_status: "not-a-list",
    });
    expect(rows[0].duplicate).toBe(false);
    expect(rows[0].errors).toEqual([]);

    const missing = bankRows({
      rows: [{ date: "2026-01-15", description: "OK", amount: "1.00" }],
    });
    expect(missing[0].duplicate).toBe(false);
    expect(missing[0].errors).toEqual([]);

    // Non-string entries inside the errors list are filtered out.
    const mixed = bankRows({
      rows: [{ date: "2026-01-15", description: "OK", amount: "1.00" }],
      rows_status: [{ duplicate: false, errors: ["bad", 7, null] }],
    });
    expect(mixed[0].errors).toEqual(["bad"]);
  });

  it("keeps rows_status aligned by raw index when rows are malformed", () => {
    const rows = bankRows({
      rows: [
        { date: 5 },
        { date: "2026-01-15", description: "OK", amount: "1.00" },
      ],
      rows_status: [
        { duplicate: true, errors: ["ignored — malformed row"] },
        { duplicate: false, errors: [] },
      ],
    });
    expect(rows).toHaveLength(1);
    expect(rows[0].duplicate).toBe(false);
    expect(rows[0].errors).toEqual([]);
  });

  it("skips malformed rows and returns [] when rows is absent", () => {
    expect(
      bankRows({
        rows: [
          { date: "2026-01-15", description: "OK", amount: "1.00" },
          { date: 5 },
          "not-an-object",
          null,
        ],
      }),
    ).toEqual([
      {
        date: "2026-01-15",
        description: "OK",
        amount: "1.00",
        account: "—",
        duplicate: false,
        errors: [],
        category: null,
        categorySource: null,
        bucket: null,
        leg: null,
        legPartnerLine: null,
        // §12.7zzz: no rows_status → the flag map defaults to empty.
        flags: {},
        sourceId: null,
      },
    ]);
    expect(bankRows({})).toEqual([]);
  });
});

describe("describeCommit", () => {
  const base: DocumentCommitResult = {
    status: "committed",
    document_id: 1,
    imported: 0,
    skipped_duplicates: 0,
    batch_id: null,
    batch_ids: [],
    warnings: [],
  };

  it("reports bank-statement import counts including skipped duplicates", () => {
    expect(
      describeCommit("bank_statement", {
        ...base,
        document_id: null,
        imported: 3,
        skipped_duplicates: 1,
      }),
    ).toBe("Imported 3 transaction(s). Skipped 1 duplicate(s).");
    expect(describeCommit("bank_statement", { ...base, imported: 2 })).toBe(
      "Imported 2 transaction(s).",
    );
  });

  it("reports the persisted record for the tax-document and mortgage kinds", () => {
    expect(describeCommit("w2", base)).toBe("Saved to tax documents.");
    expect(describeCommit("tax_1099", base)).toBe("Saved to tax documents.");
    expect(describeCommit("mortgage", base)).toBe("Saved mortgage statement.");
  });
});

describe("totalWithholding", () => {
  it("sums Box 2 + Box 17 exactly without float math", () => {
    expect(totalWithholding("12000.00", "3400.00")).toBe("15400.00");
    expect(totalWithholding("0.10", "0.20")).toBe("0.30");
    expect(totalWithholding(null, "3400.00")).toBe("3400.00");
    expect(totalWithholding("12000.00", null)).toBe("12000.00");
    expect(totalWithholding(null, null)).toBeNull();
  });
});

describe("mortgageScheduleSeed", () => {
  it("passes the suggestion through as a recurring-entry body", () => {
    const seed = mortgageScheduleSeed({
      kind: "payment",
      description: "PIEDMONT MORTGAGE mortgage",
      category: "Mortgage",
      amount: "1850.00",
      start_date: "2026-11-15",
      duration_months: 0,
      cadence: "monthly",
      notes: "Auto-filled from the 2026-11-01 mortgage statement.",
    });
    expect(seed).toEqual({
      description: "PIEDMONT MORTGAGE mortgage",
      category: "Mortgage",
      amount: "1850.00",
      start_date: "2026-11-15",
      duration_months: 0,
      cadence: "monthly",
      notes: "Auto-filled from the 2026-11-01 mortgage statement.",
    });
  });

  it("trims stray whitespace on the text fields without touching money", () => {
    const seed = mortgageScheduleSeed({
      kind: "payment",
      description: "  PIEDMONT MORTGAGE mortgage  ",
      category: " Mortgage ",
      amount: " 1850.00 ",
      start_date: " 2026-11-15 ",
      duration_months: 0,
      cadence: " monthly ",
      notes: " Auto-filled from the latest mortgage statement. ",
    });
    expect(seed.description).toBe("PIEDMONT MORTGAGE mortgage");
    expect(seed.category).toBe("Mortgage");
    expect(seed.amount).toBe("1850.00");
    expect(seed.start_date).toBe("2026-11-15");
    expect(seed.cadence).toBe("monthly");
    expect(seed.notes).toBe("Auto-filled from the latest mortgage statement.");
    expect(seed.duration_months).toBe(0);
  });
});

describe("fileToBase64", () => {
  it("resolves with the base64 payload (data-URL prefix stripped)", async () => {
    const dataUrl = "data:application/pdf;base64,SUkgQVBQUk9BSCE=";
    // jsdom's FileReader.readAsDataURL is async; override it to resolve
    // synchronously with a known data URL so the assertion is deterministic.
    const original = FileReader.prototype.readAsDataURL;
    const onloadEvent = new ProgressEvent("load") as ProgressEvent<FileReader>;
    FileReader.prototype.readAsDataURL = function (this: FileReader, _file: File): void {
      Object.defineProperty(this, "result", { value: dataUrl, configurable: true });
      this.onload?.(onloadEvent);
    };
    try {
      const file = new File(["abc"], "statement.pdf", {
        type: "application/pdf",
      });
      const encoded = await fileToBase64(file);
      expect(encoded).toBe("SUkgQVBQUk9BSCE=");
    } finally {
      // Restore the DOM signature exactly (the inline override above drops
      // the File parameter from the literal type).
      (FileReader.prototype as { readAsDataURL(file: File): void }).readAsDataURL =
        original;
    }
  });
});

describe("editableKeysFor", () => {
  it("returns the full key list for scalar kinds", () => {
    expect(editableKeysFor("w2")).toContain("employer");
    expect(editableKeysFor("w2")).toContain("box17_state_tax");
    expect(editableKeysFor("tax_1099")).toContain("tin");
    expect(editableKeysFor("mortgage")).toContain("interest_rate_percent");
  });

  it("exposes only the account for bank statements", () => {
    expect(editableKeysFor("bank_statement")).toEqual(["account"]);
  });
});

describe("editableFieldsFor", () => {
  it("flattens preview fields into raw strings (null/absent → empty)", () => {
    const edited = editableFieldsFor("w2", W2_FIELDS);
    expect(edited["employer"]).toBe("ACME ROBOTICS INC");
    expect(edited["tax_year"]).toBe("2025");
    expect(edited["box1_wages"]).toBe("85000.00");
    // A key absent from the payload becomes an empty string.
    const withNull = editableFieldsFor("w2", { ...W2_FIELDS, box17_state_tax: null });
    expect(withNull["box17_state_tax"]).toBe("");
  });

  it("covers every editable key for every kind", () => {
    for (const kind of ["w2", "tax_1099", "mortgage", "bank_statement"] as const) {
      const edited = editableFieldsFor(kind, {});
      expect(Object.keys(edited)).toEqual(editableKeysFor(kind));
    }
  });
});

describe("commitFieldsFor", () => {
  it("trims values, sends empty strings as null, keeps decimals as strings", () => {
    const fields = commitFieldsFor("w2", {
      employer: "  ACME ROBOTICS INC  ",
      ein: "12-3456789",
      tax_year: "2025",
      state: "GA",
      box1_wages: "85000.00",
      box2_federal_withheld: "",
      box3_ss_wages: "85000.00",
      box4_ss_tax: "5270.00",
      box5_medicare_wages: "85000.00",
      box6_medicare_tax: "1232.50",
      box16_state_wages: "85000.00",
      box17_state_tax: "3400.00",
    });
    expect(fields).not.toBeNull();
    expect(fields?.["employer"]).toBe("ACME ROBOTICS INC");
    expect(fields?.["tax_year"]).toBe(2025);
    expect(fields?.["box1_wages"]).toBe("85000.00");
    expect(fields?.["box2_federal_withheld"]).toBeNull();
  });

  it("returns null when a whole-number field is invalid", () => {
    expect(
      commitFieldsFor("mortgage", {
        lender: "PIEDMONT MORTGAGE",
        loan_number: "PM-99001",
        statement_date: "2026-11-01",
        due_day: "abc",
        total_payment: "1850.00",
        principal: "900.00",
        interest: "650.00",
        escrow: "300.00",
        remaining_balance: "200000.00",
        interest_rate_percent: "6.5",
      }),
    ).toBeNull();
    expect(
      commitFieldsFor("w2", {
        employer: "ACME",
        ein: "",
        tax_year: "20x25",
        state: "",
        box1_wages: "12.3.4",
        box2_federal_withheld: "",
        box3_ss_wages: "",
        box4_ss_tax: "",
        box5_medicare_wages: "",
        box6_medicare_tax: "",
        box16_state_wages: "",
        box17_state_tax: "",
      }),
    ).toBeNull();
  });

  it("keeps text fields verbatim and bank account as a plain string", () => {
    const fields = commitFieldsFor("bank_statement", { account: "checking" });
    expect(fields).toEqual({ account: "checking" });
    const w2 = commitFieldsFor("w2", {
      employer: "ACME ROBOTICS INC",
      ein: "12-3456789",
      tax_year: "2025",
      state: "GA",
      box1_wages: "85000.00",
      box2_federal_withheld: "",
      box3_ss_wages: "",
      box4_ss_tax: "",
      box5_medicare_wages: "",
      box6_medicare_tax: "",
      box16_state_wages: "",
      box17_state_tax: "",
    });
    expect(w2?.["employer"]).toBe("ACME ROBOTICS INC");
    expect(w2?.["ein"]).toBe("12-3456789");
  });

  it("carries the preview's bank rows verbatim inside the commit fields", () => {
    const previewFields = {
      account: "Navy Federal Checking + Savings",
      rows: [
        {
          date: "2025-12-15",
          description: "Transfer From Shares",
          amount: "6087.02",
          running_balance: "6087.02",
          account: "EveryDay Checking - 7077096985",
        },
        {
          date: "2025-12-15",
          description: "Deposit",
          amount: "3519.08",
          running_balance: "14379.66",
          account: "Membership Savings - 3097190072",
        },
      ],
      rows_status: [{ duplicate: false, errors: [] }, { duplicate: false, errors: [] }],
    };
    const fields = commitFieldsFor(
      "bank_statement",
      { account: "Navy Federal Checking + Savings" },
      previewFields,
    );
    expect(fields).toEqual({
      account: "Navy Federal Checking + Savings",
      rows_status: previewFields.rows_status,
      rows: previewFields.rows,
    });
  });

  it("carries the mortgage's payment_history verbatim inside the commit fields", () => {
    const history = [
      {
        payment_date: "2026-10-01",
        principal: "1200.00",
        interest: "300.00",
        escrow: "300.00",
        total: "1500.00",
        ytd_interest: "6100.00",
      },
    ];
    const activity = [
      {
        date: "2026-12-01",
        description: "Regular Payment - (Due 12/1/2026)",
        charges: "0.00",
        payments: "1721.50",
      },
    ];
    const previewFields = {
      ...MORTGAGE_FIELDS,
      payment_history: history,
      activity_rows: activity,
    };
    const fields = commitFieldsFor(
      "mortgage",
      {
        lender: "PIEDMONT MORTGAGE",
        loan_number: "PM-99001",
        statement_date: "2026-11-01",
        due_day: "1",
        total_payment: "1850.00",
        principal: "900.00",
        interest: "650.00",
        escrow: "300.00",
        remaining_balance: "240000.00",
        interest_rate_percent: "6.5000",
      },
      previewFields,
    );
    expect(fields).not.toBeNull();
    // The editable keys still build as usual …
    expect(fields?.["lender"]).toBe("PIEDMONT MORTGAGE");
    expect(fields?.["due_day"]).toBe(1);
    // … and the non-editable history + activity rows ride verbatim
    // (same reference — §12.7zxn).
    expect(fields?.["payment_history"]).toBe(history);
    expect(fields?.["activity_rows"]).toBe(activity);
  });

  it("omits payment_history when the mortgage preview carries none", () => {
    const fields = commitFieldsFor(
      "mortgage",
      {
        lender: "PIEDMONT MORTGAGE",
        loan_number: "PM-99001",
        statement_date: "2026-11-01",
        due_day: "1",
        total_payment: "1850.00",
        principal: "900.00",
        interest: "650.00",
        escrow: "300.00",
        remaining_balance: "240000.00",
        interest_rate_percent: "6.5000",
      },
      MORTGAGE_FIELDS,
    );
    expect(fields).not.toBeNull();
    expect(fields).not.toHaveProperty("payment_history");
  });

  it("patches a per-row category override onto the rows (§12.7v)", () => {
    const previewFields = {
      account: "BOA Checking",
      rows: [
        { date: "2026-01-15", description: "PUBLIX 1234", amount: "-42.10" },
        { date: "2026-01-16", description: "DILLARDS", amount: "-88.00" },
      ],
    };
    const fields = commitFieldsFor(
      "bank_statement",
      { account: "BOA Checking" },
      previewFields,
      { "2026-01-15|PUBLIX 1234": "Food & Dining" },
    );
    expect(fields).toEqual({
      account: "BOA Checking",
      rows: [
        {
          date: "2026-01-15",
          description: "PUBLIX 1234",
          amount: "-42.10",
          category: "Food & Dining",
        },
        { date: "2026-01-16", description: "DILLARDS", amount: "-88.00" },
      ],
    });
  });

  it("a cleared override sends an empty category (§12.7v)", () => {
    const previewFields = {
      account: "BOA Checking",
      rows: [{ date: "2026-01-15", description: "PUBLIX", amount: "-42.10" }],
    };
    const fields = commitFieldsFor(
      "bank_statement",
      { account: "BOA Checking" },
      previewFields,
      { "2026-01-15|PUBLIX": "" },
    );
    expect(fields).toEqual({
      account: "BOA Checking",
      rows: [{ date: "2026-01-15", description: "PUBLIX", amount: "-42.10", category: "" }],
    });
  });

  it("omits rows when the bank preview carries none (legacy payload)", () => {
    const fields = commitFieldsFor("bank_statement", { account: "checking" }, {});
    expect(fields).toEqual({ account: "checking" });
  });

  it("patches source_id onto a row's choice (§12.7zo)", () => {
    const previewFields = {
      account: "BOA Checking",
      rows: [
        { date: "2026-01-15", description: "ACME PAYROLL", amount: "3200.00" },
        { date: "2026-01-16", description: "PUBLIX", amount: "-42.10" },
      ],
    };
    const fields = commitFieldsFor(
      "bank_statement",
      { account: "BOA Checking" },
      previewFields,
      {},
      { "2026-01-15|ACME PAYROLL": 7 },
    );
    expect(fields).toEqual({
      account: "BOA Checking",
      rows: [
        {
          date: "2026-01-15",
          description: "ACME PAYROLL",
          amount: "3200.00",
          source_id: 7,
        },
        { date: "2026-01-16", description: "PUBLIX", amount: "-42.10" },
      ],
    });
  });

  it("combines a category choice with a source choice on one row (§12.7zo)", () => {
    const previewFields = {
      account: "BOA Checking",
      rows: [{ date: "2026-01-15", description: "ACME PAYROLL", amount: "3200.00" }],
    };
    const fields = commitFieldsFor(
      "bank_statement",
      { account: "BOA Checking" },
      previewFields,
      { "2026-01-15|ACME PAYROLL": "Salary" },
      { "2026-01-15|ACME PAYROLL": 7 },
    );
    expect(fields).toEqual({
      account: "BOA Checking",
      rows: [
        {
          date: "2026-01-15",
          description: "ACME PAYROLL",
          amount: "3200.00",
          category: "Salary",
          source_id: 7,
        },
      ],
    });
  });

  it("patches a per-row leg override onto the rows (§12.7zr)", () => {
    const previewFields = {
      account: "BOA Checking",
      rows: [
        { date: "2026-01-15", description: "Transfer From Shares", amount: "6087.02" },
        { date: "2026-01-16", description: "DILLARDS", amount: "-88.00" },
      ],
    };
    const fields = commitFieldsFor(
      "bank_statement",
      { account: "BOA Checking" },
      previewFields,
      {},
      {},
      {},
      { "2026-01-15|Transfer From Shares": "inflow" },
    );
    expect(fields).toEqual({
      account: "BOA Checking",
      rows: [
        {
          date: "2026-01-15",
          description: "Transfer From Shares",
          amount: "6087.02",
          leg: "inflow",
        },
        { date: "2026-01-16", description: "DILLARDS", amount: "-88.00" },
      ],
    });
  });

  it("carries the preview's ending-balance summary fields verbatim (§12.7ze)", () => {
    const previewFields = {
      account: "3340 2895 5110",
      account_type: "Adv Plus Banking",
      ending_balance: "2532.23",
      ending_balance_date: "2026-01-06",
      rows: [
        {
          date: "2026-01-02",
          description: 'Zelle payment from SELAMAWIT G TEKESTE for "rent"',
          amount: "2000.00",
        },
      ],
      rows_status: [{ duplicate: false, errors: [] }],
    };
    const fields = commitFieldsFor(
      "bank_statement",
      { account: "3340 2895 5110" },
      previewFields,
    );
    expect(fields).toEqual({
      account: "3340 2895 5110",
      rows_status: previewFields.rows_status,
      ending_balance: "2532.23",
      ending_balance_date: "2026-01-06",
      account_type: "Adv Plus Banking",
      rows: previewFields.rows,
    });
  });

  it("skips absent summary fields so the legacy payload stays unchanged", () => {
    const previewFields = {
      account: "BOA Checking",
      rows: [{ date: "2026-01-15", description: "PUBLIX", amount: "-42.10" }],
    };
    const fields = commitFieldsFor(
      "bank_statement",
      { account: "BOA Checking" },
      previewFields,
    );
    expect(fields).toEqual({ account: "BOA Checking", rows: previewFields.rows });
  });
});

describe("maskTin", () => {
  it("masks everything but the last 4 characters", () => {
    expect(maskTin("12-3456789")).toBe("••••••6789");
  });

  it("passes short values through and empties to an em-dash", () => {
    expect(maskTin("789")).toBe("789");
    expect(maskTin("1234")).toBe("1234");
    expect(maskTin("   ")).toBe("—");
    expect(maskTin("")).toBe("—");
  });
});