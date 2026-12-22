import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BankingForecastTab } from "@/pages/banking/BankingForecastTab";
import { api } from "@/lib/api";
import type {
  BankingForecastCurve,
  BankingForecastResponse,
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

function accountCurve(overrides: Partial<BankingForecastCurve> = {}): BankingForecastCurve {
  return {
    account: {
      id: 1,
      institution: "Bank of America",
      kind: "checking",
      account_number: "",
      label: "BOA Checking",
      is_asset: true,
      interest_rate_percent: null,
      lender: "",
      loan_number: "",
      notes: "",
      transaction_count: 2,
      created_at: "2026-01-01T00:00:00",
      updated_at: "2026-01-01T00:00:00",
    },
    history: [
      { month: "2026-01", balance: "1000.00" },
      { month: "2026-02", balance: "600.00" },
    ],
    projection: [{ month: "2026-03", balance: "900.00" }],
    average_monthly_net: "300.00",
    latest_balance: "600.00",
    ...overrides,
  };
}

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

const FORECAST: BankingForecastResponse = {
  months: 12,
  projection_months: 3,
  curves: [accountCurve()],
};

/**
 * ``api.get`` stub: per-path resolved payloads, or a rejected promise when
 * the stubbed value is an Error.
 */
function stubApiGet(overrides: Record<string, unknown> = {}) {
  const responses: Record<string, unknown> = {
    "/api/accounts/forecast": FORECAST,
    "/api/accounts/debt-summary": {
      loans: [
        {
          statement: statement(),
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
        },
      ],
      total_balance: "210000.00",
      total_monthly_payment: "1850.00",
      loan_count: 1,
      total_original_balance: "0.00",
      total_paid_to_date_principal: "0.00",
      total_paid_to_date_interest: "0.00",
    },
    "/api/documents/mortgage-statements": [statement()],
    ...overrides,
  };
  vi.mocked(api.get).mockImplementation(((path: string) =>
    responses[path] instanceof Error
      ? Promise.reject(responses[path])
      : Promise.resolve(responses[path])) as typeof api.get);
}

describe("BankingForecastTab", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders the balance-curve card and the debt/planner cards", async () => {
    stubApiGet();
    render(<BankingForecastTab />);

    await waitFor(
      () => {
        expect(
          screen.getByText("Balance curves by account"),
        ).toBeInTheDocument();
        expect(
          screen.getByRole("img", {
            name: "Per-account balance history and projection chart",
          }),
        ).toBeInTheDocument();
        // The account label appears in both the curve table and the chart
        // legend; assert it renders somewhere.
        expect(screen.getAllByText("BOA Checking").length).toBeGreaterThan(0);
        // D13 combined debt summary + the per-loan planner both mount.
        expect(screen.getByText("Debt summary")).toBeInTheDocument();
        expect(screen.getByText("NFCU 8050512014")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );

    expect(api.get).toHaveBeenCalledWith("/api/accounts/forecast");
    expect(api.get).toHaveBeenCalledWith("/api/accounts/debt-summary");
    expect(api.get).toHaveBeenCalledWith("/api/documents/mortgage-statements");
  });

  it("shows the empty state without bound transactions", async () => {
    stubApiGet({
      "/api/accounts/forecast": { months: 12, projection_months: 3, curves: [] },
    });
    render(<BankingForecastTab />);

    await waitFor(
      () => {
        expect(screen.getByText("No bound transactions yet")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // The debt summary + planner are forecast-only; they stay hidden.
    expect(screen.queryByText("Debt summary")).not.toBeInTheDocument();
  });

  it("shows the error state when the forecast fails", async () => {
    stubApiGet({ "/api/accounts/forecast": new Error("Forecast blew up") });
    render(<BankingForecastTab />);

    await waitFor(() => {
      expect(screen.getByText("Something went wrong")).toBeInTheDocument();
    });
    expect(screen.getByText("Forecast blew up")).toBeInTheDocument();
  });
});