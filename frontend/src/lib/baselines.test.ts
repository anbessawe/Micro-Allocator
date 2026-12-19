import { describe, expect, it } from "vitest";

import { categoryBaselinesUrl } from "./baselines";

describe("categoryBaselinesUrl", () => {
  it("leaves the URL unchanged for the defaults (mean, no exclusion)", () => {
    expect(
      categoryBaselinesUrl("/api/incomes/category-baselines", "mean", false),
    ).toBe("/api/incomes/category-baselines");
  });

  it("leaves a trailing-question-mark URL unchanged for the defaults", () => {
    expect(categoryBaselinesUrl("/api/incomes/category-baselines?", "mean", false)).toBe(
      "/api/incomes/category-baselines?",
    );
  });

  it("adds method=median when the method is median", () => {
    expect(
      categoryBaselinesUrl("/api/incomes/category-baselines", "median", false),
    ).toBe("/api/incomes/category-baselines?method=median");
  });

  it("adds exclude_outliers=true when the flag is set", () => {
    expect(
      categoryBaselinesUrl("/api/incomes/category-baselines", "mean", true),
    ).toBe("/api/incomes/category-baselines?exclude_outliers=true");
  });

  it("combines both params deterministically", () => {
    expect(
      categoryBaselinesUrl("/api/incomes/category-baselines", "median", true),
    ).toBe("/api/incomes/category-baselines?method=median&exclude_outliers=true");
  });

  it("preserves existing query params and appends new ones", () => {
    expect(
      categoryBaselinesUrl("/api/x/baselines?months=6", "median", true),
    ).toBe("/api/x/baselines?months=6&method=median&exclude_outliers=true");
  });

  it("preserves existing params and stays unchanged for the defaults", () => {
    expect(
      categoryBaselinesUrl("/api/x/baselines?months=6", "mean", false),
    ).toBe("/api/x/baselines?months=6");
  });

  it("replaces an existing method param when a non-default method is chosen", () => {
    expect(
      categoryBaselinesUrl("/api/x/baselines?method=median", "median", false),
    ).toBe("/api/x/baselines?method=median");
  });

  it("handles a base URL ending with '?' by merging into it", () => {
    expect(
      categoryBaselinesUrl("/api/x/baselines?", "median", true),
    ).toBe("/api/x/baselines?method=median&exclude_outliers=true");
  });

  it("handles a plain path without a query string", () => {
    expect(categoryBaselinesUrl("/baselines", "mean", true)).toBe(
      "/baselines?exclude_outliers=true",
    );
  });

  it("only appends exclude_outliers for a strict true boolean", () => {
    // The flag is coerced strictly (=== true), so non-boolean truthy values
    // are not appended even though TS types prevent them at compile time.
    const truthy = "true";
    expect(
      categoryBaselinesUrl("/api/x/baselines", "mean", truthy as unknown as boolean),
    ).toBe("/api/x/baselines");
    expect(
      categoryBaselinesUrl("/api/x/baselines", "mean", undefined as unknown as boolean),
    ).toBe("/api/x/baselines");
  });
});