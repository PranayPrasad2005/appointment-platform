"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "@/lib/forms/zod";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { FormField } from "@/components/ui/form-field";
import { Textarea } from "@/components/ui/textarea";
import { useToast } from "@/components/ui/toast";
import { userMessage } from "@/lib/api/errors";
import { useCancelBooking, useSetBookingStatus } from "@/lib/api/hooks/bookings";
import type { Booking } from "@/lib/api/types";
import { canCancel, canMark, otherOutcome } from "@/lib/booking/rules";
import { formatDateTime } from "@/lib/format/datetime";
import { useCan } from "@/lib/session/me";

type Mark = "completed" | "no_show";

const MARKS: Record<Mark, { button: string; title: string; confirm: string; done: string; tone: "primary" | "danger" }> = {
  completed: { button: "Completed", title: "Mark as completed?", confirm: "Mark completed", done: "Marked completed", tone: "primary" },
  no_show: { button: "No-show", title: "Mark as a no-show?", confirm: "Mark no-show", done: "Marked as a no-show", tone: "danger" },
};

/**
 * "Completed" and "No-show" for a confirmed booking that has started, and for
 * owners and managers "Change to ..." once it is marked, until a follow-up
 * email was sent. Each asks first, because it may cause an email. Used in the booking drawer and in
 * Today's "Not marked yet" list, with the same rules.
 */
export function StatusActions({ booking, timezone, now, size = "md" }: { booking: Booking; timezone: string; now: Date; size?: "sm" | "md" }) {
  const [pending, setPending] = useState<Mark | null>(null);
  const setStatus = useSetBookingStatus();
  const toast = useToast();
  const can = useCan();
  const other = otherOutcome(booking, can.manage);
  const marks: Mark[] = canMark(booking, now) ? ["completed", "no_show"] : other ? [other] : [];
  if (!marks.length) return null;
  const label = (mark: Mark) => (other ? `Change to ${MARKS[mark].button.toLowerCase()}` : MARKS[mark].button);
  const later = can.manage
    ? "You can change this until a follow-up email about it is sent."
    : "Afterwards only an owner or manager can change this.";
  const who = `${booking.customer_name}, ${booking.service_name}, ${formatDateTime(booking.start_at, timezone)}`;

  async function confirm() {
    if (!pending) return;
    try {
      await setStatus.mutateAsync({ id: booking.id, status: pending });
      toast({ title: MARKS[pending].done, description: who, tone: "success" });
      setPending(null);
    } catch {
      // The error stays in the dialog (setStatus.error).
    }
  }

  return (
    <>
      {marks.map((mark) => (
        <Button
          key={mark}
          variant="secondary"
          size={size}
          aria-label={`${label(mark)}: ${who}`}
          onClick={() => {
            setStatus.reset();
            setPending(mark);
          }}
        >
          {label(mark)}
        </Button>
      ))}
      <ConfirmDialog
        open={pending !== null}
        onOpenChange={(open) => !open && setPending(null)}
        title={pending ? MARKS[pending].title : ""}
        description={`${who}. ${later}`}
        confirmLabel={pending ? MARKS[pending].confirm : ""}
        tone={pending ? MARKS[pending].tone : "primary"}
        onConfirm={confirm}
        pending={setStatus.isPending}
        error={setStatus.error ? userMessage(setStatus.error) : undefined}
      />
    </>
  );
}

const cancelSchema = z.object({ reason: z.string().trim().max(500, "Keep the reason under 500 characters.") });
type CancelValues = z.infer<typeof cancelSchema>;

/** Cancel with an optional reason; the business may cancel at any time. */
export function CancelBooking({ booking, timezone, onCancelled }: { booking: Booking; timezone: string; onCancelled?: () => void }) {
  const [open, setOpen] = useState(false);
  const cancel = useCancelBooking();
  const toast = useToast();
  const form = useForm<CancelValues>({ resolver: zodResolver(cancelSchema), defaultValues: { reason: "" } });
  if (!canCancel(booking)) return null;
  const when = formatDateTime(booking.start_at, timezone);

  const submit = form.handleSubmit(async ({ reason }) => {
    try {
      await cancel.mutateAsync({ id: booking.id, reason: reason || null });
      toast({ title: "Booking cancelled", description: `${booking.customer_name}, ${when}`, tone: "success" });
      setOpen(false);
      onCancelled?.();
    } catch {
      // Shown in the dialog.
    }
  });

  return (
    <>
      <Button
        variant="ghost"
        onClick={() => {
          cancel.reset();
          form.reset({ reason: "" });
          setOpen(true);
        }}
      >
        Cancel booking
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title="Cancel this booking?"
        description={`${booking.customer_name}, ${booking.service_name}, ${when}. The time becomes free for others to book.`}
        confirmLabel="Cancel booking"
        tone="danger"
        onConfirm={submit}
        pending={cancel.isPending}
        error={cancel.error ? userMessage(cancel.error) : undefined}
      >
        <FormField label="Reason" hint="Optional. Kept with the booking." error={form.formState.errors.reason?.message}>
          {(control) => <Textarea {...control} rows={2} maxLength={500} {...form.register("reason")} />}
        </FormField>
      </ConfirmDialog>
    </>
  );
}
