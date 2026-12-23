import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import { BankingSettingsTab } from "@/pages/banking/BankingSettingsTab";
import { api } from "@/lib/api";
import type { Account } from "@/types";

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

// Radix Select calls ``scrollIntoView`` on the hovered item; jsdom does not
// implement it. Stub it once on Element.prototype for the whole file.
Element.prototype.scrollIntoView = function scrollIntoView() {};

/**
 * §12.7zh: the settings tab renders the merchant-rules summary, whose
 * "Manage rules" is a router ``Link`` — every render needs a router.
 */
function renderTab() {
  return render(
    <MemoryRouter>
      <BankingSettingsTab />
    </MemoryRouter>,
  );
}

const ACCOUNT: Account = {
  id: 5,
  institution: "Capital One",
  kind: "credit_card",
  account_number: "6132",
  label: "Capital One Card 6132",
  display_name: "",
  is_asset: false,
  interest_rate_percent: null,
  lender: "",
  loan_number: "",
  notes: "",
  transaction_count: 0,
  created_at: "2026-12-22T00:00:00Z",
  updated_at: "2026-12-22T00:00:00Z",
};

/**
 * ``api.get`` stub: per-path resolved payloads. The settings tab fetches
 * accounts + import batches (BindBatchesCard) + merchant-rule categories
 * (§12.7v embed) — anything unstubbed resolves to an empty list.
 */
function stubApiGet() {
  const responses: Record<string, unknown> = {
    "/api/accounts": { accounts: [ACCOUNT] },
    "/api/imports/batches": [],
    "/api/tracker/categories": [
      {
        id: 1,
        name: "Food & Dining",
        description: "Groceries, restaurants",
        is_income: false,
        parent_category: null,
        usage_count: 0,
      },
    ],
    "/api/imports/rules": [],
  };
  vi.mocked(api.get).mockImplementation(((path: string) =>
    Promise.resolve(responses[path])) as typeof api.get);
}

describe("BankingSettingsTab", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    stubApiGet();
  });

  it("renders the accounts list and the compact rules summary (§12.7zh)", async () => {
    renderTab();

    await waitFor(
      () => {
        expect(screen.getByText("Capital One Card 6132")).toBeInTheDocument();
        expect(screen.getByText("Merchant rules")).toBeInTheDocument();
        expect(screen.getByText(/No rules yet/)).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // §12.7zh: the summary fetches only the rule count — rule authoring
    // (and its category list) lives in Imports → Rules.
    expect(api.get).toHaveBeenCalledWith("/api/imports/rules");
    expect(api.get).not.toHaveBeenCalledWith("/api/tracker/categories");
  });

  it("opens the edit dialog from an account row's Edit button", async () => {
    renderTab();

    await waitFor(
      () => {
        expect(screen.getByText("Capital One Card 6132")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Edit Capital One Card 6132" }),
    );

    // §12.7v: the dialog carries the full identity — the Type select is
    // editable now, plus the asset switch and the loan/notes fields.
    await waitFor(() => {
      expect(screen.getByRole("dialog", { name: "Edit Capital One Card 6132" })).toBeInTheDocument();
    });
    const dialog = screen.getByRole("dialog", {
      name: "Edit Capital One Card 6132",
    });
    expect(within(dialog).getByLabelText(/^Institution/i)).toHaveValue("Capital One");
    expect(within(dialog).getByLabelText(/Counts as asset/i)).toBeInTheDocument();
    expect(within(dialog).getByLabelText(/Lender/i)).toBeInTheDocument();
    expect(within(dialog).getByLabelText(/Notes/i)).toBeInTheDocument();
  });

  it("re-types an account through the dialog's Type select (§12.7v)", async () => {
    renderTab();

    await waitFor(
      () => {
        expect(screen.getByText("Capital One Card 6132")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Edit Capital One Card 6132" }),
    );
    await waitFor(() => {
      expect(
        screen.getByRole("dialog", { name: "Edit Capital One Card 6132" }),
      ).toBeInTheDocument();
    });

    const dialog = screen.getByRole("dialog", {
      name: "Edit Capital One Card 6132",
    });
    fireEvent.click(within(dialog).getByLabelText(/^Type/i));
    fireEvent.click(await screen.findByRole("option", { name: "Checking" }));
    fireEvent.click(within(dialog).getByRole("button", { name: /Save changes/i }));

    await waitFor(() => {
      expect(api.put).toHaveBeenCalledWith(
        "/api/accounts/5",
        expect.objectContaining({ kind: "checking" }),
      );
    });
    // The dialog closes and the accounts list refetches.
    await waitFor(() => {
      expect(
        screen.queryByRole("dialog", { name: "Edit Capital One Card 6132" }),
      ).toBeNull();
    });
    expect(api.get).toHaveBeenCalledWith("/api/accounts");
  });
});