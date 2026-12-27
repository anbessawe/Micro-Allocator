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
  maturity_date: "2049-12-01",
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
    // §12.7zxn: the table now renders the paid-last-month / paid-year-to-
    // date paired columns — the YTD figures the extraction used to drop.
    mockFetch([
      {
        ...STATEMENT,
        payments: [
          {
            payment_date: "2026-11-01",
            principal: "607.09",
            interest: "386.80",
            escrow: "729.52",
            total: "1336.61",
            ytd_interest: "4200.00",
          },
          {
            payment_date: "2026-12-01",
            principal: "609.10",
            interest: "409.00",
            escrow: "729.52",
            total: "1338.62",
            ytd_interest: "4809.10",
            ytd_principal: "17935.77",
            ytd_escrow: "8112.90",
            ytd_total: "31016.90",
          },
        ],
      },
    ]);
    render(<MortgageSummaryCard />);
    await waitFor(() =>
      expect(screen.getByText("Past payment breakdown")).toBeInTheDocument(),
    );
    // The money cells render via formatMoney (decimal strings, display only).
    expect(screen.getByText("$1,336.61")).toBeInTheDocument();
    expect(screen.getByText("$1,338.62")).toBeInTheDocument();
    expect(screen.getByText("$4,809.10")).toBeInTheDocument();
    // §12.7zxn: the YTD column figures render too ("you can see the YTD
    // is 17,935.77 and it's ignoring that").
    expect(screen.getByText("$17,935.77")).toBeInTheDocument();
    expect(screen.getByText("$8,112.90")).toBeInTheDocument();
    expect(screen.getByText("$31,016.90")).toBeInTheDocument();
  });

  it("§12.7zxn: renders the four statement sections — amount due, breakdown, account info, activity", async () => {
    mockFetch([
      {
        ...STATEMENT,
        activity: [
          {
            date: "2026-12-01",
            description: "Regular Payment - (Due 12/1/2026)",
            charges: "0.00",
            payments: "1721.50",
          },
        ],
      },
    ]);
    render(<MortgageSummaryCard />);
    await waitFor(() =>
      expect(screen.getByText("Amount due")).toBeInTheDocument(),
    );
    // Section 1 — the amount due rows carry the due fields.
    const dueSection = screen.getByText("Amount due").parentElement;
    expect(dueSection?.textContent).toContain("$1,721.52");
    // Section 3 — the account information (maturity date included).
    expect(screen.getByText("Account information")).toBeInTheDocument();
    const infoSection = screen.getByText("Account information").parentElement;
    expect(infoSection?.textContent).toContain("2049");
    expect(infoSection?.textContent).toContain("$123,169.96");
    // Section 4 — the Transaction Activity ledger.
    expect(screen.getByText("Transaction activity")).toBeInTheDocument();
    expect(
      screen.getByText("Regular Payment - (Due 12/1/2026)"),
    ).toBeInTheDocument();
    expect(screen.getByText("$1,721.50")).toBeInTheDocument();
  });

  it("§12.7zxk: shows no history table when the statement carries none", async () => {
    // An older commit (or a statement that prints no history section) —
    // the table hides itself, no "—" filler rows.
    mockFetch([STATEMENT]);
    render(<MortgageSummaryCard />);
    await waitFor(() =>
      expect(screen.getByText("NEWREZ LLC")).toBeInTheDocument(),
    );
    expect(screen.queryByText("Past payment breakdown")).toBeNull();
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