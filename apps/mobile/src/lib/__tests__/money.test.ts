import {
  compareDecimal,
  formatMoney,
  formatMoneyShort,
  formatNumber,
  formatPrice,
  formatQuantity,
  fractionToPercent,
  isDecimal,
  isNegative,
  negate,
  parseDecimalInput,
  percentToFraction,
  percentsTotal100,
  roundDecimal,
  subtractDecimal,
  sumDecimals,
} from "../money";

describe("isDecimal", () => {
  it("accepts plain integers", () => expect(isDecimal("42")).toBe(true));
  it("accepts decimals", () => expect(isDecimal("1.23")).toBe(true));
  it("accepts negative values", () => expect(isDecimal("-99.5")).toBe(true));
  it("accepts leading/trailing whitespace", () => expect(isDecimal("  7 ")).toBe(true));
  it("rejects empty string", () => expect(isDecimal("")).toBe(false));
  it("rejects letters", () => expect(isDecimal("abc")).toBe(false));
  it("rejects comma-grouped numbers", () => expect(isDecimal("1,234")).toBe(false));
});

describe("roundDecimal", () => {
  it("rounds half up", () => expect(roundDecimal("2.345", 2)).toBe("2.35"));
  it("rounds half up for negative", () => expect(roundDecimal("-2.345", 2)).toBe("-2.35"));
  it("pads with trailing zeros", () => expect(roundDecimal("1", 2)).toBe("1.00"));
  it("rounds to 0 places", () => expect(roundDecimal("9.9", 0)).toBe("10"));
  it("strips leading zeros", () => expect(roundDecimal("007.5", 1)).toBe("7.5"));
  it("returns input unchanged for non-decimal", () => expect(roundDecimal("abc", 2)).toBe("abc"));
  it("handles carry through the integer part", () => expect(roundDecimal("99.999", 2)).toBe("100.00"));
  it("negative zero becomes unsigned", () => expect(roundDecimal("-0.001", 2)).toBe("0.00"));
});

describe("formatNumber", () => {
  it("groups thousands", () => expect(formatNumber("1234567.891")).toBe("1,234,567.89"));
  it("handles negative", () => expect(formatNumber("-1234.5", 2)).toBe("-1,234.50"));
  it("no decimal when places = 0", () => expect(formatNumber("42", 0)).toBe("42"));
});

describe("formatMoney", () => {
  it("formats GBP with symbol", () => expect(formatMoney("1234.5", "GBP")).toBe("£1,234.50"));
  it("formats USD", () => expect(formatMoney("12", "USD")).toBe("$12.00"));
  it("formats EUR", () => expect(formatMoney("-99.9", "EUR")).toBe("-€99.90"));
  it("formats unknown currency as suffix", () => expect(formatMoney("5", "CHF")).toBe("5.00 CHF"));
  it("formats GBX as pence", () => expect(formatMoney("812.5", "GBX")).toBe("812.5p"));
  it("returns em dash for null", () => expect(formatMoney(null, "GBP")).toBe("\u2014"));
  it("returns em dash for undefined", () => expect(formatMoney(undefined, "GBP")).toBe("\u2014"));
  it("returns non-decimal input as-is", () => expect(formatMoney("N/A", "GBP")).toBe("N/A"));
  it("negative with symbol", () => expect(formatMoney("-42.1", "GBP")).toBe("-£42.10"));
});

describe("formatPrice", () => {
  it("keeps up to 4 dp for precision", () => expect(formatPrice("146.8006", "GBP")).toBe("£146.8006"));
  it("drops trailing zeros past 2dp", () => expect(formatPrice("12.50", "GBP")).toBe("£12.50"));
  it("uses 3dp when needed", () => expect(formatPrice("12.345", "GBP")).toBe("£12.345"));
  it("GBX goes through formatMoney", () => expect(formatPrice("812.5", "GBX")).toBe("812.5p"));
  it("handles null", () => expect(formatPrice(null, "GBP")).toBe("\u2014"));
});

describe("formatMoneyShort", () => {
  it("rounds to whole pounds", () => expect(formatMoneyShort("1234567.89", "GBP")).toBe("£1,234,568"));
});

describe("formatQuantity", () => {
  it("drops trailing zeros", () => expect(formatQuantity("10.500000")).toBe("10.5"));
  it("groups thousands", () => expect(formatQuantity("1234")).toBe("1,234"));
  it("returns em dash for null", () => expect(formatQuantity(null)).toBe("\u2014"));
  it("returns em dash for undefined", () => expect(formatQuantity(undefined)).toBe("\u2014"));
  it("handles negative", () => expect(formatQuantity("-3.140000")).toBe("-3.14"));
});

describe("isNegative", () => {
  it("true for negative values", () => expect(isNegative("-5")).toBe(true));
  it("false for positive", () => expect(isNegative("5")).toBe(false));
  it("false for negative zero", () => expect(isNegative("-0")).toBe(false));
  it("false for -0.00", () => expect(isNegative("-0.00")).toBe(false));
});

describe("negate", () => {
  it("negates positive", () => expect(negate("5")).toBe("-5"));
  it("negates negative", () => expect(negate("-5")).toBe("5"));
  it("zero stays zero", () => expect(negate("0")).toBe("0"));
  it("negative zero stays zero", () => expect(negate("-0")).toBe("0"));
});

describe("parseDecimalInput", () => {
  it("strips commas and symbols", () => expect(parseDecimalInput("£1,234.50")).toBe("1234.50"));
  it("returns null for empty", () => expect(parseDecimalInput("")).toBeNull());
  it("returns null for non-numeric", () => expect(parseDecimalInput("abc")).toBeNull());
  it("returns null for too many decimal places", () => expect(parseDecimalInput("1.1234567")).toBeNull());
  it("accepts up to 6 dp by default", () => expect(parseDecimalInput("1.123456")).toBe("1.123456"));
  it("respects maxPlaces", () => expect(parseDecimalInput("1.123", 2)).toBeNull());
});

describe("sumDecimals", () => {
  it("sums values", () => expect(sumDecimals(["1.5", "2.5", "3"])).toBe("7"));
  it("ignores nulls", () => expect(sumDecimals(["10", null, undefined])).toBe("10"));
  it("returns 0 for empty", () => expect(sumDecimals([])).toBe("0"));
  it("handles negative values", () => expect(sumDecimals(["10", "-3.5"])).toBe("6.5"));
});

describe("subtractDecimal", () => {
  it("subtracts", () => expect(subtractDecimal("10", "3.5")).toBe("6.5"));
  it("can go negative", () => expect(subtractDecimal("1", "2")).toBe("-1"));
});

describe("fractionToPercent", () => {
  it("converts 0.6 to 60", () => expect(fractionToPercent("0.6")).toBe("60"));
  it("converts 1 to 100", () => expect(fractionToPercent("1")).toBe("100"));
  it("converts 0.055 to 5.5", () => expect(fractionToPercent("0.055")).toBe("5.5"));
});

describe("percentToFraction", () => {
  it("converts 60 to 0.6", () => expect(percentToFraction("60")).toBe("0.6"));
  it("returns null for invalid", () => expect(percentToFraction("abc")).toBeNull());
  it("returns null for >4dp", () => expect(percentToFraction("1.12345")).toBeNull());
});

describe("percentsTotal100", () => {
  it("true when they add up", () => expect(percentsTotal100(["60", "40"])).toBe(true));
  it("false when they don't", () => expect(percentsTotal100(["60", "30"])).toBe(false));
  it("handles decimals", () => expect(percentsTotal100(["33.333333", "66.666667"])).toBe(true));
});

describe("compareDecimal", () => {
  it("equal values return 0", () => expect(compareDecimal("5", "5")).toBe(0));
  it("a < b returns negative", () => expect(compareDecimal("1", "2")).toBeLessThan(0));
  it("a > b returns positive", () => expect(compareDecimal("10", "2")).toBeGreaterThan(0));
  it("handles negatives", () => expect(compareDecimal("-3", "1")).toBeLessThan(0));
  it("both negative", () => expect(compareDecimal("-1", "-5")).toBeGreaterThan(0));
  it("zeros are equal", () => expect(compareDecimal("0", "-0")).toBe(0));
  it("compares by magnitude with decimals", () => expect(compareDecimal("1.001", "1.0001")).toBeGreaterThan(0));
});
