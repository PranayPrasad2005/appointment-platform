import { describe, expect, it } from "vitest";

import { describeMinutes, splitMinutes, toMinutes } from "./units";

describe("splitMinutes", () => {
  it("shows a stored value in the largest whole unit", () => {
    expect(splitMinutes(1440)).toEqual({ value: 1, unit: "days" });
    expect(splitMinutes(43200)).toEqual({ value: 30, unit: "days" });
    expect(splitMinutes(120)).toEqual({ value: 2, unit: "hours" });
    expect(splitMinutes(60)).toEqual({ value: 1, unit: "hours" });
    expect(splitMinutes(0)).toEqual({ value: 0, unit: "hours" });
  });

  it("falls back to minutes instead of rounding", () => {
    expect(splitMinutes(90)).toEqual({ value: 90, unit: "minutes" });
  });

  it("can be limited to hours", () => {
    expect(splitMinutes(2880, ["hours"])).toEqual({ value: 48, unit: "hours" });
  });
});

describe("toMinutes", () => {
  it("converts back for the API", () => {
    expect(toMinutes(2, "days")).toBe(2880);
    expect(toMinutes(24, "hours")).toBe(1440);
    expect(toMinutes(0.25, "hours")).toBe(15);
    expect(toMinutes(45, "minutes")).toBe(45);
  });

  it("describes values in words", () => {
    expect(describeMinutes(1440)).toBe("1 day");
    expect(describeMinutes(180)).toBe("3 hours");
    expect(describeMinutes(90)).toBe("90 minutes");
  });
});
