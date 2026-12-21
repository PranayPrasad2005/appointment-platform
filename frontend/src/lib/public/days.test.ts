import { describe, expect, it } from "vitest";

import { slot } from "@/test/public-fixtures";

import { datesOf, lastBookableDay, periodOf, slotsByDate, slotsByPeriod, windowAt } from "./days";

describe("booking windows", () => {
  it("covers 14 days from the first", () => {
    const window = windowAt("2026-12-21", "2027-02-19")!;
    expect(window).toEqual({ from: "2026-12-21", to: "2027-01-03" });
    expect(datesOf(window)).toHaveLength(14);
  });

  it("stops at the last bookable day (today + horizon)", () => {
    const last = lastBookableDay("2026-12-21", 20);
    expect(last).toBe("2027-01-10");
    expect(windowAt("2027-01-04", last)).toEqual({ from: "2027-01-04", to: "2027-01-10" });
    expect(windowAt("2027-01-11", last)).toBeNull();
  });

  it("a one-day horizon gives today and tomorrow", () => {
    expect(datesOf(windowAt("2026-12-21", lastBookableDay("2026-12-21", 1))!)).toEqual(["2026-12-21", "2026-12-22"]);
  });
});

describe("grouping slots", () => {
  it("groups by the business's local date, not the device's (the device is in Los Angeles)", () => {
    // 00:30 in Kolkata on the 22nd is still the 21st in UTC and in Los Angeles.
    const early = slot("2026-12-22", "00:30");
    expect(early.start_at).toBe("2026-12-21T19:00:00Z");
    expect([...slotsByDate([early]).keys()]).toEqual(["2026-12-22"]);
  });

  it("splits morning, afternoon and evening at 12:00 and 17:00 local", () => {
    expect(periodOf(slot("2026-12-22", "11:59"))).toBe("morning");
    expect(periodOf(slot("2026-12-22", "12:00"))).toBe("afternoon");
    expect(periodOf(slot("2026-12-22", "16:59"))).toBe("afternoon");
    expect(periodOf(slot("2026-12-22", "17:00"))).toBe("evening");
  });

  it("leaves out empty periods and keeps their order", () => {
    const groups = slotsByPeriod([slot("2026-12-22", "18:00"), slot("2026-12-22", "09:00")]);
    expect(groups.map((g) => g.period)).toEqual(["morning", "evening"]);
  });
});
