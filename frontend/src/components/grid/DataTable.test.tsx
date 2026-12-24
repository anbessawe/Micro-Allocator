import { fireEvent, render, screen, within } from "@testing-library/react";
import type React from "react";
import { describe, expect, it, vi } from "vitest";

import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";

// Radix Select calls ``scrollIntoView`` on the hovered item; jsdom does not
// implement it. Stub it once on Element.prototype for the whole file.
Element.prototype.scrollIntoView = function scrollIntoView() {};

interface Person {
  id: number;
  name: string;
  category: string;
  amount: string;
}

const PEOPLE: Person[] = [
  { id: 1, name: "Ada", category: "Salary", amount: "2500.00" },
  { id: 2, name: "Grace", category: "Salary", amount: "3000.00" },
  { id: 3, name: "Linus", category: "Bonus", amount: "500.00" },
];

const COLUMNS: DataTableColumn<Person>[] = [
  { id: "name", header: "Name", accessor: (row) => row.name },
  { id: "category", header: "Category", accessor: (row) => row.category },
  {
    id: "amount",
    header: "Amount",
    accessor: (row) => row.amount,
    cell: (row) => <span data-testid={`amount-${row.id}`}>{row.amount}</span>,
  },
];

function renderTable(
  overrides: Partial<React.ComponentProps<typeof DataTable<Person>>> = {},
) {
  return render(
    <DataTable<Person>
      data={PEOPLE}
      columns={COLUMNS}
      getRowId={(row) => String(row.id)}
      {...overrides}
    />,
  );
}

describe("DataTable", () => {
  it("renders the empty message when there is no row data", () => {
    renderTable({ data: [], emptyMessage: "No people yet." });
    expect(screen.getByText("No people yet.")).toBeInTheDocument();
  });

  it("renders the default empty message when none is provided", () => {
    renderTable({ data: [] });
    expect(screen.getByText("No records found.")).toBeInTheDocument();
  });

  it("renders one row per datum with the cell renderers", () => {
    renderTable();
    expect(screen.getByText("Ada")).toBeInTheDocument();
    expect(screen.getByText("Grace")).toBeInTheDocument();
    expect(screen.getByTestId("amount-1")).toHaveTextContent("2500.00");
  });

  it("shows the loading state while data resolves", () => {
    renderTable({ loading: true, data: [] });
    expect(screen.getByRole("status")).toHaveTextContent("Loading…");
  });

  it("filters rows through the per-column input (case-insensitive contains)", () => {
    renderTable();
    fireEvent.change(screen.getByLabelText("Filter Category"), {
      target: { value: "bonus" },
    });
    expect(screen.getByText("Linus")).toBeInTheDocument();
    expect(screen.queryByText("Ada")).not.toBeInTheDocument();
  });

  it("filters rows through the global search", () => {
    renderTable();
    fireEvent.change(screen.getByLabelText("Search all columns"), {
      target: { value: "grace" },
    });
    expect(screen.getByText("Grace")).toBeInTheDocument();
    expect(screen.queryByText("Ada")).not.toBeInTheDocument();
  });

  it("sorts a column on header click (aria-sort flips)", () => {
    renderTable();
    const header = screen.getByRole("button", { name: /Name/ });
    expect(header.closest("th")).toHaveAttribute("aria-sort", "none");
    fireEvent.click(header);
    expect(header.closest("th")).toHaveAttribute("aria-sort", "ascending");
    const names = screen
      .getAllByRole("row")
      .slice(1)
      .map((row) => within(row).getAllByRole("cell")[0]?.textContent ?? "");
    expect(names[0]).toBe("Ada");
  });

  it("paginates: only the first page renders until Next is clicked", () => {
    const many: Person[] = Array.from({ length: 25 }, (_, index) => ({
      id: index + 1,
      name: `Person ${index + 1}`,
      category: "Salary",
      amount: "1.00",
    }));
    renderTable({ data: many });
    expect(screen.getByText("Person 1")).toBeInTheDocument();
    expect(screen.queryByText("Person 11")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Person 11")).toBeInTheDocument();
  });

  it("selects rows and reports the selection count", () => {
    renderTable({
      editable: true,
      onBulkApply: vi.fn().mockResolvedValue(undefined),
    });
    const checkboxes = screen.getAllByLabelText(/Select row/);
    fireEvent.click(checkboxes[0] as HTMLElement);
    fireEvent.click(checkboxes[1] as HTMLElement);
    expect(screen.getByText("2 of 3 selected")).toBeInTheDocument();
  });

  it("select-all toggles every row on the page", () => {
    renderTable({ editable: true });
    fireEvent.click(screen.getByLabelText("Select all rows"));
    expect(screen.getByText("3 of 3 selected")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Select all rows"));
    // The action bar only renders once a row is selected (§12.7zn density
    // fix, 2026-12-24): deselecting everything hides the bar entirely.
    expect(screen.queryByText(/of 3 selected/)).not.toBeInTheDocument();
  });

  it("bulk-apply receives the selected rows and the chosen value", async () => {
    const onBulkApply = vi.fn().mockResolvedValue(undefined);
    const columns: DataTableColumn<Person>[] = [
      { id: "name", header: "Name", accessor: (row) => row.name },
      {
        id: "category",
        header: "Category",
        accessor: (row) => row.category,
        edit: {
          kind: "select",
          options: [
            { value: "Salary", label: "Salary" },
            { value: "Bonus", label: "Bonus" },
          ],
        },
      },
    ];
    render(
      <DataTable
        data={PEOPLE}
        columns={columns}
        getRowId={(row) => String(row.id)}
        editable
        onBulkApply={onBulkApply}
      />,
    );
    fireEvent.click(screen.getAllByLabelText(/Select row/)[0] as HTMLElement);
    fireEvent.click(
      screen.getByLabelText("Apply Category to selected"),
    );
    fireEvent.click(screen.getAllByText("Bonus").at(-1) as HTMLElement);
    expect(onBulkApply).toHaveBeenCalledWith(
      [PEOPLE[0]],
      "category",
      "Bonus",
    );
  });

  it("opens the in-place dropdown on a cell click and commits the pick", async () => {
    const onCellEdit = vi.fn().mockResolvedValue(undefined);
    const columns: DataTableColumn<Person>[] = [
      { id: "name", header: "Name", accessor: (row) => row.name },
      {
        id: "category",
        header: "Category",
        accessor: (row) => row.category,
        edit: {
          kind: "select",
          options: [
            { value: "Salary", label: "Salary" },
            { value: "Bonus", label: "Bonus" },
          ],
        },
      },
    ];
    render(
      <DataTable
        data={PEOPLE}
        columns={columns}
        getRowId={(row) => String(row.id)}
        editable
        onCellEdit={onCellEdit}
      />,
    );
    // The first row's Category cell opens the editor on click. Cell index 2
    // because the editable grid leads with the selection checkbox cell.
    const categoryCell = screen
      .getAllByRole("row")
      .slice(1)
      .map((row) => within(row).getAllByRole("cell")[2])
      .find((cell) => cell !== undefined) as HTMLElement;
    fireEvent.click(categoryCell);
    fireEvent.click(screen.getByLabelText("Edit Category"));
    fireEvent.click(screen.getAllByText("Bonus").at(-1) as HTMLElement);
    expect(onCellEdit).toHaveBeenCalledWith(PEOPLE[0], "category", "Bonus");
  });
});