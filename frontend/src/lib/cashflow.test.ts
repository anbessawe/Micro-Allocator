import { describe, expect, it } from "vitest";

import {
  describeCalendarScope,
  describeLowestBalance,
  lowestBalanceAlert,
} from "@/lib/cashflow";
import type { CashFlowCalendarResponse } from "@/types";

function calendar(
  overrides: Partial<CashFlowCalendarResponse> = {},
): CashFlowCalendarResponse {
  return {
    starting_cash: "0.00",
    months: 3,
    entries: [],
    ending_balance: "0.00",
    lowest_balance: "0.00",
    lowest_balance_date: null,
    assumptions:
      "scheduled recurring + one-time entries only · starting cash $0.00 · no category baselines or surplus sweep",
    ...overrides,
  };
}

describe("describeLowestBalance", () => {
  it("reports the dated low-water mark when one exists", () => {
    const data = calendar({
      lowest_balance: "-500.00",
      lowest_balance_date: "2027-02-15",
    });
    expect(describeLowestBalance(data)).toBe(
      "Lowest point: Feb 15, 2027",
    );
  });

  it("explains the missing date when the balance never dipped", () => {
    const data = calendar({ lowest_balance: "1000.00" });
    expect(describeLowestBalance(data)).toBe(
      "Lowest point: the starting balance (never dipped below it)",
    );
  });
});

describe("lowestBalanceAlert", () => {
  it("returns null when the balance stays at or above zero", () => {
    const data = calendar({
      lowest_balance: "0.00",
      lowest_balance_date: null,
    });
    expect(lowestBalanceAlert(data)).toBeNull();
  });

  it("describes a negative dip with its date", () => {
    const data = calendar({
      lowest_balance: "-1800.00",
      lowest_balance_date: "2027-03-01",
    });
    const message = lowestBalanceAlert(data);
    expect(message).not.toBeNull();
    expect(message).toContain("dips below zero");
    expect(message).toContain("Mar 01, 2027");
  });

  it("falls back to the starting point when no date applies", () => {
    const data = calendar({ lowest_balance: "-1.00" });
    const message = lowestBalanceAlert(data);
    expect(message).not.toBeNull();
    expect(message).toContain("at the start");
  });
});

describe("describeCalendarScope", () => {
  it("pluralizes the month and entry counts correctly", () => {
    expect(describeCalendarScope(calendar({ months: 1 }))).toBe(
      "Next 1 month · 0 scheduled entries · running balance from starting cash",
    );
    expect(describeCalendarScope(calendar({ months: 6 }))).toBe(
      "Next 6 months · 0 scheduled entries · running balance from starting cash",
    );
  });

  it("counts the entries it was given", () => {
    const data = calendar({
      months: 2,
      entries: [
        {
          date: "2027-01-15",
          kind: "income",
          description: "Salary",
          category: "Salary",
          amount: "4000.00",
          balance_after: "4000.00",
        },
      ],
    });
    expect(describeCalendarScope(data)).toContain("1 scheduled entry ·");
  });
});