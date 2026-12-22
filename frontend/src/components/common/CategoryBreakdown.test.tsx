import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  CategoryBreakdownCard,
  CategoryPieChart,
} from "@/components/common/CategoryBreakdown";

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

  it("renders the pie view with a legend by default", async () => {
    render(
      <CategoryBreakdownCard
        title="Income by category"
        description="Where the money came from."
        amounts={{ Salary: "4000.00", Freelance: "500.00" }}
        percentages={{ Salary: "88.89", Freelance: "11.11" }}
        emptyMessage="No income recorded yet."
      />,
    );
    // The chart is the compact default: an SVG with the title's aria-label
    // plus a legend carrying the exact amounts/shares.
    await waitFor(() => {
      expect(
        screen.getByRole("img", { name: "Income by category" }),
      ).toBeInTheDocument();
    });
    expect(screen.getByText("$4,000.00")).toBeInTheDocument();
    expect(screen.getByText("$500.00")).toBeInTheDocument();
    expect(screen.getByText("88.89%")).toBeInTheDocument();
    expect(screen.getByText("11.11%")).toBeInTheDocument();
  });

  it("toggles to the table view on demand", async () => {
    render(
      <CategoryBreakdownCard
        title="Income by category"
        description="Where the money came from."
        amounts={{ Salary: "4000.00", Freelance: "500.00" }}
        percentages={{ Salary: "88.89", Freelance: "11.11" }}
        emptyMessage="No income recorded yet."
      />,
    );
    await waitFor(() => {
      expect(
        screen.getByRole("img", { name: "Income by category" }),
      ).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Table/ }));
    // AG Grid renders rows asynchronously; wait for the row text.
    expect(await screen.findByText("Salary")).toBeInTheDocument();
    expect(screen.getByText("Freelance")).toBeInTheDocument();
    expect(screen.getByText("88.89%")).toBeInTheDocument();
    expect(screen.getByText("11.11%")).toBeInTheDocument();
    // The chart is gone in the table view.
    expect(
      screen.queryByRole("img", { name: "Income by category" }),
    ).not.toBeInTheDocument();
  });

  it("hides the toggle when there are no rows", () => {
    render(
      <CategoryBreakdownCard
        title="Income by category"
        description="Where the money came from."
        amounts={{}}
        percentages={{}}
        emptyMessage="No income recorded yet."
      />,
    );
    expect(screen.queryByRole("button", { name: /Chart/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Table/ })).not.toBeInTheDocument();
  });
});

describe("CategoryPieChart", () => {
  it("draws one arc per category sized by share", () => {
    const { container } = render(
      <CategoryPieChart
        rows={[
          { category: "Salary", amount: "4000.00", percentage: "88.89" },
          { category: "Freelance", amount: "500.00", percentage: "11.11" },
        ]}
        ariaLabel="Income by category"
      />,
    );
    const paths = container.querySelectorAll("path");
    expect(paths.length).toBe(2);
    expect(screen.getByRole("img", { name: "Income by category" })).toBeInTheDocument();
    // The slice titles carry the exact decimal strings (no float math).
    expect(paths[0].querySelector("title")?.textContent).toContain("4000.00");
    expect(paths[1].querySelector("title")?.textContent).toContain("500.00");
  });

  it("draws a full ring for a single category", () => {
    const { container } = render(
      <CategoryPieChart
        rows={[{ category: "Salary", amount: "4000.00", percentage: "100.00" }]}
        ariaLabel="Income by category"
      />,
    );
    expect(container.querySelector("circle")).not.toBeNull();
    expect(container.querySelectorAll("path").length).toBe(0);
  });

  it("renders nothing for empty or non-positive input", () => {
    const { container } = render(
      <CategoryPieChart rows={[]} ariaLabel="Income by category" />,
    );
    expect(container.querySelector("svg")).toBeNull();

    const { container: container2 } = render(
      <CategoryPieChart
        rows={[{ category: "Refund", amount: "0.00", percentage: "0.00" }]}
        ariaLabel="Income by category"
      />,
    );
    expect(container2.querySelector("svg")).toBeNull();
  });
});