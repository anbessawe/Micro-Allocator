import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DebtSummaryCard } from "@/components/banking/DebtSummaryCard";
import { api } from "@/lib/api";
import type {
  DebtLoanRow,
  DebtSummaryResponse,
  MortgageStatement,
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
    maturity_date: null,
    source_sha256: "a".repeat(64),
    created_at: "2026-12-01T00:00:00",
    ...overrides,
  };
}

/** Slice C defaults for a single-statement loan row (no history). */
function singleStatementLoan(
  statement: MortgageStatement,
  overrides: Partial<DebtLoanRow> = {},
): DebtLoanRow {
  return {
    statement,
    payments: [],
    activity: [],
    remaining_balance: "210000.00",
    monthly_payment: "1850.00",
    interest_rate_percent: "6.125",
    original_balance: null,
    paid_to_date_principal: "0.00",
    paid_to_date_interest: "0.00",
    interest_remaining: null,
    total_cost_to_date: "0.00",
    statements_on_record: 1,
    payoff_month: null,
    percent_paid: null,
    ...overrides,
  };
}

function summary(overrides: Partial<DebtSummaryResponse> = {}): DebtSummaryResponse {
  return {
    loans: [
      singleStatementLoan(statement()),
      singleStatementLoan(
        statement({
          id: 2,
          lender: "NewRez",
          loan_number: "0580112914",
          interest_rate_percent: "5.5",
          remaining_balance: "150000.00",
          total_payment: "1400.00",
        }),
        {
          remaining_balance: "150000.00",
          monthly_payment: "1400.00",
          interest_rate_percent: "5.5",
        },
      ),
    ],
    total_balance: "360000.00",
    total_monthly_payment: "3250.00",
    loan_count: 2,
    total_original_balance: "0.00",
    total_paid_to_date_principal: "0.00",
    total_paid_to_date_interest: "0.00",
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

  it("renders the paid-to-date block from the statement history (slice C)", async () => {
    vi.mocked(api.get).mockResolvedValue(
      summary({
        loans: [
          singleStatementLoan(statement(), {
            original_balance: "220000.00",
            paid_to_date_principal: "10000.00",
            paid_to_date_interest: "1100.00",
            interest_remaining: "180000.00",
            total_cost_to_date: "11100.00",
            statements_on_record: 2,
            payoff_month: "2045-03",
            percent_paid: "4.5",
          }),
        ],
        total_original_balance: "220000.00",
        total_paid_to_date_principal: "10000.00",
        total_paid_to_date_interest: "1100.00",
      }),
    );
    render(<DebtSummaryCard />);

    await waitFor(
      () => {
        expect(screen.getByText("Paid to date (2 statements)")).toBeInTheDocument();
        // formatMoney renders "$10,000.00" — the paid-interest and
        // original-balance rows likewise.
        expect(screen.getByText("$10,000.00")).toBeInTheDocument();
        expect(screen.getByText("$1,100.00")).toBeInTheDocument();
        expect(
          screen.getByText("10000.00 principal · 1100.00 interest paid · 4.5% of 220000.00"),
        ).toBeInTheDocument();
        expect(
          screen.getByText("On track to pay off 2045-03 · 180000.00 interest remaining"),
        ).toBeInTheDocument();
        expect(screen.getByText("Original balance")).toBeInTheDocument();
        expect(screen.getByText("$220,000.00")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );

    // The progress bar reflects the reconstructed percent.
    const bar = screen.getByRole("progressbar", { name: "Principal paid on NFCU 8050512014" });
    expect(bar).toHaveAttribute("aria-valuenow", "4.5");
  });

  it("omits the payoff estimate when the planner cannot run", async () => {
    vi.mocked(api.get).mockResolvedValue(
      summary({
        loans: [
          singleStatementLoan(statement(), {
            interest_rate_percent: null,
            statements_on_record: 2,
            paid_to_date_principal: "621.88",
            paid_to_date_interest: "1100.00",
            payoff_month: null,
            interest_remaining: null,
          }),
        ],
        total_paid_to_date_principal: "621.88",
        total_paid_to_date_interest: "1100.00",
      }),
    );
    render(<DebtSummaryCard />);

    await waitFor(
      () => {
        expect(screen.getByText("Paid to date (2 statements)")).toBeInTheDocument();
        expect(
          screen.getByText("Payoff estimate needs the interest rate."),
        ).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(screen.queryByText(/On track to pay off/)).not.toBeInTheDocument();
  });

  it("marks a loan with no balance and no payment as incomplete", async () => {
    vi.mocked(api.get).mockResolvedValue(
      summary({
        loans: [
          singleStatementLoan(
            statement({
              id: 3,
              lender: "Mystery",
              loan_number: "",
              remaining_balance: null,
              total_payment: null,
              interest_rate_percent: null,
            }),
            {
              remaining_balance: null,
              monthly_payment: null,
              interest_rate_percent: null,
            },
          ),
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

  it("expands the loan card to show the statement's past-payment history (§12.7zxn/zxo)", async () => {
    // §12.7zxn/zxo: the breakdown table is NOT shown inline — clicking
    // the loan row opens the detailed view (the user's 2026-12-27 ask).
    vi.mocked(api.get).mockResolvedValue(
      summary({
        loans: [
          singleStatementLoan(statement(), {
            payments: [
              {
                payment_date: "2026-11-01",
                principal: "1000.00",
                interest: "300.00",
                escrow: "899.24",
                total: "2686.95",
                ytd_interest: "787.71",
              },
            ],
          }),
          singleStatementLoan(
            statement({
              id: 2,
              lender: "NewRez",
              loan_number: "0580112914",
              interest_rate_percent: "5.5",
              remaining_balance: "150000.00",
              total_payment: "1400.00",
            }),
            {
              remaining_balance: "150000.00",
              monthly_payment: "1400.00",
              interest_rate_percent: "5.5",
            },
          ),
        ],
      }),
    );
    render(<DebtSummaryCard />);

    // Collapsed first: the breakdown is hidden until the user clicks.
    await waitFor(
      () => {
        expect(screen.getByText("NFCU 8050512014")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(screen.queryByText("Past payment breakdown")).not.toBeInTheDocument();

    // Clicking the loan row expands the detail.
    fireEvent.click(screen.getByTestId("loan-toggle-1"));
    await waitFor(
      () => {
        expect(screen.getByText("Past payment breakdown")).toBeInTheDocument();
        expect(screen.getByText("$1,000.00")).toBeInTheDocument();
        // §12.7zvw: the last-month Interest leg renders under the
        // "Paid last month" Interest column.
        expect(screen.getByText("$300.00")).toBeInTheDocument();
        expect(screen.getByText("$899.24")).toBeInTheDocument();
        expect(screen.getByText("$2,686.95")).toBeInTheDocument();
        // The YTD interest figure renders under the YTD Interest column.
        expect(screen.getByText("$787.71")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
  });

  it("renders no history table for a loan without history rows", async () => {
    vi.mocked(api.get).mockResolvedValue(summary());
    render(<DebtSummaryCard />);

    await waitFor(
      () => {
        expect(screen.getByText("NFCU 8050512014")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(screen.queryByText("Past payment breakdown")).not.toBeInTheDocument();
  });
});