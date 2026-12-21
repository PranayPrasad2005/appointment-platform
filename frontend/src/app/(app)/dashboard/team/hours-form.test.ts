import { describe, expect, it } from "vitest";

import { hoursSchema, nextInterval, serverFieldFor, toForm, toIntervals } from "./hours-form";

const week = (monday: { start: string; end: string }[]) => ({
  days: [{ intervals: monday }, ...Array.from({ length: 6 }, () => ({ intervals: [] as { start: string; end: string }[] }))],
});

describe("hours form", () => {
  it("accepts a split shift and sends it sorted, with seconds", () => {
    const values = week([
      { start: "14:00", end: "18:00" },
      { start: "09:00", end: "13:00" },
    ]);
    expect(hoursSchema.safeParse(values).success).toBe(true);
    const { intervals, origin } = toIntervals(values);
    expect(intervals).toEqual([
      { weekday: 1, start_time: "09:00:00", end_time: "13:00:00" },
      { weekday: 1, start_time: "14:00:00", end_time: "18:00:00" },
    ]);
    // The API's "intervals.0" is the form's second Monday row.
    expect(serverFieldFor("intervals.0.end_time", origin)).toBe("days.0.intervals.1.end");
    expect(serverFieldFor("intervals.1.start_time", origin)).toBe("days.0.intervals.0.start");
    expect(serverFieldFor("intervals", origin)).toBeUndefined();
  });

  it("reports overlaps on both intervals before anything is sent", () => {
    const result = hoursSchema.safeParse(week([
      { start: "09:00", end: "13:00" },
      { start: "12:00", end: "15:00" },
    ]));
    expect(result.success).toBe(false);
    const paths = result.error!.issues.map((issue) => issue.path.join("."));
    expect(paths).toEqual(expect.arrayContaining(["days.0.intervals.0.end", "days.0.intervals.1.end"]));
    expect(result.error!.issues[0]!.message).toBe("Overlaps another interval on this day.");
  });

  it("loads the API's week into seven days", () => {
    const values = toForm([{ weekday: 7, start_time: "10:00:00", end_time: "14:00:00" }]);
    expect(values.days).toHaveLength(7);
    expect(values.days[6]!.intervals).toEqual([{ start: "10:00", end: "14:00" }]);
  });

  it("suggests the next interval after the last one", () => {
    expect(nextInterval([])).toEqual({ start: "09:00", end: "17:00" });
    expect(nextInterval([{ start: "09:00", end: "13:00" }])).toEqual({ start: "14:00", end: "18:00" });
  });
});
