import { describe, expect, it } from "vitest";

import {
  budgetOverBadge,
  budgetRowCopy,
  normalizeBudgetTargets,
} from "./budget";
import type { BudgetStatusRow } from "@/types";

function row(overrides: Partial<BudgetStatusRow> = {}): BudgetStatusRow {
  return {
    category: "Housing",
    target: "500.00",
    actual: "666.67",
    delta: "166.67",
    over: true,
    ...overrides,
  };
}

describe("budgetRowCopy", () => {
  it("formats an overrun delta with a plus sign", () => {
    const copy = budgetRowCopy(row());
    expect(copy.delta).toBe("+$166.67");
    expect(copy.target).toBe("$500.00");
    expect(copy.actual).toBe("$666.67");
    expect(copy.over).toBe(true);
  });

  it("formats an under-budget delta with a minus sign", () => {
    const copy = budgetRowCopy(
      row({ delta: "-100.00", over: false, target: "400.00", actual: "300.00" }),
    );
    expect(copy.delta).toBe("-$100.00");
    expect(copy.over).toBe(false);
  });
});

describe("budgetOverBadge", () => {
  it("maps the over flag to badge copy", () => {
    expect(budgetOverBadge(true)).toBe("Over budget");
    expect(budgetOverBadge(false)).toBe("On track");
  });
});

describe("normalizeBudgetTargets", () => {
  it("trims keys and values and drops empty entries", () => {
    const normalized = normalizeBudgetTargets({
      "  Housing  ": " 500.00 ",
      "": "100.00",
      "Food & Dining": "  ",
      "Utilities": "120.00",
    });
    expect(normalized).toEqual({
      Housing: "500.00",
      Utilities: "120.00",
    });
  });

  it("returns an empty object for an empty input", () => {
    expect(normalizeBudgetTargets({})).toEqual({});
  });
});