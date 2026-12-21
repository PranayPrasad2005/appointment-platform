/**
 * Dates and times in the business's timezone, never the browser's.
 *
 * An owner in Mumbai checking bookings from a phone set to London time must
 * still see 09:00 for a 09:00 appointment, so every function here takes the
 * IANA timezone from the business settings (`timezone` in /booking-settings)
 * and passes it to Intl. Nothing reads the device's zone.
 *
 * Two kinds of values come from the API:
 * - instants (bookings): ISO strings with an offset or Z, shown in `tz`;
 * - wall-clock times (working hours, time off): "2026-12-25T09:30:00" with no
 *   offset. They already are local times in the business's zone, so they are
 *   shown exactly as written (the `wall*` functions), with no conversion.
 */
export const LOCALE = "en-IN";

export type Instant = string | Date;

const formats = new Map<string, Intl.DateTimeFormat>();

function formatter(timeZone: string, options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const key = `${timeZone}|${JSON.stringify(options)}`;
  let format = formats.get(key);
  if (!format) {
    format = new Intl.DateTimeFormat(LOCALE, { ...options, timeZone });
    formats.set(key, format);
  }
  return format;
}

function toDate(instant: Instant): Date {
  const date = typeof instant === "string" ? new Date(instant) : instant;
  if (Number.isNaN(date.getTime())) throw new RangeError(`not a date: ${String(instant)}`);
  return date;
}

const DATE: Intl.DateTimeFormatOptions = { weekday: "short", day: "numeric", month: "short", year: "numeric" };
const TIME: Intl.DateTimeFormatOptions = { hour: "numeric", minute: "2-digit" };

/** "Fri, 25 Dec, 2026" (en-IN) */
export function formatDate(instant: Instant, tz: string): string {
  return formatter(tz, DATE).format(toDate(instant));
}

/** "9:30 am" */
export function formatTime(instant: Instant, tz: string): string {
  return formatter(tz, TIME).format(toDate(instant));
}

/** "Fri, 25 Dec, 2026, 9:30 am" */
export function formatDateTime(instant: Instant, tz: string): string {
  return formatter(tz, { ...DATE, ...TIME }).format(toDate(instant));
}

/** The calendar date in `tz` as "YYYY-MM-DD", for grouping by day and for ?from= queries. */
export function localDateKey(instant: Instant, tz: string): string {
  const parts = formatter(tz, { year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(toDate(instant));
  const get = (type: Intl.DateTimeFormatPartTypes) => parts.find((part) => part.type === type)?.value ?? "";
  return `${get("year")}-${get("month")}-${get("day")}`;
}

/** Today's date in the business's timezone. */
export function todayKey(tz: string, now: Date = new Date()): string {
  return localDateKey(now, tz);
}

/** "2026-12-31" + 1 -> "2027-01-01". Calendar arithmetic, no timezone involved. */
export function addDays(dateKey: string, days: number): string {
  const [y, m, d] = dateKey.split("-").map(Number) as [number, number, number];
  return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10);
}

// --- wall-clock values (no offset) ---------------------------------------------------

const WALL = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?$/;

/** A local "YYYY-MM-DD[THH:MM[:SS]]" as a Date whose UTC fields hold those numbers. */
function wallDate(value: string): Date {
  const match = WALL.exec(value);
  if (!match) throw new RangeError(`not a local date-time: ${value}`);
  const [, y, mo, d, h = "0", mi = "0", s = "0"] = match;
  return new Date(Date.UTC(Number(y), Number(mo) - 1, Number(d), Number(h), Number(mi), Number(s)));
}

/** "2026-12-25T00:00:00" -> "Fri, 25 Dec, 2026", as written. */
export function formatWallDate(value: string): string {
  return formatter("UTC", DATE).format(wallDate(value));
}

/** A local date "2027-01-11" -> "Mon, 11 Jan" (calendar column headings), as written. */
export function formatWallDay(value: string): string {
  return formatter("UTC", { weekday: "short", day: "numeric", month: "short" }).format(wallDate(value));
}

/** A local date "2027-01-11" in parts for a day strip: { weekday: "Mon", day: "11", month: "Jan" }. */
export function wallDayParts(value: string): { weekday: string; day: string; month: string } {
  const date = wallDate(value);
  return {
    weekday: formatter("UTC", { weekday: "short" }).format(date),
    day: formatter("UTC", { day: "numeric" }).format(date),
    month: formatter("UTC", { month: "short" }).format(date),
  };
}

/** A local date "2027-01-11" -> "Monday, 11 January", as written. */
export function formatWallLongDay(value: string): string {
  return formatter("UTC", { weekday: "long", day: "numeric", month: "long" }).format(wallDate(value));
}

/** "2026-12-25T13:30:00" -> "1:30 pm", as written. */
export function formatWallTime(value: string): string {
  return formatter("UTC", TIME).format(wallDate(value));
}

/** "09:00:00" or "09:00" (working hours) -> "9:00 am". */
export function formatClock(time: string): string {
  return formatWallTime(`2000-01-01T${time.length === 5 ? `${time}:00` : time}`);
}

/** The date part of a wall-clock value: "2026-12-25T13:30:00" -> "2026-12-25". */
export function wallDateKey(value: string): string {
  return value.slice(0, 10);
}

/** 90 -> "1 h 30 min", 45 -> "45 min", 120 -> "2 h". */
export function formatDuration(minutes: number): string {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (!hours) return `${rest} min`;
  return rest ? `${hours} h ${rest} min` : `${hours} h`;
}

/**
 * A stored time-off range in words. Whole days are stored as midnight to
 * midnight (the end is the next day's 00:00), and are shown as the days they
 * cover: "Fri, 25 Dec, 2026" or "Thu, 24 Dec, 2026 – Sat, 26 Dec, 2026".
 */
export function describeWallRange(startsAt: string, endsAt: string): { text: string; allDay: boolean } {
  const allDay = /T00:00(:00)?$/.test(startsAt) && /T00:00(:00)?$/.test(endsAt);
  const firstDay = wallDateKey(startsAt);
  if (allDay) {
    const lastDay = addDays(wallDateKey(endsAt), -1);
    const text = lastDay === firstDay ? formatWallDate(startsAt) : `${formatWallDate(startsAt)} – ${formatWallDate(lastDay)}`;
    return { text, allDay };
  }
  if (wallDateKey(endsAt) === firstDay) {
    return { text: `${formatWallDate(startsAt)}, ${formatWallTime(startsAt)} – ${formatWallTime(endsAt)}`, allDay };
  }
  return {
    text: `${formatWallDate(startsAt)}, ${formatWallTime(startsAt)} – ${formatWallDate(endsAt)}, ${formatWallTime(endsAt)}`,
    allDay,
  };
}
