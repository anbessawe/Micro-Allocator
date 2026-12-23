import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { IncomeWaterfallCard } from "@/components/incomes/IncomeWaterfallCard";
import type { PeriodRange } from "@/components/common/PeriodPicker";
import { api } from "@/lib/api";
import type { IncomeWaterfallResponse } from "@/types";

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

/** A trailing-days preset — the card must fetch ``?days=30`` for it. */
const PRESET: PeriodRange = { kind: "preset", days: 30 };
const PRESET_PATH = "/api/incomes/waterfall?days=30";
/** An explicit range — the card must fetch ``?start=…&end=…`` for it. */
const RANGE: PeriodRange = { kind: "range", start: "2026-01-01", end: "2026-01-31" };
const RANGE_PATH = "/api/incomes/waterfall?start=2026-01-01&end=2026-01-31";

const WATERFALL: IncomeWaterfallResponse = {
  period_start: "2026-09-22T00:00:00",
  period_end: "2026-12-21T00:00:00",
  net_deposits: "5100.00",
  allocated: "1700.00",
  unallocated: "3400.00",
  by_source: [
    { source: "ACME Corp", amount: "5000.00" },
    { source: "Unassigned", amount: "100.00" },
  ],
  by_allocation: [
    { allocation: "401k", amount: "500.00" },
    { allocation: "Taxes", amount: "1200.00" },
  ],
  w2_baseline: null,
  w2_issuer: "",
  w2_year: null,
  deposits_vs_gross: null,
};

function stubApiGet(overrides: Record<string, unknown> = {}) {
  const responses: Record<string, unknown> = {
    "/api/incomes/waterfall?days=90": WATERFALL,
    ...overrides,
  };
  vi.mocked(api.get).mockImplementation(((path: string) =>
    responses[path] instanceof Error
      ? Promise.reject(responses[path])
      : Promise.resolve(responses[path])) as typeof api.get);
}

describe("IncomeWaterfallCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders the waterfall, breakdowns and the W-2 placeholder", async () => {
    stubApiGet({ [PRESET_PATH]: WATERFALL });
    render(<IncomeWaterfallCard period={PRESET} />);

    await waitFor(() => {
      expect(
        screen.getByText("Gross-to-net waterfall"),
      ).toBeInTheDocument();
    });
    // The ag-grid rows render after the grid's initial layout; under
    // parallel-suite load that can exceed the default waitFor timeout,
    // so give the row-content assertions their own generous window.
    await waitFor(
      () => {
        expect(screen.getByText("ACME Corp")).toBeInTheDocument();
        expect(screen.getByText("Unassigned")).toBeInTheDocument();
        expect(screen.getByText("401k")).toBeInTheDocument();
        expect(screen.getByText("Taxes")).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    // D5/D12: the W-2 variance is a placeholder until a W-2 exists.
    expect(screen.getByText("W-2 baseline pending")).toBeInTheDocument();

    expect(api.get).toHaveBeenCalledWith(PRESET_PATH);
  });

  it("fetches the page's explicit custom range (§waterfall-period)", async () => {
    stubApiGet({ [RANGE_PATH]: WATERFALL });
    render(<IncomeWaterfallCard period={RANGE} />);

    await waitFor(() => {
      expect(
        screen.getByText("Gross-to-net waterfall"),
      ).toBeInTheDocument();
    });
    expect(api.get).toHaveBeenCalledWith(RANGE_PATH);
  });

  it("renders the W-2 baseline badge and variance when a W-2 exists", async () => {
    stubApiGet({
      [PRESET_PATH]: {
        ...WATERFALL,
        w2_baseline: "90000.00",
        w2_issuer: "ACME CORP",
        w2_year: 2026,
        deposits_vs_gross: "-85000.00",
      },
    });
    render(<IncomeWaterfallCard period={PRESET} />);

    await waitFor(() => {
      expect(
        screen.getByText(/W-2 2026 · ACME CORP/),
      ).toBeInTheDocument();
      expect(screen.getByText("-85000.00")).toBeInTheDocument();
    });
    expect(
      screen.queryByText("W-2 baseline pending"),
    ).not.toBeInTheDocument();
  });

  it("shows the error state when the fetch fails", async () => {
    stubApiGet({ [PRESET_PATH]: new Error("Waterfall blew up") });
    render(<IncomeWaterfallCard period={PRESET} />);

    await waitFor(() => {
      expect(screen.getByText("Waterfall blew up")).toBeInTheDocument();
    });
  });
});