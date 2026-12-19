/**
 * The weekly hours editor's model and its checks.
 *
 * The API stores intervals as { weekday 1-7 (ISO, Monday = 1), start_time,
 * end_time } in local wall-clock time, and refuses a week where two intervals
 * on one day overlap or one ends before it starts (WeekIn in the backend).
 * The editor shows the same problems while you type, before anything is sent.
 * Intervals that touch (09:00-13:00 and 13:00-17:00) are allowed, as on the
 * server.
 */
export interface Interval {
  weekday: number;
  start_time: string;
  end_time: string;
}

export interface DraftInterval {
  key: string;
  start: string; // "HH:MM"
  end: string;
}

export type Weekday = 1 | 2 | 3 | 4 | 5 | 6 | 7;
export type WeekDraft = Record<Weekday, DraftInterval[]>;
export type Problem = "order" | "overlap" | "missing";

export const WEEKDAYS: { day: Weekday; name: string; short: string }[] = [
  { day: 1, name: "Monday", short: "Mon" },
  { day: 2, name: "Tuesday", short: "Tue" },
  { day: 3, name: "Wednesday", short: "Wed" },
  { day: 4, name: "Thursday", short: "Thu" },
  { day: 5, name: "Friday", short: "Fri" },
  { day: 6, name: "Saturday", short: "Sat" },
  { day: 7, name: "Sunday", short: "Sun" },
];

let nextKey = 0;
export function newKey(): string {
  nextKey += 1;
  return `i${nextKey}`;
}

/** "09:00:00" -> "09:00" */
export function toHHMM(time: string): string {
  return time.slice(0, 5);
}

/** "09:00" -> "09:00:00" */
export function toHHMMSS(time: string): string {
  return time.length === 5 ? `${time}:00` : time;
}

export function emptyWeek(): WeekDraft {
  return { 1: [], 2: [], 3: [], 4: [], 5: [], 6: [], 7: [] };
}

export function fromIntervals(intervals: Interval[]): WeekDraft {
  const week = emptyWeek();
  for (const interval of [...intervals].sort((a, b) => a.start_time.localeCompare(b.start_time))) {
    week[interval.weekday as Weekday].push({ key: newKey(), start: toHHMM(interval.start_time), end: toHHMM(interval.end_time) });
  }
  return week;
}

export function toIntervals(week: WeekDraft): Interval[] {
  return WEEKDAYS.flatMap(({ day }) =>
    [...week[day]]
      .sort((a, b) => a.start.localeCompare(b.start))
      .map((interval) => ({ weekday: day, start_time: toHHMMSS(interval.start), end_time: toHHMMSS(interval.end) })),
  );
}

/** Problems on one day, by interval key. "HH:MM" strings compare correctly as text. */
export function dayProblems(intervals: DraftInterval[]): Map<string, Problem> {
  const problems = new Map<string, Problem>();
  for (const interval of intervals) {
    if (!interval.start || !interval.end) problems.set(interval.key, "missing");
    else if (interval.end <= interval.start) problems.set(interval.key, "order");
  }
  const valid = intervals.filter((interval) => !problems.has(interval.key)).sort((a, b) => a.start.localeCompare(b.start));
  for (let i = 1; i < valid.length; i++) {
    const previous = valid[i - 1]!;
    const current = valid[i]!;
    // Compare with every earlier interval's end, so 09-17 also catches 10-11 after 12-13.
    const latestEnd = valid.slice(0, i).reduce((end, interval) => (interval.end > end ? interval.end : end), previous.end);
    if (current.start < latestEnd) {
      problems.set(current.key, "overlap");
      for (const earlier of valid.slice(0, i)) if (earlier.end > current.start) problems.set(earlier.key, "overlap");
    }
  }
  return problems;
}

export function weekProblems(week: WeekDraft): Map<string, Problem> {
  const all = new Map<string, Problem>();
  for (const { day } of WEEKDAYS) for (const [key, problem] of dayProblems(week[day])) all.set(key, problem);
  return all;
}

export const problemText: Record<Problem, string> = {
  missing: "Enter both a start and an end time.",
  order: "The end must be after the start.",
  overlap: "Overlaps another interval on this day.",
};

/** Total working minutes on a day (for the summary line). Ignores invalid intervals. */
export function dayMinutes(intervals: DraftInterval[]): number {
  const minutes = (time: string) => Number(time.slice(0, 2)) * 60 + Number(time.slice(3, 5));
  return intervals.reduce((sum, i) => (i.start && i.end && i.end > i.start ? sum + minutes(i.end) - minutes(i.start) : sum), 0);
}
