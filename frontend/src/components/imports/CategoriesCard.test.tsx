import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CategoriesCard } from "@/components/imports/CategoriesCard";
import { api } from "@/lib/api";
import type { Category } from "@/types";

vi.mock("@/lib/api", () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
    download: vi.fn(),
  },
  login: vi.fn(),
  logout: vi.fn(),
}));

const CATEGORIES: Category[] = [
  {
    id: 1,
    name: "Food & Dining",
    description: "Groceries, restaurants",
    is_income: false,
    parent_category: null,
    // The backend's usage_count already sums transactions + merchant rules
    // + recurring entries by exact name — the card renders it as-is.
    usage_count: 3,
  },
  {
    id: 2,
    name: "Uncategorized",
    description: "Rows that haven't been categorized yet",
    is_income: false,
    parent_category: null,
    usage_count: 0,
  },
  {
    id: 3,
    name: "Housing",
    description: "Rent and utilities",
    is_income: false,
    parent_category: null,
    usage_count: 0,
  },
  {
    id: 4,
    name: "Salary",
    description: "Primary employment income",
    is_income: true,
    parent_category: null,
    usage_count: 0,
  },
  {
    id: 5,
    name: "Refund",
    description: "Refunds, credits and reversals (money back into the card)",
    is_income: true,
    sign_agnostic: true,
    parent_category: null,
    usage_count: 0,
  },
];

function renderCard(
  categories: Category[] = CATEGORIES,
  onDeleted = vi.fn(),
): { onDeleted: ReturnType<typeof vi.fn> } {
  render(<CategoriesCard categories={categories} onDeleted={onDeleted} />);
  return { onDeleted };
}

/** The row <li> for a category name. */
function rowFor(name: string): HTMLElement {
  const heading = screen.getByText(new RegExp(`^${name}`));
  const row = heading.closest("li");
  if (row === null) throw new Error(`No category row for ${name}`);
  return row as HTMLElement;
}

function deleteButtons(): HTMLElement[] {
  return screen.getAllByRole("button", { name: /^Delete "/i });
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("CategoriesCard — list rendering", () => {
  it("lists the categories with their usage lines", () => {
    renderCard();
    expect(screen.getByText("Categories")).toBeInTheDocument();
    // The backend usage_count (3) renders directly.
    expect(rowFor("Food & Dining").textContent).toContain("3 rows");
    expect(rowFor("Uncategorized").textContent).toContain("Unused");
    expect(rowFor("Housing").textContent).toContain("Unused");
    expect(rowFor("Salary").textContent).toContain("· income ·");
  });

  it("labels a sign-agnostic category (Refund) as income (§12.7c)", () => {
    renderCard();
    // A refund is money back INTO the card — income-side even though the
    // export may sign it negative. The description also contains "Refund"
    // ("money back into the card"), so scope the heading query to the row
    // paragraph instead of the bare text.
    const rows = screen.getAllByText(/^Refund/);
    const heading = rows.find((element) => element.tagName === "P");
    expect(heading).toBeDefined();
    const row = heading?.closest("li");
    expect(row?.textContent).toContain("· income ·");
  });

  it("shows the empty state when there are no categories", () => {
    renderCard([]);
    expect(screen.getByText("No categories")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Categories are seeded automatically; they appear here once loaded.",
      ),
    ).toBeInTheDocument();
  });
});

describe("CategoriesCard — delete flow", () => {
  it("opens the inline confirm with the replacement pre-filled to Uncategorized", async () => {
    const { onDeleted } = renderCard();
    fireEvent.click(deleteButtons()[0] as HTMLElement);
    const row = rowFor("Food & Dining");
    await waitFor(() => {
      expect(row.textContent).toContain("3 rows use this category");
    });
    const trigger = within(row).getByRole("combobox", {
      name: 'Replacement for "Food & Dining"',
    });
    expect(trigger).toHaveTextContent("Uncategorized");
    expect(onDeleted).not.toHaveBeenCalled();
  });

  it("confirms the delete with the replacement body and calls onDeleted", async () => {
    const { onDeleted } = renderCard();
    vi.mocked(api.delete).mockResolvedValue({
      deleted: true,
      moved: 3,
      replacement: "Housing",
    });
    fireEvent.click(deleteButtons()[0] as HTMLElement);
    const row = rowFor("Food & Dining");
    await waitFor(() => {
      expect(
        within(row).getByRole("combobox", {
          name: 'Replacement for "Food & Dining"',
        }),
      ).toBeInTheDocument();
    });
    // Pick a different replacement than the pre-filled default. The opened
    // listbox portal also contains the "Housing" category row, so scope the
    // item lookup to the listbox.
    fireEvent.click(
      within(row).getByRole("combobox", {
        name: 'Replacement for "Food & Dining"',
      }),
    );
    fireEvent.click(screen.getByRole("option", { name: "Housing" }));
    fireEvent.click(
      within(row).getByRole("button", { name: /Delete "Food & Dining"/i }),
    );

    await waitFor(() => {
      expect(api.delete).toHaveBeenCalledWith("/api/tracker/categories/1", {
        replacement: "Housing",
      });
    });
    expect(onDeleted).toHaveBeenCalledTimes(1);
  });

  it("cancel closes the confirm without an api call", async () => {
    renderCard();
    fireEvent.click(deleteButtons()[0] as HTMLElement);
    const row = rowFor("Food & Dining");
    await waitFor(() => {
      expect(
        within(row).getByRole("button", { name: /^Cancel$/i }),
      ).toBeInTheDocument();
    });
    fireEvent.click(within(row).getByRole("button", { name: /^Cancel$/i }));
    await waitFor(() => {
      expect(
        within(rowFor("Food & Dining")).queryByRole("button", {
          name: /^Cancel$/i,
        }),
      ).not.toBeInTheDocument();
    });
    expect(api.delete).not.toHaveBeenCalled();
  });

  it("surfaces a 404 in the inline destructive alert", async () => {
    const { onDeleted } = renderCard();
    vi.mocked(api.delete).mockRejectedValue(
      Object.assign(new Error("Category not found"), {
        name: "ApiError",
        status: 404,
      }),
    );
    fireEvent.click(deleteButtons()[0] as HTMLElement);
    const row = rowFor("Food & Dining");
    await waitFor(() => {
      expect(
        within(row).getByRole("button", { name: /Delete "Food & Dining"/i }),
      ).toBeInTheDocument();
    });
    fireEvent.click(
      within(row).getByRole("button", { name: /Delete "Food & Dining"/i }),
    );
    await waitFor(() => {
      expect(screen.getByText("Could not delete category")).toBeInTheDocument();
    });
    expect(screen.getByText("Category not found")).toBeInTheDocument();
    expect(onDeleted).not.toHaveBeenCalled();
  });
});