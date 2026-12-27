import { describe, expect, it } from "vitest";

import {
  addMoneyStrings,
  CALIBRATION_SECTIONS,
  CALIBRATION_SECTION_LABELS,
  CADENCE_LABELS,
  CADENCE_VALUES,
  calibrationDirection,
  calibrationErrorPercent,
  decimalToScaled,
  formatMoney,
  formatPercent,
  formatQuantity,
  formatSignedMoney,
  isCadenceValue,
  isCalibrationSection,
  isDecimalInRange,
  isIntegerInRange,
  isIsoDateString,
  isNegativeMoneyString,
  isNonNegativeDecimal,
  isPositiveDecimal,
  negatePositiveAmount,
  scaledSumEqualsOne,
  toIsoDateTime,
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

  it("formats numeric confidences with one decimal", () => {
    expect(formatPercent(85)).toBe("85.0%");
    expect(formatPercent(42.34)).toBe("42.3%");
    expect(formatPercent(0)).toBe("0.0%");
    expect(formatPercent(null)).toBe("—");
    expect(formatPercent(undefined)).toBe("—");
    expect(formatPercent(Number.NaN)).toBe("—");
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

  it("treats null and undefined (missing server values) as non-negative", () => {
    expect(isNegativeMoneyString(null)).toBe(false);
    expect(isNegativeMoneyString(undefined)).toBe(false);
  });
});

describe("calibration helpers", () => {
  it("exposes the three calibration sections with labels", () => {
    expect(CALIBRATION_SECTIONS).toEqual(["overall", "incomes", "payments"]);
    for (const section of CALIBRATION_SECTIONS) {
      expect(isCalibrationSection(section)).toBe(true);
      expect(CALIBRATION_SECTION_LABELS[section]).toBeTruthy();
    }
    expect(isCalibrationSection("investments")).toBe(false);
    expect(isCalibrationSection("")).toBe(false);
  });

  it("computes the signed error percent with ROUND_HALF_UP", () => {
    // 4800 vs 4000 -> +20.00%
    expect(calibrationErrorPercent("4000.00", "4800.00")).toBe("20.00");
    // 4000 vs 3600 -> -10.00%
    expect(calibrationErrorPercent("4000.00", "3600.00")).toBe("-10.00");
    // Exact match -> 0.00
    expect(calibrationErrorPercent("1000.00", "1000.00")).toBe("0.00");
    // Rounding: 100 vs 100.5 -> +0.50%
    expect(calibrationErrorPercent("100.00", "100.50")).toBe("0.50");
    // Half-up rounding: 1 vs 1.005 -> +0.50%
    expect(calibrationErrorPercent("1.00", "1.005")).toBe("0.50");
    // Negative projection: sign flips with the actual's direction.
    expect(calibrationErrorPercent("-100.00", "-120.00")).toBe("-20.00");
  });

  it("returns null for the division guard and malformed input", () => {
    expect(calibrationErrorPercent("0.00", "4800.00")).toBeNull();
    expect(calibrationErrorPercent("nope", "4800.00")).toBeNull();
    expect(calibrationErrorPercent("100.00", "")).toBeNull();
  });

  it("derives the direction word from the signed error", () => {
    expect(calibrationDirection("20.00")).toBe("high");
    expect(calibrationDirection("-10.00")).toBe("low");
    expect(calibrationDirection("0.00")).toBe("on target");
    expect(calibrationDirection("-0.00")).toBe("on target");
    expect(calibrationDirection("nope")).toBe("on target");
  });
});

/**
 * §12.7zxs: the datetime stamp must be IDEMPOTENT — the grid rows carry
 * the API's full ISO datetime (``TransactionResponse.date``), and a
 * blind ``T12:00:00`` append used to double-stamp (``…T12:00:00ZT12:00:00``)
 * and 422 every bulk PUT.
 */
describe("toIsoDateTime", () => {
  it("passes a full ISO datetime through unchanged", () => {
    expect(toIsoDateTime("2026-12-18T12:00:00Z")).toBe("2026-12-18T12:00:00Z");
    expect(toIsoDateTime("2026-12-18T12:00:00")).toBe("2026-12-18T12:00:00");
    expect(toIsoDateTime("2026-12-18t12:00:00")).toBe("2026-12-18t12:00:00");
    expect(toIsoDateTime(" 2026-12-18T12:00:00 ")).toBe("2026-12-18T12:00:00");
  });

  it("stamps a date-only input with noon", () => {
    expect(toIsoDateTime("2026-12-18")).toBe("2026-12-18T12:00:00");
    expect(toIsoDateTime(" 2026-12-18 ")).toBe("2026-12-18T12:00:00");
  });

  it("stamps a today-only input with the current time", () => {
    const now = new Date();
    const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
    const result = toIsoDateTime(today);
    expect(result.startsWith(`${today}T`)).toBe(true);
    expect(result).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/);
  });
});
