import { describe, expect, it } from "vitest";

import { formatAlertDueDate, severityBadge } from "./alerts";

describe("severityBadge", () => {
  it("maps each severity to copy + badge variant", () => {
    expect(severityBadge("critical")).toEqual({
      label: "Critical",
      variant: "destructive",
    });
    expect(severityBadge("warning")).toEqual({
      label: "Warning",
      variant: "warning",
    });
    expect(severityBadge("info")).toEqual({
      label: "Info",
      variant: "secondary",
    });
  });
});

describe("formatAlertDueDate", () => {
  it("passes an ISO due date through", () => {
    expect(formatAlertDueDate("2026-12-25")).toBe("2026-12-25");
  });

  it("shows an em dash for alerts without a due date", () => {
    expect(formatAlertDueDate(null)).toBe("—");
    expect(formatAlertDueDate("")).toBe("—");
  });
});