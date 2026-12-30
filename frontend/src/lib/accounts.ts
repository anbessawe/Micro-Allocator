import type { Account, AccountKind } from "@/types";

/**
 * S1 accounts helpers (architecturalnotes.md §5.1–§5.3). Pure functions
 * only — the Banking page composes them with the API layer.
 */

/** Display labels for every account kind (settings + report grouping). */
export const ACCOUNT_KIND_LABELS: Record<AccountKind, string> = {
  checking: "Checking",
  savings: "Savings",
  credit_card: "Credit card",
  mortgage: "Mortgage",
  investment: "Investment",
  employer: "Employer / payroll",
  other: "Other",
};

/** Report grouping order: banking accounts first, loans, then the rest. */
export const ACCOUNT_KIND_ORDER: AccountKind[] = [
  "checking",
  "savings",
  "credit_card",
  "mortgage",
  "investment",
  "employer",
  "other",
];

/** Human label for an account kind; unknown kinds fall back to the raw value. */
export function accountKindLabel(kind: string): string {
  return (
    ACCOUNT_KIND_LABELS[kind as AccountKind] ??
    kind.charAt(0).toUpperCase() + kind.slice(1)
  );
}

/**
 * A shortened display name for an account: the user's ``display_name``,
 * else ``label``, else institution + number, else the institution.
 */
export function accountDisplayName(account: Account): string {
  if (account.display_name !== undefined && account.display_name.trim() !== "") {
    return account.display_name.trim();
  }
  if (account.label.trim() !== "") return account.label.trim();
  const number = account.account_number.trim();
  if (number !== "") return `${account.institution} ${number}`;
  return account.institution;
}

/**
 * Group accounts by kind for the Banking report overview, in
 * ``ACCOUNT_KIND_ORDER``; kinds with no accounts are omitted. Deterministic:
 * accounts keep their server order within a group.
 */
export function groupAccountsByKind(
  accounts: Account[],
): { kind: AccountKind; label: string; accounts: Account[] }[] {
  const groups: { kind: AccountKind; label: string; accounts: Account[] }[] = [];
  for (const kind of ACCOUNT_KIND_ORDER) {
    const members = accounts.filter((account) => account.kind === kind);
    if (members.length > 0) {
      groups.push({ kind, label: accountKindLabel(kind), accounts: members });
    }
  }
  return groups;
}

/**
 * Resolve the account ids to send on a bank-statement commit from the
 * preview's ``account_labels``/``account_matches`` and the user's
 * selections — the fallback chain. §12.7zzz22 (slice 22): the re-resolution
 * answer (``matchSuggestions`` — the label the EDIT re-resolved to) layers
 * in ahead of the preview match: an explicitly hand-chosen binding wins;
 * otherwise the re-resolved match pre-selects; the preview's own extraction
 * match is the last resort. The caller (ImportsInbox) carries the chain
 * inline — this helper stays for the label-only fallback.
 *
 * ``selections`` maps a label → chosen account id (or null for "leave
 * unbound"). A label with no selection and no preview match yields no entry
 * (the backend keeps the rows unbound); an explicitly-null selection also
 * yields no entry. Returns ids in the preview's label order, skipping
 * unbound labels — the backend aligns them by position, so only fully
 * bound prefixes are meaningful; partial binding degrades per label via
 * the backend's own warnings.
 */
export function bankCommitAccountIds(
  accountLabels: string[],
  accountMatches: (Account | null)[],
  selections: Record<string, number | null>,
): number[] {
  const ids: number[] = [];
  accountLabels.forEach((label, index) => {
    // An explicit selection wins; an explicit null means "leave unbound"
    // even when the preview matched an account. Only labels with no
    // selection entry fall back to the preview match.
    if (label in selections) {
      const chosen = selections[label];
      if (chosen !== null) ids.push(chosen);
      return;
    }
    const match = accountMatches[index];
    if (match !== undefined && match !== null) {
      ids.push(match.id);
    }
  });
  return ids;
}

/**
 * Default selections for a bank-statement preview: every matched label
 * pre-selects its existing account; unmatched labels start unbound (null).
 * The user can override either in the review UI.
 */
export function defaultBankSelections(
  accountLabels: string[],
  accountMatches: (Account | null)[],
): Record<string, number | null> {
  const selections: Record<string, number | null> = {};
  accountLabels.forEach((label, index) => {
    const match = accountMatches[index];
    selections[label] = match !== undefined && match !== null ? match.id : null;
  });
  return selections;
}

/** The binding panel's "leave unbound" choice (the Select's first item). */
export const UNBOUND_VALUE = "__unbound__";
/** The statement label parser's kind keywords, in the backend's order
 *  (``_ACCOUNT_KIND_KEYWORDS``): the first hit wins, so "credit card" is
 *  checked before "card" and "money market" before "savings". */
const ACCOUNT_KIND_KEYWORDS: ReadonlyArray<readonly [string, AccountKind]> = [
  ["credit card", "credit_card"],
  ["credit", "credit_card"],
  ["savings", "savings"],
  ["shares", "savings"],
  ["money market", "savings"],
  ["checking", "checking"],
  ["card", "credit_card"],
  ["mortgage", "mortgage"],
  ["loan", "mortgage"],
  ["investment", "investment"],
  ["brokerage", "investment"],
  ["401", "investment"],
];

/** The label's institution/kind/number split (the backend's D11 parser,
 *  mirrored client-side so the create form pre-fills identically). */
export interface ParsedAccountLabel {
  institution: string;
  kind: AccountKind;
  /** Digits-only account number ("" when the label carries none). */
  account_number: string;
  /** The label verbatim (the statement's own wording). */
  label: string;
}

/**
 * Parse one statement account label into its identity split — the client
 * mirror of ``api.services.accounts.spec_from_label``. The number is the
 * FIRST 4+ digit run (groups joined by spaces/dashes); the kind is the
 * first keyword hit; the institution is the leading text before the kind
 * keyword (or before the number). ``null`` when the label carries no
 * 4+ digit number (the create form starts empty).
 */
export function parseAccountLabel(label: string): ParsedAccountLabel | null {
  const collapsed = label.trim().replace(/\s+/g, " ");
  if (collapsed === "") return null;
  const numberMatch = collapsed.match(/\d{4,}(?:[ -]\d+)*(?:[ -]\d{4,})?/);
  if (numberMatch === null) return null;
  const number = numberMatch[0].replace(/[ -]/g, "");
  const lower = collapsed.toLowerCase();
  let kind: AccountKind = "other";
  for (const [keyword, kindValue] of ACCOUNT_KIND_KEYWORDS) {
    if (lower.includes(keyword)) {
      kind = kindValue;
      break;
    }
  }
  let institution: string;
  if (kind !== "other") {
    const keywordIndex = lower.indexOf(
      ACCOUNT_KIND_KEYWORDS.find(([, value]) => value === kind)?.[0] ?? "",
    );
    institution =
      keywordIndex > 0 ? collapsed.slice(0, keywordIndex) : collapsed;
  } else {
    institution = collapsed.slice(0, numberMatch.index ?? 0);
  }
  institution = institution
    .replace(/[-–—:#\s]+$/, "")
    .trim()
    .replace(/\s+/g, " ");
  if (institution === "") institution = collapsed;
  return {
    institution,
    kind,
    account_number: number,
    label: collapsed.slice(0, 120),
  };
}
