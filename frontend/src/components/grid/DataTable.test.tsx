import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type React from "react";
import { describe, expect, it, vi } from "vitest";

import { DataTable, type DataTableColumn } from "@/components/grid/DataTable";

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
    renderTable();
    fireEvent.change(screen.getByLabelText("Search all columns"), {
      target: { value: "bonus" },
    });
    expect(screen.getByText("Linus")).toBeInTheDocument();
    expect(screen.queryByText("Ada")).not.toBeInTheDocument();
  });

  it("filters rows through the per-column input (case-insensitive contains)", () => {
    // §12.7zzz17: the per-column filters are RESTORED on the header cell —
    // the user's 2026-12-29 call: the filter belongs ON the column header,
    // and the import review flow narrows per column. The global search
    // stays beside them (grid-wide, not column-bound).
    renderTable();
    fireEvent.change(screen.getByLabelText("Filter Category"), {
      target: { value: "bonus" },
    });
    expect(screen.getByText("Linus")).toBeInTheDocument();
    expect(screen.queryByText("Ada")).not.toBeInTheDocument();
    // The search box is untouched — the column filter is independent.
    expect(screen.getByLabelText("Search all columns")).toHaveValue("");
  });

  it("omits the filter input on a display column", () => {
    // §12.7zs: computed/action columns (no accessor) never get a filter —
    // the column contract has no value to filter.
    const columns: DataTableColumn<Person>[] = [
      { id: "name", header: "Name", accessor: (row) => row.name },
      { id: "actions", header: "Actions", cell: () => <span>—</span> },
    ];
    render(
      <DataTable
        data={PEOPLE}
        columns={columns}
        getRowId={(row) => String(row.id)}
      />,
    );
    expect(screen.getByLabelText("Filter Name")).toBeInTheDocument();
    expect(screen.queryByLabelText("Filter Actions")).not.toBeInTheDocument();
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

  it("auto-detects an UNDECLARED money column as numeric (§12.7zw-next)", () => {
    // The report-tab grids never declare sortType — their money columns are
    // decimal strings, so the text sort ordered "$88.00" above "$6,087.02"
    // (the user's 2026-12-25 report: Payments-by-Category not sorting).
    // The detector must parse plain decimals ascending on the FIRST click.
    const columns: DataTableColumn<Person>[] = [
      { id: "amount", header: "Amount", accessor: (row) => row.amount },
    ];
    render(<DataTable data={PEOPLE} columns={columns} getRowId={(row) => String(row.id)} />);
    fireEvent.click(screen.getByRole("button", { name: /Amount/ }));
    const amounts = screen
      .getAllByRole("row")
      .slice(1)
      .map((row) => within(row).getAllByRole("cell")[0]?.textContent ?? "");
    expect(amounts).toEqual(["500.00", "2500.00", "3000.00"]);
  });

  it("auto-detects formatted money ($, commas, parens negatives) as numeric", () => {
    interface MoneyRow {
      id: number;
      amount: string;
    }
    const money: MoneyRow[] = [
      { id: 1, amount: "$6,087.02" },
      { id: 2, amount: "$88.00" },
      { id: 3, amount: "($4.50)" },
      { id: 4, amount: "-$32.10" },
    ];
    const columns: DataTableColumn<MoneyRow>[] = [
      { id: "amount", header: "Amount", accessor: (row) => row.amount },
    ];
    render(
      <DataTable data={money} columns={columns} getRowId={(row) => String(row.id)} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Amount/ }));
    const amounts = screen
      .getAllByRole("row")
      .slice(1)
      .map((row) => within(row).getAllByRole("cell")[0]?.textContent ?? "");
    // Ascending numeric order: -32.10 < -4.50 < 88.00 < 6087.02.
    expect(amounts).toEqual(["-$32.10", "($4.50)", "$88.00", "$6,087.02"]);
  });

  it("leaves a MIXED column on the text sort (§12.7zw-next)", () => {
    // A column with any non-numeric value (dates, names, blanks) keeps the
    // text sort — the detector only fires when EVERY value is numeric.
    // "Bonus" makes the Category column mixed, so it sorts textually while
    // the Amount column still auto-detects as numeric.
    const columns: DataTableColumn<Person>[] = [
      { id: "amount", header: "Amount", accessor: (row) => row.amount },
      { id: "category", header: "Category", accessor: (row) => row.category },
    ];
    render(<DataTable data={PEOPLE} columns={columns} getRowId={(row) => String(row.id)} />);
    fireEvent.click(screen.getByRole("button", { name: /Category/ }));
    // The mixed column's text order: Bonus < Salary, so Linus (Bonus) first.
    const categories = screen
      .getAllByRole("row")
      .slice(1)
      .map((row) => within(row).getAllByRole("cell")[1]?.textContent ?? "");
    expect(categories[0]).toBe("Bonus");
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

  it("offers the caller's pageSizes in the rows-per-page select (§12.7zzz17)", () => {
    // The wider import-grid sizes (10/25/50/100) ride the grid's own
    // pageSizes prop — the footer offers EVERY declared size.
    const many: Person[] = Array.from({ length: 25 }, (_, index) => ({
      id: index + 1,
      name: `Person ${index + 1}`,
      category: "Salary",
      amount: "1.00",
    }));
    renderTable({ data: many, pageSizes: [10, 25, 50, 100] });
    const select = screen.getByRole("combobox", { name: "Rows per page" });
    expect(select).toBeInTheDocument();
    // The initial page size stays the smallest (10) — the whole set of
    // options is what the grid declares. (The footer text is split across
    // elements — match the count portion.)
    expect(screen.getByText(/10 of 25 rows/)).toBeInTheDocument();
    expect(screen.getByText(/page 1 of 3/)).toBeInTheDocument();
    // Selecting 100 renders all 25 rows on one page.
    fireEvent.click(select);
    fireEvent.click(screen.getByRole("option", { name: "100 / page" }));
    expect(screen.getByText(/25 of 25 rows/)).toBeInTheDocument();
    expect(screen.getByText(/page 1 of 1/)).toBeInTheDocument();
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
    // §12.7zw-next: the editor opens from a DOUBLE-CLICK on the cell (the
    // per-cell pencil retired — the row-end Edit button is the prominent
    // affordance; a single click stays free for selection/row handlers).
    // Cell index 2 because the editable grid leads with the selection
    // checkbox cell.
    const categoryCell = screen
      .getAllByRole("row")
      .slice(1)
      .map((row) => within(row).getAllByRole("cell")[2])
      .find((cell) => cell !== undefined) as HTMLElement;
    fireEvent.doubleClick(categoryCell);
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
    // §12.7zw-next: the double-click opens the in-place editor (the pencil
    // retired).
    fireEvent.doubleClick(categoryCell);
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

  it("renders the row-end Edit button and routes its click (§12.7zw-next)", () => {
    // The user's 2026-12-25 call: a BIG RED "Edit" button at the end of the
    // row (beside the per-cell double-click) — the prominent affordance.
    const onRowEdit = vi.fn();
    render(
      <DataTable
        data={PEOPLE}
        columns={COLUMNS}
        getRowId={(row) => String(row.id)}
        onRowEdit={onRowEdit}
      />,
    );
    const editButtons = screen.getAllByRole("button", { name: "Edit" });
    expect(editButtons).toHaveLength(PEOPLE.length);
    fireEvent.click(editButtons[0] as HTMLElement);
    expect(onRowEdit).toHaveBeenCalledWith(PEOPLE[0]);
  });

  it("omits the row-end Edit column when onRowEdit is not set", () => {
    renderTable();
    expect(screen.queryByRole("button", { name: "Edit" })).not.toBeInTheDocument();
  });

  // --- §12.7zzz6: the in-view grouping ------------------------------------

  it("renders group header rows with the label + row count when grouped", () => {
    renderTable({
      grouping: {
        column: { id: "category", header: "Category" },
        keyOf: (row) => ({ key: row.category, label: row.category }),
      },
    });
    // One header per group, first-appearance order: Salary (2 rows) then
    // Bonus (1 row). The flat rows still render underneath.
    const salaryHeader = screen.getByLabelText("Collapse Salary (2 rows)");
    const bonusHeader = screen.getByLabelText("Collapse Bonus (1 row)");
    expect(salaryHeader).toBeInTheDocument();
    expect(bonusHeader).toBeInTheDocument();
    expect(
      salaryHeader.compareDocumentPosition(bonusHeader) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.getByText("Ada")).toBeInTheDocument();
    expect(screen.getByText("Linus")).toBeInTheDocument();
  });

  it("the collapse toggle hides the group's rows and restores them", () => {
    renderTable({
      grouping: {
        column: { id: "category", header: "Category" },
        keyOf: (row) => ({ key: row.category, label: row.category }),
      },
    });
    fireEvent.click(screen.getByLabelText("Collapse Salary (2 rows)"));
    expect(screen.queryByText("Ada")).not.toBeInTheDocument();
    expect(screen.queryByText("Grace")).not.toBeInTheDocument();
    // The other group is untouched.
    expect(screen.getByText("Linus")).toBeInTheDocument();
    // Re-expand restores the rows.
    fireEvent.click(screen.getByLabelText("Expand Salary (2 rows)"));
    expect(screen.getByText("Ada")).toBeInTheDocument();
    expect(screen.getByText("Grace")).toBeInTheDocument();
  });

  it("the group key can differ from the display label (keyOf)", () => {
    // The grouping contract separates the KEY (the group identity) from the
    // LABEL (what the header shows) — e.g. grouping by a normalized key
    // while showing a friendly label.
    renderTable({
      grouping: {
        column: { id: "category", header: "Category" },
        keyOf: (row) => ({ key: row.category.toLowerCase(), label: `Category: ${row.category}` }),
      },
    });
    expect(screen.getByLabelText("Collapse Category: Salary (2 rows)")).toBeInTheDocument();
    expect(screen.getByLabelText("Collapse Category: Bonus (1 row)")).toBeInTheDocument();
  });

  it("grouping off renders the flat rows exactly as before", () => {
    renderTable();
    expect(screen.queryByLabelText(/Collapse|Expand/)).toBeNull();
    expect(screen.getByText("Ada")).toBeInTheDocument();
    expect(screen.getByText("Grace")).toBeInTheDocument();
    expect(screen.getByText("Linus")).toBeInTheDocument();
  });
});