import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DebtSummaryCard } from "@/components/banking/DebtSummaryCard";
import { api } from "@/lib/api";
import type { DebtSummaryResponse, MortgageStatement } from "@/types";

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

function statement(overrides: Partial<MortgageStatement> = {}): MortgageStatement {
  return {
    id: 1,
    lender: "NFCU",
    loan_number: "8050512014",
    statement_date: "2026-11-01",
    due_day: 1,
    total_payment: "1850.00",
    principal: "700.00",
    interest: "1071.88",
    escrow: "78.12",
    remaining_balance: "210000.00",
    interest_rate_percent: "6.125",
    source_sha256: "a".repeat(64),
    created_at: "2026-12-01T00:00:00",
    ...overrides,
  };
}

function summary(overrides: Partial<DebtSummaryResponse> = {}): DebtSummaryResponse {
  return {
    loans: [
      {
        statement: statement(),
        remaining_balance: "210000.00",
        monthly_payment: "1850.00",
        interest_rate_percent: "6.125",
      },
      {
        statement: statement({
          id: 2,
          lender: "NewRez",
          loan_number: "0580112914",
          interest_rate_percent: "5.5",
          remaining_balance: "150000.00",
          total_payment: "1400.00",
        }),
        remaining_balance: "150000.00",
        monthly_payment: "1400.00",
        interest_rate_percent: "5.5",
      },
    ],
    total_balance: "360000.00",
    total_monthly_payment: "3250.00",
    loan_count: 2,
    ...overrides,
  };
}

describe("DebtSummaryCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders the per-loan cards and the combined totals (D13)", async () => {
    vi.mocked(api.get).mockResolvedValue(summary());
    render(<DebtSummaryCard />);

    await waitFor(
      () => {
        expect(screen.getByText("Debt summary")).toBeInTheDocument();
        expect(screen.getByText("NFCU 8050512014")).toBeInTheDocument();
        expect(screen.getByText("NewRez 0580112914")).toBeInTheDocument();
        expect(screen.getByText("2 loans · 360000.00 remaining · 3250.00/mo")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );

    expect(api.get).toHaveBeenCalledWith("/api/accounts/debt-summary");
  });

  it("shows the empty state without loans", async () => {
    vi.mocked(api.get).mockResolvedValue(
      summary({ loans: [], total_balance: "0.00", total_monthly_payment: "0.00", loan_count: 0 }),
    );
    render(<DebtSummaryCard />);

    await waitFor(
      () => {
        expect(screen.getByText("No loans yet")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
  });

  it("shows the error state when the fetch fails", async () => {
    vi.mocked(api.get).mockRejectedValue(new Error("Debt summary blew up"));
    render(<DebtSummaryCard />);

    await waitFor(() => {
      expect(screen.getByText("Something went wrong")).toBeInTheDocument();
    });
    expect(screen.getByText("Debt summary blew up")).toBeInTheDocument();
  });

  it("marks a loan with no balance and no payment as incomplete", async () => {
    vi.mocked(api.get).mockResolvedValue(
      summary({
        loans: [
          {
            statement: statement({
              id: 3,
              lender: "Mystery",
              loan_number: "",
              remaining_balance: null,
              total_payment: null,
              interest_rate_percent: null,
            }),
            remaining_balance: null,
            monthly_payment: null,
            interest_rate_percent: null,
          },
        ],
        total_balance: "0.00",
        total_monthly_payment: "0.00",
        loan_count: 0,
      }),
    );
    render(<DebtSummaryCard />);

    await waitFor(
      () => {
        expect(screen.getByText("Incomplete")).toBeInTheDocument();
        expect(screen.getByText("Mystery")).toBeInTheDocument();
        expect(screen.getAllByText("Unknown").length).toBeGreaterThanOrEqual(3);
      },
      { timeout: 4000 },
    );
  });
});