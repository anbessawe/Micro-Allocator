import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { SliderField } from "./SliderField";

function renderField(overrides: Partial<React.ComponentProps<typeof SliderField>> = {}) {
  const props: React.ComponentProps<typeof SliderField> = {
    label: "Groceries (USD/month)",
    id: "groceries",
    value: "520",
    onChange: vi.fn(),
    min: 0,
    max: 1000,
    step: 10,
    formatValue: (value) => `$${value}`,
    ...overrides,
  };
  const view = render(<SliderField {...props} />);
  return { ...view, props };
}

describe("SliderField", () => {
  it("renders a labeled range slider with the formatted readout", () => {
    renderField();
    const slider = screen.getByRole("slider", { name: "Groceries (USD/month)" });
    expect(slider).toHaveValue("520");
    expect(slider).toHaveAttribute("min", "0");
    expect(slider).toHaveAttribute("max", "1000");
    expect(slider).toHaveAttribute("step", "10");
    expect(slider).toHaveAttribute("aria-valuetext", "$520");
    expect(screen.getByText("$520")).toBeInTheDocument();
    expect(screen.getByText("0 to 1000")).toBeInTheDocument();
  });

  it("calls onChange with a decimal string when the slider moves", () => {
    const { props } = renderField();
    const slider = screen.getByRole("slider", { name: "Groceries (USD/month)" });
    fireEvent.change(slider, { target: { value: "480" } });
    expect(props.onChange).toHaveBeenCalledWith("480");
  });

  it("clamps the slider thumb but displays the raw out-of-range value", () => {
    renderField({ value: "5000" });
    const slider = screen.getByRole("slider", { name: "Groceries (USD/month)" });
    expect(slider).toHaveValue("1000");
    expect(screen.getByText("$5000")).toBeInTheDocument();
  });

  it("falls back to the minimum thumb position for non-numeric input", () => {
    renderField({ value: "abc" });
    const slider = screen.getByRole("slider", { name: "Groceries (USD/month)" });
    expect(slider).toHaveValue("0");
  });

  it("shows the hint instead of the range when provided", () => {
    renderField({ hint: "Rolling 3-month average" });
    expect(screen.getByText("Rolling 3-month average")).toBeInTheDocument();
    expect(screen.queryByText("0 to 1000")).not.toBeInTheDocument();
  });

  it("shows a reset control only when the value differs from the baseline", () => {
    const onReset = vi.fn();
    const clean = renderField({ baseline: "520", onReset });
    expect(
      screen.queryByRole("button", { name: "Reset Groceries (USD/month)" }),
    ).not.toBeInTheDocument();
    clean.unmount();

    renderField({ value: "480", baseline: "520", onReset });
    const reset = screen.getByRole("button", {
      name: "Reset Groceries (USD/month)",
    });
    fireEvent.click(reset);
    expect(onReset).toHaveBeenCalledTimes(1);
  });

  it("swaps the slider for an exact input, never showing both", () => {
    const { props } = renderField();
    fireEvent.click(screen.getByRole("button", { name: "Type exact Groceries (USD/month)" }));

    const input = screen.getByLabelText("Groceries (USD/month) exact value");
    expect(input).toHaveValue("520");
    expect(
      screen.queryByRole("slider", { name: "Groceries (USD/month)" }),
    ).not.toBeInTheDocument();

    fireEvent.change(input, { target: { value: "512.5" } });
    expect(props.onChange).toHaveBeenLastCalledWith("512.5");

    fireEvent.click(screen.getByRole("button", { name: "Use slider for Groceries (USD/month)" }));
    expect(screen.getByRole("slider", { name: "Groceries (USD/month)" })).toBeInTheDocument();
    expect(
      screen.queryByLabelText("Groceries (USD/month) exact value"),
    ).not.toBeInTheDocument();
  });

  it("keeps partial exact values while typing", () => {
    const { props } = renderField({ value: "" });
    fireEvent.click(screen.getByRole("button", { name: "Type exact Groceries (USD/month)" }));
    const input = screen.getByLabelText("Groceries (USD/month) exact value");
    fireEvent.change(input, { target: { value: "12." } });
    expect(props.onChange).toHaveBeenLastCalledWith("12.");
  });
});
