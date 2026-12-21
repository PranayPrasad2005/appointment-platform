/**
 * The booking page's dates and slot groups, all in the business's timezone.
 *
 * The page asks for availability 14 days at a time (the API's limit for one
 * request), starting today in the business's zone. "Later dates" asks for the
 * next 14, until the booking horizon: a slot can start at most
 * `booking_horizon_days` from now, so the last date that can have one is
 * today + horizon. Slots are grouped by their local date and hour, read from
 * `start_local` (the API's own conversion), never from the device's zone.
 */
import type { Slot } from "../api/types";
import { addDays } from "../format/datetime";

export const WINDOW_DAYS = 14;

export interface DayWindow {
  from: string;
  to: string;
}

/** The last local date that can have a slot. */
export function lastBookableDay(today: string, horizonDays: number): string {
  return addDays(today, horizonDays);
}

/** The window starting at `from`, cut at the last bookable day; null when `from` is past it. */
export function windowAt(from: string, lastDay: string): DayWindow | null {
  if (from > lastDay) return null;
  const end = addDays(from, WINDOW_DAYS - 1);
  return { from, to: end < lastDay ? end : lastDay };
}

/** Every date of a window, in order. */
export function datesOf(window: DayWindow): string[] {
  const dates: string[] = [];
  for (let day = window.from; day <= window.to; day = addDays(day, 1)) dates.push(day);
  return dates;
}

/** The local date of a slot ("2026-12-21T10:00:00+05:30" -> "2026-12-21"). */
export function slotDate(slot: Pick<Slot, "start_local">): string {
  return slot.start_local.slice(0, 10);
}

export function slotsByDate(slots: Slot[]): Map<string, Slot[]> {
  const byDate = new Map<string, Slot[]>();
  for (const slot of slots) {
    const date = slotDate(slot);
    byDate.set(date, [...(byDate.get(date) ?? []), slot]);
  }
  return byDate;
}

export type Period = "morning" | "afternoon" | "evening";

export const PERIOD_LABELS: Record<Period, string> = {
  morning: "Morning",
  afternoon: "Afternoon",
  evening: "Evening",
};

/** Before 12:00 morning, before 17:00 afternoon, else evening, by the business's clock. */
export function periodOf(slot: Pick<Slot, "start_local">): Period {
  const hour = Number(slot.start_local.slice(11, 13));
  if (hour < 12) return "morning";
  if (hour < 17) return "afternoon";
  return "evening";
}

export function slotsByPeriod(slots: Slot[]): { period: Period; slots: Slot[] }[] {
  const order: Period[] = ["morning", "afternoon", "evening"];
  return order
    .map((period) => ({ period, slots: slots.filter((slot) => periodOf(slot) === period) }))
    .filter((group) => group.slots.length > 0);
}
