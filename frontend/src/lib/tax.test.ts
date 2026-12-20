import { describe, expect, it } from "vitest";

import { safeHarborStatusBadge, washCalendarWeeks } from "./tax";
import type { TaxWashCalendar } from "@/types";

describe("safeHarborStatusBadge", () => {
  it("maps on_track to a success badge", () => {
    expect(safeHarborStatusBadge("on_track")).toEqual({
      label: "On track",
      variant: "success",
    });
  });

  it("maps short to a warning badge", () => {
    expect(safeHarborStatusBadge("short")).toEqual({
      label: "Short",
      variant: "warning",
    });
  });
});

describe("washCalendarWeeks", () => {
  const data: TaxWashCalendar = {
    as_of: "2026-12-20",
    total_locks: 3,
    weeks: [
      {
        week_start: "2026-12-14",
        locks: [
          { ticker: "XYZ", unlock_date: "2026-12-24", days_remaining: 4, active: true },
          { ticker: "ABC", unlock_date: "2026-12-28", days_remaining: 8, active: true },
        ],
      },
      {
        week_start: "2026-12-07",
        locks: [
          { ticker: "OLD", unlock_date: "2026-12-09", days_remaining: 0, active: false },
        ],
      },
    ],
    next_unlock: {
      ticker: "XYZ",
      unlock_date: "2026-12-24",
      days_remaining: 4,
      active: true,
    },
  };

  it("preserves the backend week order and counts locks", () => {
    const weeks = washCalendarWeeks(data);
    expect(weeks).toHaveLength(2);
    expect(weeks[0].label).toBe("Week of 2026-12-14");
    expect(weeks[0].lockCount).toBe(2);
    expect(weeks[0].activeCount).toBe(2);
    expect(weeks[1].label).toBe("Week of 2026-12-07");
    expect(weeks[1].lockCount).toBe(1);
    expect(weeks[1].activeCount).toBe(0);
  });

  it("returns an empty list when there are no locks", () => {
    expect(
      washCalendarWeeks({ as_of: "2026-12-20", total_locks: 0, weeks: [], next_unlock: null }),
    ).toEqual([]);
  });
});