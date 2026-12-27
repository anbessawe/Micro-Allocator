import { describe, expect, it } from "vitest";

import {
  deriveBoundLabel,
  deriveDestination,
  deriveDirectionLabel,
  deriveLegLabel,
  deriveTransferTypeLabel,
  deriveWhereToLabel,
} from "./AllTransactionsTab";
import type { Account, TransferRow } from "@/types";

const TRANSFERS = new Set(["Transfers"]);

/** §12.7zou: the fixture accounts for the Where-to derivation — account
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
 * §12.7zxm re-order: the ``loan`` bucket wins FIRST (a loan payment off
 * any account files under Loans even when its category says Transfers —
 * prod's loan-bucket row used to vanish into Transfers and leave the
 * Loans chip at 0), and the ``Mortgage`` category on a plain account
 * files under Mortgages (prod's NewRez row used to fall to Payments).
 *
 * §12.7zxo: the transfer-category rule is PAIRED-only — an unpaired
 * transfer row files by its category signals instead (Debt Payments →
 * Loans, Refund → Refunds, the rest by sign), and the ``Refund``
 * category has its own Refunds tab.
 */
describe("deriveDestination", () => {
  it("files a PAIRED transfer-category row under Transfers", () => {
    expect(
      deriveDestination(
        { amount: "-483.33", category: "Transfers", bucket: "payment" },
        TRANSFERS,
        undefined,
        true,
      ),
    ).toBe("Transfers");
    // Either sign: transfers accept both (the outflow AND the inflow leg).
    expect(
      deriveDestination(
        { amount: "483.33", category: "Transfers", bucket: "deposit" },
        TRANSFERS,
        undefined,
        true,
      ),
    ).toBe("Transfers");
  });

  it("§12.7zxo: an UNPAIRED transfer row files by its signals, not Transfers", () => {
    // Prod's unpaired card-payment family (20 rows on the credit card):
    // without a pair link they are not really transfers — they file by
    // sign (the negative outflow legs → Payments).
    expect(
      deriveDestination(
        { amount: "-2748.69", category: "Transfers", bucket: "payment" },
        TRANSFERS,
        "checking",
        false,
      ),
    ).toBe("Payments");
    expect(
      deriveDestination(
        { amount: "2000.00", category: "Transfers", bucket: "deposit" },
        TRANSFERS,
        "credit_card",
        false,
      ),
    ).toBe("Incomes");
    // But the CATEGORY signals still win: a Debt Payments category on an
    // unpaired transfer row files under Loans.
    expect(
      deriveDestination(
        { amount: "-1857.79", category: "Debt Payments", bucket: null },
        TRANSFERS,
        "checking",
        false,
      ),
    ).toBe("Loans");
  });

  it("§12.7zxo: the Debt Payments category files under Loans", () => {
    expect(
      deriveDestination(
        { amount: "-900.00", category: "Debt Payments", bucket: null },
        TRANSFERS,
        "checking",
      ),
    ).toBe("Loans");
  });

  it("§12.7zxo: the Refund category files under Refunds (either sign)", () => {
    // The §12.7c sign-agnostic refund family gets its own tab.
    expect(
      deriveDestination(
        { amount: "450.00", category: "Refund", bucket: "deposit" },
        TRANSFERS,
        "credit_card",
      ),
    ).toBe("Refunds");
    expect(
      deriveDestination(
        { amount: "-25.91", category: "Refund", bucket: null },
        TRANSFERS,
      ),
    ).toBe("Refunds");
  });

  it("files a bound mortgage account under Mortgages (even with a transfer-free category)", () => {
    expect(
      deriveDestination(
        { amount: "-2629.90", category: "Mortgage", bucket: "payment" },
        TRANSFERS,
        "mortgage",
      ),
    ).toBe("Mortgages");
    // The mortgage kind wins over the sign — a mortgage account's credit
    // leg is still mortgage-world. (§12.7zxm: the loan bucket still wins
    // FIRST, so a loan-bucketed row on the mortgage account files under
    // Loans — the bucket is the explicit servicing tag.)
    expect(
      deriveDestination({ amount: "100.00", category: "Mortgage", bucket: null }, TRANSFERS, "mortgage"),
    ).toBe("Mortgages");
    expect(
      deriveDestination(
        { amount: "-900.00", category: "Mortgage", bucket: "loan" },
        TRANSFERS,
        "mortgage",
      ),
    ).toBe("Loans");
  });

  it("files a loan-bucket row on a non-mortgage account under Loans", () => {
    expect(
      deriveDestination(
        { amount: "-900.00", category: "Debt Payments", bucket: "loan" },
        TRANSFERS,
        "checking",
      ),
    ).toBe("Loans");
    expect(
      deriveDestination({ amount: "-900.00", category: "Debt Payments", bucket: "loan" }, TRANSFERS),
    ).toBe("Loans");
  });

  it("§12.7zxm: the loan bucket beats a transfer category (Loans no longer empty)", () => {
    // Prod's loan-bucket row (id 14207) carries a Transfers category —
    // the loan bucket must still claim it, else the Loans chip stays 0.
    expect(
      deriveDestination(
        { amount: "-300.00", category: "Transfers", bucket: "loan" },
        TRANSFERS,
        "checking",
      ),
    ).toBe("Loans");
  });

  it("§12.7zxm: the Mortgage category on a plain account files under Mortgages", () => {
    // Prod's NewRez row (id 14211) carries the Mortgage category on a
    // plain checking account — no mortgage-kind account exists in prod.
    expect(
      deriveDestination(
        { amount: "-1400.00", category: "Mortgage", bucket: "payment" },
        TRANSFERS,
        "checking",
      ),
    ).toBe("Mortgages");
    // Unbound too: the category signal stands alone.
    expect(
      deriveDestination({ amount: "-1400.00", category: "Mortgage", bucket: null }, TRANSFERS),
    ).toBe("Mortgages");
  });

  it("splits the rest by sign: positive Incomes, negative Payments", () => {
    expect(
      deriveDestination({ amount: "483.33", category: "Other Income", bucket: "deposit" }, TRANSFERS),
    ).toBe("Incomes");
    expect(
      deriveDestination({ amount: "-20.29", category: "Groceries", bucket: "payment" }, TRANSFERS),
    ).toBe("Payments");
    // Unbucketed legacy rows still file by sign.
    expect(
      deriveDestination({ amount: "-5.00", category: "Other Expenses", bucket: null }, TRANSFERS, "checking"),
    ).toBe("Payments");
  });

  it("checks the transfer category before the account kind", () => {
    // A PAIRED transfer-category row bound to a mortgage account is still
    // a transfer (the Transfer row pairs it; nobody sums the legs).
    expect(
      deriveDestination(
        { amount: "-300.00", category: "Transfers", bucket: null },
        TRANSFERS,
        "mortgage",
        true,
      ),
    ).toBe("Transfers");
    // §12.7zxo: UNPAIRED, the mortgage account kind wins instead.
    expect(
      deriveDestination(
        { amount: "-300.00", category: "Transfers", bucket: null },
        TRANSFERS,
        "mortgage",
        false,
      ),
    ).toBe("Mortgages");
  });
});

/**
 * §12.7zxs: the Leg column's display rule — the committed ledger's
 * counterpart of the preview grid's Paired/Unpaired badge.
 */
describe("deriveLegLabel", () => {
  it("marks a PAIRED transfer-category row as Paired", () => {
    expect(
      deriveLegLabel({ category: "Transfers", transfer_pair_id: 5 }, TRANSFERS),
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
 * §12.7zou: the Where-to column's display rule — the Account column
 * holds the account the statement was pulled INTO; this column holds
 * where a PAIRED transfer leg's money ended (a different account, a
 * loan or a mortgage).
 */
describe("deriveWhereToLabel", () => {
  it("marks every non-transfer row with an em dash", () => {
    expect(
      deriveWhereToLabel(
        { category: "Groceries", account_id: 1 },
        TRANSFERS,
        TRANSFER,
        ACCOUNTS,
      ),
    ).toBe("—");
    expect(
      deriveWhereToLabel({ category: "Mortgage" }, TRANSFERS, TRANSFER, ACCOUNTS),
    ).toBe("—");
  });

  it("marks an UNPAIRED transfer row as Unpaired (no ledger row to resolve)", () => {
    expect(
      deriveWhereToLabel(
        { category: "Transfers", account_id: 1 },
        TRANSFERS,
        undefined,
        ACCOUNTS,
      ),
    ).toBe("Unpaired");
  });

  it("resolves a PAIRED outflow leg to the transfer's TO side (the mortgage)", () => {
    expect(
      deriveWhereToLabel(
        { category: "Transfers", account_id: 1, direction: "outflow" },
        TRANSFERS,
        TRANSFER,
        ACCOUNTS,
      ),
    ).toBe("NFCU Mortgage");
  });

  it("resolves a PAIRED inflow leg back to the transfer's FROM side", () => {
    expect(
      deriveWhereToLabel(
        { category: "Transfers", account_id: 2, direction: "inflow" },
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
      deriveWhereToLabel(
        { category: "Transfers", account_id: 1, direction: "transfer" },
        TRANSFERS,
        TRANSFER,
        ACCOUNTS,
      ),
    ).toBe("NFCU Mortgage");
    // The inflow leg (account 2) → the counterpart is the FROM side.
    expect(
      deriveWhereToLabel(
        { category: "Transfers", account_id: 2, direction: "transfer" },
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
      deriveWhereToLabel(
        { category: "Transfers", account_id: 1, direction: "outflow" },
        TRANSFERS,
        halfBound,
        ACCOUNTS,
      ),
    ).toBe("— unbound —");
  });
});

/**
 * §12.7zou: the Transfer-type column's three-value vocabulary — every
 * transaction is either a Transfer, a Refund or a Payment.
 */
describe("deriveTransferTypeLabel", () => {
  it("labels a transfer-category row as Transfer", () => {
    expect(deriveTransferTypeLabel({ category: "Transfers" }, TRANSFERS)).toBe(
      "Transfer",
    );
  });

  it("labels the Refund category as Refund", () => {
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
 * §12.7zou: the Bound column — what the row's account binding is: the
 * bound account's name + its kind in parentheses, "Unbound" otherwise.
 */
describe("deriveBoundLabel", () => {
  it("reads a bound checking account as \"(account)\"", () => {
    expect(deriveBoundLabel(ACCOUNTS.get(1))).toBe("BOA Checking (account)");
  });

  it("reads a bound mortgage account as \"(mortgage)\"", () => {
    expect(deriveBoundLabel(ACCOUNTS.get(2))).toBe("NFCU Mortgage (mortgage)");
  });

  it("reads a bound debt-family account as \"(loan)\"", () => {
    const loan: Account = {
      ...(ACCOUNTS.get(1) as Account),
      id: 3,
      kind: "credit_card",
      label: "Capital One Card",
    };
    expect(deriveBoundLabel(loan)).toBe("Capital One Card (loan)");
  });

  it("reads an unbound row as Unbound", () => {
    expect(deriveBoundLabel(undefined)).toBe("Unbound");
  });
});