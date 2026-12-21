"use client";

import type { CSSProperties } from "react";

import type { Booking } from "@/lib/api/types";
import { STATUS_LABELS } from "@/lib/booking/rules";
import { PX_PER_MINUTE, type PlacedBooking, type Shading } from "@/lib/calendar/layout";
import { cn } from "@/lib/cn";
import { formatTime } from "@/lib/format/datetime";
import type { HourMark } from "@/lib/format/zoned";

const px = (minutes: number) => `${minutes * PX_PER_MINUTE}px`;

const statusLook: Record<string, string> = {
  confirmed: "border-accent bg-accent-soft",
  completed: "border-success bg-success-soft",
  no_show: "border-warning bg-warning-soft",
};

/** Buffer after a booking: fine diagonal rules in the ledger's rule colour. */
const bufferStyle: CSSProperties = {
  backgroundImage: "repeating-linear-gradient(135deg, var(--hl-rule) 0 1px, transparent 1px 6px)",
};

/** Time off: a denser hatch over the sunken colour, so it reads apart from plain off-hours. */
const timeOffStyle: CSSProperties = {
  backgroundImage: "repeating-linear-gradient(45deg, var(--hl-rule-strong) 0 1px, transparent 1px 8px)",
};

/**
 * One day for one staff member, as tall as the day really is. Everything in it
 * is absolutely positioned from minutes since local midnight (layout.ts).
 */
export function DayColumn({
  minutes,
  marks,
  showMarkLabels,
  shading,
  placed,
  nowMinute,
  timezone,
  staffName,
  onOpen,
  className,
}: {
  minutes: number;
  marks: HourMark[];
  /** Label each hour inside the column (a clock-change day in the week view, whose hours differ from the gutter). */
  showMarkLabels: boolean;
  shading: Shading | undefined;
  placed: PlacedBooking<Booking>[];
  nowMinute: number | null;
  timezone: string;
  staffName: string;
  onOpen: (booking: Booking) => void;
  className?: string | undefined;
}) {
  return (
    <div className={cn("relative border-l border-rule", className)} style={{ height: px(minutes) }}>
      {shading?.offHours.map((span) => (
        <div key={`off-${span.top}`} aria-hidden="true" className="absolute inset-x-0 bg-sunken" style={{ top: px(span.top), height: px(span.height) }} />
      ))}
      {shading?.timeOff.map((span) => (
        <div
          key={`time-off-${span.id}`}
          className="absolute inset-x-0 bg-sunken"
          style={{ ...timeOffStyle, top: px(span.top), height: px(span.height) }}
          title={`${span.wholeBusiness ? "Business closed" : "Time off"}${span.reason ? `: ${span.reason}` : ""}`}
        >
          <span className="sr-only">
            {span.wholeBusiness ? "Business closed" : "Time off"}
            {span.reason ? `: ${span.reason}` : ""}
          </span>
        </div>
      ))}
      {marks.map((mark) => (
        <div key={`mark-${mark.minute}`} aria-hidden="true" className="absolute inset-x-0 border-t border-rule" style={{ top: px(mark.minute) }}>
          {showMarkLabels && mark.minute > 0 && (
            <span className="tabular absolute top-0 right-0.5 text-xs text-ink-muted">
              {mark.label}
              {mark.repeated ? " (again)" : ""}
            </span>
          )}
        </div>
      ))}
      {placed.map((item) => {
        const { booking } = item;
        const width = 100 / item.lanes;
        const position: CSSProperties = { left: `calc(${item.lane * width}% + 2px)`, width: `calc(${width}% - 4px)` };
        const label = `${booking.customer_name}, ${booking.service_name}, ${formatTime(booking.start_at, timezone)} to ${formatTime(booking.end_at, timezone)}, with ${staffName}, ${STATUS_LABELS[booking.status] ?? booking.status}`;
        return (
          <div key={booking.id}>
            {item.height > 0 && (
              <button
                type="button"
                onClick={() => onOpen(booking)}
                aria-label={label}
                className={cn(
                  "absolute z-10 flex flex-col overflow-hidden rounded-sm border-l-2 px-0.5 text-left text-xs text-ink",
                  "transition-shadow duration-150 hover:shadow-overlay focus-visible:z-20",
                  statusLook[booking.status] ?? "border-rule-strong bg-surface",
                  item.startsBefore && "rounded-t-none",
                  item.endsAfter && "rounded-b-none",
                )}
                style={{ ...position, top: px(item.top), height: px(Math.max(item.height, 14)) }}
              >
                <span className="truncate font-medium">{booking.customer_name}</span>
                <span className="truncate text-ink-muted">
                  <span className="tabular">{formatTime(booking.start_at, timezone)}</span> · {booking.service_name}
                </span>
              </button>
            )}
            {item.buffer > 0 && (
              <div
                aria-hidden="true"
                title="Buffer"
                className="absolute rounded-b-sm"
                style={{ ...bufferStyle, ...position, top: px(item.top + item.height), height: px(item.buffer) }}
              />
            )}
          </div>
        );
      })}
      {nowMinute !== null && (
        <div aria-hidden="true" className="absolute inset-x-0 z-30 h-0 border-t-2 border-accent" style={{ top: px(nowMinute) }}>
          <span className="absolute -top-0.5 -left-0.5 size-1 rounded-full bg-accent" />
        </div>
      )}
    </div>
  );
}
