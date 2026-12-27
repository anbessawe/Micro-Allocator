import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LoansPage } from "@/pages/LoansPage";
import { api } from "@/lib/api";
import type {
  DebtSummaryResponse,
  MortgageStatement,
  ReconciliationResponse,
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

const DEBT_SUMMARY: DebtSummaryResponse = {
  loans: [
    {
      statement: statement(),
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
    },
  ],
  total_balance: "210000.00",
  total_monthly_payment: "1850.00",
  loan_count: 1,
  total_original_balance: "0.00",
  total_paid_to_date_principal: "0.00",
  total_paid_to_date_interest: "0.00",
};

const RECONCILIATION: ReconciliationResponse = {
  deposits: [],
  missing_deposit_count: 0,
  transfers: [],
  loans: [
    {
      description: "Mortgage payment",
      category: "Mortgage",
      account_label: "BOA Checking",
      account_id: 1,
      expected_monthly: "1850.00",
      matched: 1,
      mismatched: 0,
      unscheduled: 0,
      status: "ok",
    },
  ],
  flagged_transfer_count: 0,
  status: "ok",
};

/**
 * ``api.get`` stub: per-path resolved payloads, or a rejected promise when
 * the stubbed value is an Error.
 */
function stubApiGet(overrides: Record<string, unknown> = {}) {
  const responses: Record<string, unknown> = {
    "/api/accounts/debt-summary": DEBT_SUMMARY,
    "/api/documents/mortgage-statements": [statement()],
    "/api/accounts/reconciliation": RECONCILIATION,
    ...overrides,
  };
  vi.mocked(api.get).mockImplementation(((path: string) =>
    responses[path] instanceof Error
      ? Promise.reject(responses[path])
      : Promise.resolve(responses[path])) as typeof api.get);
}

function renderPage(tab: string) {
  return render(
    <MemoryRouter initialEntries={[`/loans/${tab}`]}>
      <Routes>
        <Route path="/loans/:tab" element={<LoansPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("LoansPage (§12.7zo)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("defaults to the report tab and renders the debt summary", async () => {
    stubApiGet();
    renderPage("report");

    await waitFor(
      () => {
        expect(screen.getByText("Debt summary")).toBeInTheDocument();
        expect(screen.getByText("NFCU 8050512014")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(api.get).toHaveBeenCalledWith("/api/accounts/debt-summary");
  });

  it("renders the forecast tab with the debt summary and payoff planner", async () => {
    stubApiGet();
    renderPage("forecast");

    await waitFor(
      () => {
        expect(screen.getByText("Debt summary")).toBeInTheDocument();
        expect(screen.getByText("Payoff planner")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
  });

  it("renders the settings tab with the statement summary and the loan reconciliation", async () => {
    stubApiGet();
    renderPage("settings");

    await waitFor(
      () => {
        expect(screen.getByText("Latest mortgage statement")).toBeInTheDocument();
        expect(screen.getByText("Loan reconciliation")).toBeInTheDocument();
        expect(screen.getByText("Mortgage payment")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(api.get).toHaveBeenCalledWith("/api/accounts/reconciliation");
  });

  it("falls back to the report tab for an unknown tab value", async () => {
    stubApiGet();
    renderPage("bogus");

    await waitFor(
      () => {
        expect(screen.getByText("Debt summary")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(screen.queryByText("Payoff planner")).not.toBeInTheDocument();
  });
});