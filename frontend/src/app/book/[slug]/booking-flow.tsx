"use client";

/**
 * The booking flow: service -> person -> time -> details -> review -> done.
 *
 * The order and what each step keeps live in a pure reducer
 * (src/lib/public/flow.ts). This component adds the browser side:
 * - focus moves to each step's heading, and the step is announced;
 * - Confirm sends the booking through BookingSubmitter with a key kept in
 *   sessionStorage (attempt-store.ts), so a reload or a retry cannot book twice;
 * - on load, an unfinished attempt from this tab (less than 30 minutes old)
 *   is restored at the review step.
 */
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useReducer, useState } from "react";

import { Button } from "@/components/ui/button";
import { Unavailable } from "@/components/public/unavailable";
import { ApiError, userMessage } from "@/lib/api/errors";
import type { PublicBookingIn, PublicInfo, PublicService } from "@/lib/api/types";
import { BookingSubmitter, isSlotConflict } from "@/lib/booking/submit";
import { attemptStore } from "@/lib/public/attempt-store";
import { bookingBody, flowReducer, INITIAL, restoredState, visibleSteps, type Step } from "@/lib/public/flow";
import { availabilityKey, createBooking } from "@/lib/public/hooks";

import { Confirmation } from "./confirmation";
import { DetailsStep } from "./details-step";
import { ReviewStep } from "./review-step";
import { ServiceStep, StaffStep } from "./choose-steps";
import { TimeStep } from "./time-step";

export const RESTORED_NOTICE =
  "Your last attempt may not have finished. Check the details and confirm again: you won't be booked twice.";
export const CONFLICT_NOTICE = "Someone else just booked that time. Please pick another; your details are kept.";
const GONE_NOTICE = "That service or person is no longer available online. Please choose again.";

const STEP_NAMES: Record<Exclude<Step, "done">, string> = {
  service: "Service",
  staff: "Person",
  time: "Date and time",
  details: "Your details",
  review: "Review",
};

export function BookingFlow({ slug, info, services }: { slug: string; info: PublicInfo; services: PublicService[] }) {
  const queryClient = useQueryClient();
  const [state, dispatch] = useReducer(flowReducer, INITIAL);
  const [store] = useState(() => attemptStore(slug));
  const [submitter] = useState(() => new BookingSubmitter<PublicBookingIn>(undefined, store));
  const [pending, setPending] = useState(false);
  const [busyMessage, setBusyMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retryUntil, setRetryUntil] = useState<number | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  // Focus moves to a step's heading only after the customer has done something (not on first load).
  const [interacted, setInteracted] = useState(false);

  // An unfinished attempt from this tab: back to review with the same body, so the same key.
  useEffect(() => {
    const attempt = store.load();
    if (!attempt) return;
    const restored = restoredState(attempt.body, services, RESTORED_NOTICE);
    if (restored) dispatch({ type: "restore", state: restored });
    else store.clear(); // the service or person is gone: nothing to finish
  }, [store, services]);

  const service = services.find((s) => s.id === state.serviceId) ?? null;
  const go = (action: Parameters<typeof dispatch>[0]) => {
    setInteracted(true);
    setError(null);
    dispatch(action);
  };

  function startOver() {
    submitter.reset(); // forgets the saved attempt, details included
    setError(null);
    setRetryUntil(null);
    go({ type: "startOver" });
  }

  async function confirm() {
    const body = bookingBody(state);
    if (!body) return;
    setPending(true);
    setError(null);
    setBusyMessage(null);
    try {
      const created = await submitter.submit(body, (b, key) => createBooking(slug, b, key), {
        onRetry: () => setBusyMessage("The booking system is busy. Trying again…"),
      });
      void queryClient.invalidateQueries({ queryKey: availabilityKey(slug) });
      go({ type: "booked", created });
    } catch (caught) {
      handleFailure(caught);
    } finally {
      setPending(false);
      setBusyMessage(null);
    }
  }

  function handleFailure(caught: unknown) {
    if (isSlotConflict(caught)) {
      // Removed, not invalidated: the old times would show, the lost one included, while new ones load.
      queryClient.removeQueries({ queryKey: availabilityKey(slug) });
      go({ type: "conflict", notice: CONFLICT_NOTICE });
      return;
    }
    if (!(caught instanceof ApiError)) {
      setError(userMessage(caught));
      return;
    }
    if (caught.code === "not_found") {
      setUnavailable(true);
    } else if (caught.code === "service_unavailable" || caught.code === "staff_unavailable") {
      submitter.reset();
      void queryClient.invalidateQueries({ queryKey: availabilityKey(slug) });
      setInteracted(true);
      dispatch({ type: "goto", step: "service" });
      setError(GONE_NOTICE);
    } else if (caught.code === "invalid_phone" || caught.code === "validation_error") {
      go({ type: "detailsRejected", error: caught });
    } else if (caught.status === 429) {
      setRetryUntil(Date.now() + (caught.retryAfterSeconds ?? 60) * 1000);
    } else if (caught.code === "idempotency_key_reused") {
      submitter.reset(); // cannot happen with an unchanged body; a fresh key lets the next press work
      setError("Something changed while booking. Please confirm again.");
    } else {
      setError(caught.message); // network trouble, or busy after three retries: same key next time
    }
  }

  if (unavailable) {
    return (
      <div className="fixed inset-0 z-10 overflow-auto bg-paper">
        <Unavailable />
      </div>
    );
  }

  if (!services.length) {
    return (
      <p className="text-ink-muted">
        {info.name} has no services open for online booking right now. Please contact them directly.
      </p>
    );
  }

  if (state.step === "done" && state.created) {
    return <Confirmation slug={slug} info={info} created={state.created} email={state.details?.email ?? ""} onBookAnother={startOver} />;
  }

  const steps = visibleSteps(state);
  const current = state.step === "done" ? "review" : state.step;
  const index = steps.indexOf(current) + 1;
  const focus = interacted;

  return (
    <section aria-labelledby="step-heading" className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-2">
        <p aria-live="polite" className="text-sm text-ink-muted">
          Step {index} of {steps.length}: {STEP_NAMES[current]}
        </p>
        {current !== "service" && (
          <Button variant="ghost" size="sm" onClick={startOver}>
            Start over
          </Button>
        )}
      </div>
      <ol aria-hidden="true" className="flex gap-0.5">
        {steps.map((step, i) => (
          <li key={step} className={i < index ? "h-0.5 flex-1 rounded-full bg-accent" : "h-0.5 flex-1 rounded-full bg-rule"} />
        ))}
      </ol>

      {current === "service" && (
        <ServiceStep services={services} selectedId={state.serviceId} focus={focus} error={error} onChoose={(s) => go({ type: "service", service: s })} />
      )}
      {current === "staff" && service && (
        <StaffStep service={service} selectedId={state.staffId} focus={focus} onChoose={(id) => go({ type: "staff", staffId: id })} onBack={() => go({ type: "back" })} />
      )}
      {current === "time" && service && (
        <TimeStep
          slug={slug}
          info={info}
          service={service}
          staffId={state.staffId}
          selected={state.time}
          lost={state.lostTime}
          notice={state.notice}
          focus={focus}
          onChoose={(time) => go({ type: "time", time })}
          onBack={() => go({ type: "back" })}
          onUnavailable={() => setUnavailable(true)}
        />
      )}
      {current === "details" && (
        <DetailsStep
          info={info}
          initial={state.details}
          serverError={state.detailsError}
          focus={focus}
          onSubmit={(details) => go({ type: "details", details })}
          onBack={() => go({ type: "back" })}
        />
      )}
      {current === "review" && service && state.time && state.details && (
        <ReviewStep
          info={info}
          service={service}
          staffId={state.staffId}
          time={state.time}
          details={state.details}
          notice={state.notice}
          error={error}
          busyMessage={busyMessage}
          retryUntil={retryUntil}
          pending={pending}
          focus={focus}
          onEdit={(step) => go({ type: "goto", step })}
          onConfirm={() => void confirm()}
        />
      )}
    </section>
  );
}
