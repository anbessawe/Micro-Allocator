import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import { PaymentsReportTab } from "@/pages/payments/PaymentsReportTab";
import { api } from "@/lib/api";
import type { PaymentReport } from "@/types";

// Radix Select calls ``scrollIntoView`` on the hovered item; jsdom does not
// implement it. Stub it once on Element.prototype for the whole file.
Element.prototype.scrollIntoView = function scrollIntoView() {};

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

/** The §12.7zh production shape: January payments with two catchall rows. */
const REPORT: PaymentReport = {
  period_start: "2026-01-01T00:00:00",
  period_end: "2026-01-31T00:00:00",
  total_payments: "979.44",
  payments_by_category: { Groceries: "361.13", "Other Expenses": "86.96" },
  payment_percentages: { Groceries: "36.87", "Other Expenses": "8.88" },
  child_support_paid: "0.00",
  mortgage_paid: "0.00",
  monthly: [{ month: "2026-01", payments: "979.44" }],
  transactions: [
    {
      id: 1,
      date: "2026-01-05T00:00:00",
      description: "PUBLIX #1777",
      amount: "-20.29",
      category: "Groceries",
      subcategory: "",
      is_child_support: false,
      source: "Statement",
      notes: "",
      account_id: 22,
      source_id: null,
    },
  ],
  uncategorized_count: 2,
  uncategorized_amount: "86.96",
};

function stubApiGet(report: PaymentReport) {
  vi.mocked(api.get).mockImplementation(((path: string) => {
    if (path.startsWith("/api/payments/report")) return Promise.resolve(report);
    if (path.startsWith("/api/payments/budget-status")) {
      return Promise.resolve({ rows: [], months: 3, total_target: "0.00", total_actual: "0.00" });
    }
    if (path === "/api/tracker/categories") {
      return Promise.resolve([
        { id: 1, name: "Groceries", description: "", is_income: false },
        { id: 2, name: "Transfers", description: "", is_income: false },
      ]);
    }
    return Promise.resolve([]);
  }) as typeof api.get);
}

function renderTab() {
  return render(
    <MemoryRouter>
      <PaymentsReportTab />
    </MemoryRouter>,
  );
}

describe("PaymentsReportTab", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("surfaces the catchall rows instead of a row-count filler (§12.7zh)", async () => {
    stubApiGet(REPORT);
    renderTab();

    await waitFor(
      () => {
        expect(screen.getByText("Uncategorized rows")).toBeInTheDocument();
        expect(screen.getByText(/2 row\(s\) sit in a catchall category/)).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // The redundant "Payment transactions" count card is gone; the grid
    // card keeps that title, so exactly one occurrence remains and the
    // catchall card carries the actionable signal instead.
    expect(screen.getAllByText("Payment transactions")).toHaveLength(1);
    expect(screen.getByText("$86.96 in catchall categories")).toBeInTheDocument();
    expect(screen.getByText("Total payments")).toBeInTheDocument();
  });

  it("hides the callout when every row is deliberate", async () => {
    const clean: PaymentReport = {
      ...REPORT,
      uncategorized_count: 0,
      uncategorized_amount: "0.00",
    };
    stubApiGet(clean);
    renderTab();

    await waitFor(
      () => {
        expect(screen.getByText("Uncategorized rows")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(screen.queryByText(/sit in a catchall category/)).toBeNull();
    expect(
      screen.getByText(/Every row has a deliberate category/),
    ).toBeInTheDocument();
  });

  it("renders the error state when the report fails", async () => {
    vi.mocked(api.get).mockImplementation(((path: string) =>
      path.startsWith("/api/payments/report")
        ? Promise.reject(new Error("Payments blew up"))
        : path.startsWith("/api/payments/budget-status")
          ? Promise.resolve({ rows: [], months: 3, total_target: "0.00", total_actual: "0.00" })
          : Promise.resolve([])) as typeof api.get);
    renderTab();

    await waitFor(() => {
      expect(screen.getByText("Payments blew up")).toBeInTheDocument();
    });
  });

  it("migrated transaction grid: select + bulk-apply PUTs every selected row (§12.7zn)", async () => {
    const twoRows: PaymentReport = {
      ...REPORT,
      transactions: [
        REPORT.transactions[0],
        {
          ...REPORT.transactions[0],
          id: 2,
          description: "SHELLPOINT MORTGAGE",
          category: "Other Expenses",
          amount: "-2629.90",
        },
      ],
      uncategorized_count: 1,
    };
    stubApiGet(twoRows);
    vi.mocked(api.put).mockResolvedValue({ id: 2 } as never);
    renderTab();

    await waitFor(() => {
      expect(screen.getByText("PUBLIX #1777")).toBeInTheDocument();
    });
    // The selection column is present on the editable grid.
    fireEvent.click(screen.getByLabelText("Select all rows"));
    expect(screen.getByText("2 of 2 selected")).toBeInTheDocument();
    // Bulk-apply category → Transfers: one PUT per selected row.
    fireEvent.click(screen.getByLabelText("Apply Category to selected"));
    fireEvent.click(screen.getAllByText("Transfers").at(-1) as HTMLElement);
    await waitFor(() => {
      expect(api.put).toHaveBeenCalledTimes(2);
    });
    expect(vi.mocked(api.put).mock.calls[0]?.[0]).toBe(
      "/api/tracker/transactions/1",
    );
    expect(vi.mocked(api.put).mock.calls[1]?.[0]).toBe(
      "/api/tracker/transactions/2",
    );
    // The PUT body carries the full-row TransactionUpdate with the new category.
    const body = vi.mocked(api.put).mock.calls[0]?.[1] as { category: string };
    expect(body.category).toBe("Transfers");
  });

  it("migrated transaction grid: in-cell Category dropdown commits one PUT (§12.7zn)", async () => {
    stubApiGet(REPORT);
    vi.mocked(api.put).mockResolvedValue({ id: 1 } as never);
    renderTab();

    await waitFor(() => {
      expect(screen.getByText("PUBLIX #1777")).toBeInTheDocument();
    });
    // Cell index 3 = Category: index 0 is the selection checkbox cell and
    // index 1 is Date. (The monthly-series table above uses role=gridcell,
    // so scope the query to the rows that carry the selection checkbox.)
    const dataRow = screen
      .getAllByRole("row")
      .find((row) => within(row).queryAllByLabelText(/Select row/).length === 1) as HTMLElement;
    const categoryCell = within(dataRow)
      .getAllByRole("cell")[3] as HTMLElement;
    // §12.7zr: the pencil opens the editor (a bare cell click no longer does).
    fireEvent.click(
      within(categoryCell).getByRole("button", { name: /Edit Category/ }),
    );
    fireEvent.click(screen.getByLabelText("Edit Category"));
    fireEvent.click(screen.getAllByText("Transfers").at(-1) as HTMLElement);
    await waitFor(() => {
      expect(api.put).toHaveBeenCalledTimes(1);
    });
    expect(vi.mocked(api.put).mock.calls[0]?.[0]).toBe(
      "/api/tracker/transactions/1",
    );
  });
});