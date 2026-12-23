/**
 * Pure helpers for the §11.7 alerts feed: severity badge copy/variant and
 * the due-date display. The backend already sorts the feed (severity, then
 * key), so no client-side re-sorting happens here.
 */

import type { AlertItem } from "@/types";

export interface SeverityBadge {
  /** Badge copy shown next to the alert. */
  label: string;
  /** Shared ``Badge`` variant for the severity. */
  variant: "warning" | "secondary" | "destructive";
}

const SEVERITY_BADGES: Record<AlertItem["severity"], SeverityBadge> = {
  critical: { label: "Critical", variant: "destructive" },
  warning: { label: "Warning", variant: "warning" },
  info: { label: "Info", variant: "secondary" },
};

export function severityBadge(severity: AlertItem["severity"]): SeverityBadge {
  return SEVERITY_BADGES[severity];
}

/**
 * Due-date display copy: an ISO date reads as the human date; an alert
 * without a due date (drift/OCR) shows an em dash instead of "Invalid".
 */
export function formatAlertDueDate(dueDate: string | null): string {
  if (dueDate === null || dueDate === "") return "—";
  return dueDate;
}

/**
 * §12.7zc: the alert keys the "Acknowledge all" button sends — every
 * alert currently in the feed, deduped (the backend keys are stable, so a
 * duplicate key can never occur; the dedupe is pure defense).
 */
export function acknowledgeAllKeys(alerts: AlertItem[]): string[] {
  const seen = new Set<string>();
  const keys: string[] = [];
  for (const alert of alerts) {
    if (seen.has(alert.key)) continue;
    seen.add(alert.key);
    keys.push(alert.key);
  }
  return keys;
}

/** §12.7zc: the toast copy after an acknowledge call. */
export function acknowledgeToast(count: number): string {
  return count === 1
    ? "Alert acknowledged — it will re-fire when it happens again."
    : `${count} alerts acknowledged — they will re-fire when they happen again.`;
}