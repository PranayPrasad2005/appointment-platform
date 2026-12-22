"use client";

/**
 * Date and time. One availability request covers a 14-day window (the API's
 * limit), so the day strip knows at once which days have open times; days
 * without any are disabled. "Later dates" moves to the next window, up to the
 * booking horizon. Times are grouped Morning / Afternoon / Evening and shown
 * in the business's timezone, which the heading names.
 */
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";

import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState } from "@/components/ui/empty-state";
import { Notice } from "@/components/ui/notice";
import { LoadingBlock } from "@/components/ui/skeleton";
import { ApiError, userMessage } from "@/lib/api/errors";
import type { PublicInfo, PublicService, Slot } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { addDays, formatTime, formatWallDate, formatWallLongDay, localDateKey, todayKey, wallDayParts } from "@/lib/format/datetime";
import { datesOf, lastBookableDay, PERIOD_LABELS, slotsByDate, slotsByPeriod, windowAt } from "@/lib/public/days";
import type { ChosenTime } from "@/lib/public/flow";
import { useAvailability } from "@/lib/public/hooks";
import { zoneLabel } from "@/lib/public/zone";

import { BackButton, StepHeading } from "./step-heading";

export function TimeStep({
  slug,
  info,
  service,
  staffId,
  selected,
  lost,
  notice,
  focus,
  onChoose,
  onBack,
  onUnavailable,
}: {
  slug: string;
  info: PublicInfo;
  service: PublicService;
  staffId: string | null;
  selected: ChosenTime | null;
  /** The time someone else just booked: open on its day. */
  lost: ChosenTime | null;
  notice: string | null;
  focus: boolean;
  onChoose: (time: ChosenTime) => void;
  onBack: () => void;
  onUnavailable: () => void;
}) {
  const tz = info.timezone;
  const today = useMemo(() => todayKey(tz), [tz]);
  const lastDay = lastBookableDay(today, info.booking_horizon_days);
  const returnTo = selected ?? lost;
  const selectedDate = returnTo ? localDateKey(returnTo.start_at, tz) : null;
  const [windowStart, setWindowStart] = useState(() => {
    // Coming back to this step: open the window that holds the chosen day.
    if (!selectedDate || selectedDate < today) return today;
    let start = today;
    while (addDays(start, 13) < selectedDate) start = addDays(start, 14);
    return start;
  });
  const range = windowAt(windowStart, lastDay) ?? { from: today, to: today };
  const later = windowAt(addDays(range.to, 1), lastDay);
  const query = useAvailability(slug, service.id, staffId, range);
  const [chosenDate, setChosenDate] = useState<string | null>(selectedDate);

  const isGone = query.error instanceof ApiError && query.error.status === 404;
  useEffect(() => {
    if (isGone) onUnavailable();
  }, [isGone, onUnavailable]);

  const byDate = useMemo(() => slotsByDate(query.data?.slots ?? []), [query.data]);
  const dates = datesOf(range);
  const firstOpen = dates.find((date) => byDate.get(date)?.length);
  // The day of the lost time has no times left. Say so rather than moving to another day unasked.
  const fullDay = lost && chosenDate && chosenDate === selectedDate && !byDate.get(chosenDate)?.length ? chosenDate : null;
  const activeDate = fullDay ? null : chosenDate && byDate.get(chosenDate)?.length ? chosenDate : (firstOpen ?? null);
  const daySlots = activeDate ? (byDate.get(activeDate) ?? []) : [];

  function move(windowFrom: string) {
    setWindowStart(windowFrom);
    setChosenDate(null);
  }

  return (
    <div className="flex flex-col gap-2">
      <BackButton onClick={onBack} />
      <StepHeading focus={focus}>Choose a date and time</StepHeading>
      <p className="text-sm text-ink-muted">
        {service.name}
        {staffId ? ` with ${service.staff.find((s) => s.id === staffId)?.name ?? ""}` : ""}. Times are in{" "}
        <strong className="font-medium text-ink">{zoneLabel(tz)}</strong>.
      </p>
      {notice && <Notice tone="warning">{notice}</Notice>}

      {query.isPending ? (
        <LoadingBlock label="Loading open times" rows={4} />
      ) : query.isError ? (
        isGone ? null : (
          <ErrorState title="Open times could not be loaded." message={userMessage(query.error)} onRetry={() => void query.refetch()} />
        )
      ) : (
        <>
          <DayStrip dates={dates} byDate={byDate} active={activeDate} onChoose={setChosenDate} />
          {firstOpen && fullDay && (
            <EmptyState title={`No times left on ${formatWallLongDay(fullDay)}`}>Please pick another day.</EmptyState>
          )}
          {!firstOpen && (
            <EmptyState title="No open times in these two weeks">
              {later ? "Try later dates." : "Please contact the business to find a time."}
            </EmptyState>
          )}
          {activeDate && (
            <div className="flex flex-col gap-2">
              <h3 className="text-base font-medium text-ink">{formatWallLongDay(activeDate)}</h3>
              {slotsByPeriod(daySlots).map((group) => (
                <div key={group.period} role="group" aria-label={PERIOD_LABELS[group.period]} className="flex flex-col gap-1">
                  <p className="text-sm text-ink-muted">{PERIOD_LABELS[group.period]}</p>
                  <ul className="grid grid-cols-3 gap-1 sm:grid-cols-4">
                    {group.slots.map((slot) => (
                      <li key={slot.start_at}>
                        <SlotButton slot={slot} tz={tz} selected={selected?.start_at === slot.start_at} onChoose={onChoose} />
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          )}
        </>
      )}

      <div className="flex flex-wrap justify-between gap-1">
        {range.from > today ? (
          <Button variant="secondary" size="lg" onClick={() => move(addDays(range.from, -14) < today ? today : addDays(range.from, -14))}>
            Earlier dates
          </Button>
        ) : (
          <span />
        )}
        {later && (
          <Button variant="secondary" size="lg" onClick={() => move(later.from)}>
            Later dates
          </Button>
        )}
      </div>
      {!later && !query.isPending && (
        <p className="text-sm text-ink-muted">
          Bookings open up to {formatWallDate(lastDay)}.
        </p>
      )}
    </div>
  );
}

function SlotButton({
  slot,
  tz,
  selected,
  onChoose,
}: {
  slot: Slot;
  tz: string;
  selected: boolean;
  onChoose: (time: ChosenTime) => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={() => onChoose({ start_at: slot.start_at, end_at: slot.end_at })}
      className={cn(
        "tabular h-6 w-full rounded-md border text-base transition-[background-color,border-color] duration-150 ease-out",
        selected ? "border-accent bg-accent text-on-accent" : "border-rule-strong bg-surface text-ink hover:bg-sunken",
      )}
    >
      {formatTime(slot.start_at, tz)}
    </button>
  );
}

/**
 * The 14 days of the window as one radio group: Tab enters at the chosen day,
 * arrow keys move between days that have times (skipping the disabled ones),
 * Home and End jump to the first and last.
 */
function DayStrip({
  dates,
  byDate,
  active,
  onChoose,
}: {
  dates: string[];
  byDate: Map<string, Slot[]>;
  active: string | null;
  onChoose: (date: string) => void;
}) {
  const refs = useRef(new Map<string, HTMLButtonElement>());
  const open = dates.filter((date) => byDate.get(date)?.length);
  const tabStop = active ?? open[0]; // with no day chosen, Tab still reaches the group

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (!open.length) return;
    const index = active ? open.indexOf(active) : -1;
    const target =
      event.key === "ArrowRight" || event.key === "ArrowDown"
        ? open[Math.min(index + 1, open.length - 1)]
        : event.key === "ArrowLeft" || event.key === "ArrowUp"
          ? open[Math.max(index - 1, 0)]
          : event.key === "Home"
            ? open[0]
            : event.key === "End"
              ? open[open.length - 1]
              : undefined;
    if (!target) return;
    event.preventDefault();
    onChoose(target);
    refs.current.get(target)?.focus();
  }

  return (
    <div
      role="radiogroup"
      aria-label="Day"
      onKeyDown={onKeyDown}
      className="-mx-2 flex snap-x gap-1 overflow-x-auto px-2 pt-0.5 pb-1 sm:mx-0 sm:px-0"
    >
      {dates.map((date, i) => {
        const count = byDate.get(date)?.length ?? 0;
        const isActive = date === active;
        const parts = wallDayParts(date);
        const showMonth = i === 0 || parts.day === "1";
        return (
          <button
            key={date}
            ref={(node) => {
              if (node) refs.current.set(date, node);
              else refs.current.delete(date);
            }}
            type="button"
            role="radio"
            aria-checked={isActive}
            aria-label={`${formatWallLongDay(date)}${count ? "" : ", no open times"}`}
            disabled={!count}
            tabIndex={date === tabStop ? 0 : -1}
            onClick={() => onChoose(date)}
            className={cn(
              "flex h-9 w-7 shrink-0 snap-start flex-col items-center justify-center rounded-md border",
              "transition-[background-color,border-color] duration-150 ease-out",
              !count
                ? "cursor-not-allowed border-rule bg-paper text-ink-muted line-through decoration-rule-strong"
                : isActive
                  ? "border-accent bg-accent text-on-accent"
                  : "border-rule-strong bg-surface text-ink hover:bg-sunken",
            )}
          >
            <span className="text-xs">{parts.weekday}</span>
            <span className="tabular text-lg leading-tight">{parts.day}</span>
            <span className="text-xs">{showMonth ? parts.month : "\u00a0"}</span>
          </button>
        );
      })}
    </div>
  );
}
