/**
 * The settings form never asks for raw minutes: owners think in hours and
 * days. The API stores minutes; these helpers convert both ways.
 */
export type TimeUnit = "minutes" | "hours" | "days";

export const MINUTES_PER: Record<TimeUnit, number> = { minutes: 1, hours: 60, days: 1440 };

/**
 * A stored number of minutes in the largest whole unit: 1440 -> 1 day,
 * 120 -> 2 hours, 90 -> 90 minutes. `units` limits the choice (minutes is
 * always the fallback, so no value is ever rounded on load).
 */
export function splitMinutes(minutes: number, units: TimeUnit[] = ["days", "hours"]): { value: number; unit: TimeUnit } {
  if (minutes === 0) return { value: 0, unit: units.includes("hours") ? "hours" : (units[0] ?? "minutes") };
  for (const unit of ["days", "hours"] as const) {
    if (units.includes(unit) && minutes % MINUTES_PER[unit] === 0) return { value: minutes / MINUTES_PER[unit], unit };
  }
  return { value: minutes, unit: "minutes" };
}

/** 2, "days" -> 2880. Rounds to whole minutes (0.25 hours -> 15). */
export function toMinutes(value: number, unit: TimeUnit): number {
  return Math.round(value * MINUTES_PER[unit]);
}

/** "1 day", "3 hours", "90 minutes" */
export function describeMinutes(minutes: number): string {
  const { value, unit } = splitMinutes(minutes);
  const singular = unit.slice(0, -1);
  return `${value} ${value === 1 ? singular : unit}`;
}
