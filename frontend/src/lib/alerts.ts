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