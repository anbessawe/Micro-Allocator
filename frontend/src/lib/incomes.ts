import type { IncomeWaterfallResponse } from "@/types";

/**
 * S4 incomes helpers (architecturalnotes.md §5.1/§5.6). Pure functions
 * only — the Incomes page composes them with the API layer.
 */

/** Display labels for every income source kind (§5.1). */
export const INCOME_SOURCE_KIND_LABELS: Record<string, string> = {
  w2_employer: "W-2 employer",
  personal: "Personal",
  other: "Other",
};

/** Report grouping order: employers first, then personal, then the rest. */
export const INCOME_SOURCE_KIND_ORDER: string[] = [
  "w2_employer",
  "personal",
  "other",
];

/** Human label for an income source kind; unknown kinds fall back. */
export function incomeSourceKindLabel(kind: string): string {
  return (
    INCOME_SOURCE_KIND_LABELS[kind] ??
    kind.charAt(0).toUpperCase() + kind.slice(1)
  );
}

/**
 * Group income sources by kind for the Incomes settings view, in
 * ``INCOME_SOURCE_KIND_ORDER``; kinds with no sources are omitted.
 * Deterministic: sources keep their server (alphabetical) order within
 * a group.
 */
export function groupSourcesByKind(
  sources: { id: number; name: string; kind: string; notes?: string }[],
): { kind: string; label: string; sources: { id: number; name: string; kind: string; notes?: string }[] }[] {
  const groups: {
    kind: string;
    label: string;
    sources: { id: number; name: string; kind: string; notes?: string }[];
  }[] = [];
  for (const kind of INCOME_SOURCE_KIND_ORDER) {
    const members = sources.filter((source) => source.kind === kind);
    if (members.length > 0) {
      groups.push({ kind, label: incomeSourceKindLabel(kind), sources: members });
    }
  }
  return groups;
}

/**
 * Format the W-2 baseline variance for the waterfall card:
 * ``null`` → "" (no W-2 yet), otherwise a signed money string. The
 * caller passes the formatted absolute values through ``formatMoney``;
 * this helper only composes the sign + label.
 */
export function waterfallVarianceLabel(
  data: Pick<IncomeWaterfallResponse, "w2_baseline" | "deposits_vs_gross">,
): string | null {
  if (data.w2_baseline === null || data.deposits_vs_gross === null) {
    return null;
  }
  const sign = data.deposits_vs_gross.startsWith("-") ? "" : "+";
  return `${sign}${data.deposits_vs_gross}`;
}