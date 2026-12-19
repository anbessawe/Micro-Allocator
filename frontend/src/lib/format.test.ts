import { describe, expect, it } from "vitest";

import {
  addMoneyStrings,
  CADENCE_LABELS,
  CADENCE_VALUES,
  decimalToScaled,
  formatMoney,
  formatPercent,
  formatQuantity,
  formatSignedMoney,
  isCadenceValue,
  isDecimalInRange,
  isIntegerInRange,
  isIsoDateString,
  isNegativeMoneyString,
  isNonNegativeDecimal,
  isPositiveDecimal,
  negatePositiveAmount,
  scaledSumEqualsOne,
  validatePositiveAmount,
} from "./format";

describe("formatMoney", () => {
  it.each([
    ["1234.56", "$1,234.56"],
    ["0", "$0.00"],
    ["0.5", "$0.50"],
    ["-1234.5", "-$1,234.50"],
    ["+100", "$100.00"],
    ["1000000.999", "$1,000,000.99"],
    ["not-a-number", "not-a-number"],
    ["", "—"],
    [null, "—"],
    [undefined, "—"],
  ])("formats %s as %s", (input, expected) => {
    expect(formatMoney(input)).toBe(expected);
  });
});

describe("formatSignedMoney", () => {
  it.each([
    ["+12.30", "+$12.30"],
    ["-12.30", "-$12.30"],
    ["5", "$5.00"],
    ["bad", "bad"],
    [null, "—"],
  ])("formats %s as %s", (input, expected) => {
    expect(formatSignedMoney(input)).toBe(expected);
  });
});

describe("formatQuantity", () => {
  it("trims trailing zeros and groups thousands", () => {
    expect(formatQuantity("12.340000000")).toBe("12.34");
    expect(formatQuantity("1000000.123456789")).toBe("1,000,000.123456");
    expect(formatQuantity("-0.500000")).toBe("-0.5");
    expect(formatQuantity("42")).toBe("42");
    expect(formatQuantity(null)).toBe("—");
  });
});

describe("formatPercent", () => {
  // Note: formatPercent truncates at two decimals instead of padding.
  it.each([
    ["12.5", "12.5%"],
    ["0", "0.00%"],
    ["-3.256", "-3.25%"],
    ["oops", "oops"],
  ])("formats %s as %s", (input, expected) => {
    expect(formatPercent(input)).toBe(expected);
  });
});

describe("addMoneyStrings", () => {
  it("adds decimal strings exactly (no float drift)", () => {
    expect(addMoneyStrings("0.10", "0.20")).toBe("0.30");
    expect(addMoneyStrings("10.50", "-3.25")).toBe("7.25");
    expect(addMoneyStrings("-0.10", "-0.20")).toBe("-0.30");
    expect(addMoneyStrings("10.00", "-10.00")).toBe("0.00");
  });

  it("ignores null, undefined and malformed values", () => {
    expect(addMoneyStrings(null, "1.25", undefined, "nope", "2.75")).toBe("4.00");
    expect(addMoneyStrings()).toBe("0.00");
  });
});

describe("decimalToScaled", () => {
  it("converts decimal strings to scaled BigInt values", () => {
    expect(decimalToScaled("1.5", 6)).toBe(1_500_000n);
    expect(decimalToScaled("-0.000001", 6)).toBe(-1n);
    expect(decimalToScaled("0", 4)).toBe(0n);
    expect(decimalToScaled(" 2.25 ", 2)).toBe(225n);
  });

  it("rejects too many decimals and non-decimal input", () => {
    expect(decimalToScaled("1.2345678", 6)).toBeNull();
    expect(decimalToScaled("1e3", 6)).toBeNull();
    expect(decimalToScaled("abc", 6)).toBeNull();
    expect(decimalToScaled("", 6)).toBeNull();
  });
});

describe("scaledSumEqualsOne", () => {
  it("checks allocations sum to exactly 1.0000", () => {
    expect(scaledSumEqualsOne(["0.6", "0.4"])).toBe(true);
    expect(scaledSumEqualsOne(["0.25", "0.25", "0.5"])).toBe(true);
    expect(scaledSumEqualsOne(["0.6", "0.5"])).toBe(false);
    expect(scaledSumEqualsOne(["-0.5", "1.5"])).toBe(false);
    expect(scaledSumEqualsOne(["0.12345", "0.87655"])).toBe(false);
  });
});

describe("validatePositiveAmount", () => {
  it.each([
    ["10.50", "10.50"],
    [" 5 ", "5"],
    ["0.01", "0.01"],
    ["0", null],
    ["0.00", null],
    ["-5", null],
    ["10.555", null],
    ["abc", null],
    ["", null],
  ])("validates %s as %s", (input, expected) => {
    expect(validatePositiveAmount(input)).toBe(expected);
  });
});

describe("negatePositiveAmount", () => {
  it("returns the negated amount only for valid positive input", () => {
    expect(negatePositiveAmount("12.30")).toBe("-12.30");
    expect(negatePositiveAmount("0")).toBeNull();
    expect(negatePositiveAmount("-1")).toBeNull();
  });
});

describe("decimal range helpers", () => {
  it("evaluates non-negative, positive and bounded decimals", () => {
    expect(isNonNegativeDecimal("0")).toBe(true);
    expect(isNonNegativeDecimal("-0.01")).toBe(false);
    expect(isNonNegativeDecimal("0.0000001")).toBe(false);
    expect(isPositiveDecimal("0")).toBe(false);
    expect(isPositiveDecimal("0.000001")).toBe(true);
    expect(isDecimalInRange("0.02", "-0.05", "0.05")).toBe(true);
    expect(isDecimalInRange("-0.05", "-0.05", "0.05")).toBe(true);
    expect(isDecimalInRange("0.06", "-0.05", "0.05")).toBe(false);
    expect(isDecimalInRange("bad", "-1", "1")).toBe(false);
  });
});

describe("isIsoDateString", () => {
  it.each([
    ["2026-02-28", true],
    ["2026-02-29", false],
    ["2024-02-29", true],
    ["2026-12-31", true],
    ["12/31/2026", false],
    ["2026-13-01", false],
  ])("checks %s as %s", (input, expected) => {
    expect(isIsoDateString(input)).toBe(expected);
  });
});

describe("isIntegerInRange", () => {
  it("accepts only integers within the inclusive bounds", () => {
    expect(isIntegerInRange("1", 1, 3)).toBe(true);
    expect(isIntegerInRange("3", 1, 3)).toBe(true);
    expect(isIntegerInRange("0", 1, 3)).toBe(false);
    expect(isIntegerInRange("4", 1, 3)).toBe(false);
    expect(isIntegerInRange("1.5", 1, 3)).toBe(false);
    expect(isIntegerInRange("abc", 1, 3)).toBe(false);
  });
});

describe("cadence helpers", () => {
  it("accepts exactly the four backend cadence values", () => {
    expect(CADENCE_VALUES).toEqual(["monthly", "quarterly", "annual", "one_time"]);
    for (const value of CADENCE_VALUES) {
      expect(isCadenceValue(value)).toBe(true);
    }
    expect(CADENCE_LABELS.monthly).toBe("Monthly");
    expect(CADENCE_LABELS.one_time).toBe("One-time");
  });

  it.each(["weekly", "Monthly", "", "biennially", "daily"])(
    "rejects %s",
    (value) => {
      expect(isCadenceValue(value)).toBe(false);
    },
  );
});

describe("isNegativeMoneyString", () => {
  it("detects strictly negative money strings", () => {
    expect(isNegativeMoneyString("-0.01")).toBe(true);
    expect(isNegativeMoneyString("-1234.56")).toBe(true);
    expect(isNegativeMoneyString(" -5.00 ")).toBe(true);
  });

  it("treats zero, positive and malformed input as non-negative", () => {
    expect(isNegativeMoneyString("0")).toBe(false);
    expect(isNegativeMoneyString("-0.00")).toBe(false);
    expect(isNegativeMoneyString("0.00")).toBe(false);
    expect(isNegativeMoneyString("12.5")).toBe(false);
    expect(isNegativeMoneyString("")).toBe(false);
    expect(isNegativeMoneyString("nope")).toBe(false);
  });
});
