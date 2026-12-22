/**
 * Expected dates and times, worked out here with plain Intl rather than with
 * the app's own formatting code: a bug there must not hide itself.
 */
export const BUSINESS_ZONE = "Asia/Kolkata";

/** "2027-01-14": today plus `days` on the business's calendar. */
export function businessDay(days: number): string {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: BUSINESS_ZONE }).format(new Date());
  const date = new Date(`${today}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

/** "Thursday, 14 January", as the day buttons are named. */
export function longDay(day: string): string {
  return new Intl.DateTimeFormat("en-IN", { timeZone: "UTC", weekday: "long", day: "numeric", month: "long" }).format(new Date(`${day}T00:00:00Z`));
}

/** A clock time in India (UTC+5:30, no daylight saving) as an instant: ("2027-01-14", "10:00"). */
export function businessInstant(day: string, time: string): Date {
  return new Date(`${day}T${time}:00+05:30`);
}

/** What a clock in `zone` shows at that instant: "8:30 pm". */
export function clockIn(zone: string, instant: Date): string {
  return new Intl.DateTimeFormat("en-IN", { timeZone: zone, hour: "numeric", minute: "2-digit" }).format(instant).replace(/\s/g, " ");
}
