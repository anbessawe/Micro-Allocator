import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { CategoryMappingPanel } from "@/components/imports/CategoryMappingPanel";
import type {
  AiCategorySuggestion,
  Category,
  ImportPreview,
  ImportPreviewRow,
} from "@/types";

function row(overrides: Partial<ImportPreviewRow> = {}): ImportPreviewRow {
  return {
    line: 1,
    date: "2026-03-29",
    description: "AMAZON RETA* BC16870J2",
    amount: "-105.82",
    category: "Merchandise",
    category_source: "new",
    bank_category: "Merchandise",
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
    duplicate: false,
    errors: [],
    ...overrides,
  };
}

function preview(rows: ImportPreviewRow[]): ImportPreview {
  return {
    columns: ["Date", "Description", "Amount", "Category"],
    mapping: {
      date: "Date",
      description: "Description",
      amount: "Amount",
      debit: null,
      credit: null,
      category: "Category",
    },
    rows,
    warnings: [],
    total_rows: rows.length,
    valid_rows: rows.filter(
      (item) => item.errors.length === 0 && !item.duplicate,
    ).length,
    duplicate_rows: rows.filter((item) => item.duplicate).length,
    invalid_rows: rows.filter((item) => item.errors.length > 0).length,
    new_category_rows: rows.filter(
      (item) =>
        item.errors.length === 0 &&
        !item.duplicate &&
        item.category_source === "new",
    ).length,
    account_match: null,
  };
}

const CATEGORIES: Category[] = [
  {
    id: 1,
    name: "Food & Dining",
    description: "Groceries, restaurants",
    is_income: false,
    parent_category: null,
    usage_count: 0,
  },
  {
    id: 2,
    name: "Debt Payments",
    description: "Credit cards, loans",
    is_income: false,
    parent_category: null,
    usage_count: 0,
  },
  {
    id: 3,
    name: "Other Income",
    description: "Other sources of income",
    is_income: true,
    parent_category: null,
    usage_count: 0,
  },
];

function renderPanel(
  overrides: Partial<Parameters<typeof CategoryMappingPanel>[0]> = {},
) {
  const props = {
    preview: preview([row()]),
    categories: CATEGORIES,
    overrides: {},
    onOverride: vi.fn(),
    onCreateCategory: vi.fn(() => Promise.resolve()),
    onMapAlias: vi.fn(() => Promise.resolve()),
    busy: false,
    ...overrides,
  };
  render(<CategoryMappingPanel {...props} />);
  return props;
}

describe("CategoryMappingPanel — new bank categories (§12.1)", () => {
  it("renders one block per proposed group with heading and examples", () => {
    const source = preview([
      row({ line: 2 }),
      row({
        line: 3,
        description: "TARGET",
        amount: "-25.00",
      }),
    ]);
    renderPanel({ preview: source });
    expect(
      screen.getByText(/New "Merchandise" · 2 row\(s\) · payment/),
    ).toBeInTheDocument();
    // The example lines split their text across nodes; match by regex.
    // (Line 1's default row shares the AMAZON description and the TARGET
    // row also renders as a per-row override, so each appears twice.)
    expect(screen.getAllByText(/AMAZON RETA\* BC16870J2/)).toHaveLength(2);
    expect(screen.getAllByText(/TARGET/)).toHaveLength(2);
  });

  it("calls onCreateCategory with the proposed name and sign", async () => {
    const props = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Create category" }));
    await waitFor(() => {
      expect(props.onCreateCategory).toHaveBeenCalledWith(
        "Merchandise",
        false,
      );
    });
  });

  it("disables Create with a hint when the name already exists", () => {
    const categories = [
      ...CATEGORIES,
      {
        id: 4,
        name: "  MERCHandise  ",
        description: "",
        is_income: false,
        parent_category: null,
        usage_count: 0,
      },
    ];
    renderPanel({ categories });
    const create = screen.getByRole("button", { name: "Create category" });
    expect(create).toBeDisabled();
    expect(
      screen.getByText(/A category named "Merchandise" already exists/),
    ).toBeInTheDocument();
  });

  it("maps the label to a sign-compatible category via the Select", async () => {
    const props = renderPanel();
    fireEvent.click(
      screen.getByRole("combobox", {
        name: 'Map "Merchandise" to an existing category',
      }),
    );
    fireEvent.click(screen.getByText("Debt Payments"));
    fireEvent.click(screen.getByRole("button", { name: "Map" }));
    await waitFor(() => {
      expect(props.onMapAlias).toHaveBeenCalledWith("Merchandise", "Debt Payments");
    });
  });

  it("offers only sign-compatible targets in the map Select", () => {
    renderPanel({
      preview: preview([
        row({
          line: 4,
          category: "Payment/Credit",
          amount: "3500.00",
          bank_category: "Payment/Credit",
        }),
      ]),
    });
    expect(
      screen.getByText('New "Payment/Credit" · 1 row(s) · income'),
    ).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("combobox", {
        name: 'Map "Payment/Credit" to an existing category',
      }),
    );
    // Only income categories are offered for an income group.
    expect(screen.getByText("Other Income")).toBeInTheDocument();
    expect(screen.queryByText("Debt Payments")).not.toBeInTheDocument();
  });

  it("calls onOverride from the per-row category Select", () => {
    const props = renderPanel();
    fireEvent.click(
      screen.getByRole("combobox", { name: "Category for line 1" }),
    );
    fireEvent.click(screen.getByText("Food & Dining"));
    expect(props.onOverride).toHaveBeenCalledWith(1, "Food & Dining");
  });

  it("renders an inline destructive alert when a callback rejects", async () => {
    renderPanel({
      onCreateCategory: vi.fn(() => Promise.reject(new Error("boom"))),
    });
    fireEvent.click(screen.getByRole("button", { name: "Create category" }));
    await waitFor(() => {
      expect(screen.getByText("Category decision failed")).toBeInTheDocument();
    });
  });

  it("renders nothing when there are no new or fallback rows", () => {
    const source = preview([
      row({ category_source: "bank", bank_category: "Insurance" }),
    ]);
    const { container } = render(
      <CategoryMappingPanel
        preview={source}
        categories={CATEGORIES}
        overrides={{}}
        onOverride={vi.fn()}
        onCreateCategory={vi.fn(() => Promise.resolve())}
        onMapAlias={vi.fn(() => Promise.resolve())}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the needs-review section for fallback rows", () => {
    const source = preview([
      row({
        line: 6,
        category: "Other Expenses",
        category_source: "fallback",
        bank_category: null,
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
      }),
    ]);
    renderPanel({ preview: source });
    expect(screen.getByText("Needs review (1)")).toBeInTheDocument();
    expect(
      screen.getByRole("combobox", { name: "Category for line 6" }),
    ).toBeInTheDocument();
  });

  it("disables every control while busy", () => {
    renderPanel({ busy: true });
    expect(
      screen.getByRole("button", { name: "Create category" }),
    ).toBeDisabled();
    expect(
      screen.getByRole("combobox", {
        name: 'Map "Merchandise" to an existing category',
      }),
    ).toBeDisabled();
    expect(
      screen.getByRole("combobox", { name: "Category for line 1" }),
    ).toBeDisabled();
  });

  it("keeps the group's Map button disabled until a target is chosen", () => {
    renderPanel();
    expect(screen.getByRole("button", { name: "Map" })).toBeDisabled();
  });
});

describe("CategoryMappingPanel — duplicate-name steering", () => {
  it("uses the server's trimmed/collapsed/lowercased equality", () => {
    const categories = [
      ...CATEGORIES,
      {
        id: 5,
        name: "Food   &   dining",
        description: "",
        is_income: false,
        parent_category: null,
        usage_count: 0,
      },
    ];
    renderPanel({
      categories,
      preview: preview([
        row({ category: "Food & Dining", bank_category: "Food & Dining" }),
      ]),
    });
    expect(
      screen.getByRole("button", { name: "Create category" }),
    ).toBeDisabled();
  });
});

describe("CategoryMappingPanel — alias delete visibility", () => {
  it("re-renders groups after the override map changes", () => {
    const { rerender } = render(
      <CategoryMappingPanel
        preview={preview([row()])}
        categories={CATEGORIES}
        overrides={{}}
        onOverride={vi.fn()}
        onCreateCategory={vi.fn(() => Promise.resolve())}
        onMapAlias={vi.fn(() => Promise.resolve())}
      />,
    );
    const overrides: Record<number, string> = { 1: "Food & Dining" };
    rerender(
      <CategoryMappingPanel
        preview={preview([row()])}
        categories={CATEGORIES}
        overrides={overrides}
        onOverride={vi.fn()}
        onCreateCategory={vi.fn(() => Promise.resolve())}
        onMapAlias={vi.fn(() => Promise.resolve())}
      />,
    );
    expect(
      screen.getByRole("combobox", { name: "Category for line 1" }),
    ).toBeInTheDocument();
  });
});

describe("CategoryMappingPanel — typed create + sign-filtered overrides", () => {
  it("pre-fills the Create-as input with the bank label", () => {
    renderPanel();
    expect(screen.getByLabelText(/Create as/)).toHaveValue("Merchandise");
  });

  it("creates the TYPED name with the group's sign", async () => {
    const props = renderPanel();
    fireEvent.change(screen.getByLabelText(/Create as/), {
      target: { value: "Shopping" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create category" }));
    await waitFor(() => {
      expect(props.onCreateCategory).toHaveBeenCalledWith("Shopping", false);
    });
  });

  it("disables Create for a blank typed name", () => {
    renderPanel();
    fireEvent.change(screen.getByLabelText(/Create as/), {
      target: { value: "   " },
    });
    expect(
      screen.getByRole("button", { name: "Create category" }),
    ).toBeDisabled();
    expect(screen.getByText("Type a category name to create it")).toBeInTheDocument();
  });

  it("disables Create when the typed name duplicates an existing category", () => {
    renderPanel();
    fireEvent.change(screen.getByLabelText(/Create as/), {
      target: { value: "  food &   dining " },
    });
    expect(
      screen.getByRole("button", { name: "Create category" }),
    ).toBeDisabled();
    expect(
      screen.getByText(/A category named "food & .*dining" already exists/),
    ).toBeInTheDocument();
  });

  it("lets a group whose bank label exists still type a different name", () => {
    const categories = [
      ...CATEGORIES,
      {
        id: 4,
        name: "Merchandise",
        description: "",
        is_income: false,
        parent_category: null,
        usage_count: 0,
      },
    ];
    renderPanel({ categories });
    // Pre-filled with the existing label, so Create starts disabled…
    expect(
      screen.getByRole("button", { name: "Create category" }),
    ).toBeDisabled();
    expect(
      screen.getByText(/A category named "Merchandise" already exists/),
    ).toBeInTheDocument();
    // …but typing a new name re-enables it.
    fireEvent.change(screen.getByLabelText(/Create as/), {
      target: { value: "Electronics" },
    });
    expect(
      screen.getByRole("button", { name: "Create category" }),
    ).toBeEnabled();
  });

  it("filters a payment group's override Selects to payment categories", () => {
    renderPanel();
    fireEvent.click(
      screen.getByRole("combobox", { name: "Category for line 1" }),
    );
    expect(screen.getByText("Food & Dining")).toBeInTheDocument();
    expect(screen.getByText("Debt Payments")).toBeInTheDocument();
    // An income category on a payment row 400s at commit — not offered.
    expect(screen.queryByText("Other Income")).not.toBeInTheDocument();
  });

  it("filters an income group's override Selects to income categories", () => {
    renderPanel({
      preview: preview([
        row({
          line: 7,
          category: "Refunds",
          amount: "12.00",
          bank_category: "Refunds",
        }),
      ]),
    });
    fireEvent.click(
      screen.getByRole("combobox", { name: "Category for line 7" }),
    );
    expect(screen.getByText("Other Income")).toBeInTheDocument();
    expect(screen.queryByText("Food & Dining")).not.toBeInTheDocument();
    expect(screen.queryByText("Debt Payments")).not.toBeInTheDocument();
  });

  it("filters a needs-review row's Select by the row's own sign", () => {
    renderPanel({
      preview: preview([
        row({
          line: 8,
          amount: "3500.00",
          category: "Other Expenses",
          category_source: "fallback",
          bank_category: null,
    bucket: null,
    leg: null,
    leg_partner_line: null,
    source_id: null,
        }),
      ]),
    });
    fireEvent.click(
      screen.getByRole("combobox", { name: "Category for line 8" }),
    );
    // Positive amount → income row → only income categories.
    expect(screen.getByText("Other Income")).toBeInTheDocument();
    expect(screen.queryByText("Food & Dining")).not.toBeInTheDocument();
  });

  it("offers a sign-agnostic category (Refund) in both sign lists (§12.7c)", () => {
    const refund: Category = {
      id: 5,
      name: "Refund",
      description: "Refunds, credits and reversals",
      is_income: false,
      sign_agnostic: true,
      parent_category: null,
      usage_count: 0,
    };
    renderPanel({ categories: [...CATEGORIES, refund] });
    fireEvent.click(
      screen.getByRole("combobox", { name: "Category for line 1" }),
    );
    // Payment row: Refund is offered alongside the payment categories.
    expect(screen.getByText("Refund")).toBeInTheDocument();
    expect(screen.getByText("Food & Dining")).toBeInTheDocument();
  });

  it("disables the typed-create input while busy", () => {
    renderPanel({ busy: true });
    expect(screen.getByLabelText(/Create as/)).toBeDisabled();
  });
});

describe("within-import sanity", () => {
  it("scopes text queries inside a group block", () => {
    renderPanel();
    const block = screen
      .getByText(/New "Merchandise" · 1 row\(s\) · payment/)
      .closest(".space-y-2") as HTMLElement;
    expect(
      within(block).getByRole("button", { name: "Create category" }),
    ).toBeInTheDocument();
    expect(
      within(block).getByRole("combobox", { name: "Category for line 1" }),
    ).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------
// §12.7y-next: the AI suggestion card
// ---------------------------------------------------------------------------

function suggestion(
  overrides: Partial<AiCategorySuggestion> = {},
): AiCategorySuggestion {
  return {
    pattern: "some unrulled merchant",
    category: "Merchandise",
    create_category: true,
    is_income: false,
    examples: ["SOME UNRULLED MERCHANT"],
    reason: "It is a merchant.",
    ...overrides,
  };
}

describe("CategoryMappingPanel — AI suggestions (§12.7y-next)", () => {
  it("renders nothing when there is no suggest callback and no decisions", () => {
    const source = preview([
      row({ category_source: "bank", bank_category: "Insurance" }),
    ]);
    const { container } = render(
      <CategoryMappingPanel
        preview={source}
        categories={CATEGORIES}
        overrides={{}}
        onOverride={vi.fn()}
        onCreateCategory={vi.fn(() => Promise.resolve())}
        onMapAlias={vi.fn(() => Promise.resolve())}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the AI card whenever an onSuggest callback exists", () => {
    renderPanel({ onSuggest: vi.fn(() => Promise.resolve({ suggestions: [], error: "" })) });
    expect(screen.getByText("AI category suggestions")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Ask the AI" }),
    ).toBeInTheDocument();
  });

  it("calls onSuggest and renders the proposals with examples + reason", async () => {
    const onSuggest = vi.fn(() =>
      Promise.resolve({
        suggestions: [suggestion()],
        error: "",
      }),
    );
    renderPanel({ onSuggest });
    fireEvent.click(screen.getByRole("button", { name: "Ask the AI" }));
    await waitFor(() => {
      expect(onSuggest).toHaveBeenCalledTimes(1);
    });
    expect(
      await screen.findByText(
        '"some unrulled merchant" → Merchandise · payment (new category)',
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("SOME UNRULLED MERCHANT")).toBeInTheDocument();
    expect(screen.getByText("It is a merchant.")).toBeInTheDocument();
  });

  it("shows the fail-safe error inline and the empty answer hint", async () => {
    renderPanel({
      onSuggest: vi.fn(() =>
        Promise.resolve({
          suggestions: [],
          error: "Fail-safe: LLM_HOST is not configured",
        }),
      ),
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask the AI" }));
    expect(
      await screen.findByText(/Fail-safe: LLM_HOST is not configured/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/no unruled families worth proposing/),
    ).toBeInTheDocument();
  });

  it("calls onAcceptSuggestion with the proposal from the Accept button", async () => {
    const onAcceptSuggestion = vi.fn(() => Promise.resolve());
    renderPanel({
      onSuggest: vi.fn(() =>
        Promise.resolve({ suggestions: [suggestion()], error: "" }),
      ),
      onAcceptSuggestion,
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask the AI" }));
    const accept = await screen.findByRole("button", { name: "Accept" });
    fireEvent.click(accept);
    await waitFor(() => {
      expect(onAcceptSuggestion).toHaveBeenCalledWith(
        expect.objectContaining({ pattern: "some unrulled merchant" }),
      );
    });
  });

  it("renders the inline destructive alert when a callback rejects", async () => {
    renderPanel({
      onSuggest: vi.fn(() => Promise.reject(new Error("suggest boom"))),
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask the AI" }));
    await waitFor(() => {
      expect(screen.getByText("Category decision failed")).toBeInTheDocument();
      expect(screen.getByText("suggest boom")).toBeInTheDocument();
    });
  });

  it("disables Ask the AI while busy", () => {
    renderPanel({
      onSuggest: vi.fn(() => Promise.resolve({ suggestions: [], error: "" })),
      busy: true,
    });
    expect(
      screen.getByRole("button", { name: "Ask the AI" }),
    ).toBeDisabled();
  });
});