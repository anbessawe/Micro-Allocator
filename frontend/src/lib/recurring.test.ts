import { describe, expect, it } from "vitest";

import {
  recurringSuggestionEvidence,
  suggestionToCreatePayload,
} from "@/lib/recurring";
import { formatMoney } from "@/lib/format";
import type { RecurringSuggestion } from "@/types";

function suggestion(overrides: Partial<RecurringSuggestion> = {}): RecurringSuggestion {
  return {
    kind: "payment",
    description: "NETFLIX",
    category: "Entertainment",
    amount: "15.99",
    start_date: "2027-01-15",
    cadence: "monthly",
    occurrence_count: 7,
    months_covered: 7,
    existing: false,
    ...overrides,
  };
}

describe("suggestionToCreatePayload", () => {
  it("maps a suggestion onto the recurring create body", () => {
    expect(suggestionToCreatePayload(suggestion())).toEqual({
      kind: "payment",
      description: "NETFLIX",
      category: "Entertainment",
      amount: "15.99",
      start_date: "2027-01-15",
      duration_months: 0,
      cadence: "monthly",
      notes: "Detected from transaction history",
    });
  });

  it("keeps income suggestions and their money strings untouched", () => {
    const payload = suggestionToCreatePayload(
      suggestion({ kind: "income", amount: "2400.00", occurrence_count: 4, months_covered: 4 }),
    );
    expect(payload.kind).toBe("income");
    expect(payload.amount).toBe("2400.00");
    expect(payload.duration_months).toBe(0);
  });
});

describe("recurringSuggestionEvidence", () => {
  it("renders the month coverage and formatted amount", () => {
    expect(recurringSuggestionEvidence(suggestion(), formatMoney)).toBe(
      "7 of 7 months · $15.99",
    );
  });

  it("formats larger amounts through the money helper", () => {
    expect(
      recurringSuggestionEvidence(
        suggestion({ amount: "1800.50", kind: "income", occurrence_count: 3, months_covered: 3 }),
        formatMoney,
      ),
    ).toBe("3 of 3 months · $1,800.50");
  });
});