import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CategoryBreakdownCard } from "@/components/common/CategoryBreakdown";

describe("CategoryBreakdownCard", () => {
  it("renders the empty message when there are no categories", () => {
    render(
      <CategoryBreakdownCard
        title="Income by category"
        description="Where the money came from."
        amounts={{}}
        percentages={{}}
        emptyMessage="No income recorded yet."
      />,
    );
    expect(screen.getByText("Income by category")).toBeInTheDocument();
    expect(screen.getByText("No income recorded yet.")).toBeInTheDocument();
  });

  it("renders one row per category with its share", async () => {
    render(
      <CategoryBreakdownCard
        title="Income by category"
        description="Where the money came from."
        amounts={{ Salary: "4000.00", Freelance: "500.00" }}
        percentages={{ Salary: "88.89", Freelance: "11.11" }}
        emptyMessage="No income recorded yet."
      />,
    );
    // AG Grid renders rows asynchronously; wait for the row text.
    expect(await screen.findByText("Salary")).toBeInTheDocument();
    expect(screen.getByText("Freelance")).toBeInTheDocument();
    expect(screen.getByText("88.89%")).toBeInTheDocument();
    expect(screen.getByText("11.11%")).toBeInTheDocument();
  });
});