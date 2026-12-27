import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BankingPage } from "@/pages/BankingPage";
import { api } from "@/lib/api";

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

/**
 * §12.7zxk: the Banking section's four tabs — the all-transactions view
 * is its OWN tab (report / transactions / forecast / settings), not a
 * card on the report. The /banking/transactions route renders the
 * full-page grid; the default route stays the report.
 */

/** The stubbed endpoints the report tab fetches (a rejected Error = fail). */
function stubApiGet(overrides: Record<string, unknown> = {}) {
  const responses: Record<string, unknown> = {
    "/api/accounts": {
      accounts: [
        {
          id: 1,
          institution: "Bank of America",
          kind: "checking",
          account_number: "334028955110",
          label: "BOA Checking",
          is_asset: true,
          interest_rate_percent: null,
          lender: "",
          loan_number: "",
          notes: "",
          transaction_count: 0,
          created_at: "2026-01-01T00:00:00",
          updated_at: "2026-01-01T00:00:00",
        },
      ],
    },
    "/api/accounts/reconciliation": {
      deposits: [],
      missing_deposit_count: 0,
      transfers: [],
      loans: [],
      flagged_transfer_count: 0,
      status: "ok",
    },
    "/api/accounts/transfers": { transfers: [], total_transfers: "0.00", transfer_count: 0 },
    "/api/accounts/transfers/monthly": { months: [], total_transfers: "0.00" },
    "/api/tracker/transactions": [
      {
        id: 1,
        date: "2026-12-20T00:00:00",
        description: "PUBLIX #1777",
        amount: "-20.29",
        category: "Groceries",
        subcategory: "",
        is_child_support: false,
        source: "Statement",
        notes: "",
        account_id: 1,
        source_id: null,
        bucket: "payment",
      },
    ],
    "/api/tracker/categories": [
      { id: 1, name: "Groceries", description: "", is_income: false },
    ],
    ...overrides,
  };
  vi.mocked(api.get).mockImplementation(((path: string) =>
    responses[path] instanceof Error
      ? Promise.reject(responses[path])
      : Promise.resolve(responses[path])) as typeof api.get);
}

function renderAt(path: string) {
  // The page reads the tab from the route params — mount it on a Route
  // (as LoansPage.test does) so useParams sees the entry path.
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/banking/:tab?" element={<BankingPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("BankingPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("defaults to the report tab and offers the transactions tab (§12.7zxk)", async () => {
    stubApiGet();
    renderAt("/banking");

    await waitFor(() => {
      expect(screen.getByText("Accounts by type")).toBeInTheDocument();
    });
    // The tab strip carries the new Transactions trigger.
    const strip = screen.getByRole("tablist", { name: "banking views" });
    expect(withinTab(strip, "Transactions")).not.toBeNull();
  });

  it("renders the full-page all-transactions grid on /banking/transactions", async () => {
    stubApiGet();
    renderAt("/banking/transactions");

    // The grid + the view tabs render; the report's cards do not.
    await waitFor(() => {
      expect(screen.getByText("PUBLIX #1777")).toBeInTheDocument();
      expect(
        screen.getByRole("button", { name: "All (1)" }),
      ).toBeInTheDocument();
    });
    expect(screen.queryByText("Accounts by type")).toBeNull();
    // The grid asks the API for the full ledger + the derivation inputs.
    expect(api.get).toHaveBeenCalledWith("/api/tracker/transactions");
    expect(api.get).toHaveBeenCalledWith("/api/tracker/categories");
  });

  it("falls back to the report tab for an unknown tab value", async () => {
    stubApiGet();
    renderAt("/banking/nope");

    await waitFor(() => {
      expect(screen.getByText("Accounts by type")).toBeInTheDocument();
    });
  });
});

/** Query the tablist's trigger by its accessible name (null when absent). */
function withinTab(strip: HTMLElement, name: string): HTMLElement | null {
  return Array.from(strip.querySelectorAll('[role="tab"]')).find(
    (trigger) => trigger.textContent?.trim() === name,
  ) as HTMLElement | null;
}