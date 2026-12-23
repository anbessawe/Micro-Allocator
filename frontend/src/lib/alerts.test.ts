import { describe, expect, it } from "vitest";

import {
  acknowledgeAllKeys,
  acknowledgeToast,
  formatAlertDueDate,
  severityBadge,
} from "./alerts";
import type { AlertItem } from "@/types";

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

describe("acknowledgeAllKeys", () => {
  const alert = (key: string): AlertItem => ({
    key,
    severity: "warning",
    message: "msg",
    due_date: "2026-12-25",
  });

  it("collects every key in feed order", () => {
    expect(
      acknowledgeAllKeys([alert("bill:1"), alert("dip:2026-12"), alert("bill:1")]),
    ).toEqual(["bill:1", "dip:2026-12"]);
  });

  it("returns an empty list for an empty feed", () => {
    expect(acknowledgeAllKeys([])).toEqual([]);
  });
});

describe("acknowledgeToast", () => {
  it("uses the singular copy for one alert", () => {
    expect(acknowledgeToast(1)).toContain("Alert acknowledged");
    expect(acknowledgeToast(1)).toContain("re-fire");
  });

  it("uses the plural copy for many alerts", () => {
    expect(acknowledgeToast(3)).toContain("3 alerts");
  });
});