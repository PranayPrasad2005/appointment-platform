"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";

import { BookingDrawer } from "@/components/booking/booking-drawer";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState } from "@/components/ui/empty-state";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/page-header";
import { Segmented } from "@/components/ui/segmented";
import { Select } from "@/components/ui/select";
import { LoadingBlock } from "@/components/ui/skeleton";
import { userMessage } from "@/lib/api/errors";
import { useBookingsInRange } from "@/lib/api/hooks/bookings";
import { useExceptions } from "@/lib/api/hooks/exceptions";
import { useBookingSettings } from "@/lib/api/hooks/settings";
import { useHoursFor, useStaffList } from "@/lib/api/hooks/staff";
import type { Booking, Staff } from "@/lib/api/types";
import {
  PX_PER_MINUTE,
  layoutBookings,
  nowOffset,
  scrollTarget,
  shadeDay,
  visibleStaff,
  weekDays,
} from "@/lib/calendar/layout";
import { calendarSearch, newBookingHref, parseCalendar, type CalendarState, type CalendarView } from "@/lib/calendar/url-state";
import { cn } from "@/lib/cn";
import { addDays, formatDate, todayKey } from "@/lib/format/datetime";
import { dayBounds, hourMarks, isDateKey, weekStart, type DayBounds } from "@/lib/format/zoned";
import { ownStaff, useCan, useMe } from "@/lib/session/me";
import { useNow } from "@/lib/use-now";
import { useSearchState } from "@/lib/use-search-state";

import { DayColumn } from "./day-column";

const VIEWS: { value: CalendarView; label: string }[] = [
  { value: "day", label: "Day" },
  { value: "week", label: "Week" },
];

const DAY_LABEL: Intl.DateTimeFormatOptions = { weekday: "short", day: "numeric", month: "short" };

/** "Mon, 21 Dec" for a local date key, as written (no timezone involved). */
function dayLabel(dateKey: string): string {
  const [y, m, d] = dateKey.split("-").map(Number) as [number, number, number];
  return new Intl.DateTimeFormat("en-IN", { ...DAY_LABEL, timeZone: "UTC" }).format(new Date(Date.UTC(y, m - 1, d)));
}

function clockChange(day: DayBounds): string | null {
  if (day.minutes < 1440) return `Clocks go forward: ${day.minutes / 60}-hour day`;
  if (day.minutes > 1440) return `Clocks go back: ${day.minutes / 60}-hour day`;
  return null;
}

function overlaps(booking: Booking, from: Date, to: Date): boolean {
  return new Date(booking.start_at) < to && new Date(booking.blocks_until) > from;
}

interface Column {
  key: string;
  staff: Staff & { inactiveWithBookings?: boolean };
  day: DayBounds;
  heading: string;
  badge: string | null;
}

/**
 * The calendar: a CSS grid, no calendar library. Day view has one column per
 * staff member; week view seven days of one person. Every column is as tall as
 * its day really is (see layout.ts), so bookings sit at their real time on the
 * days the clocks change. View, date, staff and an open booking live in the URL.
 */
export function CalendarScreen() {
  const me = useMe();
  const can = useCan();
  const now = useNow(30_000);
  const { params, replace } = useSearchState();
  const settings = useBookingSettings();
  const staffList = useStaffList();
  const tz = settings.data?.timezone;
  const today = tz ? todayKey(tz, now) : "";
  const state = parseCalendar(params, today);
  const mine = ownStaff(me, staffList.data);

  const go = (changes: Partial<CalendarState>) => replace(calendarSearch({ ...state, ...changes }));

  const monday = state.view === "week" && state.date ? weekStart(state.date) : state.date;
  const days = !tz || !state.date ? [] : state.view === "week" ? weekDays(monday, tz) : [dayBounds(state.date, tz)];
  const first = days[0];
  const last = days[days.length - 1];

  // Staff the person may see: managers everyone, staff only themselves.
  const allowed = !staffList.data ? [] : can.manage ? staffList.data : mine ? [mine] : [];

  // Week view: one person, from the URL, else yourself, else the first active member.
  const weekCandidate =
    allowed.find((member) => member.id === state.staff)?.id ?? mine?.id ?? allowed.find((member) => member.active)?.id ?? allowed[0]?.id ?? null;
  const weekStaffId = state.view === "week" ? weekCandidate : null;

  // Start one day early so a booking running past midnight into the first day still shows.
  const bookings = useBookingsInRange(
    { from: first ? addDays(first.dateKey, -1) : "", to: last?.dateKey ?? "", staffId: weekStaffId ?? (can.manage ? null : (mine?.id ?? null)) },
    Boolean(first && last && (can.manage || mine)),
  );
  const inView = first && last ? (bookings.data ?? []).filter((booking) => overlaps(booking, first.start, last.end)) : [];

  const columnStaff =
    state.view === "week"
      ? allowed.filter((member) => member.id === weekStaffId)
      : can.manage
        ? visibleStaff(allowed, inView)
        : allowed;

  const hours = useHoursFor(columnStaff.map((member) => member.id));
  const exceptions = useExceptions({
    ...(first ? { from: first.dateKey } : { from: undefined }),
    ...(last ? { to: last.dateKey } : {}),
    ...(weekStaffId ? { staffId: weekStaffId } : {}),
  });

  const columns: Column[] =
    state.view === "week"
      ? days.map((day) => ({
          key: day.dateKey,
          staff: columnStaff[0]!,
          day,
          heading: dayLabel(day.dateKey),
          badge: clockChange(day),
        }))
      : columnStaff.map((member) => ({
          key: member.id,
          staff: member,
          day: days[0]!,
          heading: member.name,
          badge: "inactiveWithBookings" in member && member.inactiveWithBookings ? "Inactive" : null,
        }));
  const usable = columns.filter((column) => column.staff && column.day);

  // Phones show one column at a time: the one in the URL, else the first.
  const phoneColumn = state.view === "day" ? (usable.find((column) => column.staff.id === state.staff)?.key ?? usable[0]?.key) : null;

  const gutterDay = days.find((day) => day.minutes === 1440) ?? days[0];
  const gutterMarks = gutterDay && tz ? hourMarks(gutterDay, tz) : [];
  const height = Math.max(0, ...days.map((day) => day.minutes)) * PX_PER_MINUTE;

  const shadings = usable.map((column) => {
    const staffIndex = columnStaff.findIndex((member) => member.id === column.staff.id);
    const staffHours = hours[staffIndex]?.data;
    if (!staffHours || !tz) return undefined;
    const relevant = (exceptions.data ?? []).filter((exception) => exception.staff_id === null || exception.staff_id === column.staff.id);
    return shadeDay(column.day, tz, staffHours, relevant);
  });

  // Scroll to the start of work (or to now on today) when the view or date changes.
  const scroller = useRef<HTMLDivElement>(null);
  const scrolledFor = useRef<string | null>(null);
  const viewKey = `${state.view}|${state.date}|${weekStaffId ?? ""}`;
  const ready = shadings.length > 0 && shadings.every(Boolean);
  const target = ready
    ? scrollTarget(
        shadings.filter((shade) => shade !== undefined),
        days.map((day) => nowOffset(now, day)).find((minute) => minute !== null) ?? null,
      )
    : null;
  useEffect(() => {
    if (target === null || scrolledFor.current === viewKey || !scroller.current) return;
    scrolledFor.current = viewKey;
    scroller.current.scrollTop = target * PX_PER_MINUTE;
  }, [target, viewKey]);

  const step = state.view === "week" ? 7 : 1;
  const title = !tz || !first ? "Calendar" : state.view === "week" ? `Week of ${dayLabel(first.dateKey)}` : formatDate(first.start, tz);

  let grid;
  if (settings.isPending || staffList.isPending) grid = <LoadingBlock label="Loading the calendar" />;
  else if (settings.error || staffList.error)
    grid = <ErrorState message={userMessage(settings.error ?? staffList.error)} onRetry={() => (settings.refetch(), staffList.refetch())} />;
  else if (!can.manage && !mine)
    grid = (
      <Notice tone="warning" title="Your login is not linked to a team member yet">
        Ask an owner or manager to link it on the Team screen. Until then your calendar stays empty.
      </Notice>
    );
  else if (!usable.length)
    grid = (
      <EmptyState
        title="No team members yet"
        action={
          can.manage && (
            <Button variant="secondary" asChild>
              <Link href="/dashboard/team">Add your team</Link>
            </Button>
          )
        }
      >
        The calendar has a column for each person customers can book.
      </EmptyState>
    );
  else
    grid = (
      <div className="flex flex-col gap-1">
        {bookings.error && <ErrorState message={userMessage(bookings.error)} onRetry={() => bookings.refetch()} />}
        <div
          ref={scroller}
          className="max-h-[70dvh] overflow-auto rounded-md border border-rule bg-surface"
          aria-busy={bookings.isFetching || undefined}
        >
          <div
            className="grid min-w-full"
            style={{ gridTemplateColumns: `4rem repeat(${usable.length}, minmax(9rem, 1fr))` }}
            role="group"
            aria-label={title}
          >
            <div className="sticky top-0 left-0 z-50 border-b border-rule-strong bg-surface" />
            {usable.map((column) => (
              <div
                key={`head-${column.key}`}
                className={cn(
                  "sticky top-0 z-40 min-h-6 flex-col justify-center gap-0.5 border-b border-l border-rule-strong border-l-rule bg-surface px-1 py-0.5",
                  column.key !== phoneColumn && state.view === "day" ? "hidden sm:flex" : "flex",
                  state.view === "week" && column.day.dateKey === today && "text-accent",
                )}
              >
                <span className="truncate text-sm font-medium">{column.heading}</span>
                {column.badge && <Badge tone={column.badge === "Inactive" ? "neutral" : "warning"}>{column.badge}</Badge>}
              </div>
            ))}

            <div className="sticky left-0 z-30 border-r border-rule bg-surface" style={{ height }} aria-hidden="true">
              <div className="relative h-full">
                {gutterMarks.map((mark) => (
                  <span
                    key={mark.minute}
                    className={cn("tabular absolute right-0.5 text-xs text-ink-muted", mark.minute > 0 && "-translate-y-1/2")}
                    style={{ top: mark.minute * PX_PER_MINUTE }}
                  >
                    {mark.label}
                  </span>
                ))}
              </div>
            </div>
            {usable.map((column, index) => {
              const placed = layoutBookings(
                inView.filter((booking) => booking.staff_id === column.staff.id),
                column.day,
              );
              return (
                <DayColumnCell
                  key={column.key}
                  column={column}
                  hidden={state.view === "day" && column.key !== phoneColumn}
                  marks={tz ? hourMarks(column.day, tz) : []}
                  showMarkLabels={state.view === "week" && column.day.minutes !== gutterDay?.minutes}
                  shading={shadings[index]}
                  placed={placed}
                  nowMinute={nowOffset(now, column.day)}
                  timezone={tz!}
                  onOpen={(booking) => go({ booking: booking.id })}
                />
              );
            })}
          </div>
        </div>
        <Legend />
      </div>
    );

  return (
    <>
      <PageHeader
        title="Calendar"
        kicker={title !== "Calendar" ? title : undefined}
        action={
          (can.manage || mine) && (
            <Button asChild>
              <Link href={newBookingHref({ date: state.date || null, staff: weekStaffId ?? (can.manage ? null : (mine?.id ?? null)) })}>New booking</Link>
            </Button>
          )
        }
      />

      {tz && (
        <div className="flex flex-wrap items-end gap-2">
          <div className="flex items-end gap-1">
            <Button variant="secondary" aria-label={state.view === "week" ? "Previous week" : "Previous day"} onClick={() => go({ date: addDays(state.date, -step) })}>
              ‹
            </Button>
            <Button variant="secondary" onClick={() => go({ date: today })} disabled={state.view === "day" ? state.date === today : weekStart(today) === monday}>
              Today
            </Button>
            <Button variant="secondary" aria-label={state.view === "week" ? "Next week" : "Next day"} onClick={() => go({ date: addDays(state.date, step) })}>
              ›
            </Button>
          </div>
          <FormField label="Date" className="w-20">
            {(control) => (
              <Input
                {...control}
                type="date"
                value={state.date}
                onChange={(event) => isDateKey(event.target.value) && go({ date: event.target.value })}
              />
            )}
          </FormField>
          <Segmented label="Calendar view" value={state.view} options={VIEWS} onChange={(view) => go({ view, staff: view === "week" ? weekCandidate : state.staff })} />
          {can.manage && (state.view === "week" || usable.length > 1) && (
            <FormField label="Team member" className={cn("w-24", state.view === "day" && "sm:hidden")}>
              {(control) => (
                <Select
                  {...control}
                  value={(state.view === "week" ? weekStaffId : usable.find((column) => column.key === phoneColumn)?.staff.id) ?? undefined}
                  onValueChange={(staff) => go({ staff })}
                  options={(state.view === "week" ? visibleStaff(allowed, inView) : usable.map((column) => ({ ...column.staff, inactiveWithBookings: false }))).map(
                    (member) => ({
                      value: member.id,
                      label: member.active ? member.name : `${member.name} (inactive)`,
                    }),
                  )}
                />
              )}
            </FormField>
          )}
        </div>
      )}

      {grid}

      {tz && <BookingDrawer bookingId={state.booking} timezone={tz} onClose={() => go({ booking: null })} />}
    </>
  );
}

function DayColumnCell({
  column,
  hidden,
  ...props
}: {
  column: Column;
  hidden: boolean;
} & Omit<Parameters<typeof DayColumn>[0], "minutes" | "staffName" | "className">) {
  return (
    <DayColumn
      {...props}
      minutes={column.day.minutes}
      staffName={column.staff.name}
      className={hidden ? "hidden sm:block" : undefined}
    />
  );
}

function Legend() {
  return (
    <ul className="flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-ink-muted" aria-label="Legend">
      <li className="flex items-center gap-0.5">
        <span aria-hidden="true" className="inline-block size-1.5 rounded-sm border-l-2 border-accent bg-accent-soft" /> Booked
      </li>
      <li className="flex items-center gap-0.5">
        <span aria-hidden="true" className="inline-block size-1.5 rounded-sm border-l-2 border-success bg-success-soft" /> Completed
      </li>
      <li className="flex items-center gap-0.5">
        <span aria-hidden="true" className="inline-block size-1.5 rounded-sm border-l-2 border-warning bg-warning-soft" /> No-show
      </li>
      <li className="flex items-center gap-0.5">
        <span aria-hidden="true" className="inline-block size-1.5 rounded-sm border border-rule bg-sunken" /> Not working
      </li>
      <li className="flex items-center gap-0.5">
        <span aria-hidden="true" className="inline-block h-0 w-2 border-t-2 border-accent" /> Now
      </li>
    </ul>
  );
}
