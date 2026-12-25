import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ProcessedGrid } from "@/components/imports/ProcessedGrid";
import type { Account, IncomeSource, ProcessedRow } from "@/types";

// Radix Select calls ``scrollIntoView`` on the hovered item; jsdom does not
// implement it. Stub it once on Element.prototype for the whole file.
Element.prototype.scrollIntoView = function scrollIntoView() {};

const ACCOUNTS: Account[] = [
  {
    id: 1,
    institution: "Navy Federal",
    kind: "checking",
    account_number: "7077096985",
    label: "EveryDay Checking",
    is_asset: true,
    interest_rate_percent: null,
    lender: "",
    loan_number: "",
    notes: "",
    transaction_count: 0,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
  {
    id: 2,
    institution: "Navy Federal",
    kind: "savings",
    account_number: "3097190072",
    label: "Membership Savings",
    is_asset: true,
    interest_rate_percent: null,
    lender: "",
    loan_number: "",
    notes: "",
    transaction_count: 0,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
];

const SOURCES: IncomeSource[] = [
  {
    id: 7,
    name: "ACME ROBOTICS",
    kind: "w2_employer",
    notes: "",
    created_at: "2026-01-01T00:00:00",
    updated_at: "2026-01-01T00:00:00",
  },
];

const CATEGORIES = ["Salary", "Food & Dining", "Transfers"];

function row(overrides: Partial<ProcessedRow> = {}): ProcessedRow {
  return {
    line: 2,
    date: "2026-01-15",
    description: "ACME PAYROLL",
    amount: "2500.00",
    category: "Salary",
    category_source: "bank",
    bucket: "deposit",
    account_id: null,
    account: null,
    source_id: null,
    leg: null,
    leg_partner_line: null,
    duplicate: false,
    errors: [],
    ...overrides,
  };
}

function renderGrid(rows: ProcessedRow[], overrides: Partial<Parameters<typeof ProcessedGrid>[0]> = {}) {
  const onEdit = vi.fn();
  render(
    <ProcessedGrid
      rows={rows}
      importable={rows.length}
      duplicates={0}
      transfersCreated={0}
      warnings={[]}
      accounts={ACCOUNTS}
      categories={CATEGORIES}
      sources={SOURCES}
      onEdit={onEdit}
      rowKeyOf={(item) => item.line}
      {...overrides}
    />,
  );
  return { onEdit };
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("ProcessedGrid (§12.7zp)", () => {
  it("renders the plan rows with their bucket, account and leg badges", () => {
    renderGrid([
      row(),
      row({
        line: 3,
        description: "TRANSFER TO CHECKING",
        amount: "-6087.02",
        category: "Transfers",
        bucket: "payment",
        account: ACCOUNTS[0],
        leg: "outflow",
        leg_partner_line: 2,
      }),
      row({
        line: 4,
        description: "UNPAIRED TRANSFER",
        amount: "-12.00",
        category: "Transfers",
        bucket: "payment",
        leg: "transfer",
      }),
    ]);
    expect(screen.getByText("ACME PAYROLL")).toBeInTheDocument();
    // The transfer row shows its pair badge; the unpaired leg gets the
    // warning variant (the commit stamps it, the backfill pairs it later).
    expect(screen.getByText("Outflow")).toBeInTheDocument();
    expect(screen.getByText("Transfer (unpaired)")).toBeInTheDocument();
    // The bound account renders its display name.
    expect(screen.getByText("EveryDay Checking")).toBeInTheDocument();
  });

  it("renders the summary badges (importable / duplicates / transfers)", () => {
    renderGrid([row()], { duplicates: 2, transfersCreated: 1 });
    expect(screen.getByText("1 importable")).toBeInTheDocument();
    expect(screen.getByText("2 duplicate")).toBeInTheDocument();
    expect(screen.getByText("1 transfer pair")).toBeInTheDocument();
  });

  it("renders the processing warnings alert", () => {
    renderGrid([row()], { warnings: ["Line 3: unknown category"] });
    expect(
      screen.getByText("Line 3: unknown category"),
    ).toBeInTheDocument();
  });

  it("marks duplicate and error rows with their badges", () => {
    renderGrid([
      row({ duplicate: true }),
      row({ line: 3, errors: ["Line 3: unknown category"] }),
    ]);
    expect(screen.getByText("Duplicate")).toBeInTheDocument();
    expect(screen.getByText("Line 3: unknown category")).toBeInTheDocument();
  });

  it("opens the Edit Selected dialog on selection and applies the choice", () => {
    const { onEdit } = renderGrid([row(), row({ line: 3, description: "COFFEE" })]);
    // Select both rows via the checkboxes (0 = the select-all header).
    const checkboxes = screen.getAllByLabelText(/Select row/);
    fireEvent.click(checkboxes[0] as HTMLElement);
    fireEvent.click(checkboxes[1] as HTMLElement);
    // The "Edit selected" button becomes enabled with the count.
    const editButton = screen.getByRole("button", { name: /Edit selected \(2\)/ });
    expect(editButton).toBeEnabled();
    fireEvent.click(editButton);
    // The dialog shows the common bucket (both rows derive deposit).
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByText("will derive: deposit")).toBeInTheDocument();
    // Apply a category choice through the dialog's Category select.
    fireEvent.click(screen.getByLabelText("Category to apply"));
    fireEvent.click(screen.getByRole("option", { name: "Food & Dining" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(onEdit).toHaveBeenCalledWith([2, 3], {
      category: "Food & Dining",
      accountId: null,
      sourceId: null,
      leg: null,
    });
  });

  it("applies a leg override through the dialog's Leg select (§12.7zr)", () => {
    const { onEdit } = renderGrid([row(), row({ line: 3, description: "COFFEE" })]);
    const checkboxes = screen.getAllByLabelText(/Select row/);
    fireEvent.click(checkboxes[0] as HTMLElement);
    fireEvent.click(checkboxes[1] as HTMLElement);
    fireEvent.click(screen.getByRole("button", { name: /Edit selected \(2\)/ }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    // The Leg select rides the dialog next to Category/Account/Source.
    fireEvent.click(screen.getByLabelText("Leg to apply"));
    fireEvent.click(screen.getByRole("option", { name: "Inflow" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(onEdit).toHaveBeenCalledWith([2, 3], {
      // The dialog pre-fills the rows' common value (both rows are Salary).
      category: "Salary",
      accountId: null,
      sourceId: null,
      leg: "inflow",
    });
  });

  it("keeps the dialog closed when nothing is selected", () => {
    renderGrid([row()]);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Edit selected$/ })).toBeDisabled();
  });

  it("hides the Edit Selected button when the selection is cleared", () => {
    renderGrid([row()]);
    const checkboxes = screen.getAllByLabelText(/Select row/);
    fireEvent.click(checkboxes[0] as HTMLElement);
    expect(screen.getByRole("button", { name: /Edit selected \(1\)/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear selection" }));
    expect(screen.getByRole("button", { name: /Edit selected$/ })).toBeDisabled();
  });
});