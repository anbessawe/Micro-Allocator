import { describe, expect, it } from "vitest";

import type { BankingForecastCurve } from "@/types";

import {
  balanceAsOfCopy,
  balanceCurveSeries,
  combinedMonthAxis,
  debtSummaryCopy,
  loanLabel,
  paddedSeriesValues,
  recordedBalanceCount,
} from "./banking";

function curve(
  id: number,
  label: string,
  history: [string, string][],
  projection: [string, string][],
): BankingForecastCurve {
  return {
    account: {
      id,
      institution: "Bank",
      kind: "checking",
      account_number: "",
      label,
      is_asset: true,
      interest_rate_percent: null,
      lender: "",
      loan_number: "",
      notes: "",
      transaction_count: history.length,
      created_at: "2026-01-01T00:00:00",
      updated_at: "2026-01-01T00:00:00",
    },
    history: history.map(([month, balance]) => ({ month, balance })),
    projection: projection.map(([month, balance]) => ({ month, balance })),
    average_monthly_net: "0.00",
    latest_balance: history.length > 0 ? history[history.length - 1][1] : "0.00",
  };
}

describe("balanceCurveSeries", () => {
  it("flattens curves into series and drops empty ones", () => {
    const series = balanceCurveSeries([
      curve(1, "BOA Checking", [["2026-01", "100.00"]], [["2026-02", "200.00"]]),
      curve(2, "Empty", [], []),
    ]);
    expect(series).toHaveLength(1);
    expect(series[0].key).toBe("account_1");
    expect(series[0].label).toBe("BOA Checking");
    expect(series[0].months).toEqual(["2026-01"]);
    expect(series[0].history).toEqual(["100.00"]);
    expect(series[0].projection).toEqual(["200.00"]);
    expect(series[0].projectionMonths).toEqual(["2026-02"]);
  });
});

describe("combinedMonthAxis", () => {
  it("unions and sorts the month labels", () => {
    const series = balanceCurveSeries([
      curve(1, "A", [["2026-02", "1.00"]], [["2026-03", "2.00"]]),
      curve(2, "B", [["2026-01", "3.00"]], [["2026-04", "4.00"]]),
    ]);
    const axis = combinedMonthAxis(series);
    expect(axis.months).toEqual(["2026-01", "2026-02", "2026-03", "2026-04"]);
    expect(axis.historyLength).toBe(1);
  });

  it("returns an empty axis for no series", () => {
    const axis = combinedMonthAxis([]);
    expect(axis.months).toEqual([]);
    expect(axis.historyLength).toBe(0);
  });
});

describe("paddedSeriesValues", () => {
  it("pads history and projection values onto the combined axis", () => {
    const series = balanceCurveSeries([
      curve(1, "A", [["2026-01", "10.00"], ["2026-02", "20.00"]], [["2026-03", "30.00"]]),
      curve(2, "B", [["2026-02", "5.00"]], []),
    ]);
    const axis = combinedMonthAxis(series);
    const padded = paddedSeriesValues(series, axis);
    expect(padded[0].values).toEqual(["10.00", "20.00", "30.00"]);
    expect(padded[1].values).toEqual([null, "5.00", null]);
  });
});

describe("debtSummaryCopy", () => {
  it('returns "" with no loans', () => {
    expect(
      debtSummaryCopy({
        loans: [],
        total_balance: "0.00",
        total_monthly_payment: "0.00",
        loan_count: 0,
      }),
    ).toBe("");
  });

  it("summarizes one and many loans", () => {
    expect(
      debtSummaryCopy({
        loans: [],
        total_balance: "210000.00",
        total_monthly_payment: "1850.00",
        loan_count: 1,
      }),
    ).toBe("1 loan · 210000.00 remaining · 1850.00/mo");
    expect(
      debtSummaryCopy({
        loans: [],
        total_balance: "360000.00",
        total_monthly_payment: "3250.00",
        loan_count: 2,
      }),
    ).toBe("2 loans · 360000.00 remaining · 3250.00/mo");
  });
});

describe("loanLabel", () => {
  it("joins lender and loan number", () => {
    expect(loanLabel("NFCU", "8050512014")).toBe("NFCU 8050512014");
    expect(loanLabel(" NewRez ", " 0580112914 ")).toBe("NewRez 0580112914");
  });

  it("falls back when both are blank", () => {
    expect(loanLabel("", "")).toBe("Mortgage");
    expect(loanLabel("  ", " ")).toBe("Mortgage");
  });

  it("handles a missing loan number", () => {
    expect(loanLabel("NFCU", "")).toBe("NFCU");
  });
});

describe("balanceAsOfCopy", () => {
  it("returns the caption for a dated balance", () => {
    expect(balanceAsOfCopy("1234.56", "2026-12-01")).toBe(
      "Balance 1234.56 · as of 2026-12-01",
    );
  });

  it("flags a missing date on a recorded balance", () => {
    expect(balanceAsOfCopy("1234.56", null)).toBe(
      "Balance 1234.56 · no date recorded",
    );
  });

  it("returns empty for an unrecorded balance", () => {
    expect(balanceAsOfCopy(null, null)).toBe("");
    expect(balanceAsOfCopy(null, "2026-12-01")).toBe("");
  });
});

describe("recordedBalanceCount", () => {
  it("counts only the rows carrying a balance", () => {
    expect(
      recordedBalanceCount([
        { account_id: 1, label: "A", institution: "Bank", kind: "checking", balance: "100.00", balance_as_of: "2026-12-01" },
        { account_id: 2, label: "B", institution: "Bank", kind: "checking", balance: null, balance_as_of: null },
        { account_id: 3, label: "C", institution: "Bank", kind: "checking", balance: "-50.00", balance_as_of: "2026-12-02" },
      ]),
    ).toBe(2);
    expect(recordedBalanceCount([])).toBe(0);
  });
});