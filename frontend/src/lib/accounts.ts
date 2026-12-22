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
 * preview's ``account_labels``/``account_matches`` and the user's selections.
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