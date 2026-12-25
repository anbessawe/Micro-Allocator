import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ProcessedSuggestionsPanel } from "@/components/imports/ProcessedSuggestionsPanel";
import type { AiCategorySuggestion } from "@/types";

function suggestion(
  overrides: Partial<AiCategorySuggestion> = {},
): AiCategorySuggestion {
  return {
    pattern: "coffee shop",
    category: "Food & Dining",
    create_category: false,
    is_income: false,
    examples: ["COFFEE SHOP"],
    reason: "It is a coffee shop.",
    ...overrides,
  };
}

describe("ProcessedSuggestionsPanel (§12.7zv)", () => {
  it("renders nothing actionable for an empty answer + empty error", () => {
    render(
      <ProcessedSuggestionsPanel
        suggestions={[]}
        suggestError=""
        onAccept={vi.fn(() => Promise.resolve())}
      />,
    );
    expect(
      screen.getByText(/no unruled families worth proposing/),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Accept" }),
    ).not.toBeInTheDocument();
  });

  it("renders the fail-safe error inline (the gate's degraded answer)", () => {
    render(
      <ProcessedSuggestionsPanel
        suggestions={[]}
        suggestError="Fail-safe: LLM_HOST is not configured"
        onAccept={vi.fn(() => Promise.resolve())}
      />,
    );
    expect(
      screen.getByText(/Fail-safe: LLM_HOST is not configured/),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Accept" }),
    ).not.toBeInTheDocument();
  });

  it("renders the proposals with examples + reason and routes Accept", () => {
    const onAccept = vi.fn(() => Promise.resolve());
    render(
      <ProcessedSuggestionsPanel
        suggestions={[
          suggestion(),
          suggestion({
            pattern: "uber trip",
            category: "Transportation",
            create_category: true,
            examples: ["UBER TRIP"],
            reason: "",
          }),
        ]}
        suggestError=""
        onAccept={onAccept}
      />,
    );
    expect(
      screen.getByText(/"coffee shop" → Food & Dining/),
    ).toBeInTheDocument();
    expect(screen.getByText("COFFEE SHOP")).toBeInTheDocument();
    // Only the first proposal carries a reason (the second has none).
    expect(screen.getByText("It is a coffee shop.")).toBeInTheDocument();
    // The second proposal shows its new-category flag.
    expect(
      screen.getByText(/"uber trip" → Transportation · payment \(new category\)/),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Accept" })).toHaveLength(2);
    fireEvent.click(screen.getAllByRole("button", { name: "Accept" })[0] as HTMLElement);
    expect(onAccept).toHaveBeenCalledWith(
      expect.objectContaining({ pattern: "coffee shop" }),
    );
  });

  it("renders the inline destructive alert when the accept rejects", async () => {
    render(
      <ProcessedSuggestionsPanel
        suggestions={[suggestion()]}
        suggestError=""
        onAccept={() => Promise.reject(new Error("accept boom"))}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Accept" }));
    expect(
      await screen.findByText("Category decision failed"),
    ).toBeInTheDocument();
    expect(screen.getByText("accept boom")).toBeInTheDocument();
  });

  it("disables the controls while busy", () => {
    render(
      <ProcessedSuggestionsPanel
        suggestions={[suggestion()]}
        suggestError=""
        busy
        onAccept={vi.fn(() => Promise.resolve())}
      />,
    );
    expect(
      screen.getByRole("button", { name: "Accept" }),
    ).toBeDisabled();
  });
});