import { describe, expect, it } from "vitest";

import {
  groupSourcesByKind,
  incomeSourceKindLabel,
  waterfallVarianceLabel,
} from "@/lib/incomes";

describe("incomeSourceKindLabel", () => {
  it("labels the known kinds", () => {
    expect(incomeSourceKindLabel("w2_employer")).toBe("W-2 employer");
    expect(incomeSourceKindLabel("personal")).toBe("Personal");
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
    ]);
    expect(groups.map((group) => group.kind)).toEqual([
      "w2_employer",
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