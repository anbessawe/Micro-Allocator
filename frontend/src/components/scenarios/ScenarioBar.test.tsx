import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ScenarioBar } from "@/components/scenarios/ScenarioBar";
import type { NamedScenario } from "@/lib/scenarios";

function scenario(overrides: Partial<NamedScenario> = {}): NamedScenario {
  return {
    id: 1,
    section: "overall",
    name: "Raise",
    payload: {},
    created_at: "2026-01-01T00:00:00+00:00",
    updated_at: "2026-01-01T00:00:00+00:00",
    ...overrides,
  };
}

function renderBar(
  overrides: Partial<React.ComponentProps<typeof ScenarioBar>> = {},
) {
  const props: React.ComponentProps<typeof ScenarioBar> = {
    items: [],
    loading: false,
    error: null,
    busy: false,
    activeId: null,
    levers: null,
    onSave: vi.fn(async () => true),
    onApply: vi.fn(),
    onDelete: vi.fn(async () => {}),
    onReload: vi.fn(),
    ...overrides,
  };
  return { ...render(<ScenarioBar {...props} />), props };
}

describe("ScenarioBar", () => {
  it("shows the empty state when no scenarios are saved", () => {
    renderBar();
    expect(
      screen.getByText(/No saved scenarios yet/),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("list", { name: "Saved scenarios" }),
    ).not.toBeInTheDocument();
  });

  it("shows a loading state while fetching with no items yet", () => {
    renderBar({ loading: true });
    expect(screen.getByText(/Loading saved scenarios/)).toBeInTheDocument();
  });

  it("renders saved scenario chips", () => {
    renderBar({ items: [scenario(), scenario({ id: 2, name: "Layoff" })] });
    expect(
      screen.getByRole("button", { name: "Apply saved scenario Raise" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Apply saved scenario Layoff" }),
    ).toBeInTheDocument();
  });

  it("applies a scenario on chip click", () => {
    const item = scenario();
    const { props } = renderBar({ items: [item] });
    fireEvent.click(screen.getByRole("button", { name: "Apply saved scenario Raise" }));
    expect(props.onApply).toHaveBeenCalledWith(item);
  });

  it("deletes a scenario only after a confirming second click", async () => {
    const item = scenario();
    const { props } = renderBar({ items: [item] });
    const deleteButton = screen.getByRole("button", {
      name: "Delete scenario Raise",
    });

    // First click arms the confirm state; nothing is deleted yet.
    fireEvent.click(deleteButton);
    expect(props.onDelete).not.toHaveBeenCalled();
    expect(
      screen.getByRole("button", { name: "Confirm deleting scenario Raise" }),
    ).toBeInTheDocument();

    // Second click deletes.
    fireEvent.click(
      screen.getByRole("button", { name: "Confirm deleting scenario Raise" }),
    );
    expect(props.onDelete).toHaveBeenCalledWith(item);
  });

  it("surfaces a load error with a retry button", () => {
    const { props } = renderBar({ error: "network down" });
    expect(screen.getByRole("alert")).toHaveTextContent("network down");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(props.onReload).toHaveBeenCalled();
  });
});