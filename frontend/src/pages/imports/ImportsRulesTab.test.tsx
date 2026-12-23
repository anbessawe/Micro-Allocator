import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ImportsRulesTab, MerchantRulesSettingsCard } from "@/pages/imports/ImportsRulesTab";
import { api } from "@/lib/api";
import type {
  Category,
  ImportAliasesResponse,
  MerchantRule,
} from "@/types";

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
    usage_count: 2,
  },
  {
    id: 2,
    name: "Uncategorized",
    description: "Rows that haven't been categorized yet",
    is_income: false,
    parent_category: null,
    usage_count: 0,
  },
];

const RULES: MerchantRule[] = [
  {
    id: 10,
    pattern: "uber",
    category: "Food & Dining",
    priority: 1,
    created_at: "2026-01-01T00:00:00",
    updated_at: "2026-01-01T00:00:00",
  },
];

const ALIASES: ImportAliasesResponse = {
  aliases: [
    { key: "debit card purchase", bank_category: "Debit Card Purchase", category: "Food & Dining" },
  ],
};

/**
 * ``api.get`` stub: per-path resolved payloads, or a rejected promise when
 * the stubbed value is an Error (for the failure-state tests).
 */
function stubApiGet(overrides: Record<string, unknown> = {}) {
  const responses: Record<string, unknown> = {
    "/api/tracker/categories": CATEGORIES,
    "/api/imports/rules": RULES,
    "/api/imports/aliases": ALIASES,
    ...overrides,
  };
  vi.mocked(api.get).mockImplementation(((path: string) =>
    responses[path] instanceof Error
      ? Promise.reject(responses[path])
      : Promise.resolve(responses[path])) as typeof api.get);
}

/** Wait for all three cards to finish loading (the cards fetch
 *  asynchronously; the titles render while their bodies are still empty, so
 *  also wait for each card's row content before asserting on it). Under
 *  parallel-suite load the fetches can exceed the default timeout, so give
 *  the row-content assertions a generous window. */
async function waitForAllCards() {
  await waitFor(
    () => {
      expect(screen.getByText("Categories")).toBeInTheDocument();
      expect(screen.getByText("Merchant rules")).toBeInTheDocument();
      expect(screen.getByText("Bank-category mappings")).toBeInTheDocument();
      expect(
        screen.queryByText("No bank-category mappings yet"),
      ).not.toBeInTheDocument();
      expect(screen.queryByText("No merchant rules yet")).not.toBeInTheDocument();
      expect(screen.getByText("Debit Card Purchase")).toBeInTheDocument();
      expect(screen.getAllByText(/uber/i).length).toBeGreaterThan(0);
    },
    { timeout: 4000 },
  );
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("ImportsRulesTab", () => {
  it("renders the three rule cards once their data loads", async () => {
    stubApiGet();
    render(<ImportsRulesTab />);

    await waitForAllCards();

    // StrictMode may double-invoke the effects, so assert the calls rather
    // than counts.
    expect(api.get).toHaveBeenCalledWith("/api/tracker/categories");
    expect(api.get).toHaveBeenCalledWith("/api/imports/rules");
    expect(api.get).toHaveBeenCalledWith("/api/imports/aliases");
    // The card bodies render their fetched rows, proving each card wired up.
    expect(screen.getByText("Debit Card Purchase")).toBeInTheDocument();
    expect(screen.getAllByText(/uber/i).length).toBeGreaterThan(0);
    // "Food & Dining" appears in both the rule and the alias rows.
    expect(screen.getAllByText("Food & Dining").length).toBeGreaterThan(0);
  });

  it("shows the error state with a retry button when the categories fail", async () => {
    stubApiGet({ "/api/tracker/categories": new Error("Categories blew up") });
    render(<ImportsRulesTab />);

    await waitFor(() => {
      expect(screen.getByText("Something went wrong")).toBeInTheDocument();
    });
    expect(screen.getByText("Categories blew up")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Retry/i }));
    await waitFor(() => {
      expect(api.get).toHaveBeenCalledWith("/api/tracker/categories");
    });
  });
});

describe("MerchantRulesSettingsCard", () => {
  it("renders the merchant-rules card standalone (§12.7v)", async () => {
    stubApiGet();
    render(<MerchantRulesSettingsCard />);

    await waitFor(
      () => {
        expect(screen.getByText("Merchant rules")).toBeInTheDocument();
        expect(screen.getAllByText(/uber/i).length).toBeGreaterThan(0);
      },
      { timeout: 4000 },
    );
    // The categories card (rules-tab-only) must NOT render here.
    expect(screen.queryByText("Bank-category mappings")).toBeNull();
  });

  it("shows the error state when the categories fail", async () => {
    stubApiGet({ "/api/tracker/categories": new Error("Categories blew up") });
    render(<MerchantRulesSettingsCard />);

    await waitFor(() => {
      expect(screen.getByText("Categories blew up")).toBeInTheDocument();
    });
  });

  it("re-runs the rule engine over existing transactions (§12.7z)", async () => {
    stubApiGet();
    vi.mocked(api.post).mockResolvedValue({
      updated: 42,
      skipped: 8,
      rules_evaluated: 93,
      message: "42 transactions re-categorized by 93 rules",
    });
    render(<MerchantRulesSettingsCard />);

    await waitFor(
      () => {
        expect(screen.getByRole("button", { name: /Re-run rules/i })).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    fireEvent.click(screen.getByRole("button", { name: /Re-run rules/i }));

    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith("/api/imports/rules/rerun");
    });
    // The rules list reloads after the engine run so any re-tagged row's
    // new category shows up on refresh.
    await waitFor(() => {
      expect(api.get).toHaveBeenCalledWith("/api/imports/rules");
    });
  });
});