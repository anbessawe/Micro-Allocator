import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import { IncomesReportTab } from "@/pages/incomes/IncomesReportTab";
import { api } from "@/lib/api";
import type { IncomeReport } from "@/types";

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

/** The §12.7zh production shape: 3,444.49 of January income, 1,444.49
 *  of it with no bound source. */
const REPORT: IncomeReport = {
  period_start: "2026-01-01T00:00:00",
  period_end: "2026-01-31T00:00:00",
  total_income: "3444.49",
  income_by_category: { "Other Income": "3444.49" },
  income_percentages: { "Other Income": "100.00" },
  monthly: [{ month: "2026-01", income: "3444.49" }],
  transactions: [
    {
      id: 1,
      date: "2026-01-02T00:00:00",
      description: "Zelle rent",
      amount: "2000.00",
      category: "Other Income",
      subcategory: "",
      is_child_support: false,
      source: "Statement",
      notes: "",
      account_id: 21,
      source_id: 3,
    },
    {
      id: 2,
      date: "2026-01-18T00:00:00",
      description: "PAYMENT FROM CHK 5110",
      amount: "1444.49",
      category: "Other Income",
      subcategory: "",
      is_child_support: false,
      source: "Statement",
      notes: "",
      account_id: 22,
      source_id: null,
    },
  ],
  allocations_by_transaction: {},
  unassigned_income: "1444.49",
  unassigned_count: 1,
  bound_source_count: 1,
};

function stubApiGet(report: IncomeReport) {
  vi.mocked(api.get).mockImplementation(((path: string) => {
    if (path.startsWith("/api/incomes/report")) return Promise.resolve(report);
    // §12.7zl: the per-source monthly trend chart's fetch.
    if (path.startsWith("/api/incomes/sources/monthly")) {
      return Promise.resolve({
        period_start: "2026-01-01T00:00:00",
        period_end: "2026-01-31T00:00:00",
        months: ["2026-01"],
        sources: [
          {
            source: "House Rental",
            months: [{ month: "2026-01", amount: "2000.00" }],
            total: "2000.00",
          },
          {
            source: "Unassigned",
            months: [{ month: "2026-01", amount: "1444.49" }],
            total: "1444.49",
          },
        ],
      });
    }
    if (path.startsWith("/api/incomes/waterfall")) {
      return Promise.resolve({
        period_start: "2026-01-01T00:00:00",
        period_end: "2026-01-31T00:00:00",
        net_deposits: report.total_income,
        allocated: "0.00",
        unallocated: report.total_income,
        by_source: [
          { source: "House Rental", amount: "2000.00" },
          { source: "Unassigned", amount: "1444.49" },
        ],
        by_allocation: [],
        w2_baseline: null,
        w2_issuer: "",
        w2_year: null,
        deposits_vs_gross: null,
      });
    }
    if (path === "/api/tracker/categories") return Promise.resolve([]);
    return Promise.resolve([]);
  }) as typeof api.get);
}

function renderTab() {
  return render(
    <MemoryRouter>
      <IncomesReportTab />
    </MemoryRouter>,
  );
}

describe("IncomesReportTab", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows ONE total (the waterfall's) and flags the unassigned income (§12.7zh)", async () => {
    stubApiGet(REPORT);
    renderTab();

    await waitFor(
      () => {
        expect(screen.getByText("Net deposits")).toBeInTheDocument();
        expect(screen.getAllByText("$3,444.49").length).toBeGreaterThan(0);
      },
      { timeout: 4000 },
    );
    // §12.7zh: the redundant "Total income" StatCard is gone — the
    // waterfall's Net deposits is the single total.
    expect(screen.queryByText("Total income")).toBeNull();
    // The actionable callout names the unassigned amount and row count.
    expect(screen.getByText("$1,444.49 has no income source")).toBeInTheDocument();
    expect(screen.getByText(/1 row\(s\) sit in the waterfall's/)).toBeInTheDocument();
    // The stat trio carries the source-coverage picture instead.
    expect(screen.getByText("Bound sources")).toBeInTheDocument();
    expect(screen.getByText("Unassigned income")).toBeInTheDocument();
    // §12.7zl: the per-source trend chart renders the source curves.
    expect(
      screen.getByRole("img", { name: "Income per source by month" }),
    ).toBeInTheDocument();
    // The source name appears in the waterfall grid AND the chart legend.
    expect(
      screen.getAllByText("House Rental").length,
    ).toBeGreaterThan(0);
  });

  it("hides the callout when every row has a source", async () => {
    const assigned: IncomeReport = {
      ...REPORT,
      unassigned_income: "0.00",
      unassigned_count: 0,
      bound_source_count: 2,
    };
    stubApiGet(assigned);
    renderTab();

    await waitFor(
      () => {
        expect(screen.getByText("Bound sources")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(screen.queryByText(/has no income source/)).toBeNull();
  });

  it("renders the error state when the report fails", async () => {
    vi.mocked(api.get).mockImplementation(((path: string) =>
      path.startsWith("/api/incomes/report")
        ? Promise.reject(new Error("Income blew up"))
        : path.startsWith("/api/incomes/sources/monthly")
          ? Promise.resolve({
              period_start: "2026-01-01T00:00:00",
              period_end: "2026-01-31T00:00:00",
              months: ["2026-01"],
              sources: [],
            })
          : path.startsWith("/api/incomes/waterfall")
          ? Promise.resolve({
              period_start: "2026-01-01T00:00:00",
              period_end: "2026-01-31T00:00:00",
              net_deposits: "0.00",
              allocated: "0.00",
              unallocated: "0.00",
              by_source: [],
              by_allocation: [],
              w2_baseline: null,
              w2_issuer: "",
              w2_year: null,
              deposits_vs_gross: null,
            })
          : Promise.resolve([])) as typeof api.get);
    renderTab();

    await waitFor(() => {
      expect(screen.getByText("Income blew up")).toBeInTheDocument();
    });
  });
});