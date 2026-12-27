"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { Drawer } from "@/components/ui/drawer";
import { ErrorState } from "@/components/ui/empty-state";
import { LoadingBlock } from "@/components/ui/skeleton";
import { ApiError, userMessage } from "@/lib/api/errors";
import { useBooking } from "@/lib/api/hooks/bookings";
import { otherOutcome, SOURCE_LABELS, typedNameIfDifferent } from "@/lib/booking/rules";
import { formatDate, formatDateTime, formatTime } from "@/lib/format/datetime";
import { formatMoney } from "@/lib/format/money";
import { useCan, useMe } from "@/lib/session/me";
import { useNow } from "@/lib/use-now";

import { CancelBooking, StatusActions } from "./booking-actions";
import { StatusBadge } from "./status-badge";

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[8rem_1fr] gap-1 border-b border-rule py-1 last:border-b-0">
      <dt className="text-sm text-ink-muted">{label}</dt>
      <dd className="min-w-0 text-ink">{children}</dd>
    </div>
  );
}

/**
 * One booking's details and what can be done with it. Opened from Today, the
 * calendar, the list and a customer's history; the screen keeps `?booking=<id>`
 * in the address so a reload reopens it.
 */
export function BookingDrawer({ bookingId, timezone, onClose }: { bookingId: string | null; timezone: string; onClose: () => void }) {
  const me = useMe();
  const can = useCan();
  const now = useNow();
  const booking = useBooking(bookingId);
  const data = booking.data;

  let body: ReactNode;
  if (booking.isPending) body = <LoadingBlock label="Loading the booking" />;
  else if (booking.error)
    body =
      booking.error instanceof ApiError && booking.error.status === 404 ? (
        <ErrorState title="This booking is not available." message="It may belong to another team member, or the link is out of date." />
      ) : (
        <ErrorState message={userMessage(booking.error)} onRetry={() => booking.refetch()} />
      );
  else if (data) {
    const typed = typedNameIfDifferent(data);
    body = (
      <dl className="flex flex-col">
        <Row label="Status">
          <StatusBadge status={data.status} />
        </Row>
        <Row label="Service">{data.service_name}</Row>
        <Row label="With">{data.staff_name}</Row>
        <Row label="When">
          <span className="tabular">
            {formatDate(data.start_at, timezone)}
            <br />
            {formatTime(data.start_at, timezone)} – {formatTime(data.end_at, timezone)}
          </span>
        </Row>
        <Row label="Price">
          <span className="tabular">{formatMoney(data.price_minor, data.currency)}</span>
        </Row>
        <Row label="Booked through">{SOURCE_LABELS[data.source] ?? data.source}</Row>
        <Row label="Customer">
          <span className="flex flex-col">
            {can.manage ? (
              <Link
                href={`/dashboard/customers?customer=${data.customer_id}`}
                className="w-fit underline decoration-rule-strong underline-offset-4 hover:decoration-accent"
              >
                {data.customer_name}
              </Link>
            ) : (
              <span>{data.customer_name}</span>
            )}
            <a href={`tel:${data.customer_phone}`} className="tabular w-fit text-sm text-ink-muted underline-offset-4 hover:underline">
              {data.customer_phone}
            </a>
            {data.customer_email && <span className="text-sm text-ink-muted">{data.customer_email}</span>}
          </span>
        </Row>
        {typed && <Row label="Name given">{typed}</Row>}
        {data.contact_email && data.contact_email !== data.customer_email && (
          <Row label="Email given">
            <span className="break-all">{data.contact_email}</span>
          </Row>
        )}
        {!data.email_customer && <Row label="Emails">Off for this booking</Row>}
        {data.follow_up_sent && <Row label="Follow-up">Email sent, so the outcome is final</Row>}
        {data.customer_note && (
          <Row label="Note">
            <span className="whitespace-pre-line">{data.customer_note}</span>
          </Row>
        )}
        {data.status === "cancelled" && data.cancelled_at && (
          <Row label="Cancelled">
            <span className="flex flex-col">
              <span>
                {formatDateTime(data.cancelled_at, timezone)},{" "}
                {data.cancelled_by === "customer" ? "by the customer" : data.cancelled_by_user_id === me.user_id ? "by you" : "by the business"}
              </span>
              {data.cancel_reason && <span className="text-sm text-ink-muted">“{data.cancel_reason}”</span>}
            </span>
          </Row>
        )}
      </dl>
    );
  }

  const actions =
    data && (data.status === "confirmed" || otherOutcome(data, can.manage)) ? (
      <>
        <StatusActions booking={data} timezone={timezone} now={now} />
        <CancelBooking booking={data} timezone={timezone} />
      </>
    ) : null;

  return (
    <Drawer
      open={bookingId !== null}
      onOpenChange={(open) => !open && onClose()}
      title={data ? data.customer_name : "Booking"}
      description={data ? `${data.service_name} · ${formatDateTime(data.start_at, timezone)}` : undefined}
      footer={actions}
    >
      {body}
    </Drawer>
  );
}
