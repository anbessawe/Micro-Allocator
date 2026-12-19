import { describe, expect, it, vi } from "vitest";

import {
  buildScenarioPayload,
  parseScenarioPayload,
  scenarioIdFromParam,
  scenarioString,
  toScenarioControls,
  type NamedScenariosController,
} from "@/lib/scenarios";

describe("buildScenarioPayload", () => {
  it("wraps the scenario state and copies lever overrides", () => {
    const scenario = { months: "12" };
    const payload = buildScenarioPayload(
      "incomes",
      scenario,
      { Salary: "5000.00" },
    );
    expect(payload).toEqual({
      version: 1,
      section: "incomes",
      scenario: { months: "12" },
      levers: { Salary: "5000.00" },
    });
    expect(payload.scenario).not.toBe(scenario);
  });

  it("collapses missing levers to an empty object", () => {
    expect(buildScenarioPayload("overall", { months: "24" }, null).levers).toEqual(
      {},
    );
  });

  it("keeps only string lever values", () => {
    const payload = buildScenarioPayload(
      "payments",
      { months: "12" },
      { Rent: "1000.00", bad: 42 as unknown as string },
    );
    expect(payload.levers).toEqual({ Rent: "1000.00" });
  });
});

describe("parseScenarioPayload", () => {
  const valid = {
    version: 1,
    section: "incomes",
    scenario: { months: "12", schedules: [] },
    levers: { Salary: "6500.00" },
  };

  it("accepts a matching payload", () => {
    const parsed = parseScenarioPayload(valid, "incomes");
    expect(parsed).toEqual({
      scenario: { months: "12", schedules: [] },
      levers: { Salary: "6500.00" },
    });
  });

  it("defaults missing levers to an empty object", () => {
    const { levers: _levers, ...withoutLevers } = valid;
    void _levers;
    expect(parseScenarioPayload(withoutLevers, "incomes")?.levers).toEqual({});
  });

  it("rejects payloads from another section", () => {
    expect(parseScenarioPayload(valid, "payments")).toBeNull();
  });

  it.each([
    ["non-object", "nope"],
    ["null", null],
    ["wrong version", { ...valid, version: 2 }],
    ["non-object scenario", { ...valid, scenario: ["x"] }],
    ["string levers", { ...valid, levers: "Salary=5000" }],
    ["non-string lever value", { ...valid, levers: { Salary: 5000 } }],
  ])("rejects %s", (_label, raw) => {
    expect(parseScenarioPayload(raw, "incomes")).toBeNull();
  });
});

describe("scenarioIdFromParam", () => {
  it("accepts positive integer ids", () => {
    expect(scenarioIdFromParam("1")).toBe(1);
    expect(scenarioIdFromParam("42")).toBe(42);
  });

  it.each(["", null, "0", "-3", "1.5", "abc", "01", "1e3"])(
    "rejects %p",
    (value) => {
      expect(scenarioIdFromParam(value)).toBeNull();
    },
  );
});

describe("scenarioString", () => {
  it("reads string and finite numeric fields as strings", () => {
    expect(scenarioString({ months: "12" }, "months")).toBe("12");
    expect(scenarioString({ months: 12 }, "months")).toBe("12");
  });

  it("returns null for missing or non-scalar fields", () => {
    expect(scenarioString({}, "months")).toBeNull();
    expect(scenarioString({ months: null }, "months")).toBeNull();
    expect(scenarioString({ months: ["12"] }, "months")).toBeNull();
    expect(scenarioString({ months: Number.NaN }, "months")).toBeNull();
  });
});

describe("toScenarioControls", () => {
  it("forwards controller fields and captures the scenario at save time", async () => {
    let current = { months: "12" };
    const saveScenario = vi.fn().mockResolvedValue(true);
    const controller: NamedScenariosController = {
      items: [],
      loading: false,
      error: null,
      busy: false,
      activeId: null,
      appliedToken: 0,
      appliedLevers: null,
      saveScenario,
      applySaved: vi.fn(),
      deleteSaved: vi.fn(),
      reload: vi.fn(),
    };
    const controls = toScenarioControls(controller, () => ({ ...current }));
    current = { months: "24" };
    await controls.onSave("Raise", { Salary: "6500.00" });
    expect(saveScenario).toHaveBeenCalledWith(
      "Raise",
      { months: "24" },
      { Salary: "6500.00" },
    );
  });
});

describe("toScenarioControls overlays", () => {
  it("forwards the overlay wiring when provided", () => {
    const controller: NamedScenariosController = {
      items: [],
      loading: false,
      error: null,
      busy: false,
      activeId: null,
      appliedToken: 0,
      appliedLevers: null,
      saveScenario: vi.fn().mockResolvedValue(true),
      applySaved: vi.fn(),
      deleteSaved: vi.fn(),
      reload: vi.fn(),
    };
    const overlays = {
      overlayKeys: [7],
      onToggleOverlay: vi.fn(),
      readouts: { "scenario-7": "+$4,210.00" },
      overlays: [],
    };
    const controls = toScenarioControls(controller, () => ({ months: "12" }), overlays);
    expect(controls.overlays).toBe(overlays);
  });

  it("leaves overlays undefined when not provided", () => {
    const controller: NamedScenariosController = {
      items: [],
      loading: false,
      error: null,
      busy: false,
      activeId: null,
      appliedToken: 0,
      appliedLevers: null,
      saveScenario: vi.fn().mockResolvedValue(true),
      applySaved: vi.fn(),
      deleteSaved: vi.fn(),
      reload: vi.fn(),
    };
    expect(toScenarioControls(controller, () => ({})).overlays).toBeUndefined();
  });
});
