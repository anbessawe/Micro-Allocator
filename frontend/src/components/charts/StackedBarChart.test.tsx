import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { StackedBarChart } from "@/components/charts/StackedBarChart";

describe("StackedBarChart", () => {
  it("renders one rect per positive segment and a legend per series", () => {
    render(
      <StackedBarChart
        months={["2026-01", "2026-02"]}
        series={[
          { key: "groceries", label: "Groceries", values: ["100.00", "0.00"] },
          { key: "utilities", label: "Utilities", values: ["50.00", "75.00"] },
        ]}
        ariaLabel="Spending by category over time"
      />,
    );

    const chart = screen.getByRole("img", {
      name: "Spending by category over time",
    });
    // The two positive segments render as rects; the zero month contributes
    // no segment (a zero-height rect would be invisible anyway).
    const rects = chart.querySelectorAll("rect");
    expect(rects).toHaveLength(3);
    // The legend labels every series.
    expect(screen.getByText("Groceries")).toBeInTheDocument();
    expect(screen.getByText("Utilities")).toBeInTheDocument();
  });

  it("renders no chart when the data is empty", () => {
    const { container } = render(
      <StackedBarChart
        months={[]}
        series={[{ key: "x", label: "X", values: [] }]}
        ariaLabel="Empty chart"
      />,
    );
    expect(container.querySelector("svg")).toBeNull();
  });

  it("keeps the x-axis tick labels capped at ~8 months", () => {
    const months = Array.from({ length: 12 }, (_unused, index) => {
      const month = String(index + 1).padStart(2, "0");
      return `2026-${month}`;
    });
    render(
      <StackedBarChart
        months={months}
        series={[
          {
            key: "total",
            label: "Total",
            values: months.map((_month, index) => `${index * 10}.00`),
          },
        ]}
        ariaLabel="Twelve months of totals"
      />,
    );
    const chart = screen.getByRole("img", { name: "Twelve months of totals" });
    // 12 months, capped ticks: at most 8 tick labels (the last always shows).
    const ticks = Array.from(chart.querySelectorAll("text")).filter(
      (node) => /^\d{2}\/\d{2}$/.test(node.textContent ?? ""),
    );
    expect(ticks.length).toBeLessThanOrEqual(8);
    // The final month's tick is always present.
    expect(chart.textContent).toContain("26/12");
  });
});