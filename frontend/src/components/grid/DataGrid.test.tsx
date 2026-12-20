import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { DataGrid } from "@/components/grid/DataGrid";

describe("DataGrid", () => {
  it("renders the empty message when there is no row data", () => {
    render(
      <DataGrid<{ name: string }>
        rowData={[]}
        columnDefs={[{ field: "name", headerName: "Name" }]}
        emptyMessage="No imports yet."
      />,
    );
    expect(screen.getByText("No imports yet.")).toBeInTheDocument();
  });

  it("renders the default empty message when none is provided", () => {
    render(
      <DataGrid<{ name: string }>
        rowData={[]}
        columnDefs={[{ field: "name", headerName: "Name" }]}
      />,
    );
    expect(screen.getByText("No records found.")).toBeInTheDocument();
  });
});