import { describe, expect, it } from "vitest";

import { deriveDestination, deriveLegLabel } from "./AllTransactionsTab";

const TRANSFERS = new Set(["Transfers"]);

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