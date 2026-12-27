import { describe, expect, it } from "vitest";

import {
  isValidExtraPrincipal,
  plannerPointRows,
  plannerSummaryCopy,
} from "./mortgage";
import type { MortgagePlannerResponse } from "@/types";

function result(overrides: Partial<MortgagePlannerResponse> = {}): MortgagePlannerResponse {
  return {
    statement: {
      id: 1,
      lender: "TEST BANK",
      loan_number: "PL-1",
      statement_date: "2026-01-01",
      due_day: null,
      total_payment: "1199.10",
      principal: "199.10",
      interest: "1000.00",
      escrow: "0.00",
      remaining_balance: "200000.00",
      interest_rate_percent: "6.0000",
      maturity_date: null,
      source_sha256: "d".repeat(64),
      created_at: "2026-01-01T00:00:00Z",
    },
    monthly_rate_percent: "0.005000000000",
    scheduled_payment: "1199.10",
    extra_principal: "0.00",
    months: 400,
    paid_off: true,
    payoff_month: "2056-01",
    total_interest: "232265.74",
    total_principal: "200000.00",
    points: [
      {
        month: "2026-01",
        interest: "1000.00",
        principal: "199.10",
        extra: "0.00",
        balance: "199800.90",
        paid_off: false,
      },
    ],
    warnings: [],
    ...overrides,
  };
}

describe("plannerSummaryCopy", () => {
  it("names the payoff month for a paid-off loan", () => {
    const copy = plannerSummaryCopy(result());
    expect(copy.paidOff).toBe(true);
    expect(copy.headline).toBe("Paid off in 2056-01 (1 month(s)).");
  });

  it("reports the horizon for an unfinished loan", () => {
    const copy = plannerSummaryCopy(
      result({ paid_off: false, payoff_month: null, months: 12 }),
    );
    expect(copy.paidOff).toBe(false);
    expect(copy.headline).toBe("Not paid off within the 12-month horizon.");
  });
});

describe("plannerPointRows", () => {
  it("flattens the points into grid rows in order", () => {
    const rows = plannerPointRows(result());
    expect(rows).toEqual([
      {
        month: "2026-01",
        interest: "1000.00",
        principal: "199.10",
        extra: "0.00",
        balance: "199800.90",
      },
    ]);
  });
});

describe("isValidExtraPrincipal", () => {
  it("accepts empty (no extra) and non-negative decimals", () => {
    expect(isValidExtraPrincipal("")).toBe(true);
    expect(isValidExtraPrincipal("200.00")).toBe(true);
    expect(isValidExtraPrincipal("0")).toBe(true);
    expect(isValidExtraPrincipal(" 150.5 ")).toBe(true);
  });

  it("rejects negatives and over-precise amounts", () => {
    expect(isValidExtraPrincipal("-5.00")).toBe(false);
    expect(isValidExtraPrincipal("1.234")).toBe(false);
    expect(isValidExtraPrincipal("abc")).toBe(false);
  });
});