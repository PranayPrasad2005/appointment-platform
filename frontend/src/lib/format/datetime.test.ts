import { describe, expect, it } from "vitest";

import {
  addDays,
  formatWallDay,
  describeWallRange,
  formatClock,
  formatDate,
  formatDateTime,
  formatDuration,
  formatTime,
  formatWallDate,
  formatWallTime,
  localDateKey,
  todayKey,
} from "./datetime";

describe("the test environment", () => {
  it("runs in a device zone that is neither UTC nor India", () => {
    // 1 Jan 2026 is winter in Los Angeles: UTC-8, so the offset is +480 minutes.
    expect(new Date("2026-01-01T00:00:00Z").getTimezoneOffset()).toBe(480);
  });
});

describe("Asia/Kolkata", () => {
  const tz = "Asia/Kolkata";

  it("shows 03:30 UTC as 9:00 am", () => {
    expect(formatTime("2026-12-21T03:30:00Z", tz)).toBe("9:00 am");
    expect(formatDate("2026-12-21T03:30:00Z", tz)).toBe("Mon, 21 Dec, 2026");
  });

  it("puts a late-evening UTC instant on the next local day", () => {
    // 20:00 UTC on 31 Dec is 01:30 on 1 Jan in India (and noon on 31 Dec in Los Angeles).
    const instant = "2026-12-31T20:00:00Z";
    expect(localDateKey(instant, tz)).toBe("2027-01-01");
    expect(formatDateTime(instant, tz)).toBe("Fri, 1 Jan, 2027, 1:30 am");
  });

  it("reads offsets in the API's strings", () => {
    expect(formatTime("2026-12-21T09:00:00+05:30", tz)).toBe("9:00 am");
  });

  it("knows today by the business's calendar, not the device's", () => {
    // 19:00 in Los Angeles on 20 Dec is already 21 Dec in India.
    const now = new Date("2026-12-21T03:00:00Z");
    expect(todayKey(tz, now)).toBe("2026-12-21");
    expect(todayKey("America/Los_Angeles", now)).toBe("2026-12-20");
  });
});

describe("Europe/London across daylight saving", () => {
  const tz = "Europe/London";

  it("springs forward on 29 Mar 2026: 01:00 GMT becomes 02:00 BST", () => {
    expect(formatTime("2026-03-29T00:30:00Z", tz)).toBe("12:30 am"); // GMT, UTC+0
    expect(formatTime("2026-03-29T01:30:00Z", tz)).toBe("2:30 am"); // BST, UTC+1: 01:xx never shows
    expect(localDateKey("2026-03-28T23:30:00Z", tz)).toBe("2026-03-28");
    expect(localDateKey("2026-03-29T23:30:00Z", tz)).toBe("2026-03-30"); // 00:30 BST on the 30th
  });

  it("falls back on 25 Oct 2026: 01:30 happens twice", () => {
    expect(formatTime("2026-10-25T00:30:00Z", tz)).toBe("1:30 am"); // first time, BST
    expect(formatTime("2026-10-25T01:30:00Z", tz)).toBe("1:30 am"); // second time, GMT
    expect(formatTime("2026-10-25T02:30:00Z", tz)).toBe("2:30 am");
  });
});

describe("wall-clock values", () => {
  it("shows time off exactly as stored, whatever the device zone", () => {
    expect(formatWallDate("2026-12-25T00:00:00")).toBe("Fri, 25 Dec, 2026");
    expect(formatWallTime("2026-12-25T13:30:00")).toBe("1:30 pm");
    expect(formatClock("09:00:00")).toBe("9:00 am");
    expect(formatClock("17:30")).toBe("5:30 pm");
  });

  it("adds calendar days across months and years", () => {
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
    expect(addDays("2026-03-29", 1)).toBe("2026-03-30"); // a 23-hour day in London is still one day
    expect(addDays("2028-02-28", 1)).toBe("2028-02-29");
  });
});

describe("formatDuration", () => {
  it.each([
    [45, "45 min"],
    [60, "1 h"],
    [90, "1 h 30 min"],
    [720, "12 h"],
  ])("%i minutes -> %s", (minutes, text) => {
    expect(formatDuration(minutes)).toBe(text);
  });
});

describe("describeWallRange", () => {
  it("shows whole days as the days they cover", () => {
    expect(describeWallRange("2026-12-25T00:00:00", "2026-12-26T00:00:00")).toEqual({ text: "Fri, 25 Dec, 2026", allDay: true });
    expect(describeWallRange("2026-12-24T00:00:00", "2026-12-27T00:00:00").text).toBe("Thu, 24 Dec, 2026 – Sat, 26 Dec, 2026");
  });

  it("shows times for part of a day", () => {
    expect(describeWallRange("2026-12-24T14:00:00", "2026-12-24T18:00:00")).toEqual({
      text: "Thu, 24 Dec, 2026, 2:00 pm – 6:00 pm",
      allDay: false,
    });
    expect(describeWallRange("2026-12-24T14:00:00", "2026-12-25T10:00:00").text).toBe(
      "Thu, 24 Dec, 2026, 2:00 pm – Fri, 25 Dec, 2026, 10:00 am",
    );
  });
});

describe("formatWallDay", () => {
  it("shows a local date key as written, without the device's zone", () => {
    expect(formatWallDay("2027-01-11")).toBe("Mon, 11 Jan");
  });
});
