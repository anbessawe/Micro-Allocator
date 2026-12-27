import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { MortgageSummaryCard } from "@/components/mortgage/MortgageSummaryCard";
import type { MortgageStatement, MortgageSuggestion } from "@/types";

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

vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

import { api } from "@/lib/api";

const STATEMENT: MortgageStatement = {
  id: 9,
  lender: "NEWREZ LLC",
  loan_number: "0580112914",
  statement_date: "2026-12-05",
  due_day: 1,
  total_payment: "1721.52",
  principal: "607.09",
  interest: "384.91",
  escrow: "729.52",
  remaining_balance: "123169.96",
  interest_rate_percent: "3.7500",
  source_sha256: "c947f003199512bb8d5b3e2820bcd700f1d7dd1059a461af265cdc7bcf9ca6c7",
  created_at: "2026-12-23T09:45:25.598045Z",
};

const SUGGESTION: MortgageSuggestion = {
  kind: "payment",
  description: "NEWREZ LLC mortgage",
  category: "Mortgage",
  amount: "1721.52",
  start_date: "2026-12-05",
  duration_months: 0,
  cadence: "monthly",
  notes: "",
};

function mockFetch(statements: MortgageStatement[]) {
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    if (path === "/api/documents/mortgage-statements") {
      return statements as never;
    }
    if (path === `/api/documents/mortgage-statements/${STATEMENT.id}/schedule-suggestion`) {
      return SUGGESTION as never;
    }
    throw new Error(`unexpected GET ${path}`);
  });
}

describe("MortgageSummaryCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows the empty state when nothing is committed", async () => {
    mockFetch([]);
    render(<MortgageSummaryCard />);
    await waitFor(() =>
      expect(screen.getByText("No mortgage statements yet")).toBeInTheDocument(),
    );
  });

  it("renders the latest statement's split and its audit caption", async () => {
    mockFetch([STATEMENT]);
    render(<MortgageSummaryCard />);
    await waitFor(() =>
      expect(screen.getByText("NEWREZ LLC")).toBeInTheDocument(),
    );
    expect(screen.getByText("$1,721.52")).toBeInTheDocument();
    expect(screen.getByText(/Audit row/)).toBeInTheDocument();
  });

  it("§12.7zxk: renders the statement's captured payment history", async () => {
    // Both prod mortgage statements carry a past-payment breakdown (§slice
    // A captured it into mortgage_statement_payments + the list endpoint's
    // ``payments``), but the mortgage data views never rendered it.
    mockFetch([
      {
        ...STATEMENT,
        payments: [
          {
            payment_date: "2026-11-01",
            principal_and_interest: "607.09",
            escrow: "729.52",
            total: "1336.61",
            ytd_interest: "4200.00",
          },
          {
            payment_date: "2026-12-01",
            principal_and_interest: "609.10",
            escrow: "729.52",
            total: "1338.62",
            ytd_interest: "4809.10",
          },
        ],
      },
    ]);
    render(<MortgageSummaryCard />);
    await waitFor(() =>
      expect(screen.getByText("Payment history")).toBeInTheDocument(),
    );
    // The money cells render via formatMoney (decimal strings, display only).
    expect(screen.getByText("$1,336.61")).toBeInTheDocument();
    expect(screen.getByText("$1,338.62")).toBeInTheDocument();
    expect(screen.getByText("$4,809.10")).toBeInTheDocument();
  });

  it("§12.7zxk: shows no history table when the statement carries none", async () => {
    // An older commit (or a statement that prints no history section) —
    // the table hides itself, no "—" filler rows.
    mockFetch([STATEMENT]);
    render(<MortgageSummaryCard />);
    await waitFor(() =>
      expect(screen.getByText("NEWREZ LLC")).toBeInTheDocument(),
    );
    expect(screen.queryByText("Payment history")).toBeNull();
  });

  it("§12.7zg: Delete removes the statement row through the new endpoint", async () => {
    mockFetch([STATEMENT]);
    vi.mocked(api.delete).mockResolvedValue({ deleted: true });
    render(<MortgageSummaryCard />);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /Delete/ }),
      ).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: /^Delete$/ }));
    await waitFor(() =>
      expect(api.delete).toHaveBeenCalledWith(
        "/api/documents/mortgage-statements/9",
      ),
    );
  });

  it("the Delete button shows its busy copy while deleting", async () => {
    mockFetch([STATEMENT]);
    let release: () => void = () => {};
    vi.mocked(api.delete).mockImplementation(
      () =>
        new Promise((resolve) => {
          release = () => resolve({ deleted: true } as never);
        }),
    );
    render(<MortgageSummaryCard />);
    const button = await screen.findByRole("button", { name: /^Delete$/ });
    fireEvent.click(button);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /Deleting…/ }),
      ).toBeInTheDocument(),
    );
    release();
  });

  it("seeds the monthly schedule from the statement", async () => {
    mockFetch([STATEMENT]);
    vi.mocked(api.post).mockResolvedValue({ id: 1 } as never);
    render(<MortgageSummaryCard onScheduleSeeded={vi.fn()} />);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /Seed monthly schedule/ }),
      ).toBeInTheDocument(),
    );
    fireEvent.click(
      screen.getByRole("button", { name: /Seed monthly schedule/ }),
    );
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith("/api/tracker/recurring", {
        kind: "payment",
        description: "NEWREZ LLC mortgage",
        category: "Mortgage",
        amount: "1721.52",
        start_date: "2026-12-05",
        duration_months: 0,
        cadence: "monthly",
        notes: "",
      }),
    );
  });
});