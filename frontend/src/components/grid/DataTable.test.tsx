import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

  it("filters rows through the global search (case-insensitive contains)", () => {
    // §12.7zs: the global search is the ONLY filter — the per-column
    // filter Inputs are gone.
    renderTable();
    fireEvent.change(screen.getByLabelText("Search all columns"), {
      target: { value: "bonus" },
    });
    expect(screen.getByText("Linus")).toBeInTheDocument();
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

  it("sorts a numeric column NUMERICALLY, ascending on the first click", () => {
    // §12.7zr: the amounts are strings; the text sort would order them
    // lexicographically ("1.00" before "2500.00") and the auto-sample would
    // start the non-string column DESCENDING. sortType: "number" fixes both.
    const columns: DataTableColumn<Person>[] = [
      { id: "name", header: "Name", accessor: (row) => row.name },
      { id: "amount", header: "Amount", accessor: (row) => row.amount, sortType: "number" },
    ];
    render(<DataTable data={PEOPLE} columns={columns} getRowId={(row) => String(row.id)} />);
    const header = screen.getByRole("button", { name: /Amount/ });
    fireEvent.click(header);
    expect(header.closest("th")).toHaveAttribute("aria-sort", "ascending");
    const amounts = screen
      .getAllByRole("row")
      .slice(1)
      .map((row) => within(row).getAllByRole("cell")[1]?.textContent ?? "");
    expect(amounts).toEqual(["500.00", "2500.00", "3000.00"]);
  });

  it("keeps the chrome + an in-body empty message when a filter matches nothing", () => {
    // §12.7zr: a search that hides every row must not remove the search box
    // (the chrome stays; only the body swaps to the empty message).
    renderTable();
    fireEvent.change(screen.getByLabelText("Search all columns"), {
      target: { value: "nobody-here" },
    });
    expect(screen.getByText("No records found.")).toBeInTheDocument();
    // The search box itself is still there — the user can clear the filter.
    expect(screen.getByLabelText("Search all columns")).toHaveValue("nobody-here");
    expect(screen.getByRole("button", { name: /Name/ })).toBeInTheDocument();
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
    // §12.7zr: the editor opens from the cell's PENCIL affordance (a bare
    // cell click no longer edits — the row click stays free for selection).
    // Cell index 2 because the editable grid leads with the selection
    // checkbox cell.
    const categoryCell = screen
      .getAllByRole("row")
      .slice(1)
      .map((row) => within(row).getAllByRole("cell")[2])
      .find((cell) => cell !== undefined) as HTMLElement;
    fireEvent.click(within(categoryCell).getByRole("button", { name: /Edit Category/ }));
    fireEvent.click(screen.getByLabelText("Edit Category"));
    fireEvent.click(screen.getAllByText("Bonus").at(-1) as HTMLElement);
    expect(onCellEdit).toHaveBeenCalledWith(PEOPLE[0], "category", "Bonus");
  });

  it("escape closes the in-place dropdown without committing (§12.7zt)", async () => {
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
    const categoryCell = screen
      .getAllByRole("row")
      .slice(1)
      .map((row) => within(row).getAllByRole("cell")[2])
      .find((cell) => cell !== undefined) as HTMLElement;
    fireEvent.click(within(categoryCell).getByRole("button", { name: /Edit Category/ }));
    fireEvent.click(screen.getByLabelText("Edit Category"));
    // §12.7zt: the Select is controlled — Escape (or a click away)
    // closes it WITHOUT a commit; the force-open Select used to stay
    // stuck open with no way out.
    fireEvent.keyDown(screen.getByLabelText("Edit Category"), { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByRole("option", { name: "Bonus" })).not.toBeInTheDocument();
    });
    expect(onCellEdit).not.toHaveBeenCalled();
  });
});