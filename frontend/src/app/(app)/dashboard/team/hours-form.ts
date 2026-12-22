/**
 * The weekly hours form: seven days, each with any number of intervals
 * (split shifts: 09:00-13:00 and 14:00-18:00). The zod schema runs the same
 * checks as the API (end after start, no overlaps on a day), so problems show
 * while the owner types and Save waits until they are fixed.
 */
import { z } from "@/lib/forms/zod";

import type { HoursInterval } from "@/lib/api/types";
import { dayProblems, fromIntervals, problemText, toHHMMSS, WEEKDAYS } from "@/lib/hours/week";

export const MAX_INTERVALS_PER_DAY = 6;

const interval = z.object({ start: z.string(), end: z.string() });

export const hoursSchema = z
  .object({ days: z.array(z.object({ intervals: z.array(interval).max(MAX_INTERVALS_PER_DAY) })).length(7) })
  .superRefine((value, ctx) => {
    value.days.forEach((day, d) => {
      const problems = dayProblems(day.intervals.map((iv, j) => ({ key: String(j), ...iv })));
      for (const [key, problem] of problems) {
        const j = Number(key);
        const field = problem === "missing" && !day.intervals[j]?.start ? "start" : "end";
        ctx.addIssue({ code: "custom", path: ["days", d, "intervals", j, field], message: problemText[problem] });
      }
    });
  });

export type HoursValues = z.infer<typeof hoursSchema>;

export function toForm(hours: HoursInterval[]): HoursValues {
  const week = fromIntervals(hours);
  return { days: WEEKDAYS.map(({ day }) => ({ intervals: week[day].map(({ start, end }) => ({ start, end })) })) };
}

/** The intervals for PUT /staff/{id}/hours, sorted by day and start, plus where each came from in the form. */
export function toIntervals(values: HoursValues): { intervals: HoursInterval[]; origin: { day: number; index: number }[] } {
  const rows = values.days.flatMap((day, d) =>
    day.intervals.map((iv, index) => ({ day: d, index, ...iv })).sort((a, b) => a.start.localeCompare(b.start)),
  );
  return {
    intervals: rows.map((row) => ({ weekday: row.day + 1, start_time: toHHMMSS(row.start), end_time: toHHMMSS(row.end) })),
    origin: rows.map(({ day, index }) => ({ day, index })),
  };
}

/** "intervals.3.end_time" from the API -> the form field it came from. */
export function serverFieldFor(path: string, origin: { day: number; index: number }[]): string | undefined {
  const match = /^intervals\.(\d+)(?:\.(start_time|end_time))?/.exec(path);
  const row = match ? origin[Number(match[1])] : undefined;
  if (!row) return undefined;
  return `days.${row.day}.intervals.${row.index}.${match![2] === "start_time" ? "start" : "end"}`;
}

/** A sensible next interval: 09:00-17:00 on an empty day, else an hour after the last one ends. */
export function nextInterval(existing: { start: string; end: string }[]): { start: string; end: string } {
  const last = [...existing].sort((a, b) => a.end.localeCompare(b.end)).at(-1);
  if (!last?.end) return { start: "09:00", end: "17:00" };
  const minutes = (t: string) => Number(t.slice(0, 2)) * 60 + Number(t.slice(3, 5));
  const clock = (m: number) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
  const start = Math.min(minutes(last.end) + 60, 23 * 60);
  return { start: clock(start), end: clock(Math.min(start + 4 * 60, 23 * 60 + 59)) };
}
