import { accountDisplayName, accountKindLabel } from "@/lib/accounts";
import type { Account, TransferRow, Transaction } from "@/types";

/**
 * §12.7zxy: the shared transaction-derivation module — the single home of
 * the all-transactions grid's derived columns, extracted from
 * ``AllTransactionsTab`` so EVERY consumer of a row (the grid today, the
 * shared Edit dialog's "Row details" block tomorrow) derives each label
 * through the SAME pure functions and can never disagree with it.
 *
 * §12.7zzz14: the DESTINATION derivation (the view tabs'/chips' world
 * membership) LEFT this module — the backend owns it now (the row's
 * ``destination`` field, computed through ``api.pipeline.classify.world_for``'s
 * structural-first precedence: loan bucket → pair link → account kind →
 * the card-family split → the pre-pairing transfer gate → the legacy
 * category names → the sign split). The grid reads the server-computed
 * value instead of re-deriving it client-side; this module keeps the
 * DISPLAY-ONLY labels (the Leg/Bound/Transfer-type/Direction columns and
 * the account-identity labels) whose inputs are the row's own fields.
 *
 * §12.7zoo-next (the 2026-12-30 transfer-destination model): the
 * STRUCTURAL-FIRST contract governs every derivation — a row's identity
 * comes from STRUCTURAL signals first (the ``transfer_pair_id`` pair
 * link, the leg ``direction`` stamp, the import-time ``bucket`` tag, the
 * bound account's KIND), the seeded category NAMES (``Mortgage`` /
 * ``Debt Payments`` / ``Refund``) are demoted to last-resort LEGACY
 * fallbacks for rows that predate the structural columns. Direction is
 * ACCOUNT-TYPE-AWARE (a credit card's sign meaning inverts — a negative
 * row is an Inflow, a payment INTO the card); transfer type surfaces the
 * transfer's PURPOSE (Loans/Mortgages/Refund) instead of a generic
 * "Transfer" for paired rows; and "Goes to" is DESTINATION-aware (a
 * transfer row shows the counterpart/selected account, never the origin).
 *
 * The same module owns the transfer-world labels (Leg/Bound/Transfer
 * type/Direction) and the account-identity labels (Account type /
 * Financial institution / Account #) — see each function.
 */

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
 * exported as the column's single source.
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
 * names. Pure — exported as the column's single source.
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
 * The Transfer-type column's display rule — §12.7zzy's account-kind
 * mapping (the user's 2026-12-27 ask) under the 2026-12-30
 * transfer-destination model: the type says which WORLD a row lives in /
 * what a transfer is FOR — a card payment is the loans world, a mortgage
 * payment the mortgages world, a refund-driven move the refund family.
 * The pair link still decides TRANSFER membership (a paired row is a
 * transfer — never a plain Payment), but its label is the transfer's
 * PURPOSE (``derivePurpose``), not a generic "Transfer": the user's ask
 * ("all transfers would have a transfer type — either transfers to loans,
 * because of a refund, or because of a mortgage").
 *
 * Precedence (one rule, every consumer reads it here):
 *
 * - the REFUND FAMILY first: the legacy ``Refund`` category or a
 *    non-transfer POSITIVE on the row's OWN credit card (a purchase
 *    adjustment / a merchant credit — money back, not the card-payment
 *    family);
 * - a bound MORTGAGE account (the row's own) → **"Mortgages"**;
 * - a bound CREDIT-CARD account (the row's own) in every other case →
 *    **"Loans"** (the card IS the loans world — §12.7zzz);
 * - a PAIRED transfer row (or an unpaired transfer-category row) → the
 *    PURPOSE: the COUNTERPART account decides — a card counterpart →
 *    **"Loans"**, a mortgage counterpart → **"Mortgages"**, a plain
 *    internal move → **"Transfer"** (the row's own account is the origin;
 *    the transfer's world is where the money GOES);
 * - **"Payment"** — every other row.
 *
 * ``accountKind`` is the bound account's kind (undefined when unbound);
 * ``counterpartKind`` the transfer counterpart's kind (undefined when the
 * row is not a transfer row or the counterpart is unknown). Pure —
 * exported as the column's single source.
 */
export function deriveTransferTypeLabel(
  tx: Pick<Transaction, "category" | "transfer_pair_id"> & { amount?: string },
  transferNames: ReadonlySet<string>,
  accountKind?: string,
  counterpartKind?: string,
): string {
  if (tx.category === "Refund") return "Refund";
  if (accountKind === "credit_card") {
    // §12.7zzz: the refund family is the NON-transfer card positive;
    // the card-payment family (transfer-category positives) and every
    // negative row are the card's loans world.
    return Number(tx.amount) > 0 && !transferNames.has(tx.category)
      ? "Refund"
      : "Loans";
  }
  if (accountKind === "mortgage") return "Mortgages";
  const paired = tx.transfer_pair_id != null;
  const transferCategory = transferNames.has(tx.category);
  if (paired || transferCategory) {
    return derivePurpose(tx, transferNames, accountKind, counterpartKind);
  }
  return "Payment";
}

/**
 * The transfer's PURPOSE label — what the move is FOR (the 2026-12-30
 * model: "all transfers would have a transfer type — either transfers to
 * loans, because of a refund, or because of a mortgage"). The refund
 * family (the legacy ``Refund`` category, or a non-transfer card positive
 * on the row's own account) reads **"Refund"**; a card counterpart (or a
 * card-bound row) reads **"Loans"** (the card IS the loans world —
 * §12.7zzz); a mortgage counterpart reads **"Mortgages"**; everything
 * else — a plain internal move between the user's own accounts — reads
 * **"Transfer"**. The counterpart decides because the row's own account
 * is the ORIGIN: an AUTOPAY CAPITAL ONE payment FROM checking IS a loans
 * transfer even though the row lives on the checking account.
 *
 * ``accountKind`` is the row's own bound account's kind; ``counterpartKind``
 * the transfer counterpart's kind (both undefined when unknown). Pure —
 * exported so the grid's per-row control can preview it.
 */
export function derivePurpose(
  tx: Pick<Transaction, "category" | "transfer_pair_id"> & { amount?: string },
  transferNames: ReadonlySet<string>,
  accountKind?: string,
  counterpartKind?: string,
): string {
  if (tx.category === "Refund") return "Refund";
  if (accountKind === "credit_card") {
    return Number(tx.amount) > 0 && !transferNames.has(tx.category)
      ? "Refund"
      : "Loans";
  }
  if (counterpartKind === "credit_card") return "Loans";
  if (counterpartKind === "mortgage") return "Mortgages";
  return "Transfer";
}

/**
 * The Direction column's display rule — the 2026-12-30 model: the row's
 * money direction, ACCOUNT-TYPE-AWARE. On a CREDIT CARD the sign meaning
 * INVERTS (the card's statement reads from the card's side): a NEGATIVE
 * row is an **Inflow** (a payment INTO the card — the balance drops), a
 * POSITIVE one an **Outflow** (a purchase — new debt). On every other
 * account kind the sign reads naturally: positive = **Inflow** (money
 * into the account), negative = **Outflow**. A zero/unparseable amount
 * reads "—".
 *
 * The Incomes/Payments REPORTS keep the raw-sign split (they answer
 * household cash flow, where a card payment IS an outflow) — this column
 * answers the row's own world, so the two never have to agree.
 *
 * Pure — exported as the column's single source.
 */
export function deriveDirectionLabel(
  tx: Pick<Transaction, "amount">,
  accountKind?: string,
): string {
  const amount = Number(tx.amount);
  if (!Number.isFinite(amount)) return "—";
  if (accountKind === "credit_card") {
    if (amount < 0) return "Inflow";
    if (amount > 0) return "Outflow";
    return "—";
  }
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
 * exported as the column's single source.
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
 * Pure — exported as the column's single source.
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
 * The "Goes to" COLUMN's display rule — the 2026-12-30 model: where the
 * row's money GOES, the destination. For a TRANSFER row (paired or an
 * unpaired transfer-category row) the destination is the COUNTERPART
 * side of the row's Transfer — an outflow leg's counterpart is the
 * transfer's ``to_account`` (where the money went; for a one-leg transfer
 * the user selected it with the row's "set where it goes" control, so the
 * counterpart IS the selected account on record), an inflow leg's is the
 * ``from_account``. For every other row the destination is the account
 * the row is filed under (the bound account's display name). An unbound
 * row reads **"Unbound"**; a counterpart missing from the accounts list
 * reads "— unbound —".
 *
 * This REPLACES §12.7zzy's origin-based rule (the bound account's name —
 * which made "Goes to" a duplicate of the Account column and showed the
 * ORIGIN for a transfer, e.g. Navy Federal on an NFCU→Capital One
 * payment). The user's model: "bound and goes to becomes the NewRez
 * mortgage account that is on record in the application" — the column
 * answers where the row's money ENDS, the tabs answer which world it
 * lives in.
 *
 * Pure — exported as the column's single source.
 */
export function deriveGoesToLabel(
  tx: Pick<Transaction, "category" | "transfer_pair_id" | "account_id" | "direction">,
  transferNames: ReadonlySet<string>,
  transfer: TransferRow | undefined,
  accountById: ReadonlyMap<number, Account>,
): string {
  const paired = tx.transfer_pair_id != null;
  const transferRow = transferNames.has(tx.category);
  if (paired || transferRow) {
    const counterpart = counterpartAccount(tx, transfer, accountById);
    if (counterpart === undefined) return "— unbound —";
    return accountDisplayName(counterpart);
  }
  const account =
    tx.account_id != null ? accountById.get(tx.account_id) : undefined;
  if (account === undefined) return "Unbound";
  return accountDisplayName(account);
}

/**
 * The transfer counterpart's account id — the side that is NOT the row's
 * own account (the money's destination for an outflow leg, its source for
 * an inflow one). The leg's ``direction`` stamp decides; a neutral/unknown
 * direction falls back to whichever side is NOT the row's own bound
 * account, so a same-account pair degrades sensibly. ``undefined`` when
 * the Transfer row is missing (the pair link points nowhere).
 */
export function counterpartAccountId(
  tx: Pick<Transaction, "account_id" | "direction">,
  transfer: TransferRow | undefined,
): number | null | undefined {
  if (transfer === undefined) return undefined;
  if (tx.direction === "outflow") return transfer.to_account_id;
  if (tx.direction === "inflow") return transfer.from_account_id;
  return transfer.from_account_id === tx.account_id
    ? transfer.to_account_id
    : transfer.from_account_id;
}

/**
 * The counterpart account OBJECT for a transfer row (undefined when the
 * row is not a transfer row, the pair link points nowhere, or the side
 * is unbound/missing from the accounts list) — the account whose KIND
 * decides the transfer's PURPOSE (:func:`deriveTransferTypeLabel`) and
 * whose NAME the Bound / "Goes to" columns render.
 */
export function counterpartAccount(
  tx: Pick<Transaction, "account_id" | "direction">,
  transfer: TransferRow | undefined,
  accountById: ReadonlyMap<number, Account>,
): Account | undefined {
  const counterpartId = counterpartAccountId(tx, transfer);
  if (counterpartId == null) return undefined;
  return accountById.get(counterpartId);
}

/**
 * The Account-number column's display rule — the account number the
 * import IDENTIFIED for the row (the bound account's ``account_number``
 * — the statement's account/card number the D11 parser read). "" when
 * the row is unbound (the grid renders "—"). Pure — exported as the
 * column's single source.
 */
export function deriveAccountNumberLabel(account: Account | undefined): string {
  return account !== undefined ? account.account_number : "";
}