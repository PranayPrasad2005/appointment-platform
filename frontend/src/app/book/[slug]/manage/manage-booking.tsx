"use client";

/**
 * The manage page's browser side: read #t=, show the booking, cancel it.
 *
 * The token stays in the address bar (the link works again until the booking
 * is cancelled or starts) and goes to the API only in POST bodies. Looking
 * does not use the link up; a successful cancel does, so afterwards the same
 * link says it has expired. A cancel refused by the cutoff (409 too_late)
 * leaves the link working, and the page explains whom to contact.
 */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState, useSyncExternalStore, type ReactNode } from "react";

import { Unavailable } from "@/components/public/unavailable";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { EmptyState, ErrorState } from "@/components/ui/empty-state";
import { FormField } from "@/components/ui/form-field";
import { Notice } from "@/components/ui/notice";
import { LoadingBlock } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { ApiError, userMessage } from "@/lib/api/errors";
import type { PublicBooking, PublicInfo } from "@/lib/api/types";
import { formatDate, formatDateTime, formatTime } from "@/lib/format/datetime";
import { describeMinutes } from "@/lib/format/units";
import { cancelBooking, readBooking } from "@/lib/public/hooks";
import { manageTokenFrom } from "@/lib/public/manage-token";
import { useNow } from "@/lib/use-now";
import { zoneLabel } from "@/lib/public/zone";

type TokenState = { state: "reading" } | { state: "missing" } | { state: "found"; token: string };

const READING: TokenState = { state: "reading" };
let cached: { hash: string; value: TokenState } | undefined;

function readToken(): TokenState {
  const hash = window.location.hash;
  if (!cached || cached.hash !== hash) {
    const token = manageTokenFrom(hash);
    cached = { hash, value: token ? { state: "found", token } : { state: "missing" } };
  }
  return cached.value;
}

function subscribe(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

/** "reading" on the server and during hydration, then the token from #t= (left in place). */
export function useManageToken(): TokenState {
  return useSyncExternalStore(subscribe, readToken, () => READING);
}

const STATUS_TEXT: Record<string, string> = {
  confirmed: "Confirmed",
  cancelled: "Cancelled",
  completed: "Completed",
  no_show: "Missed",
};

export function ManageBooking({ slug, info }: { slug: string; info: PublicInfo }) {
  const token = useManageToken();
  if (token.state === "reading") return <LoadingBlock label="Opening your booking" />;
  if (token.state === "missing") {
    return (
      <EmptyState title="This link is incomplete">
        Open the full link from your booking confirmation. If you copied it by hand, check that nothing after the # is
        missing.
      </EmptyState>
    );
  }
  return <BookingView slug={slug} info={info} token={token.token} />;
}

function BookingView({ slug, info, token }: { slug: string; info: PublicInfo; token: string }) {
  const tz = info.timezone;
  const queryClient = useQueryClient();
  const now = useNow();
  const key = ["public", slug, "manage", token];
  const query = useQuery({ queryKey: key, queryFn: () => readBooking(slug, token), retry: false });
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState(false);
  const [dialogError, setDialogError] = useState<string | undefined>();
  const [tooLate, setTooLate] = useState(false);
  const [justCancelled, setJustCancelled] = useState(false);

  async function cancel() {
    setPending(true);
    setDialogError(undefined);
    try {
      const booking = await cancelBooking(slug, token, reason.trim());
      queryClient.setQueryData<PublicBooking>(key, booking);
      setJustCancelled(true);
      setOpen(false);
    } catch (error) {
      if (error instanceof ApiError && error.code === "too_late") {
        setTooLate(true);
        setOpen(false);
      } else if (error instanceof ApiError && (error.code === "invalid_link" || error.code === "invalid_transition")) {
        setOpen(false);
        void query.refetch();
      } else {
        setDialogError(userMessage(error));
      }
    } finally {
      setPending(false);
    }
  }

  if (query.isPending) return <LoadingBlock label="Opening your booking" />;
  if (query.isError) {
    const error = query.error;
    if (error instanceof ApiError && error.code === "not_found") {
      return (
        <div className="fixed inset-0 z-10 overflow-auto bg-paper">
          <Unavailable />
        </div>
      );
    }
    if (error instanceof ApiError && error.code === "invalid_link") {
      return (
        <EmptyState
          title="This link no longer works"
          action={
            <Button asChild variant="secondary" size="lg">
              <Link href={`/book/${slug}`}>Make a new booking</Link>
            </Button>
          }
        >
          The booking was cancelled, or it has already started. For anything else, please contact {info.name}.
        </EmptyState>
      );
    }
    return <ErrorState title="Your booking could not be opened." message={userMessage(error)} onRetry={() => void query.refetch()} />;
  }

  const booking = query.data;
  const confirmed = booking.status === "confirmed";
  const beforeCutoff = now < new Date(booking.cancellable_until);
  const canCancel = confirmed && beforeCutoff && !tooLate;

  return (
    <section aria-labelledby="booking-heading" className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <p className="text-sm text-ink-muted">Your booking</p>
        <h2 id="booking-heading" className="font-display text-2xl text-ink">
          {booking.service_name}
        </h2>
        <p className={confirmed ? "text-base text-success" : "text-base text-ink-muted"}>{STATUS_TEXT[booking.status] ?? booking.status}</p>
      </div>

      <dl className="flex flex-col border-t border-rule">
        <Row label="With">{booking.staff_name}</Row>
        <Row label="When">
          {formatDate(booking.start_at, tz)}
          <span className="tabular block">
            {formatTime(booking.start_at, tz)} – {formatTime(booking.end_at, tz)}
          </span>
          <span className="block text-sm text-ink-muted">{zoneLabel(tz, new Date(booking.start_at))}</span>
        </Row>
      </dl>

      {justCancelled && (
        <Notice tone="success" title="Your booking is cancelled">
          The time is free again, and {info.name} will see the cancellation in their bookings. This link has done its job and will stop working.
        </Notice>
      )}

      {confirmed && !tooLate && beforeCutoff && (
        <p className="text-base text-ink">
          You can cancel online until <strong className="font-medium">{formatDateTime(booking.cancellable_until, tz)}</strong>.
        </p>
      )}

      {confirmed && (tooLate || !beforeCutoff) && (
        <Notice tone="warning" title="It's too late to cancel online">
          {info.name} accepts online cancellations up to{" "}
          {info.cancel_cutoff_minutes ? `${describeMinutes(info.cancel_cutoff_minutes)} before` : "the start of"} an
          appointment (for this one, until {formatDateTime(booking.cancellable_until, tz)}). Please contact {info.name}{" "}
          directly if you can&rsquo;t make it.
        </Notice>
      )}

      {canCancel && (
        <Button variant="danger" size="lg" className="w-full" onClick={() => setOpen(true)}>
          Cancel booking
        </Button>
      )}

      {!confirmed && (
        <Button asChild variant="secondary" size="lg" className="w-full">
          <Link href={`/book/${slug}`}>Book again</Link>
        </Button>
      )}

      <ConfirmDialog
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          if (!next) setDialogError(undefined);
        }}
        title="Cancel this booking?"
        description={`${booking.service_name}, ${formatDateTime(booking.start_at, tz)}. The time is freed for someone else.`}
        confirmLabel="Cancel booking"
        tone="danger"
        onConfirm={() => void cancel()}
        pending={pending}
        error={dialogError}
      >
        <FormField label="Reason (optional)" hint="Shared with the business." error={reason.length > 500 ? "At most 500 characters." : undefined}>
          {(control) => <Textarea {...control} rows={3} maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)} />}
        </FormField>
      </ConfirmDialog>
    </section>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-start gap-2 border-b border-rule py-1.5">
      <dt className="w-10 shrink-0 text-sm text-ink-muted">{label}</dt>
      <dd className="min-w-0 flex-1 text-base text-ink">{children}</dd>
    </div>
  );
}
