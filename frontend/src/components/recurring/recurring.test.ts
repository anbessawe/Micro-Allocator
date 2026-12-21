import { describe, expect, it } from "vitest";

import {
  scenarioFromRecurring,
  scenarioRequestEntries,
  validateScenarioSchedules,
  type ScenarioScheduleDraft,
} from "@/components/recurring/ScenarioScheduleEditor";
import {
  validateRecurringDraft,
  type RecurringDraft,
} from "@/components/recurring/RecurringSchedulesCard";
import type { RecurringEntry } from "@/types";

const CATEGORY_OPTIONS = ["Salary", "Mortgage"];

function recurringEntry(overrides: Partial<RecurringEntry> = {}): RecurringEntry {
  return {
    id: 1,
    kind: "income",
    description: "Salary",
    category: "Salary",
    amount: "4000.00",
    start_date: "2027-01-01",
    duration_months: 0,
    cadence: "monthly",
    notes: "",
    ...overrides,
  };
}

function draft(overrides: Partial<ScenarioScheduleDraft> = {}): ScenarioScheduleDraft {
  return {
    key: "entry-1",
    label: "Salary (Salary)",
    amount: "4000.00",
    start_date: "2027-01-01",
    duration_months: "0",
    cadence: "monthly",
    ...overrides,
  };
}

describe("scenarioFromRecurring", () => {
  it("carries cadence from saved entries into drafts", () => {
    const drafts = scenarioFromRecurring([
      recurringEntry({ cadence: "quarterly" }),
      recurringEntry({ id: 2, description: "Rent", category: "Mortgage", cadence: "one_time" }),
    ]);
    expect(drafts).toHaveLength(2);
    expect(drafts[0]).toMatchObject({
      key: "entry-1",
      label: "Salary (Salary)",
      amount: "4000.00",
      cadence: "quarterly",
    });
    expect(drafts[1]).toMatchObject({
      key: "entry-2",
      label: "Rent (Mortgage)",
      cadence: "one_time",
    });
  });
});

describe("validateScenarioSchedules", () => {
  it("accepts valid rows with any cadence", () => {
    expect(validateScenarioSchedules([draft(), draft({ cadence: "annual" })])).toBeNull();
  });

  it("rejects unknown cadence values", () => {
    expect(validateScenarioSchedules([draft({ cadence: "weekly" })])).toBe(
      "cadence must be monthly, quarterly, annual or one-time.",
    );
  });

  it("prefixes the schedule index when multiple rows fail", () => {
    expect(
      validateScenarioSchedules([
        draft(),
        draft({ key: "entry-2", cadence: "fortnightly" }),
      ]),
    ).toBe("Schedule 2: cadence must be monthly, quarterly, annual or one-time.");
  });

  it("still rejects bad amounts, dates and durations", () => {
    expect(validateScenarioSchedules([draft({ amount: "-5.00" })])).toBe(
      "amount must be positive with up to 2 decimals.",
    );
    expect(validateScenarioSchedules([draft({ start_date: "nope" })])).toBe(
      "start date must be a valid YYYY-MM-DD date.",
    );
    expect(validateScenarioSchedules([draft({ duration_months: "601" })])).toBe(
      "duration must be 0 (ongoing) or a whole number up to 600 months.",
    );
  });
});

describe("scenarioRequestEntries", () => {
  it("omits the monthly cadence key so the backend default applies", () => {
    expect(scenarioRequestEntries([draft()])).toEqual([
      { amount: "4000.00", start_date: "2027-01-01", duration_months: 0 },
    ]);
  });

  it("sends non-monthly cadences explicitly", () => {
    expect(
      scenarioRequestEntries([draft({ cadence: "quarterly", duration_months: "6" })]),
    ).toEqual([
      { amount: "4000.00", start_date: "2027-01-01", duration_months: 6, cadence: "quarterly" },
    ]);
    expect(scenarioRequestEntries([draft({ cadence: "one_time" })])).toEqual([
      { amount: "4000.00", start_date: "2027-01-01", duration_months: 0, cadence: "one_time" },
    ]);
  });

  it("falls back to monthly when the draft cadence is invalid", () => {
    expect(scenarioRequestEntries([draft({ cadence: "weekly" })])).toEqual([
      { amount: "4000.00", start_date: "2027-01-01", duration_months: 0 },
    ]);
  });
});

describe("validateRecurringDraft", () => {
  function recurringDraft(overrides: Partial<RecurringDraft> = {}): RecurringDraft {
    return {
      description: "Salary",
      category: "Salary",
      amount: "4000.00",
      start_date: "2027-01-01",
      duration_months: "0",
      cadence: "monthly",
      notes: "",
      account_id: "unbound",
      ...overrides,
    };
  }

  it("accepts valid drafts with any cadence", () => {
    expect(
      validateRecurringDraft(recurringDraft(), CATEGORY_OPTIONS),
    ).toBeNull();
    expect(
      validateRecurringDraft(recurringDraft({ cadence: "annual" }), CATEGORY_OPTIONS),
    ).toBeNull();
  });

  it("rejects unknown cadence values", () => {
    expect(
      validateRecurringDraft(recurringDraft({ cadence: "weekly" }), CATEGORY_OPTIONS),
    ).toBe("Cadence must be monthly, quarterly, annual or one-time.");
  });

  it("accepts drafts with an account binding (S3)", () => {
    expect(
      validateRecurringDraft(recurringDraft({ account_id: "4" }), CATEGORY_OPTIONS),
    ).toBeNull();
  });
});