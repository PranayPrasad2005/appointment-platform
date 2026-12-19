import { describe, expect, it } from "vitest";

import { dayBounds, wallToInstant } from "../format/zoned";

import { layoutBookings, nowOffset, scrollTarget, shadeDay, visibleStaff, weekDays } from "./layout";

const LONDON = "Europe/London";
const KOLKATA = "Asia/Kolkata";

function booking(id: string, start: Date, minutes: number, buffer = 0, status = "confirmed") {
  const end = new Date(start.getTime() + minutes * 60_000);
  return {
    id,
    start_at: start.toISOString(),
    end_at: end.toISOString(),
    blocks_until: new Date(end.getTime() + buffer * 60_000).toISOString(),
    status,
  };
}

describe("layoutBookings", () => {
  it("places 03:00 at 120 real minutes on the London spring-forward day", () => {
    const day = dayBounds("2026-03-29", LONDON);
    const [placed] = layoutBookings([booking("a", wallToInstant("2026-03-29", "03:00", LONDON), 60)], day);
    expect(placed).toMatchObject({ top: 120, height: 60 });
  });

  it("places 03:00 at 240 real minutes on the London fall-back day", () => {
    const day = dayBounds("2026-10-25", LONDON);
    const [placed] = layoutBookings([booking("a", wallToInstant("2026-10-25", "03:00", LONDON), 60)], day);
    expect(placed).toMatchObject({ top: 240, height: 60 });
  });

  it("keeps a booking across the skipped hour at its real length", () => {
    const day = dayBounds("2026-03-29", LONDON);
    // 00:30 GMT for 90 real minutes ends at 03:00 BST.
    const [placed] = layoutBookings([booking("a", wallToInstant("2026-03-29", "00:30", LONDON), 90)], day);
    expect(placed).toMatchObject({ top: 30, height: 90 });
  });

  it("positions Kolkata bookings from local midnight and draws the buffer after", () => {
    const day = dayBounds("2026-12-21", KOLKATA);
    const [placed] = layoutBookings([booking("a", wallToInstant("2026-12-21", "10:30", KOLKATA), 45, 15)], day);
    expect(placed).toMatchObject({ top: 630, height: 45, buffer: 15, startsBefore: false, endsAfter: false });
  });

  it("clips a booking that runs past midnight and leaves out cancelled ones", () => {
    const day = dayBounds("2026-12-21", KOLKATA);
    const late = booking("late", wallToInstant("2026-12-21", "23:30", KOLKATA), 60, 15);
    const gone = booking("gone", wallToInstant("2026-12-21", "10:00", KOLKATA), 30, 0, "cancelled");
    const placed = layoutBookings([late, gone], day);
    expect(placed).toHaveLength(1);
    expect(placed[0]).toMatchObject({ top: 1410, height: 30, buffer: 0, endsAfter: true });
    const next = layoutBookings([late], dayBounds("2026-12-22", KOLKATA));
    expect(next[0]).toMatchObject({ top: 0, height: 30, buffer: 15, startsBefore: true });
  });

  it("puts overlapping bookings side by side", () => {
    const day = dayBounds("2026-12-21", KOLKATA);
    const at = (time: string) => wallToInstant("2026-12-21", time, KOLKATA);
    const placed = layoutBookings([booking("a", at("09:00"), 60), booking("b", at("09:30"), 60), booking("c", at("11:00"), 30)], day);
    const byId = Object.fromEntries(placed.map((item) => [item.booking.id, item]));
    expect([byId.a!.lane, byId.a!.lanes]).toEqual([0, 2]);
    expect([byId.b!.lane, byId.b!.lanes]).toEqual([1, 2]);
    expect([byId.c!.lane, byId.c!.lanes]).toEqual([0, 1]);
  });
});

describe("shadeDay", () => {
  it("shades outside 00:00-04:00 on the London spring day: work lasts three real hours", () => {
    const day = dayBounds("2026-03-29", LONDON); // a Sunday
    const shade = shadeDay(day, LONDON, [{ weekday: 7, start_time: "00:00:00", end_time: "04:00:00" }], []);
    expect(shade.offHours).toEqual([{ top: 180, height: 23 * 60 - 180 }]);
    expect(shade.dayOff).toBe(false);
  });

  it("gives the repeated hour to the shift on the fall-back day", () => {
    const day = dayBounds("2026-10-25", LONDON);
    const shade = shadeDay(day, LONDON, [{ weekday: 7, start_time: "00:00:00", end_time: "04:00:00" }], []);
    expect(shade.offHours).toEqual([{ top: 300, height: 25 * 60 - 300 }]);
  });

  it("shades a day with no hours entirely and clips time off to the day", () => {
    const day = dayBounds("2026-12-21", KOLKATA); // Monday
    const shade = shadeDay(day, KOLKATA, [{ weekday: 2, start_time: "09:00:00", end_time: "17:00:00" }], [
      { id: "x", staff_id: null, starts_at: "2026-12-20T00:00:00", ends_at: "2026-12-21T12:00:00", reason: "Holiday" },
    ]);
    expect(shade.dayOff).toBe(true);
    expect(shade.offHours).toEqual([{ top: 0, height: 1440 }]);
    expect(shade.timeOff).toEqual([{ id: "x", top: 0, height: 720, reason: "Holiday", wholeBusiness: true }]);
  });
});

describe("now and scrolling", () => {
  it("finds now only on its own day and scrolls to the start of work otherwise", () => {
    const day = dayBounds("2026-12-21", KOLKATA);
    expect(nowOffset(new Date("2026-12-21T04:30:00Z"), day)).toBe(600);
    expect(nowOffset(new Date("2026-12-22T04:30:00Z"), day)).toBeNull();
    const shade = shadeDay(day, KOLKATA, [{ weekday: 1, start_time: "09:00:00", end_time: "17:00:00" }], []);
    expect(scrollTarget([shade], null)).toBe(510);
    expect(scrollTarget([shade], 600)).toBe(540);
  });

  it("builds a week of real day lengths across the London clock change", () => {
    expect(weekDays("2026-10-19", LONDON).map((day) => day.minutes)).toEqual([1440, 1440, 1440, 1440, 1440, 1440, 1500]);
  });
});

describe("visibleStaff", () => {
  const staff = [
    { id: "b", name: "Ben", active: true },
    { id: "z", name: "Zara", active: false },
    { id: "y", name: "Yusuf", active: false },
    { id: "a", name: "Asha", active: true },
  ];

  it("keeps inactive members who still have bookings in view, after the active ones", () => {
    const shown = visibleStaff(staff, [
      { staff_id: "z", status: "confirmed" },
      { staff_id: "y", status: "cancelled" },
    ]);
    expect(shown.map((member) => [member.name, member.inactiveWithBookings])).toEqual([
      ["Asha", false],
      ["Ben", false],
      ["Zara", true],
    ]);
  });
});
