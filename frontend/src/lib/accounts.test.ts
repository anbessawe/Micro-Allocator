import { describe, expect, it } from "vitest";

import type { Account } from "@/types";

import {
  accountDisplayName,
  accountKindLabel,
  bankCommitAccountIds,
  defaultBankSelections,
  groupAccountsByKind,
  parseAccountLabel,
} from "./accounts";

function account(overrides: Partial<Account> = {}): Account {
  return {
    id: 1,
    institution: "Bank of America",
    kind: "checking",
    account_number: "334028955110",
    label: "BOA Checking",
    is_asset: true,
    interest_rate_percent: null,
    lender: "",
    loan_number: "",
    notes: "",
    transaction_count: 0,
    created_at: "2026-12-21T00:00:00Z",
    updated_at: "2026-12-21T00:00:00Z",
    ...overrides,
  };
}

describe("accountKindLabel", () => {
  it("labels known kinds", () => {
    expect(accountKindLabel("checking")).toBe("Checking");
    expect(accountKindLabel("credit_card")).toBe("Credit card");
    expect(accountKindLabel("mortgage")).toBe("Mortgage");
  });

  it("capitalizes unknown kinds as a fallback", () => {
    expect(accountKindLabel("wallet")).toBe("Wallet");
  });
});

describe("accountDisplayName", () => {
  it("prefers the display name", () => {
    expect(
      accountDisplayName(account({ display_name: "Capital One" })),
    ).toBe("Capital One");
  });

  it("prefers the label", () => {
    expect(accountDisplayName(account())).toBe("BOA Checking");
  });

  it("falls back to institution + number", () => {
    expect(accountDisplayName(account({ label: "", account_number: "6132" }))).toBe(
      "Bank of America 6132",
    );
  });

  it("falls back to the institution alone", () => {
    expect(accountDisplayName(account({ label: "", account_number: "" }))).toBe(
      "Bank of America",
    );
  });

  it("treats a whitespace-only display name as unset", () => {
    expect(accountDisplayName(account({ display_name: "   " }))).toBe("BOA Checking");
  });
});

describe("groupAccountsByKind", () => {
  it("groups in kind order and omits empty kinds", () => {
    const groups = groupAccountsByKind([
      account({ id: 2, kind: "mortgage", label: "NFCU Mortgage" }),
      account({ id: 1, kind: "checking" }),
      account({ id: 3, kind: "credit_card", label: "BOA Visa" }),
    ]);
    expect(groups.map((group) => group.kind)).toEqual([
      "checking",
      "credit_card",
      "mortgage",
    ]);
    expect(groups[0].accounts).toHaveLength(1);
  });

  it("returns nothing for an empty list", () => {
    expect(groupAccountsByKind([])).toEqual([]);
  });
});

describe("bankCommitAccountIds", () => {
  const labels = ["BOA Checking 3340 2895 5110", "NFCU Savings 3097190072"];
  const matches = [account({ id: 7 }), null];

  it("uses explicit selections first", () => {
    expect(
      bankCommitAccountIds(labels, matches, {
        "BOA Checking 3340 2895 5110": 9,
        "NFCU Savings 3097190072": 11,
      }),
    ).toEqual([9, 11]);
  });

  it("falls back to preview matches, skipping unmatched labels", () => {
    expect(bankCommitAccountIds(labels, matches, {})).toEqual([7]);
  });

  it("treats an explicit null as unbound, even when a match exists", () => {
    expect(
      bankCommitAccountIds(labels, matches, {
        "BOA Checking 3340 2895 5110": null,
      }),
    ).toEqual([]);
  });
});

describe("defaultBankSelections", () => {
  it("pre-selects matched accounts and leaves unmatched null", () => {
    expect(
      defaultBankSelections(["A", "B"], [account({ id: 3 }), null]),
    ).toEqual({ A: 3, B: null });
  });

  it("handles missing match entries", () => {
    expect(defaultBankSelections(["A"], [])).toEqual({ A: null });
  });
});
describe("parseAccountLabel", () => {
  it("splits institution / kind / digits-only number", () => {
    const parsed = parseAccountLabel("EveryDay Checking - 7077096985");
    expect(parsed).not.toBeNull();
    expect(parsed?.institution).toBe("EveryDay");
    expect(parsed?.kind).toBe("checking");
    expect(parsed?.account_number).toBe("7077096985");
    expect(parsed?.label).toBe("EveryDay Checking - 7077096985");
  });

  it("reads a digitless keyword label's kind", () => {
    const parsed = parseAccountLabel("Membership Savings 3097190072");
    expect(parsed?.kind).toBe("savings");
    expect(parsed?.account_number).toBe("3097190072");
  });

  it("returns null without a 4+ digit number", () => {
    expect(parseAccountLabel("MICHAEL DAMTE HAILE")).toBeNull();
    expect(parseAccountLabel("   ")).toBeNull();
  });

  it("prefers 'credit card' over 'card' and 'money market' over 'savings'", () => {
    expect(parseAccountLabel("BOA Credit Card 4400 6600")?.kind).toBe("credit_card");
    expect(parseAccountLabel("NFCU Money Market 12345678")?.kind).toBe("savings");
  });

  it("strips trailing separators from the institution", () => {
    expect(parseAccountLabel("Navy Federal - 3097190072")?.institution).toBe(
      "Navy Federal",
    );
  });
});
