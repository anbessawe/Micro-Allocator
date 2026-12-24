import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import { OverallReportTab } from "@/pages/overall/OverallReportTab";
import { api } from "@/lib/api";
import type { OverallReport } from "@/types";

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

/** The §12.7zh production shape: real bank cash, no investments yet. */
const REPORT: OverallReport = {
  period_start: "2026-01-01T00:00:00",
  period_end: "2026-01-31T23:59:59",
  total_income: "3444.49",
  total_payments: "979.44",
  net_cash_flow: "2465.05",
  total_resources: "3444.49",
  free_cash_flow: "2465.05",
  savings_rate: "71.57",
  health_score: 72,
  savings_target_percent: "20.00",
  investment_value: "0.00",
  investment_principal: "0.00",
  investment_unrealized: "0.00",
  investment_tax_escrow: "0.00",
  safe_to_pocket: "0.00",
  investment_contributions: "0.00",
  investment_payouts: "0.00",
  net_worth: "2465.05",
  cash_balance: "2597.22",
  net_worth_incl_cash: "5062.27",
  child_support_paid: "0.00",
  mortgage_paid: "0.00",
  income_by_category: { "Other Income": "3444.49" },
  income_percentages: { "Other Income": "100.00" },
  payments_by_category: { Groceries: "361.13" },
  payment_percentages: { Groceries: "36.87" },
  monthly_cash_flow: [
    { month: "2026-01", income: "3444.49", payments: "979.44", net: "2465.05" },
  ],
  recent_ledger: [],
  scorecard_verdict: "GREEN LIGHT",
  scorecard_exit_signal: null,
  mode: "paper",
  paused: false,
  price_warnings: [],
};

/** The page mounts with ``thisMonthRange`` — resolve whatever it fetches. */
function stubRangeAware(report: OverallReport) {
  vi.mocked(api.get).mockImplementation(((path: string) => {
    if (path.startsWith("/api/overall/report")) return Promise.resolve(report);
    // §12.7zl: the stacked category-spend chart's fetch.
    if (path.startsWith("/api/overall/category-monthly")) {
      return Promise.resolve({
        period_start: "2026-01-01T00:00:00",
        period_end: "2026-01-31T23:59:59",
        months: ["2026-01"],
        categories: [
          {
            category: "Groceries",
            months: [{ month: "2026-01", amount: "361.13" }],
            total: "361.13",
          },
        ],
      });
    }
    // The alerts feed is the only other fetch the tab makes.
    if (path.startsWith("/api/alerts")) {
      return Promise.resolve({ as_of: "2026-12-23", alerts: [] });
    }
    return Promise.resolve([]);
  }) as typeof api.get);
}

function renderTab() {
  return render(
    <MemoryRouter>
      <OverallReportTab />
    </MemoryRouter>,
  );
}

describe("OverallReportTab", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("leads with cash-inclusive net worth and surfaces the cash (§12.7zh)", async () => {
    stubRangeAware(REPORT);
    renderTab();

    await waitFor(
      () => {
        expect(screen.getByText("Net worth incl. cash")).toBeInTheDocument();
        expect(screen.getByText("Cash on hand")).toBeInTheDocument();
        expect(screen.getByText("Free cash flow")).toBeInTheDocument();
        expect(screen.getByText("Savings rate")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // The headline carries the cash-inclusive number.
    expect(screen.getByText("$5,062.27")).toBeInTheDocument();
    expect(screen.getAllByText("$2,597.22").length).toBeGreaterThan(0);
    // §12.7zl: the trend charts render — the income-vs-payments curves and
    // the stacked category-spend composition.
    expect(
      screen.getByRole("img", { name: "Income versus payments by month" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("img", { name: "Spending by category over time" }),
    ).toBeInTheDocument();
  });

  it("drops the duplicated income cards the waterfall already shows", async () => {
    stubRangeAware(REPORT);
    renderTab();

    await waitFor(
      () => {
        expect(screen.getByText("Income by category")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // §12.7zh: "Total resources in" and "From income" restated the same
    // number the breakdown already sums to — both are gone.
    expect(screen.queryByText("Total resources in")).toBeNull();
    expect(screen.queryByText("From income")).toBeNull();
    expect(screen.queryByText("From investment payouts")).toBeNull();
    expect(screen.queryByText("Recent investment ledger")).toBeNull();
  });

  it("flags idle cash when the portfolio is empty (§12.7zh)", async () => {
    stubRangeAware(REPORT);
    renderTab();

    await waitFor(
      () => {
        expect(screen.getByText("Needs your attention")).toBeInTheDocument();
        expect(screen.getByText("No investments yet")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(
      screen.getByText(/2,597.22 of cash is idle/),
    ).toBeInTheDocument();
  });

  it("reports a settled period when nothing needs attention", async () => {
    const settled: OverallReport = {
      ...REPORT,
      investment_value: "5000.00",
      investment_principal: "5000.00",
      investment_unrealized: "0.00",
      investment_contributions: "100.00",
      investment_payouts: "0.00",
      net_worth: "5100.00",
      net_worth_incl_cash: "7697.22",
    };
    stubRangeAware(settled);
    renderTab();

    await waitFor(
      () => {
        expect(screen.getByText("Needs your attention")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // Investment activity this period is the one real item.
    expect(screen.getByText("Investment activity this period")).toBeInTheDocument();
  });

  it("shows the quiet state when every card is settled", async () => {
    const quiet: OverallReport = {
      ...REPORT,
      investment_value: "5000.00",
      investment_principal: "5000.00",
      // A positive unrealized gain is not an action item.
      investment_unrealized: "250.00",
      investment_contributions: "0.00",
      investment_payouts: "0.00",
      net_worth: "5250.00",
      net_worth_incl_cash: "7847.22",
    };
    stubRangeAware(quiet);
    renderTab();

    // The settled banner replaces the "Needs your attention" card entirely.
    await waitFor(
      () => {
        expect(screen.getByText(/Everything is settled/)).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(screen.queryByText("Needs your attention")).toBeNull();
  });

  it("renders the error state when the report fails", async () => {
    vi.mocked(api.get).mockImplementation(((path: string) =>
      path.startsWith("/api/overall/report")
        ? Promise.reject(new Error("Report blew up"))
        : path.startsWith("/api/alerts")
          ? Promise.resolve({ as_of: "2026-12-23", alerts: [] })
          : Promise.resolve([])) as typeof api.get);
    renderTab();

    await waitFor(() => {
      expect(screen.getByText("Report blew up")).toBeInTheDocument();
    });
  });
});