import { describe, expect, it } from "vitest";

import { dayMinutes, dayProblems, fromIntervals, toIntervals, type DraftInterval } from "./week";

const d = (key: string, start: string, end: string): DraftInterval => ({ key, start, end });

describe("dayProblems", () => {
  it("accepts split shifts, including ones that touch", () => {
    expect(dayProblems([d("a", "09:00", "13:00"), d("b", "14:00", "18:00")]).size).toBe(0);
    expect(dayProblems([d("a", "09:00", "13:00"), d("b", "13:00", "17:00")]).size).toBe(0);
  });

  it("flags both intervals of an overlap, in any order", () => {
    const problems = dayProblems([d("b", "12:00", "15:00"), d("a", "09:00", "13:00")]);
    expect(problems).toEqual(new Map([["a", "overlap"], ["b", "overlap"]]));
  });

  it("finds an interval inside a long one even when another sits between", () => {
    const problems = dayProblems([d("long", "09:00", "17:00"), d("x", "10:00", "11:00"), d("y", "12:00", "13:00")]);
    expect(problems.get("long")).toBe("overlap");
    expect(problems.get("x")).toBe("overlap");
    expect(problems.get("y")).toBe("overlap");
  });

  it("flags an end that is not after the start, and empty times", () => {
    expect(dayProblems([d("a", "17:00", "09:00")]).get("a")).toBe("order");
    expect(dayProblems([d("a", "09:00", "09:00")]).get("a")).toBe("order");
    expect(dayProblems([d("a", "", "09:00")]).get("a")).toBe("missing");
  });
});

describe("converting to and from the API", () => {
  it("groups by weekday, sorts, and writes seconds back", () => {
    const week = fromIntervals([
      { weekday: 1, start_time: "14:00:00", end_time: "18:00:00" },
      { weekday: 1, start_time: "09:00:00", end_time: "13:00:00" },
      { weekday: 6, start_time: "10:00:00", end_time: "14:00:00" },
    ]);
    expect(week[1].map((i) => [i.start, i.end])).toEqual([["09:00", "13:00"], ["14:00", "18:00"]]);
    expect(week[7]).toEqual([]);
    expect(toIntervals(week)).toEqual([
      { weekday: 1, start_time: "09:00:00", end_time: "13:00:00" },
      { weekday: 1, start_time: "14:00:00", end_time: "18:00:00" },
      { weekday: 6, start_time: "10:00:00", end_time: "14:00:00" },
    ]);
  });

  it("adds up a day's hours", () => {
    expect(dayMinutes([d("a", "09:00", "13:00"), d("b", "14:00", "18:30")])).toBe(510);
  });
});
