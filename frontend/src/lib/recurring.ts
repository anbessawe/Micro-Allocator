import type { RecurringEntry, RecurringSuggestion } from "@/types";

/** Note stamped onto schedules seeded from detected transaction patterns. */
export const SUGGESTION_NOTES = "Detected from transaction history";

/**
 * Map a detected recurring-pattern suggestion onto the
 * ``POST /api/tracker/recurring`` body shape (money stays a decimal string;
 * duration 0 means open-ended and cadence is always monthly for detected
 * patterns).
 */
export function suggestionToCreatePayload(
  suggestion: RecurringSuggestion,
): Omit<RecurringEntry, "id"> {
  return {
    kind: suggestion.kind,
    description: suggestion.description,
    category: suggestion.category,
    amount: suggestion.amount,
    start_date: suggestion.start_date,
    duration_months: 0,
    cadence: suggestion.cadence,
    notes: SUGGESTION_NOTES,
  };
}

/**
 * Human-readable evidence line for one suggestion, e.g. "7 of 7 months" or
 * "4 of 4 months · $15.99". Money is formatted through the existing
 * decimal-string helper so no float math happens.
 */
export function recurringSuggestionEvidence(
  suggestion: RecurringSuggestion,
  formatMoney: (value: string | null | undefined) => string,
): string {
  const months = `${suggestion.occurrence_count} of ${suggestion.months_covered} months`;
  return `${months} · ${formatMoney(suggestion.amount)}`;
}