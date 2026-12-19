/**
 * Local wall-clock times in the business's timezone turned into real instants,
 * with no date library: Intl knows every zone's offsets.
 *
 * The calendar needs this because working hours and time off are stored as
 * wall-clock times ("09:00 on Mondays", "25 Dec 00:00 to 26 Dec 00:00"), while
 * bookings are instants. To draw both on one column, both become instants and
 * then minutes since the start of the local day.
 *
 * Same rules as the backend's `local_to_utc` (availability.py), so the shading
 * matches the slots the API offers:
 * - a time the clock skips (01:30 on the London spring-forward day) moves
 *   forward by the length of the gap (02:30 BST);
 * - a time that happens twice (01:30 on the autumn day) is the first
 *   occurrence for the start of a range and the second for its end, so a range
 *   is never shortened.
 *
 * A local day is not always 24 hours: London has a 23-hour day in March and a
 * 25-hour day in October. `dayBounds` measures it in real minutes.
 */
import { addDays } from "./datetime";

const MINUTE = 60_000;

const partFormats = new Map<string, Intl.DateTimeFormat>();

function partsFormat(timeZone: string): Intl.DateTimeFormat {
  let format = partFormats.get(timeZone);
  if (!format) {
    format = new Intl.DateTimeFormat("en-US", {
      timeZone,
      hourCycle: "h23",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
    partFormats.set(timeZone, format);
  }
  return format;
}

/** The wall-clock fields of an instant in `tz`, as if they were UTC (milliseconds). */
function wallMillis(instantMs: number, tz: string): number {
  const parts = partsFormat(tz).formatToParts(new Date(instantMs));
  const get = (type: Intl.DateTimeFormatPartTypes) => Number(parts.find((part) => part.type === type)?.value ?? 0);
  return Date.UTC(get("year"), get("month") - 1, get("day"), get("hour") % 24, get("minute"), get("second"));
}

/** The zone's offset from UTC at an instant, in minutes (Asia/Kolkata: 330). */
export function offsetMinutes(instantMs: number, tz: string): number {
  const floored = Math.floor(instantMs / 1000) * 1000;
  return Math.round((wallMillis(floored, tz) - floored) / MINUTE);
}

const DATE_KEY = /^(\d{4})-(\d{2})-(\d{2})$/;
const WALL = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?/;
const TIME = /^(\d{2}):(\d{2})(?::(\d{2}))?$/;

/** True for a real calendar date "YYYY-MM-DD" (rejects 2026-02-30). */
export function isDateKey(value: string): boolean {
  const match = DATE_KEY.exec(value);
  if (!match) return false;
  const [, y, m, d] = match.map(Number) as [number, number, number, number];
  const date = new Date(Date.UTC(y, m - 1, d));
  return date.getUTCFullYear() === y && date.getUTCMonth() === m - 1 && date.getUTCDate() === d;
}

export type Edge = "start" | "end";

/** A local time (wall fields as UTC milliseconds) to the real instant, by the rules above. */
function wallToMs(wall: number, tz: string, edge: Edge): number {
  // The offsets in force a day either side cover any single transition near this time.
  const candidates = new Set([offsetMinutes(wall - 24 * 60 * MINUTE, tz), offsetMinutes(wall + 24 * 60 * MINUTE, tz)]);
  const valid = [...candidates]
    .map((offset) => wall - offset * MINUTE)
    .filter((instant) => wallMillis(instant, tz) === wall)
    .sort((a, b) => a - b);
  if (valid.length) return edge === "end" ? valid[valid.length - 1]! : valid[0]!;
  // Skipped by the clock: read it with the offset from before the change, which lands after the gap.
  return wall - offsetMinutes(wall - 24 * 60 * MINUTE, tz) * MINUTE;
}

/** "2026-03-29" + "09:00" in Europe/London -> the instant (a Date). "24:00" is the next midnight. */
export function wallToInstant(dateKey: string, time: string, tz: string, edge: Edge = "start"): Date {
  const date = DATE_KEY.exec(dateKey);
  const clock = TIME.exec(time);
  if (!date || !clock) throw new RangeError(`not a local date and time: ${dateKey} ${time}`);
  const [, y, m, d] = date.map(Number) as [number, number, number, number];
  const [, h, mi, s = 0] = clock.map((part) => Number(part ?? 0)) as [number, number, number, number];
  return new Date(wallToMs(Date.UTC(y, m - 1, d, h, mi, s), tz, edge));
}

/** A wall-clock date-time from the API ("2026-12-25T09:30:00", no offset) to the instant. */
export function wallDateTimeToInstant(value: string, tz: string, edge: Edge = "start"): Date {
  const match = WALL.exec(value);
  if (!match) throw new RangeError(`not a local date-time: ${value}`);
  const [, y, m, d, h, mi, s = "0"] = match;
  return new Date(wallToMs(Date.UTC(Number(y), Number(m) - 1, Number(d), Number(h), Number(mi), Number(s)), tz, edge));
}

export interface DayBounds {
  dateKey: string;
  start: Date; // local midnight
  end: Date; // the next local midnight
  minutes: number; // 1380, 1440 or 1500 in London
}

/** From local midnight to the next local midnight, in real minutes. */
export function dayBounds(dateKey: string, tz: string): DayBounds {
  const start = wallToInstant(dateKey, "00:00", tz);
  const end = wallToInstant(addDays(dateKey, 1), "00:00", tz);
  return { dateKey, start, end, minutes: Math.round((end.getTime() - start.getTime()) / MINUTE) };
}

export interface HourMark {
  minute: number; // real minutes since local midnight
  label: string; // the local clock time, "02:00"
  repeated: boolean; // the second "01:00" on a fall-back day
}

/**
 * One mark per real hour since local midnight, labelled with the local clock.
 * Spring forward in London: 00:00, 02:00, 03:00 ... (23 marks). Fall back:
 * 00:00, 01:00, 01:00 again, 02:00 ... (25 marks).
 */
export function hourMarks(day: DayBounds, tz: string): HourMark[] {
  const marks: HourMark[] = [];
  const seen = new Set<string>();
  for (let minute = 0; minute < day.minutes; minute += 60) {
    const wall = new Date(wallMillis(day.start.getTime() + minute * MINUTE, tz));
    const label = `${String(wall.getUTCHours()).padStart(2, "0")}:${String(wall.getUTCMinutes()).padStart(2, "0")}`;
    marks.push({ minute, label, repeated: seen.has(label) });
    seen.add(label);
  }
  return marks;
}

/** ISO weekday of a local date: 1 = Monday ... 7 = Sunday (as the API's working hours). */
export function isoWeekday(dateKey: string): number {
  const [y, m, d] = dateKey.split("-").map(Number) as [number, number, number];
  const day = new Date(Date.UTC(y, m - 1, d)).getUTCDay();
  return day === 0 ? 7 : day;
}

/** The Monday on or before a date. */
export function weekStart(dateKey: string): string {
  return addDays(dateKey, 1 - isoWeekday(dateKey));
}

/** The local clock time of an instant in `tz`, "HH:MM", 24-hour (for labels the format helpers do not cover). */
export function localClock(instant: Date, tz: string): string {
  const wall = new Date(wallMillis(instant.getTime(), tz));
  return `${String(wall.getUTCHours()).padStart(2, "0")}:${String(wall.getUTCMinutes()).padStart(2, "0")}`;
}
