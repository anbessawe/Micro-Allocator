import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { InvestAdviceCard } from "@/components/investments/InvestAdviceCard";
import { api } from "@/lib/api";
import type {
  AccountsResponse,
  InvestAdvice,
  InvestTransferResult,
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

const ADVICE: InvestAdvice = {
  projection_month: "2027-01",
  current_cash: "8000.00",
  balances: [
    {
      account_id: 1,
      label: "EveryDay Checking",
      institution: "Navy Federal",
      kind: "checking",
      balance: "8000.00",
    },
  ],
  scheduled_net: "1500.00",
  projected_month_end_cash: "9500.00",
  emergency_reserve: "5000.00",
  surplus: "4500.00",
  recommended_amount: "4500.00",
  ai_approved: true,
  ai_reason: "The reserve stays intact.",
};

const ACCOUNTS: AccountsResponse = {
  accounts: [
    {
      id: 1,
      institution: "Navy Federal",
      kind: "checking",
      account_number: "7077096985",
      label: "EveryDay Checking",
      is_asset: true,
      interest_rate_percent: null,
      lender: "",
      loan_number: "",
      notes: "",
      balance: "8000.00",
      balance_as_of: "2026-12-15",
      transaction_count: 0,
      created_at: "2026-12-01T00:00:00",
      updated_at: "2026-12-15T00:00:00",
    },
  ],
};

const INVEST_RESULT: InvestTransferResult = {
  transfer_id: 7,
  from_account_id: 1,
  to_account_id: 2,
  amount: "4500.00",
  voo_price: "540.00",
  recorded: true,
  message: "Investment recorded",
};

describe("InvestAdviceCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.get).mockImplementation((path: string) => {
      if (path === "/api/investments/invest-advice") return Promise.resolve(ADVICE);
      if (path === "/api/accounts") return Promise.resolve(ACCOUNTS);
      return Promise.reject(new Error(`unexpected ${path}`));
    });
  });

  it("renders the projection stats, the AI verdict and the action form", async () => {
    render(<InvestAdviceCard />);

    await waitFor(
      () => {
        expect(screen.getByText("Investable cash")).toBeInTheDocument();
        expect(screen.getByText("$8,000.00")).toBeInTheDocument();
        expect(screen.getByText("$9,500.00")).toBeInTheDocument();
        expect(screen.getByText("$4,500.00")).toBeInTheDocument();
        expect(screen.getByText("AI gate approved")).toBeInTheDocument();
        expect(screen.getByText("The reserve stays intact.")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );

    expect(api.get).toHaveBeenCalledWith("/api/investments/invest-advice");
    expect(api.get).toHaveBeenCalledWith("/api/accounts");
  });

  it("shows the nothing-to-invest state when the surplus is zero", async () => {
    vi.mocked(api.get).mockImplementation((path: string) => {
      if (path === "/api/investments/invest-advice") {
        return Promise.resolve({ ...ADVICE, surplus: "0.00", recommended_amount: "0.00", ai_approved: false, ai_reason: "" });
      }
      return Promise.resolve(ACCOUNTS);
    });
    render(<InvestAdviceCard />);

    await waitFor(
      () => {
        expect(screen.getByText("Nothing to invest yet")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(screen.queryByRole("button", { name: "Invest now" })).toBeNull();
  });

  it("shows the empty state when no balances are recorded", async () => {
    vi.mocked(api.get).mockImplementation((path: string) => {
      if (path === "/api/investments/invest-advice") {
        return Promise.resolve({
          ...ADVICE,
          balances: [],
          current_cash: "0.00",
          surplus: "0.00",
          recommended_amount: "0.00",
        });
      }
      return Promise.resolve(ACCOUNTS);
    });
    render(<InvestAdviceCard />);

    await waitFor(
      () => {
        expect(screen.getByText("No balances recorded")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
  });

  it("surfaces the error state with a retry", async () => {
    vi.mocked(api.get).mockRejectedValue(new Error("advisor blew up"));
    render(<InvestAdviceCard />);

    await waitFor(
      () => {
        expect(screen.getByText("Something went wrong")).toBeInTheDocument();
        expect(screen.getByText("advisor blew up")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
  });

  it("posts the invest action with the selected account and amount", async () => {
    vi.mocked(api.post).mockResolvedValue(INVEST_RESULT);
    render(<InvestAdviceCard />);

    await waitFor(() => expect(api.get).toHaveBeenCalled(), { timeout: 4000 });

    fireEvent.change(screen.getByLabelText("From account"), {
      target: { value: "1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Invest now" }));

    await waitFor(
      () => {
        expect(api.post).toHaveBeenCalledWith("/api/investments/invest", {
          amount: "4500.00",
          from_account_id: 1,
        });
      },
      { timeout: 4000 },
    );
  });

  it("warns when no source account is selected", async () => {
    render(<InvestAdviceCard />);

    await waitFor(() => expect(api.get).toHaveBeenCalled(), { timeout: 4000 });
    fireEvent.click(screen.getByRole("button", { name: "Invest now" }));

    await waitFor(
      () => {
        expect(
          screen.getByText("Pick the bank account the money leaves."),
        ).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(api.post).not.toHaveBeenCalled();
  });

  it("shows the AI-did-not-approve warning on a veto", async () => {
    vi.mocked(api.get).mockImplementation((path: string) => {
      if (path === "/api/investments/invest-advice") {
        return Promise.resolve({
          ...ADVICE,
          ai_approved: false,
          ai_reason: "Fail-safe: URLError - connection refused",
        });
      }
      return Promise.resolve(ACCOUNTS);
    });
    render(<InvestAdviceCard />);

    await waitFor(
      () => {
        expect(screen.getByText("AI gate did not approve")).toBeInTheDocument();
        expect(
          screen.getByText("Fail-safe: URLError - connection refused"),
        ).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
  });
});