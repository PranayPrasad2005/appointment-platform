import { describe, expect, it } from "vitest";

import { dayBounds, hourMarks, isDateKey, isoWeekday, localClock, offsetMinutes, wallDateTimeToInstant, wallToInstant, weekStart } from "./zoned";

const LONDON = "Europe/London";
const KOLKATA = "Asia/Kolkata";

describe("wallToInstant", () => {
  it("converts Kolkata wall time with its half-hour offset (the device is in Los Angeles)", () => {
    expect(wallToInstant("2026-12-21", "10:00", KOLKATA).toISOString()).toBe("2026-12-21T04:30:00.000Z");
    expect(offsetMinutes(Date.UTC(2026, 11, 21), KOLKATA)).toBe(330);
  });

  it("uses GMT in winter and BST in summer in London", () => {
    expect(wallToInstant("2026-01-15", "09:00", LONDON).toISOString()).toBe("2026-01-15T09:00:00.000Z");
    expect(wallToInstant("2026-07-15", "09:00", LONDON).toISOString()).toBe("2026-07-15T08:00:00.000Z");
  });

  it("moves a skipped time forward past the gap, as the backend does", () => {
    // 29 Mar 2026: 01:00 GMT becomes 02:00 BST, so 01:30 does not exist and means 02:30 BST.
    expect(wallToInstant("2026-03-29", "01:30", LONDON).toISOString()).toBe("2026-03-29T01:30:00.000Z");
    expect(localClock(wallToInstant("2026-03-29", "01:30", LONDON), LONDON)).toBe("02:30");
  });

  it("takes the first 01:30 for a start and the second for an end on the fall-back day", () => {
    // 25 Oct 2026: 02:00 BST becomes 01:00 GMT, so 01:30 happens at 00:30Z and again at 01:30Z.
    expect(wallToInstant("2026-10-25", "01:30", LONDON, "start").toISOString()).toBe("2026-10-25T00:30:00.000Z");
    expect(wallToInstant("2026-10-25", "01:30", LONDON, "end").toISOString()).toBe("2026-10-25T01:30:00.000Z");
  });

  it("reads wall date-times from the API without an offset", () => {
    expect(wallDateTimeToInstant("2026-12-25T00:00:00", KOLKATA).toISOString()).toBe("2026-12-24T18:30:00.000Z");
  });

  it("refuses malformed input", () => {
    expect(() => wallToInstant("2026-1-1", "09:00", LONDON)).toThrow(RangeError);
    expect(() => wallToInstant("2026-01-01", "9am", LONDON)).toThrow(RangeError);
  });
});

describe("dayBounds and hourMarks", () => {
  it("measures the 23-hour spring-forward day in London", () => {
    const day = dayBounds("2026-03-29", LONDON);
    expect(day.minutes).toBe(23 * 60);
    const marks = hourMarks(day, LONDON);
    expect(marks).toHaveLength(23);
    expect(marks.slice(0, 3).map((mark) => mark.label)).toEqual(["00:00", "02:00", "03:00"]);
  });

  it("measures the 25-hour fall-back day and marks the repeated hour", () => {
    const day = dayBounds("2026-10-25", LONDON);
    expect(day.minutes).toBe(25 * 60);
    const marks = hourMarks(day, LONDON);
    expect(marks).toHaveLength(25);
    expect(marks.slice(0, 4).map((mark) => [mark.label, mark.repeated])).toEqual([
      ["00:00", false],
      ["01:00", false],
      ["01:00", true],
      ["02:00", false],
    ]);
  });

  it("gives Kolkata a plain 24-hour day starting at 18:30 UTC", () => {
    const day = dayBounds("2026-12-21", KOLKATA);
    expect(day.start.toISOString()).toBe("2026-12-20T18:30:00.000Z");
    expect(day.minutes).toBe(1440);
    expect(hourMarks(day, KOLKATA)[9]!.label).toBe("09:00");
  });
});

describe("date keys", () => {
  it("validates real dates and finds ISO weekdays and Mondays", () => {
    expect(isDateKey("2026-02-28")).toBe(true);
    expect(isDateKey("2026-02-30")).toBe(false);
    expect(isDateKey("tomorrow")).toBe(false);
    expect(isoWeekday("2026-12-20")).toBe(7); // a Sunday
    expect(weekStart("2026-12-20")).toBe("2026-12-14");
    expect(weekStart("2026-12-21")).toBe("2026-12-21");
  });
});
