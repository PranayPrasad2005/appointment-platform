/**
 * Where things go on a calendar day column, in real minutes since local
 * midnight. Pure functions: no React, no clock, no device timezone.
 *
 * A column is as tall as its day is long (1380, 1440 or 1500 minutes in
 * London), so a booking at 03:00 sits 120 minutes down on the spring-forward
 * day and 240 minutes down on the fall-back day, exactly where real time puts
 * it. Working hours and time off are wall-clock values, converted per date by
 * `zoned.ts` with the backend's rules, then measured the same way.
 */
import { dayBounds, isoWeekday, wallDateTimeToInstant, wallToInstant, type DayBounds } from "../format/zoned";

const MINUTE = 60_000;

/** Pixels per real minute: an hour is 72px, nine steps of the 8px grid. */
export const PX_PER_MINUTE = 1.2;

export interface Span {
  top: number; // minutes since the start of the day
  height: number; // minutes
}

export function minutesFromDayStart(instant: Date | string, day: DayBounds): number {
  const ms = typeof instant === "string" ? new Date(instant).getTime() : instant.getTime();
  return (ms - day.start.getTime()) / MINUTE;
}

/** Clip [from, to) minutes to the day; null when nothing of it falls inside. */
function clip(from: number, to: number, day: DayBounds): Span | null {
  const top = Math.max(0, from);
  const bottom = Math.min(day.minutes, to);
  return bottom > top ? { top, height: bottom - top } : null;
}

export interface BookingLike {
  id: string;
  start_at: string;
  end_at: string;
  blocks_until: string;
  status: string;
}

export interface PlacedBooking<B extends BookingLike> {
  booking: B;
  top: number;
  height: number; // the appointment itself
  buffer: number; // minutes of buffer drawn right after it (within the day)
  startsBefore: boolean; // began on the previous day
  endsAfter: boolean; // runs into the next day
  lane: number; // side-by-side position when bookings overlap
  lanes: number; // how many lanes its overlap group needs
}

/**
 * Bookings positioned on one day column. Cancelled bookings are left out
 * (they free their time). Bookings that overlap (possible only for cancelled
 * then rebooked edge cases, or data from before a constraint) get lanes side by
 * side so none hides another.
 */
export function layoutBookings<B extends BookingLike>(bookings: B[], day: DayBounds): PlacedBooking<B>[] {
  const placed: PlacedBooking<B>[] = [];
  for (const booking of bookings) {
    if (booking.status === "cancelled") continue;
    const start = minutesFromDayStart(booking.start_at, day);
    const end = minutesFromDayStart(booking.end_at, day);
    const blocks = Math.max(end, minutesFromDayStart(booking.blocks_until, day));
    const main = clip(start, end, day);
    const whole = clip(start, blocks, day);
    if (!whole) continue;
    const top = main?.top ?? whole.top;
    const height = main?.height ?? 0;
    placed.push({
      booking,
      top,
      height,
      buffer: whole.top + whole.height - (top + height),
      startsBefore: start < 0,
      endsAfter: end > day.minutes,
      lane: 0,
      lanes: 1,
    });
  }
  placed.sort((a, b) => a.top - b.top || b.height - a.height);

  // Overlap groups: a run of bookings whose [top, top + height + buffer) intervals chain together.
  let group: PlacedBooking<B>[] = [];
  let groupEnd = -Infinity;
  const finish = () => {
    const laneEnds: number[] = [];
    for (const item of group) {
      const lane = laneEnds.findIndex((endsAt) => endsAt <= item.top);
      const index = lane === -1 ? laneEnds.length : lane;
      laneEnds[index] = item.top + item.height + item.buffer;
      item.lane = index;
    }
    for (const item of group) item.lanes = Math.max(1, laneEnds.length);
  };
  for (const item of placed) {
    if (item.top >= groupEnd && group.length) {
      finish();
      group = [];
    }
    group.push(item);
    groupEnd = Math.max(groupEnd, item.top + item.height + item.buffer);
  }
  if (group.length) finish();
  return placed;
}

export interface HoursLike {
  weekday: number;
  start_time: string;
  end_time: string;
}

export interface ExceptionLike {
  id: string;
  staff_id: string | null;
  starts_at: string;
  ends_at: string;
  reason: string | null;
}

export interface Shading {
  /** Not working: everything outside the day's working intervals. */
  offHours: Span[];
  /** Time off for this person or the whole business, with its reason. */
  timeOff: (Span & { id: string; reason: string | null; wholeBusiness: boolean })[];
  /** True when the person has no working hours at all that weekday. */
  dayOff: boolean;
}

/** Working hours for the day's weekday, as spans; their complement is shaded. */
export function shadeDay(day: DayBounds, tz: string, hours: HoursLike[], exceptions: ExceptionLike[]): Shading {
  const weekday = isoWeekday(day.dateKey);
  const working = hours
    .filter((interval) => interval.weekday === weekday)
    .map((interval) => {
      const from = minutesFromDayStart(wallToInstant(day.dateKey, interval.start_time.slice(0, 5), tz, "start"), day);
      const to = minutesFromDayStart(wallToInstant(day.dateKey, interval.end_time.slice(0, 5), tz, "end"), day);
      return clip(from, to, day);
    })
    .filter((span): span is Span => span !== null)
    .sort((a, b) => a.top - b.top);

  const offHours: Span[] = [];
  let cursor = 0;
  for (const span of working) {
    if (span.top > cursor) offHours.push({ top: cursor, height: span.top - cursor });
    cursor = Math.max(cursor, span.top + span.height);
  }
  if (cursor < day.minutes) offHours.push({ top: cursor, height: day.minutes - cursor });

  const timeOff = exceptions.flatMap((exception) => {
    const from = minutesFromDayStart(wallDateTimeToInstant(exception.starts_at, tz, "start"), day);
    const to = minutesFromDayStart(wallDateTimeToInstant(exception.ends_at, tz, "end"), day);
    const span = clip(from, to, day);
    return span ? [{ ...span, id: exception.id, reason: exception.reason, wholeBusiness: exception.staff_id === null }] : [];
  });

  return { offHours, timeOff, dayOff: working.length === 0 };
}

/** Where the current-time line goes, or null when now is not on this day. */
export function nowOffset(now: Date, day: DayBounds): number | null {
  const minute = minutesFromDayStart(now, day);
  return minute >= 0 && minute < day.minutes ? minute : null;
}

/** The first minute worth scrolling to: the start of work, or a little before now on today. */
export function scrollTarget(shadings: Shading[], now: number | null): number {
  if (now !== null) return Math.max(0, now - 60);
  const starts = shadings
    .filter((shade) => !shade.dayOff)
    .map((shade) => (shade.offHours[0]?.top === 0 ? shade.offHours[0].height : 0));
  return starts.length ? Math.max(0, Math.min(...starts) - 30) : 8 * 60;
}

export interface StaffLike {
  id: string;
  name: string;
  active: boolean;
}

/**
 * The staff to show as columns or filter options: every active member, plus
 * inactive ones who still have bookings in view (confirmed, and also completed
 * or no-show ones, which stay on the calendar as history), so a booking never
 * disappears because its staff member left. Active first, then by name.
 */
export function visibleStaff<S extends StaffLike>(
  staff: S[],
  bookings: { staff_id: string; status: string }[],
): (S & { inactiveWithBookings: boolean })[] {
  const booked = new Set(bookings.filter((b) => b.status !== "cancelled").map((b) => b.staff_id));
  return staff
    .filter((member) => member.active || booked.has(member.id))
    .map((member) => ({ ...member, inactiveWithBookings: !member.active }))
    .sort((a, b) => Number(b.active) - Number(a.active) || a.name.localeCompare(b.name));
}

/** The local days of a week view, Monday first. */
export function weekDays(monday: string, tz: string): DayBounds[] {
  return Array.from({ length: 7 }, (_, i) => {
    const [y, m, d] = monday.split("-").map(Number) as [number, number, number];
    return dayBounds(new Date(Date.UTC(y, m - 1, d + i)).toISOString().slice(0, 10), tz);
  });
}
