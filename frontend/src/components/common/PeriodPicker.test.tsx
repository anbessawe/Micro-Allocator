import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  PeriodPicker,
  rangeQuery,
  thisMonthRange,
  type PeriodRange,
} from "@/components/common/PeriodPicker";

function isoToday(): string {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${day}`;
}

/** Open a Radix Select (jsdom: click the combobox trigger, then the item). */
function openSelect(label: string): void {
  fireEvent.click(screen.getByRole("combobox", { name: label }));
}

describe("PeriodPicker", () => {
  it("defaults to the This-month selection and renders the custom controls", () => {
    const onChange = vi.fn();
    const value: PeriodRange = thisMonthRange();
    render(<PeriodPicker value={value} onChange={onChange} />);
    // The range inputs are visible because the default IS an explicit range.
    expect(value.kind).toBe("range");
    if (value.kind !== "range") return;
    expect(screen.getByLabelText("Range start")).toHaveValue(value.start);
    expect(screen.getByLabelText("Range end")).toHaveValue(value.end);
    // Year + month selects are present (custom mode is active for a range).
    expect(screen.getByLabelText("Report year")).toBeInTheDocument();
    expect(screen.getByLabelText("Report month")).toBeInTheDocument();
  });

  it("switching to a preset emits the day-count selection", () => {
    const onChange = vi.fn();
    render(
      <PeriodPicker
        value={{ kind: "range", start: "2026-12-01", end: "2026-12-21" }}
        onChange={onChange}
      />,
    );
    openSelect("Report period");
    fireEvent.click(screen.getByText("Last 90 days"));
    expect(onChange).toHaveBeenCalledWith({ kind: "preset", days: 90 });
  });

  it("switching to Custom range… reveals the range controls", () => {
    const onChange = vi.fn();
    const first = render(
      <PeriodPicker
        value={{ kind: "preset", days: 90 }}
        onChange={onChange}
      />,
    );
    // A preset selection shows no range controls yet.
    expect(screen.queryByLabelText("Range start")).toBeNull();
    openSelect("Report period");
    fireEvent.click(screen.getByText("Custom range…"));
    // Selecting it emits the month-to-date range (the default window).
    expect(onChange).toHaveBeenCalledWith(thisMonthRange());
    first.unmount();
    // With the parent's updated value, the range controls are visible.
    render(
      <PeriodPicker value={thisMonthRange()} onChange={onChange} />,
    );
    expect(screen.getByLabelText("Range start")).toBeInTheDocument();
    expect(screen.getByLabelText("Range end")).toBeInTheDocument();
  });

  it("the year select re-ranges to that year+month", () => {
    const onChange = vi.fn();
    const year = new Date().getFullYear();
    render(
      <PeriodPicker
        value={{ kind: "range", start: "2026-12-01", end: "2026-12-21" }}
        onChange={onChange}
      />,
    );
    openSelect("Report year");
    fireEvent.click(screen.getByText(String(year - 1)));
    expect(onChange).toHaveBeenCalledWith({
      kind: "range",
      start: `${year - 1}-12-01`,
      end: `${year - 1}-12-31`,
    });
  });

  it("the month select re-ranges to that month of the current custom year", () => {
    const onChange = vi.fn();
    const year = new Date().getFullYear();
    render(
      <PeriodPicker
        value={{ kind: "range", start: "2026-12-01", end: "2026-12-21" }}
        onChange={onChange}
      />,
    );
    openSelect("Report month");
    fireEvent.click(screen.getByText("March"));
    expect(onChange).toHaveBeenCalledWith({
      kind: "range",
      start: `${year}-03-01`,
      end: `${year}-03-31`,
    });
  });

  it("the date inputs emit an arbitrary from/to range", () => {
    const onChange = vi.fn();
    const first = render(
      <PeriodPicker
        value={{ kind: "range", start: "2026-12-01", end: "2026-12-21" }}
        onChange={onChange}
      />,
    );
    fireEvent.change(screen.getByLabelText("Range start"), {
      target: { value: "2026-01-01" },
    });
    expect(onChange).toHaveBeenCalledWith({
      kind: "range",
      start: "2026-01-01",
      end: "2026-12-21",
    });
    // The SECOND change carries the parent's updated value — unmount the
    // first tree and re-render with the value the parent would hold.
    first.unmount();
    onChange.mockClear();
    render(
      <PeriodPicker
        value={{ kind: "range", start: "2026-01-01", end: "2026-12-21" }}
        onChange={onChange}
      />,
    );
    fireEvent.change(screen.getByLabelText("Range end"), {
      target: { value: "2026-01-31" },
    });
    expect(onChange).toHaveBeenCalledWith({
      kind: "range",
      start: "2026-01-01",
      end: "2026-01-31",
    });
  });

  it("an inverted date change is ignored (start must be <= end)", () => {
    const onChange = vi.fn();
    render(
      <PeriodPicker
        value={{ kind: "range", start: "2026-12-01", end: "2026-12-21" }}
        onChange={onChange}
      />,
    );
    fireEvent.change(screen.getByLabelText("Range start"), {
      target: { value: "2026-12-25" },
    });
    expect(onChange).not.toHaveBeenCalled();
  });

  it("the This-month reset button restores the default range", () => {
    const onChange = vi.fn();
    render(
      <PeriodPicker
        value={{ kind: "range", start: "2026-01-01", end: "2026-01-31" }}
        onChange={onChange}
      />,
    );
    fireEvent.click(screen.getByLabelText("Reset to this month"));
    expect(onChange).toHaveBeenCalledWith(thisMonthRange());
  });

  it("switching back to a preset hides the range controls", () => {
    const onChange = vi.fn();
    const first = render(
      <PeriodPicker value={thisMonthRange()} onChange={onChange} />,
    );
    expect(screen.getByLabelText("Range start")).toBeInTheDocument();
    openSelect("Report period");
    fireEvent.click(screen.getByText("Last 30 days"));
    expect(onChange).toHaveBeenCalledWith({ kind: "preset", days: 30 });
    first.unmount();
    render(
      <PeriodPicker value={{ kind: "preset", days: 30 }} onChange={onChange} />,
    );
    expect(screen.queryByLabelText("Range start")).toBeNull();
  });
});

describe("rangeQuery", () => {
  it("renders a preset as ?days=", () => {
    expect(rangeQuery({ kind: "preset", days: 90 })).toBe("?days=90");
  });

  it("renders a range as ?start=&end=", () => {
    expect(
      rangeQuery({ kind: "range", start: "2026-12-01", end: "2026-12-21" }),
    ).toBe("?start=2026-12-01&end=2026-12-21");
  });
});

describe("thisMonthRange", () => {
  it("spans the current month's 1st through today", () => {
    const range = thisMonthRange();
    expect(range.kind).toBe("range");
    if (range.kind !== "range") return;
    const today = isoToday();
    expect(range.end).toBe(today);
    expect(range.start.endsWith("-01")).toBe(true);
    expect(range.start.slice(0, 7)).toBe(today.slice(0, 7));
  });
});