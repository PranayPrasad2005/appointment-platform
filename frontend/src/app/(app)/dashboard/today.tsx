"use client";

import Link from "next/link";
import { useState } from "react";

import { BookingDrawer } from "@/components/booking/booking-drawer";
import { StatusActions } from "@/components/booking/booking-actions";
import { StatusBadge } from "@/components/booking/status-badge";
import { BookingLink } from "@/components/dashboard/booking-link";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState } from "@/components/ui/empty-state";
import { Notice } from "@/components/ui/notice";
import { PageHeader, Section } from "@/components/ui/page-header";
import { LoadingBlock, Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, unwrap } from "@/lib/api/client";
import { userMessage } from "@/lib/api/errors";
import { useBookingsInRange } from "@/lib/api/hooks/bookings";
import { useServices } from "@/lib/api/hooks/services";
import { useBookingSettings } from "@/lib/api/hooks/settings";
import { useStaffList } from "@/lib/api/hooks/staff";
import type { Booking } from "@/lib/api/types";
import { inProgress, needsMarking } from "@/lib/booking/rules";
import { newBookingHref } from "@/lib/calendar/url-state";
import { visibleStaff } from "@/lib/calendar/layout";
import { cn } from "@/lib/cn";
import { addDays, formatDate, formatTime, todayKey } from "@/lib/format/datetime";
import { ownStaff, useCan, useMe } from "@/lib/session/me";
import { useNow } from "@/lib/use-now";
import { useSearchState } from "@/lib/use-search-state";

/** How far back "Not marked yet" looks: today and the previous 7 days. */
export const UNMARKED_DAYS = 7;

function byStart(a: Booking, b: Booking) {
  return a.start_at.localeCompare(b.start_at) || a.id.localeCompare(b.id);
}

export interface DayCounts {
  booked: number;
  toCome: number;
  completed: number;
  noShow: number;
  cancelled: number;
}

export function countDay(bookings: Booking[], now: Date): DayCounts {
  const counts: DayCounts = { booked: 0, toCome: 0, completed: 0, noShow: 0, cancelled: 0 };
  for (const booking of bookings) {
    if (booking.status === "cancelled") counts.cancelled += 1;
    else counts.booked += 1;
    if (booking.status === "completed") counts.completed += 1;
    if (booking.status === "no_show") counts.noShow += 1;
    if (booking.status === "confirmed" && new Date(booking.start_at) > now) counts.toCome += 1;
  }
  return counts;
}

/** The booking to highlight: one in progress, else the next confirmed one to start. */
export function nextBooking(bookings: Booking[], now: Date): Booking | undefined {
  const sorted = bookings.filter((booking) => booking.status === "confirmed").sort(byStart);
  return sorted.find((booking) => inProgress(booking, now)) ?? sorted.find((booking) => new Date(booking.start_at) >= now);
}

/** Today: the business day's agenda by staff member, what still needs marking, and setup until it is done. */
export function Today() {
  const me = useMe();
  const can = useCan();
  const now = useNow();
  const { params, set } = useSearchState();
  const settings = useBookingSettings();
  const staff = useStaffList();
  const tz = settings.data?.timezone;
  const today = tz ? todayKey(tz, now) : "";
  const mine = ownStaff(me, staff.data);
  const linkedOrManager = can.manage || mine !== null;

  const day = useBookingsInRange({ from: today, to: today }, Boolean(tz));
  const recent = useBookingsInRange({ from: addDays(today || "2000-01-01", -UNMARKED_DAYS), to: today, status: "confirmed" }, Boolean(tz));

  const bookings = [...(day.data ?? [])].sort(byStart);
  const unmarked = (recent.data ?? []).filter((booking) => needsMarking(booking, now)).sort(byStart);
  const counts = countDay(bookings, now);
  const next = nextBooking(bookings, now);
  const groups = visibleStaff(staff.data ?? [], bookings)
    .map((member) => ({ member, items: bookings.filter((booking) => booking.staff_id === member.id) }))
    .filter((group) => group.items.length > 0);
  const openBooking = params.get("booking");

  return (
    <>
      <PageHeader
        kicker={tz ? formatDate(now, tz) : <Skeleton className="w-12" />}
        title="Today"
        description={tz && day.data ? summary(counts) : undefined}
        action={
          linkedOrManager && (
            <Button asChild>
              <Link href={newBookingHref({ date: today || null, staff: can.manage ? null : (mine?.id ?? null) })}>New booking</Link>
            </Button>
          )
        }
      />

      {!me.email_verified && <VerifyEmailNotice email={me.email} />}
      {!can.manage && staff.data && !mine && (
        <Notice tone="warning" title="Your login is not linked to a team member yet">
          Ask an owner or manager to link it on the Team screen. Until then you cannot see or make bookings.
        </Notice>
      )}

      <SetupChecklist />

      {linkedOrManager && (
        <Section id="agenda" title={can.manage ? "Today's bookings" : "Your bookings today"}>
          {day.isPending || settings.isPending || staff.isPending ? (
            <LoadingBlock label="Loading today's bookings" />
          ) : day.error ? (
            <ErrorState message={userMessage(day.error)} onRetry={() => day.refetch()} />
          ) : bookings.length === 0 ? (
            <EmptyState
              title="Nothing booked today"
              action={
                <Button variant="secondary" asChild>
                  <Link href={newBookingHref({ date: today, staff: can.manage ? null : (mine?.id ?? null) })}>Add a booking</Link>
                </Button>
              }
            >
              {can.manage ? "Add a walk-in or a phone booking, or share your booking link below so customers can book themselves." : "Bookings made with you appear here."}
            </EmptyState>
          ) : (
            <div className="flex flex-col gap-3">
              {groups.map(({ member, items }) => (
                <section key={member.id} aria-label={member.name} className="flex flex-col">
                  <h3 className="flex items-center gap-1 border-b border-rule-strong pb-0.5 text-sm font-medium text-ink-muted">
                    {member.name}
                    {member.inactiveWithBookings && <Badge>Inactive</Badge>}
                  </h3>
                  <ul className="flex flex-col">
                    {items.map((booking) => (
                      <li key={booking.id}>
                        <AgendaRow
                          booking={booking}
                          timezone={tz!}
                          highlight={booking.id === next?.id}
                          now={inProgress(booking, now)}
                          onOpen={() => set({ booking: booking.id })}
                        />
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
            </div>
          )}
        </Section>
      )}

      {linkedOrManager && tz && unmarked.length > 0 && (
        <Section
          id="unmarked"
          title="Not marked yet"
          description={`Finished bookings from the last ${UNMARKED_DAYS} days still marked as booked. Did the customer come?`}
        >
          <ul className="flex flex-col">
            {unmarked.map((booking) => (
              <li key={booking.id} className="flex flex-col gap-1 border-b border-rule py-1 last:border-b-0 sm:flex-row sm:items-center sm:justify-between">
                <button
                  type="button"
                  onClick={() => set({ booking: booking.id })}
                  className="flex min-w-0 flex-col items-start text-left hover:underline"
                >
                  <span className="font-medium text-ink">{booking.customer_name}</span>
                  <span className="tabular text-sm text-ink-muted">
                    {formatDate(booking.start_at, tz)}, {formatTime(booking.start_at, tz)} · {booking.service_name} · {booking.staff_name}
                  </span>
                </button>
                <div className="flex shrink-0 gap-1">
                  <StatusActions booking={booking} timezone={tz} now={now} size="sm" />
                </div>
              </li>
            ))}
          </ul>
        </Section>
      )}

      {can.manage && (
        <Section id="link" title="Your booking link" description="Share it wherever customers find you.">
          <BookingLink slug={me.tenant.slug} name={me.tenant.name} enabled={settings.data?.public_booking_enabled} />
          {settings.data && !settings.data.public_booking_enabled && (
            <Notice tone="warning" title="Public booking is switched off">
              The link shows &ldquo;This booking page isn&rsquo;t available&rdquo; to customers until you switch it on in{" "}
              <Link href="/dashboard/settings" className="underline underline-offset-4">
                Settings
              </Link>
              .
            </Notice>
          )}
        </Section>
      )}

      {tz && <BookingDrawer bookingId={openBooking} timezone={tz} onClose={() => set({ booking: null })} />}
    </>
  );
}

function summary(counts: DayCounts): string {
  if (!counts.booked && !counts.cancelled) return "No bookings today.";
  const parts = [`${counts.booked} booked`, `${counts.toCome} still to come`];
  if (counts.completed) parts.push(`${counts.completed} completed`);
  if (counts.noShow) parts.push(`${counts.noShow} no-show`);
  if (counts.cancelled) parts.push(`${counts.cancelled} cancelled`);
  return `${parts.join(" · ")}.`;
}

function AgendaRow({
  booking,
  timezone,
  highlight,
  now,
  onOpen,
}: {
  booking: Booking;
  timezone: string;
  highlight: boolean;
  now: boolean;
  onOpen: () => void;
}) {
  const cancelled = booking.status === "cancelled";
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-current={highlight ? "true" : undefined}
      className={cn(
        "relative flex w-full items-start gap-2 border-b border-rule py-1 pr-1 pl-1.5 text-left transition-colors duration-150 hover:bg-sunken/60",
        highlight && "bg-accent-soft",
      )}
    >
      {highlight && <span aria-hidden="true" className="absolute inset-y-0 left-0 w-0.5 bg-accent" />}
      <span className={cn("tabular w-12 shrink-0 text-sm", cancelled ? "text-ink-muted line-through" : "text-ink")}>
        {formatTime(booking.start_at, timezone)} – {formatTime(booking.end_at, timezone)}
      </span>
      <span className="flex min-w-0 flex-1 flex-col">
        <span className={cn("font-medium", cancelled ? "text-ink-muted line-through" : "text-ink")}>{booking.customer_name}</span>
        <span className="text-sm text-ink-muted">{booking.service_name}</span>
      </span>
      <span className="flex shrink-0 flex-col items-end gap-0.5">
        {highlight && <span className="text-xs font-medium text-accent">{now ? "Now" : "Next"}</span>}
        {booking.status !== "confirmed" && <StatusBadge status={booking.status} />}
      </span>
    </button>
  );
}

/** The setup steps, shown until every one is done. */
function SetupChecklist() {
  const can = useCan();
  const settings = useBookingSettings();
  const services = useServices();
  const staff = useStaffList();

  const activeServices = services.data?.filter((service) => service.active) ?? [];
  const activeStaff = staff.data?.filter((member) => member.active) ?? [];
  const staffWithServices = activeStaff.filter((member) => member.service_ids.length > 0);

  const steps = [
    {
      done: Boolean(settings.data && settings.data.country_code && settings.data.timezone !== "UTC"),
      loading: settings.isPending,
      title: "Check your timezone and country",
      detail: settings.data ? `Now ${settings.data.timezone}${settings.data.country_code ? `, ${settings.data.country_code}` : ", no country"}.` : "",
      href: "/dashboard/settings",
    },
    {
      done: activeServices.length > 0,
      loading: services.isPending,
      title: "Add the services you offer",
      detail: activeServices.length ? `${activeServices.length} active.` : "With price and duration.",
      href: "/dashboard/services",
    },
    {
      done: staffWithServices.length > 0,
      loading: staff.isPending,
      title: "Add your team, their services and hours",
      detail: activeStaff.length ? `${activeStaff.length} active, ${staffWithServices.length} with services.` : "Customers book a person.",
      href: "/dashboard/team",
    },
    {
      done: settings.data?.public_booking_enabled === true,
      loading: settings.isPending,
      title: "Switch public booking on",
      detail: settings.data?.public_booking_enabled ? "Customers can book online." : "Your booking link shows nothing until then.",
      href: "/dashboard/settings",
    },
  ];
  if (steps.some((step) => step.loading)) return null;
  const remaining = steps.filter((step) => !step.done).length;
  if (!remaining) return null;

  return (
    <Section id="setup" title="Get ready for bookings" description={`${remaining} of ${steps.length} steps left.`}>
      <ol className="flex flex-col">
        {steps.map((step, index) => (
          <li key={step.title} className="flex items-start gap-1.5 border-b border-rule py-1.5 last:border-b-0">
            <span
              aria-hidden="true"
              className={cn(
                "tabular mt-0.5 inline-flex size-3 shrink-0 items-center justify-center rounded-full border text-xs",
                step.done ? "border-success bg-success-soft text-success" : "border-rule-strong text-ink-muted",
              )}
            >
              {step.done ? "✓" : index + 1}
            </span>
            <div className="flex min-w-0 flex-1 flex-col">
              <Link href={step.href} className="w-fit text-ink underline decoration-rule-strong underline-offset-4 hover:decoration-accent">
                {step.title}
              </Link>
              <span className="text-sm text-ink-muted">{step.detail}</span>
            </div>
            <span className="sr-only">{step.done ? "Done" : "Not done yet"}</span>
          </li>
        ))}
      </ol>
      {!can.manage && <p className="text-sm text-ink-muted">An owner or manager completes these steps.</p>}
    </Section>
  );
}

function VerifyEmailNotice({ email }: { email: string }) {
  const toast = useToast();
  const [sending, setSending] = useState(false);

  async function resend() {
    setSending(true);
    try {
      await unwrap(api.POST("/auth/resend-verification"));
      toast({ title: "Email sent", description: `Check ${email} for the confirmation link.`, tone: "success" });
    } catch (error) {
      toast({ title: "Could not send the email", description: userMessage(error), tone: "danger" });
    } finally {
      setSending(false);
    }
  }

  return (
    <Notice
      tone="warning"
      title="Confirm your email address"
      action={
        <Button variant="secondary" size="sm" onClick={resend} loading={sending}>
          Resend the email
        </Button>
      }
    >
      Until you do, Hourloom cannot send booking confirmations to your customers.
    </Notice>
  );
}
