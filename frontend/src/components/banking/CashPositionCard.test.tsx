import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CashPositionCard } from "@/components/banking/CashPositionCard";
import { api } from "@/lib/api";
import type { CashPositionResponse } from "@/types";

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

const CASH: CashPositionResponse = {
  rows: [
    {
      account_id: 1,
      label: "NFCU Checking",
      institution: "Navy Federal",
      kind: "checking",
      balance: "4200.00",
      balance_as_of: "2026-12-15",
    },
    {
      account_id: 2,
      label: "Membership Savings",
      institution: "Navy Federal",
      kind: "savings",
      balance: null,
      balance_as_of: null,
    },
  ],
  total: "4200.00",
  suggested_starting_cash: "4200.00",
};

describe("CashPositionCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders the recorded total, the suggestion and the per-account rows", async () => {
    vi.mocked(api.get).mockResolvedValue(CASH);
    render(<CashPositionCard />);

    expect(await screen.findByText("Recorded cash")).toBeInTheDocument();
    // The total appears on the stat card AND the account row.
    expect(screen.getAllByText("$4,200.00").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("Suggested starting cash")).toBeInTheDocument();
    expect(screen.getByText("1 of 2 asset accounts")).toBeInTheDocument();
    expect(screen.getByText("NFCU Checking · Navy Federal")).toBeInTheDocument();
    expect(screen.getByText("Membership Savings · Navy Federal")).toBeInTheDocument();
    expect(screen.getByText("Not recorded")).toBeInTheDocument();
    expect(screen.getByText("Unrecorded")).toBeInTheDocument();
  });

  it("shows the empty state when no asset accounts exist", async () => {
    vi.mocked(api.get).mockResolvedValue({
      rows: [],
      total: "0.00",
      suggested_starting_cash: "0.00",
    });
    render(<CashPositionCard />);

    expect(
      await screen.findByText("No asset accounts yet"),
    ).toBeInTheDocument();
  });

  it("warns when no balances are recorded yet", async () => {
    vi.mocked(api.get).mockResolvedValue({
      rows: [
        {
          account_id: 1,
          label: "NFCU Checking",
          institution: "Navy Federal",
          kind: "checking",
          balance: null,
          balance_as_of: null,
        },
      ],
      total: "0.00",
      suggested_starting_cash: "0.00",
    });
    render(<CashPositionCard />);

    expect(await screen.findByText("No balances recorded")).toBeInTheDocument();
  });

  it("surfaces the error state with a retry", async () => {
    vi.mocked(api.get).mockRejectedValue(new Error("boom"));
    render(<CashPositionCard />);

    expect(await screen.findByText("boom")).toBeInTheDocument();
  });

  it("reloads the cash position on the Refresh button", async () => {
    vi.mocked(api.get).mockResolvedValue(CASH);
    render(<CashPositionCard />);

    await waitFor(() => expect(api.get).toHaveBeenCalled());
    const firstCalls = vi.mocked(api.get).mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() =>
      expect(vi.mocked(api.get).mock.calls.length).toBeGreaterThan(firstCalls),
    );
  });
});