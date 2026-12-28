import { accountDisplayName, accountKindLabel } from "@/lib/accounts";
import type { Account, Transaction, TransferRow } from "@/types";

/**
 * §12.7zxy: the shared transaction-derivation module — the single home of
 * the all-transactions grid's derived columns, extracted from
 * ``AllTransactionsTab`` so EVERY consumer of a row (the grid today, the
 * shared Edit dialog's "Row details" block tomorrow) derives each label
 * through the SAME pure functions and can never disagree with it.
 *
 * The structural-first contract (the user's 2026-12-27 answers): a row's
 * identity comes from STRUCTURAL signals — the ``transfer_pair_id`` pair
 * link, the import-time ``bucket`` tag, the bound account's KIND — and
 * the seeded category NAMES (``Mortgage`` / ``Debt Payments`` /
 * ``Refund``) are demoted to last-resort LEGACY fallbacks for rows that
 * predate the structural columns. The order is one rule, and every
 * consumer reads it here:
 *
 * 1. ``bucket === "loan"`` → **Loans** (the debt-servicing tag wins
 *    first — a loan payment files under Loans whatever its category
 *    says; §12.7zxm);
 * 2. ``transfer_pair_id`` set → **Transfers** (the pair link wins over
 *    EVERY other signal — the Transfer row is the truth; the
 *    ``is_transfer`` category gate only matters pre-pairing, see 5);
 * 3. the bound account's kind is ``mortgage`` → **Mortgages**;
 * 4. an unpaired credit-card INFLOW (``credit_card`` account, positive
 *    amount, no pair link) → **Refunds** — the structural refund rule
 *    (money back into the card is not income; the ``Refund`` category
 *    name is only the legacy fallback);
 * 5. legacy category names (the seeded vocabulary's own): ``Mortgage``
 *    → Mortgages, ``Debt Payments`` → Loans, ``Refund`` → Refunds;
 * 6. the sign split: ``amount > 0`` → **Incomes**, ``amount < 0`` →
 *    **Payments**.
 *
 * The same module owns the transfer-world labels (Leg/Bound/Transfer
 * type/Direction) and the account-identity labels (Account type /
 * Financial institution / Account #) — see each function.
 */

/**
 * The destination derivation — the tab membership AND the "Goes to"
 * column's single source of truth:
 *
 * 1. the ``loan`` bucket → **Loans** (debt servicing, whatever the
 *    category says — §12.7zxm: the loan bucket wins FIRST; prod's
 *    loan-bucket row carries a Transfers category and used to file
 *    under Transfers, which left the Loans chip at 0);
 * 2. a ``transfer_pair_id`` → **Transfers** — the pair link WINS over
 *    every other signal (the Transfer row pairs the legs; nobody sums
 *    them). The ``is_transfer`` category gate is only the
 *    pre-pairing/legacy signal (step 5) — an unpaired transfer row is
 *    NOT really a transfer yet (§12.7zxo: the unpaired card-payment
 *    family files by its signals instead);
 * 3. a bound MORTGAGE-kind account → **Mortgages** (the account kind
 *    beats the category's sign split — the mortgage account's credit
 *    leg is still mortgage-world; §12.7zxm: the loan bucket still wins
 *    FIRST, so a loan-bucketed row on the mortgage account files under
 *    Loans — the bucket is the explicit servicing tag);
 * 4. an unpaired credit-card INFLOW → **Refunds** — the structural
 *    refund rule (§12.7zxy): money back INTO the card is not income;
 *    the ``Refund`` category name below is only the legacy fallback;
 * 5. the legacy category names: ``Mortgage`` → **Mortgages**;
 *    ``Debt Payments`` → **Loans**; ``Refund`` → **Refunds** (the
 *    §12.7c sign-agnostic refund family — its own tab);
 * 6. ``amount > 0`` → **Incomes**, ``amount < 0`` → **Payments**.
 *
 * ``accountKind`` is the bound account's kind (undefined when unbound);
 * ``transferNames`` the ``is_transfer`` category names (only consulted
 * for unpaired legacy rows — defaults to the empty set when the caller
 * has no categories loaded). Pure — exported for the unit tests.
 */
export function deriveDestination(
  tx: Pick<Transaction, "amount" | "category" | "bucket" | "transfer_pair_id">,
  accountKind?: string,
  transferNames: ReadonlySet<string> = new Set(),
): string {
  if (tx.bucket === "loan") return "Loans";
  if (tx.transfer_pair_id != null) return "Transfers";
  if (accountKind === "mortgage") return "Mortgages";
  if (accountKind === "credit_card" && Number(tx.amount) > 0) return "Refunds";
  // The pre-pairing/legacy transfer gate (§12.7zxo): a transfer-category
  // row whose money comes IN (the positive side the sign split would
  // file as Incomes) still files under Transfers when the caller passes
  // the transfer names — the deterministic sorting the user asked for.
  // The negative outflow legs fall through to the sign split (Payments):
  // an unpaired card-payment outflow is a real payment, not a transfer.
  const amount = Number(tx.amount);
  if (transferNames.has(tx.category) && Number.isFinite(amount) && amount > 0) {
    return "Transfers";
  }
  if (tx.category === "Mortgage") return "Mortgages";
  if (tx.category === "Debt Payments") return "Loans";
  if (tx.category === "Refund") return "Refunds";
  if (Number.isFinite(amount) && amount > 0) return "Incomes";
  return "Payments";
}

/**
 * The Leg column's display rule — the committed ledger's counterpart of
 * the preview grid's Paired/Unpaired badge (the user's 2026-12-27 ask:
 * the grid shows ALL available columns):
 *
 * - **Paired** — a row whose ``transfer_pair_id`` is set (a completed
 *    pair half; the leg belongs to a Transfer) — the pair link decides,
 *    whatever the category says (a re-categorised paired leg is still
 *    paired);
 * - **Unpaired** — a transfer-category row WITHOUT a pair link (the
 *    card-payment family the pairing never linked — the §12.7zxo
 *    signal);
 * - **"—"** — every other row (not a transfer row at all).
 *
 * ``transferNames`` is the ``is_transfer`` category-name set. Pure —
 * exported for the unit tests.
 */
export function deriveLegLabel(
  tx: Pick<Transaction, "category" | "transfer_pair_id">,
  transferNames: ReadonlySet<string>,
): string {
  if (tx.transfer_pair_id != null) return "Paired";
  return transferNames.has(tx.category) ? "Unpaired" : "—";
}

/**
 * The Bound column's display rule — the LEG BOUND: where the transfer
 * leg's money ended. The §12.7zvu rename ("Where to" → "Bound" — the
 * same rule): the **Account** column holds the account the statement
 * was pulled INTO (always a bank account), and this column holds where
 * an OUTFLOW was recorded — the paired transfer's other side. The rule:
 *
 * - **"—"** — a row with no pair link AND not a transfer-category row;
 * - **"Unpaired"** — a transfer-category row WITHOUT a pair link (the
 *    card-payment family the pairing never linked — the §12.7zxo
 *    signal; the destination is unknown until a Transfer forms);
 * - **"Unpaired"** — a PAIRED row whose ledger row is missing (the
 *    transfers fetch failed / the Transfer was deleted — the pair link
 *    points nowhere; degraded, never a crash);
 * - the counterpart account's display name — a PAIRED transfer row: the
 *    leg's ``direction`` stamp picks the side (``outflow`` → the
 *    transfer's ``to_account`` — where the money went; ``inflow`` →
 *    ``from_account`` — where it came from; a neutral/unknown direction
 *    falls back to whichever side is NOT the row's own bound account, so
 *    a same-account pair degrades sensibly). A side that is unbound or
 *    missing from the accounts list reads "— unbound —".
 *
 * ``transferNames`` is the ``is_transfer`` category-name set; ``transfer``
 * the ledger row the pair link points at (undefined when the transfers
 * ledger failed); ``accountById`` the accounts lookup for the display
 * names. Pure — exported for the unit tests.
 */
export function deriveBoundLabel(
  tx: Pick<Transaction, "category" | "transfer_pair_id" | "account_id" | "direction">,
  transferNames: ReadonlySet<string>,
  transfer: TransferRow | undefined,
  accountById: ReadonlyMap<number, Account>,
): string {
  const paired = tx.transfer_pair_id != null;
  if (!paired && !transferNames.has(tx.category)) return "—";
  if (transfer === undefined) return "Unpaired";
  const counterpartId =
    tx.direction === "outflow"
      ? transfer.to_account_id
      : tx.direction === "inflow"
        ? transfer.from_account_id
        : transfer.from_account_id === tx.account_id
          ? transfer.to_account_id
          : transfer.from_account_id;
  if (counterpartId == null) return "— unbound —";
  const counterpart = accountById.get(counterpartId);
  return counterpart !== undefined
    ? accountDisplayName(counterpart)
    : "— unbound —";
}

/**
 * The Transfer-type column's display rule — the deterministic three-value
 * vocabulary the user asked for: every transaction is either a Transfer,
 * a Refund or a Payment. Structural-first (§12.7zxy):
 *
 * - **"Transfer"** — the row's ``transfer_pair_id`` is set (the pair
 *    link decides, whatever the category says); otherwise a transfer
 *    category (``is_transfer``) row — the pre-pairing signal;
 * - **"Refund"** — an unpaired credit-card INFLOW (the structural refund
 *    rule: money back into the card, not a transfer and not a payment)
 *    or the legacy ``Refund`` category;
 * - **"Payment"** — every other row.
 *
 * ``accountKind`` is the bound account's kind (undefined when unbound).
 * Pure — exported for the unit tests.
 */
export function deriveTransferTypeLabel(
  tx: Pick<Transaction, "category" | "transfer_pair_id"> & { amount?: string },
  transferNames: ReadonlySet<string>,
  accountKind?: string,
): string {
  if (tx.transfer_pair_id != null) return "Transfer";
  if (transferNames.has(tx.category)) return "Transfer";
  if (accountKind === "credit_card" && Number(tx.amount) > 0) return "Refund";
  if (tx.category === "Refund") return "Refund";
  return "Payment";
}

/**
 * The Direction column's display rule — the row's money direction: a
 * POSITIVE amount is an **Inflow** (money into the bound account), a
 * NEGATIVE one an **Outflow**. The same sign split the Incomes/Payments
 * reports use, so a row's direction never disagrees with the tab it
 * files under. A zero/unparseable amount reads "—".
 *
 * Pure — exported for the unit tests.
 */
export function deriveDirectionLabel(
  tx: Pick<Transaction, "amount">,
): string {
  const amount = Number(tx.amount);
  if (!Number.isFinite(amount)) return "—";
  if (amount > 0) return "Inflow";
  if (amount < 0) return "Outflow";
  return "—";
}

/**
 * The Account-type column's display rule — the user's 2026-12-27 ask
 * ("the transaction table doesn't have account type, we should track that
 * too"): the bound account's KIND in human words — "Checking" /
 * "Savings" / "Credit card" / "Mortgage" / "Investment" / "Employer /
 * payroll" / "Other" (the ``accountKindLabel`` vocabulary — an unknown
 * kind falls back to its capitalized raw value, same contract as the
 * accounts grids), or **"Unbound"** when ``account_id`` is null or the
 * account is missing from the list.
 *
 * ``account`` is the row's bound account (undefined when unbound). Pure —
 * exported for the unit tests.
 */
export function deriveAccountTypeLabel(account: Account | undefined): string {
  if (account === undefined) return "Unbound";
  return accountKindLabel(account.kind);
}

/**
 * The Financial-institution column's display rule — the user's
 * 2026-12-27 ask: every transaction carries the FINANCIAL INSTITUTION it
 * belongs to (the entity tier above the accounts — Capital One, NFCU,
 * BOA). The row's stamped ``financial_institution_id`` resolves through
 * the institutions list (the FK is the source of truth — the alias
 * families mean "NFCU" and "Navy Federal Credit Union" read as ONE
 * entity); an id missing from the list falls back to the bound account's
 * denormalized ``institution`` cache (never a crash), and a row with no
 * stamped id reads **"—"** (manual rows until bound).
 *
 * ``institutionId`` is the row's stamped FK (null when unstamped);
 * ``institutionById`` the id → canonical-name lookup; ``accountInstitution``
 * the bound account's cached institution name (undefined when unbound).
 * Pure — exported for the unit tests.
 */
export function deriveInstitutionLabel(
  institutionId: number | null | undefined,
  institutionById: ReadonlyMap<number, string>,
  accountInstitution?: string,
): string {
  if (institutionId != null) {
    const name = institutionById.get(institutionId);
    if (name !== undefined && name !== "") return name;
  }
  return accountInstitution !== undefined && accountInstitution !== ""
    ? accountInstitution
    : "—";
}

/**
 * The Account-number column's display rule — the account number the
 * import IDENTIFIED for the row (the bound account's ``account_number``
 * — the statement's account/card number the D11 parser read). "" when
 * the row is unbound (the grid renders "—"). Pure — exported for the
 * unit tests.
 */
export function deriveAccountNumberLabel(account: Account | undefined): string {
  return account !== undefined ? account.account_number : "";
}