import { describe, expect, it } from "vitest";

import {
  groupSourcesByKind,
  incomeSourceKindLabel,
  waterfallVarianceLabel,
} from "@/lib/incomes";

describe("incomeSourceKindLabel", () => {
  it("labels the known kinds", () => {
    // §12.7zt: the deposit-bucket income kinds are first-class.
    expect(incomeSourceKindLabel("salary")).toBe("Salary");
    expect(incomeSourceKindLabel("rent")).toBe("Rent");
    expect(incomeSourceKindLabel("dividends")).toBe("Dividends / interest");
    expect(incomeSourceKindLabel("gifts")).toBe("Gifts");
    expect(incomeSourceKindLabel("rewards")).toBe("Rewards");
    expect(incomeSourceKindLabel("refund")).toBe("Refund");
    expect(incomeSourceKindLabel("w2_employer")).toBe("W-2 employer");
    expect(incomeSourceKindLabel("self_employed")).toBe("Self-employed");
    expect(incomeSourceKindLabel("gig")).toBe("Gig / side work");
    expect(incomeSourceKindLabel("investments")).toBe("Investments");
    expect(incomeSourceKindLabel("retirement")).toBe("Retirement / pension");
    expect(incomeSourceKindLabel("rental")).toBe("Rental income");
    expect(incomeSourceKindLabel("benefits")).toBe("Benefits / assistance");
    expect(incomeSourceKindLabel("personal")).toBe("Personal");
    expect(incomeSourceKindLabel("other_income")).toBe("Other income");
    expect(incomeSourceKindLabel("other")).toBe("Other");
  });

  it("falls back for unknown kinds", () => {
    expect(incomeSourceKindLabel("brokerage")).toBe("Brokerage");
  });
});

describe("groupSourcesByKind", () => {
  it("groups in kind order and omits empty kinds", () => {
    const groups = groupSourcesByKind([
      { id: 1, name: "Zeta LLC", kind: "other" },
      { id: 2, name: "ACME Corp", kind: "w2_employer" },
      { id: 3, name: "Mom", kind: "personal" },
      { id: 4, name: "Freelance", kind: "self_employed" },
      { id: 5, name: "Rents", kind: "rental" },
    ]);
    expect(groups.map((group) => group.kind)).toEqual([
      "w2_employer",
      "self_employed",
      "rental",
      "personal",
      "other",
    ]);
    expect(groups[0].sources.map((source) => source.name)).toEqual([
      "ACME Corp",
    ]);
  });

  it("keeps server order within a group and omits empty groups", () => {
    const groups = groupSourcesByKind([
      { id: 3, name: "Beta Inc", kind: "w2_employer" },
      { id: 1, name: "Alpha Inc", kind: "w2_employer" },
    ]);
    expect(groups).toHaveLength(1);
    expect(groups[0].sources.map((source) => source.name)).toEqual([
      "Beta Inc",
      "Alpha Inc",
    ]);
  });

  it("returns no groups for no sources", () => {
    expect(groupSourcesByKind([])).toEqual([]);
  });
});

describe("waterfallVarianceLabel", () => {
  it("returns null without a W-2 baseline", () => {
    expect(
      waterfallVarianceLabel({ w2_baseline: null, deposits_vs_gross: null }),
    ).toBeNull();
  });

  it("signs a negative variance", () => {
    expect(
      waterfallVarianceLabel({
        w2_baseline: "90000.00",
        deposits_vs_gross: "-85000.00",
      }),
    ).toBe("-85000.00");
  });

  it("signs a positive variance", () => {
    expect(
      waterfallVarianceLabel({
        w2_baseline: "90000.00",
        deposits_vs_gross: "1200.00",
      }),
    ).toBe("+1200.00");
  });
});