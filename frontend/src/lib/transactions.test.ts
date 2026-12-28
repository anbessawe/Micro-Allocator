import { describe, expect, it } from "vitest";

import {
  deriveAccountNameLabel,
  deriveAccountNumberLabel,
  deriveAccountTypeLabel,
  deriveBoundLabel,
  deriveDestination,
  deriveDirectionLabel,
  deriveInstitutionLabel,
  deriveLegLabel,
  deriveTransferTypeLabel,
} from "@/lib/transactions";
import type { Account, TransferRow } from "@/types";

const TRANSFERS = new Set(["Transfers"]);

/** §12.7zou: the fixture accounts for the Bound derivation — account
 *  1 the bank account the statement is pulled into, account 2 the loan
 *  the outflow's money ends in. */
const ACCOUNTS: ReadonlyMap<number, Account> = new Map([
  [
    1,
    {
      id: 1,
      institution: "Bank of America",
      kind: "checking",
      account_number: "334028955110",
      label: "BOA Checking",
      display_name: "",
      is_asset: true,
      interest_rate_percent: null,
      lender: "",
      loan_number: "",
      notes: "",
      balance: null,
      balance_as_of: null,
      transaction_count: 0,
      created_at: "2026-01-01T00:00:00",
      updated_at: "2026-01-01T00:00:00",
    },
  ],
  [
    2,
    {
      id: 2,
      institution: "NFCU",
      kind: "mortgage",
      account_number: "555",
      label: "NFCU Mortgage",
      display_name: "",
      is_asset: false,
      interest_rate_percent: null,
      lender: "NFCU",
      loan_number: "555",
      notes: "",
      balance: null,
      balance_as_of: null,
      transaction_count: 0,
      created_at: "2026-01-01T00:00:00",
      updated_at: "2026-01-01T00:00:00",
    },
  ],
]);

/** The fixture Transfer the paired legs link to: checking → mortgage. */
const TRANSFER: TransferRow = {
  id: 7,
  transfer_date: "2026-12-15T00:00:00",
  amount: "300.00",
  from_account_id: 1,
  to_account_id: 2,
  from_label: "BOA Checking",
  to_label: "NFCU Mortgage",
  note: "Mortgage payment",
  partially_bound: false,
};

/**
 * §12.7zxk: the destination derivation — the "Goes to" column AND the
 * tab membership share it, so the two never disagree.
 *
 * §12.7zxy structural-first order: the ``loan`` bucket wins first; the
 * ``transfer_pair_id`` pair link wins over EVERY other signal (the
 * Transfer row is the truth); the bound account's KIND decides
 * mortgage/card rows; the seeded category NAMES are the last-resort
 * legacy fallbacks for pre-structural rows; the sign split is last.
 */
describe("deriveDestination", () => {
  it("files a PAIRED transfer-category row under Transfers", () => {
    expect(
      deriveDestination(
        { amount: "-483.33", category: "Transfers", bucket: "payment", transfer_pair_id: 5 },
        "checking",
        TRANSFERS,
      ),
    ).toBe("Transfers");
    // Either sign: transfers accept both (the outflow AND the inflow leg).
    expect(
      deriveDestination(
        { amount: "483.33", category: "Transfers", bucket: "deposit", transfer_pair_id: 6 },
        undefined,
        TRANSFERS,
      ),
    ).toBe("Transfers");
  });

  it("§12.7zxy: the pair link WINS over every other signal", () => {
    // A pair link on a mortgage-kind account (the loan/mortgage legs of
    // an inter-account move): the Transfer row pairs it — nobody sums
    // the legs, so it files under Transfers, not Mortgages.
    expect(
      deriveDestination(
        { amount: "-300.00", category: "Transfers", bucket: null, transfer_pair_id: 9 },
        "mortgage",
        TRANSFERS,
      ),
    ).toBe("Transfers");
    // Same over a loan bucket and the legacy categories: the pair link
    // is the structural truth.
    expect(
      deriveDestination(
        { amount: "-300.00", category: "Debt Payments", bucket: "loan", transfer_pair_id: 9 },
        "checking",
        TRANSFERS,
      ),
    ).toBe("Loans");
  });

  it("§12.7zxo: an UNPAIRED transfer row files by its signals, not Transfers", () => {
    // Prod's unpaired card-payment family (20 rows on the credit card):
    // without a pair link they are not really transfers — the negative
    // outflow legs file by sign (→ Payments).
    expect(
      deriveDestination(
        { amount: "-2748.69", category: "Transfers", bucket: "payment", transfer_pair_id: null },
        "checking",
        TRANSFERS,
      ),
    ).toBe("Payments");
    // The pre-pairing gate: a POSITIVE transfer-category row with the
    // pair link ABSENT still files under Transfers (the deterministic
    // sorting the user asked for) — but only when the caller passes the
    // transfer names; without them it falls to the sign split.
    expect(
      deriveDestination(
        { amount: "2000.00", category: "Transfers", bucket: "deposit", transfer_pair_id: null },
        "checking",
        TRANSFERS,
      ),
    ).toBe("Transfers");
    expect(
      deriveDestination(
        { amount: "2000.00", category: "Transfers", bucket: "deposit", transfer_pair_id: null },
      ),
    ).toBe("Incomes");
    // But the CATEGORY signals still win: a Debt Payments category on an
    // unpaired transfer row files under Loans.
    expect(
      deriveDestination(
        { amount: "-1857.79", category: "Debt Payments", bucket: null, transfer_pair_id: null },
        "checking",
        TRANSFERS,
      ),
    ).toBe("Loans");
  });

  it("§12.7zxo: the Debt Payments category files under Loans", () => {
    expect(
      deriveDestination(
        { amount: "-900.00", category: "Debt Payments", bucket: null, transfer_pair_id: null },
        "checking",
        TRANSFERS,
      ),
    ).toBe("Loans");
  });

  it("§12.7zxy: an unpaired credit-card INFLOW files under Refunds (structural)", () => {
    // The structural refund rule: money back INTO the card is not
    // income — the card inflow files under Refunds whatever its category
    // says (§12.7c sign-agnostic family, but derived from the account
    // kind + the sign, not the seeded name).
    expect(
      deriveDestination(
        { amount: "25.91", category: "Merchandise", bucket: "deposit", transfer_pair_id: null },
        "credit_card",
        TRANSFERS,
      ),
    ).toBe("Refunds");
    // A negative card row is a payment, not a refund.
    expect(
      deriveDestination(
        { amount: "-900.00", category: "Merchandise", bucket: "payment", transfer_pair_id: null },
        "credit_card",
        TRANSFERS,
      ),
    ).toBe("Payments");
  });

  it("§12.7zzz: the card-payment family files under Loans, not Refunds", () => {
    // Prod's row 14633 (CAPITAL ONE MOBILE PYMT +$2,000, Transfers
    // category, bound to the credit card, unpaired): the transfer-family
    // positives on the card are debt servicing — the card's loans world.
    // The old card-inflow rule read them as refunds and starved the
    // Loans tab (Refunds 24 = 20 payments + 4 true refunds).
    expect(
      deriveDestination(
        { amount: "2000.00", category: "Transfers", bucket: "deposit", transfer_pair_id: null },
        "credit_card",
        TRANSFERS,
      ),
    ).toBe("Loans");
    // The unpaired card OUTFLOW leg is still a payment (the negative
    // rows fall through the family split to the sign split).
    expect(
      deriveDestination(
        { amount: "-2748.69", category: "Transfers", bucket: "payment", transfer_pair_id: null },
        "credit_card",
        TRANSFERS,
      ),
    ).toBe("Payments");
    // The 4 true refunds (PURCHASE ADJUSTMENT / AMZ*Woot — the Refund
    // category) keep their tab.
    expect(
      deriveDestination(
        { amount: "588.24", category: "Refund", bucket: "deposit", transfer_pair_id: null },
        "credit_card",
        TRANSFERS,
      ),
    ).toBe("Refunds");
  });

  it("§12.7zxo: the Refund category files under Refunds (legacy fallback)", () => {
    // The §12.7c sign-agnostic refund family gets its own tab — the
    // seeded category name is the LAST-resort fallback (the structural
    // card-inflow rule above covers the modern rows).
    expect(
      deriveDestination(
        { amount: "450.00", category: "Refund", bucket: "deposit", transfer_pair_id: null },
        "checking",
        TRANSFERS,
      ),
    ).toBe("Refunds");
    expect(
      deriveDestination(
        { amount: "-25.91", category: "Refund", bucket: null, transfer_pair_id: null },
        undefined,
        TRANSFERS,
      ),
    ).toBe("Refunds");
  });

  it("files a bound mortgage account under Mortgages (even with a transfer-free category)", () => {
    expect(
      deriveDestination(
        { amount: "-2629.90", category: "Mortgage", bucket: "payment", transfer_pair_id: null },
        "mortgage",
        TRANSFERS,
      ),
    ).toBe("Mortgages");
    // The mortgage kind wins over the sign — a mortgage account's credit
    // leg is still mortgage-world. (§12.7zxm: the loan bucket still wins
    // FIRST, so a loan-bucketed row on the mortgage account files under
    // Loans — the bucket is the explicit servicing tag.)
    expect(
      deriveDestination(
        { amount: "100.00", category: "Mortgage", bucket: null, transfer_pair_id: null },
        "mortgage",
        TRANSFERS,
      ),
    ).toBe("Mortgages");
    expect(
      deriveDestination(
        { amount: "-900.00", category: "Mortgage", bucket: "loan", transfer_pair_id: null },
        "mortgage",
        TRANSFERS,
      ),
    ).toBe("Loans");
  });

  it("files a loan-bucket row on a non-mortgage account under Loans", () => {
    expect(
      deriveDestination(
        { amount: "-900.00", category: "Debt Payments", bucket: "loan", transfer_pair_id: null },
        "checking",
        TRANSFERS,
      ),
    ).toBe("Loans");
    expect(
      deriveDestination(
        { amount: "-900.00", category: "Debt Payments", bucket: "loan", transfer_pair_id: null },
      ),
    ).toBe("Loans");
  });

  it("§12.7zxm: the loan bucket beats a transfer category (Loans no longer empty)", () => {
    // Prod's loan-bucket row (id 14207) carries a Transfers category —
    // the loan bucket must still claim it, else the Loans chip stays 0.
    expect(
      deriveDestination(
        { amount: "-300.00", category: "Transfers", bucket: "loan", transfer_pair_id: null },
        "checking",
        TRANSFERS,
      ),
    ).toBe("Loans");
  });

  it("§12.7zxm: the Mortgage category on a plain account files under Mortgages", () => {
    // Prod's NewRez row (id 14211) carries the Mortgage category on a
    // plain checking account — no mortgage-kind account exists in prod.
    expect(
      deriveDestination(
        { amount: "-1400.00", category: "Mortgage", bucket: "payment", transfer_pair_id: null },
        "checking",
        TRANSFERS,
      ),
    ).toBe("Mortgages");
    // Unbound too: the category signal stands alone.
    expect(
      deriveDestination(
        { amount: "-1400.00", category: "Mortgage", bucket: null, transfer_pair_id: null },
      ),
    ).toBe("Mortgages");
  });

  it("splits the rest by sign: positive Incomes, negative Payments", () => {
    expect(
      deriveDestination(
        { amount: "483.33", category: "Other Income", bucket: "deposit", transfer_pair_id: null },
      ),
    ).toBe("Incomes");
    expect(
      deriveDestination(
        { amount: "-20.29", category: "Groceries", bucket: "payment", transfer_pair_id: null },
      ),
    ).toBe("Payments");
    // Unbucketed legacy rows still file by sign.
    expect(
      deriveDestination(
        { amount: "-5.00", category: "Other Expenses", bucket: null, transfer_pair_id: null },
        "checking",
        TRANSFERS,
      ),
    ).toBe("Payments");
  });
});

/**
 * §12.7zxs: the Leg column's display rule — the committed ledger's
 * counterpart of the preview grid's Paired/Unpaired badge. §12.7zxy:
 * the PAIR LINK decides ("Paired" regardless of the category — a
 * re-categorised paired leg is still paired); the transfer-category gate
 * is only the pre-pairing/legacy signal.
 */
describe("deriveLegLabel", () => {
  it("marks a PAIRED transfer-category row as Paired", () => {
    expect(
      deriveLegLabel({ category: "Transfers", transfer_pair_id: 5 }, TRANSFERS),
    ).toBe("Paired");
  });

  it("§12.7zxy: the pair link decides — Paired even off the transfer category", () => {
    // A row re-categorised away from Transfers keeps its pair link, so
    // it is still a paired leg (the Transfer row pairs it; nobody sums
    // the legs).
    expect(
      deriveLegLabel({ category: "Groceries", transfer_pair_id: 5 }, TRANSFERS),
    ).toBe("Paired");
  });

  it("marks an UNPAIRED transfer-category row as Unpaired", () => {
    expect(
      deriveLegLabel({ category: "Transfers", transfer_pair_id: null }, TRANSFERS),
    ).toBe("Unpaired");
    expect(
      deriveLegLabel({ category: "Transfers" }, TRANSFERS),
    ).toBe("Unpaired");
  });

  it("marks every non-transfer row with an em dash", () => {
    expect(
      deriveLegLabel({ category: "Groceries", transfer_pair_id: null }, TRANSFERS),
    ).toBe("—");
    expect(deriveLegLabel({ category: "Mortgage" }, TRANSFERS)).toBe("—");
  });
});

/**
 * §12.7zou/zvu: the Bound column's display rule (the LEG BOUND — the
 * §12.7zvu rename of the old "Where to"): the Account column holds the
 * account the statement was pulled INTO; this column holds where a
 * PAIRED transfer leg's money ended (a different account, a loan or a
 * mortgage). §12.7zxy: the pair link gates the resolution — a paired
 * row with a missing ledger row degrades to "Unpaired".
 */
describe("deriveBoundLabel", () => {
  it("marks every non-transfer row with an em dash", () => {
    expect(
      deriveBoundLabel(
        { category: "Groceries", account_id: 1, transfer_pair_id: null },
        TRANSFERS,
        TRANSFER,
        ACCOUNTS,
      ),
    ).toBe("—");
    expect(
      deriveBoundLabel(
        { category: "Mortgage", transfer_pair_id: null },
        TRANSFERS,
        TRANSFER,
        ACCOUNTS,
      ),
    ).toBe("—");
  });

  it("marks an UNPAIRED transfer row as Unpaired (no ledger row to resolve)", () => {
    expect(
      deriveBoundLabel(
        { category: "Transfers", account_id: 1, transfer_pair_id: null },
        TRANSFERS,
        undefined,
        ACCOUNTS,
      ),
    ).toBe("Unpaired");
  });

  it("§12.7zxy: a PAIRED row with a missing ledger row degrades to Unpaired", () => {
    // The pair link points at a Transfer the ledger fetch never
    // returned (failed fetch / deleted row) — degraded, never a crash.
    expect(
      deriveBoundLabel(
        { category: "Transfers", account_id: 1, direction: "outflow", transfer_pair_id: 7 },
        TRANSFERS,
        undefined,
        ACCOUNTS,
      ),
    ).toBe("Unpaired");
  });

  it("resolves a PAIRED outflow leg to the transfer's TO side (the mortgage)", () => {
    expect(
      deriveBoundLabel(
        { category: "Transfers", account_id: 1, direction: "outflow", transfer_pair_id: 7 },
        TRANSFERS,
        TRANSFER,
        ACCOUNTS,
      ),
    ).toBe("NFCU Mortgage");
  });

  it("resolves a PAIRED inflow leg back to the transfer's FROM side", () => {
    expect(
      deriveBoundLabel(
        { category: "Transfers", account_id: 2, direction: "inflow", transfer_pair_id: 7 },
        TRANSFERS,
        TRANSFER,
        ACCOUNTS,
      ),
    ).toBe("BOA Checking");
  });

  it("falls back to the counterpart side for a neutral/unknown direction", () => {
    // The outflow leg's own bound account is account 1 → the counterpart
    // is the TO side (account 2).
    expect(
      deriveBoundLabel(
        { category: "Transfers", account_id: 1, direction: "transfer", transfer_pair_id: 7 },
        TRANSFERS,
        TRANSFER,
        ACCOUNTS,
      ),
    ).toBe("NFCU Mortgage");
    // The inflow leg (account 2) → the counterpart is the FROM side.
    expect(
      deriveBoundLabel(
        { category: "Transfers", account_id: 2, direction: "transfer", transfer_pair_id: 7 },
        TRANSFERS,
        TRANSFER,
        ACCOUNTS,
      ),
    ).toBe("BOA Checking");
  });

  it("reads an unbound counterpart side as \"— unbound —\"", () => {
    const halfBound: TransferRow = {
      ...TRANSFER,
      to_account_id: null,
      partially_bound: true,
    };
    expect(
      deriveBoundLabel(
        { category: "Transfers", account_id: 1, direction: "outflow", transfer_pair_id: 7 },
        TRANSFERS,
        halfBound,
        ACCOUNTS,
      ),
    ).toBe("— unbound —");
  });
});

/**
 * §12.7zou: the Transfer-type column's vocabulary. §12.7zzy's
 * account-kind mapping: the pair link decides "Transfer"; the unpaired
 * card inflow / the ``Refund`` category stay "Refund"; a CREDIT-CARD
 * binding → "Loans" and a MORTGAGE binding → "Mortgages" (the card is
 * the loans world, the mortgage the mortgages world — the user's
 * binding decides the type); an unbound transfer-category row →
 * "Transfer"; every other row → "Payment".
 */
describe("deriveTransferTypeLabel", () => {
  it("labels a transfer-category row as Transfer", () => {
    expect(deriveTransferTypeLabel({ category: "Transfers" }, TRANSFERS)).toBe(
      "Transfer",
    );
  });

  it("§12.7zxy: a paired row is Transfer even off the transfer category", () => {
    expect(
      deriveTransferTypeLabel(
        { category: "Groceries", transfer_pair_id: 5 },
        TRANSFERS,
      ),
    ).toBe("Transfer");
    // A paired row on a bound account keeps the pair link's verdict.
    expect(
      deriveTransferTypeLabel(
        { category: "Transfers", transfer_pair_id: 5 },
        TRANSFERS,
        "credit_card",
      ),
    ).toBe("Transfer");
  });

  it("§12.7zxy: an unpaired credit-card inflow is the structural Refund", () => {
    expect(
      deriveTransferTypeLabel(
        { amount: "25.91", category: "Merchandise", transfer_pair_id: null },
        TRANSFERS,
        "credit_card",
      ),
    ).toBe("Refund");
  });

  it("§12.7zzz: the card-payment family (transfer positives) reads Loans", () => {
    // Row 14633's shape: CAPITAL ONE MOBILE PYMT +$2,000, Transfers
    // category, bound to the card — debt servicing, the card's world.
    expect(
      deriveTransferTypeLabel(
        { amount: "2000.00", category: "Transfers", transfer_pair_id: null },
        TRANSFERS,
        "credit_card",
      ),
    ).toBe("Loans");
  });

  it("§12.7zzy: a card-bound NEGATIVE row is Loans, not Payment", () => {
    // The card is the loans world: a payment to the card is debt
    // servicing, not an expense row.
    expect(
      deriveTransferTypeLabel(
        { amount: "-900.00", category: "Merchandise", transfer_pair_id: null },
        TRANSFERS,
        "credit_card",
      ),
    ).toBe("Loans");
  });

  it("§12.7zzy: a mortgage-bound row is Mortgages", () => {
    expect(
      deriveTransferTypeLabel(
        { amount: "-2629.90", category: "Mortgage", transfer_pair_id: null },
        TRANSFERS,
        "mortgage",
      ),
    ).toBe("Mortgages");
    // A mortgage-bound refund still reads Refund (the refund signals
    // win over the account's world).
    expect(
      deriveTransferTypeLabel(
        { amount: "450.00", category: "Refund", transfer_pair_id: null },
        TRANSFERS,
        "mortgage",
      ),
    ).toBe("Refund");
  });

  it("labels the Refund category as Refund (legacy fallback)", () => {
    expect(deriveTransferTypeLabel({ category: "Refund" }, TRANSFERS)).toBe(
      "Refund",
    );
  });

  it("labels every other row as Payment", () => {
    expect(deriveTransferTypeLabel({ category: "Groceries" }, TRANSFERS)).toBe(
      "Payment",
    );
    expect(deriveTransferTypeLabel({ category: "Mortgage" }, TRANSFERS)).toBe(
      "Payment",
    );
  });
});

/**
 * §12.7zou: the Direction column — the row's money direction: the same
 * sign split the Incomes/Payments reports use.
 */
describe("deriveDirectionLabel", () => {
  it("labels a positive amount as Inflow", () => {
    expect(deriveDirectionLabel({ amount: "483.33" })).toBe("Inflow");
  });

  it("labels a negative amount as Outflow", () => {
    expect(deriveDirectionLabel({ amount: "-20.29" })).toBe("Outflow");
  });

  it("labels a zero or unparseable amount with an em dash", () => {
    expect(deriveDirectionLabel({ amount: "0.00" })).toBe("—");
    expect(deriveDirectionLabel({ amount: "nope" })).toBe("—");
  });
});

/**
 * §12.7zou/zvu: the Account-type column — the bound account's kind in
 * human words; "Unbound" without a binding.
 */
describe("deriveAccountTypeLabel", () => {
  it("labels a bound checking account as Checking", () => {
    expect(deriveAccountTypeLabel(ACCOUNTS.get(1))).toBe("Checking");
  });

  it("labels a bound mortgage account as Mortgage", () => {
    expect(deriveAccountTypeLabel(ACCOUNTS.get(2))).toBe("Mortgage");
  });

  it("labels the debt-family kinds from the shared vocabulary", () => {
    const card: Account = {
      ...(ACCOUNTS.get(1) as Account),
      id: 3,
      kind: "credit_card",
      label: "Capital One Card",
    };
    expect(deriveAccountTypeLabel(card)).toBe("Credit card");
    const savings: Account = {
      ...(ACCOUNTS.get(1) as Account),
      id: 4,
      kind: "savings",
    };
    expect(deriveAccountTypeLabel(savings)).toBe("Savings");
  });

  it("capitalizes an unknown kind as its raw value", () => {
    const wallet: Account = {
      ...(ACCOUNTS.get(1) as Account),
      id: 5,
      kind: "wallet" as Account["kind"],
    };
    expect(deriveAccountTypeLabel(wallet)).toBe("Wallet");
  });

  it("reads an unbound row as Unbound", () => {
    expect(deriveAccountTypeLabel(undefined)).toBe("Unbound");
  });
});

/**
 * §12.7zvv: the Financial-institution column — the row's stamped
 * institution FK resolves through the institutions list (the FK is the
 * source of truth), with the bound account's cached institution as the
 * fallback and "—" for a row with no institution.
 */
describe("deriveInstitutionLabel", () => {
  const INSTITUTIONS: ReadonlyMap<number, string> = new Map([
    [1, "Capital One"],
    [2, "Navy Federal Credit Union"],
  ]);

  it("reads the stamped id through the institution list", () => {
    expect(deriveInstitutionLabel(1, INSTITUTIONS)).toBe("Capital One");
    expect(deriveInstitutionLabel(2, INSTITUTIONS)).toBe("Navy Federal Credit Union");
  });

  it("falls back to the bound account's cached institution for an unlisted id", () => {
    // The institutions list failed / the id is stale — the account's
    // denormalized cache keeps the column alive (never a crash).
    expect(deriveInstitutionLabel(9, INSTITUTIONS, "Bank of America")).toBe(
      "Bank of America",
    );
  });

  it("reads an unstamped row as an em dash", () => {
    expect(deriveInstitutionLabel(null, INSTITUTIONS)).toBe("—");
    expect(deriveInstitutionLabel(undefined, INSTITUTIONS)).toBe("—");
    // A stamped id whose lookup misses AND no bound account → "—".
    expect(deriveInstitutionLabel(9, INSTITUTIONS)).toBe("—");
  });
});

/**
 * §12.7zvv: the Account-number column — the account number the import
 * IDENTIFIED (the bound account's number); "" when unbound.
 */
describe("deriveAccountNumberLabel", () => {
  it("reads the bound account's number", () => {
    expect(deriveAccountNumberLabel(ACCOUNTS.get(1))).toBe("334028955110");
  });

  it("reads an unbound row as empty", () => {
    expect(deriveAccountNumberLabel(undefined)).toBe("");
  });
});

/**
 * §12.7zzy: the "Goes to" column — the bound-ACCOUNT NAME (the user's
 * ask: "the goes to shows us the account name for example capital one");
 * "Unbound" when the row carries no account. The view tabs keep filtering
 * on the destination (the worlds) — this is the account label only.
 */
describe("deriveAccountNameLabel", () => {
  it("reads the bound account's display name", () => {
    // The display name wins over the label when the user set one.
    const named: Account = {
      ...(ACCOUNTS.get(1) as Account),
      display_name: "My Checking",
    };
    expect(deriveAccountNameLabel(named)).toBe("My Checking");
    // No display name → the label.
    expect(deriveAccountNameLabel(ACCOUNTS.get(1))).toBe("BOA Checking");
    // No label → institution + number.
    const bare: Account = {
      ...(ACCOUNTS.get(1) as Account),
      label: "",
      display_name: "",
    };
    expect(deriveAccountNameLabel(bare)).toBe("Bank of America 334028955110");
  });

  it("reads an unbound row as Unbound", () => {
    expect(deriveAccountNameLabel(undefined)).toBe("Unbound");
  });
});