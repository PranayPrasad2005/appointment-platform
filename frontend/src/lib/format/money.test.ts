import { describe, expect, it } from "vitest";

import { currencySymbol, formatMoney, fromMinor, isAmount, minorDigits, toMinor } from "./money";

describe("formatMoney", () => {
  it("formats paise as rupees with Indian digit grouping", () => {
    expect(formatMoney(12345650, "INR")).toBe("₹1,23,456.50");
    expect(formatMoney(49950, "INR")).toBe("₹499.50");
    expect(formatMoney(0, "INR")).toBe("₹0.00");
  });

  it("uses each currency's own minor digits", () => {
    expect(minorDigits("INR")).toBe(2);
    expect(minorDigits("JPY")).toBe(0);
    expect(minorDigits("KWD")).toBe(3);
    expect(formatMoney(1500, "JPY")).toBe("JP¥1,500");
  });

  it("knows the symbol to show before a price field", () => {
    expect(currencySymbol("INR")).toBe("₹");
  });
});

describe("toMinor", () => {
  it("converts typed rupees to paise without floating-point error", () => {
    expect(19.99 * 100).not.toBe(1999); // why this module exists
    expect(toMinor("19.99", "INR")).toBe(1999);
    expect(toMinor("499.5", "INR")).toBe(49950);
    expect(toMinor("500", "INR")).toBe(50000);
    expect(toMinor("1,200", "INR")).toBe(120000);
    expect(toMinor(" 0.05 ", "INR")).toBe(5);
    expect(toMinor("1500", "JPY")).toBe(1500);
  });

  it("refuses text that is not an amount", () => {
    expect(isAmount("12.345", "INR")).toBe(false);
    expect(isAmount("-5", "INR")).toBe(false);
    expect(isAmount("abc", "INR")).toBe(false);
    expect(isAmount("1.5", "JPY")).toBe(false);
    expect(isAmount("", "INR")).toBe(false);
    expect(() => toMinor("12.345", "INR")).toThrow(RangeError);
  });
});

describe("fromMinor", () => {
  it("fills a price field from stored paise", () => {
    expect(fromMinor(49950, "INR")).toBe("499.50");
    expect(fromMinor(50000, "INR")).toBe("500");
    expect(fromMinor(5, "INR")).toBe("0.05");
    expect(fromMinor(1500, "JPY")).toBe("1500");
  });

  it("round-trips", () => {
    for (const minor of [0, 1, 99, 100, 1999, 49950, 1234567]) expect(toMinor(fromMinor(minor, "INR"), "INR")).toBe(minor);
  });
});
