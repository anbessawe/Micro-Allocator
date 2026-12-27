import { describe, expect, it } from "vitest";

import { deriveDestination } from "./AllTransactionsCard";

const TRANSFERS = new Set(["Transfers"]);

/**
 * §12.7zxk: the destination derivation — the "Goes to" column AND the
 * tab membership share it, so the two never disagree.
 */
describe("deriveDestination", () => {
  it("files a transfer-category row under Transfers", () => {
    expect(
      deriveDestination({ amount: "-483.33", category: "Transfers", bucket: "payment" }, TRANSFERS),
    ).toBe("Transfers");
    // Either sign: transfers accept both (the outflow AND the inflow leg).
    expect(
      deriveDestination({ amount: "483.33", category: "Transfers", bucket: "deposit" }, TRANSFERS),
    ).toBe("Transfers");
  });

  it("files a bound mortgage account under Mortgages (even with a transfer-free category)", () => {
    expect(
      deriveDestination(
        { amount: "-2629.90", category: "Mortgage", bucket: "loan" },
        TRANSFERS,
        "mortgage",
      ),
    ).toBe("Mortgages");
    // The mortgage kind wins over the loan bucket (same answer) and over
    // the sign — a mortgage account's credit leg is still mortgage-world.
    expect(
      deriveDestination({ amount: "100.00", category: "Mortgage", bucket: null }, TRANSFERS, "mortgage"),
    ).toBe("Mortgages");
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
    // A transfer-category row bound to a mortgage account is still a
    // transfer (the Transfer row pairs it; nobody sums the legs).
    expect(
      deriveDestination(
        { amount: "-300.00", category: "Transfers", bucket: null },
        TRANSFERS,
        "mortgage",
      ),
    ).toBe("Transfers");
  });
});