"use client";

import { useEffect, useRef, useState } from "react";

import { AuthHeading, TextLink } from "@/components/auth/auth-heading";
import { Notice } from "@/components/ui/notice";
import { Spinner } from "@/components/ui/spinner";
import { api, unwrap } from "@/lib/api/client";
import { ApiError, userMessage } from "@/lib/api/errors";
import { useSession, useSessionController } from "@/lib/session/provider";
import { useFragmentToken } from "@/lib/use-fragment-token";

type Outcome = { state: "working" } | { state: "done" } | { state: "invalid" } | { state: "failed"; message: string };

export function VerifyEmail() {
  const link = useFragmentToken();
  const session = useSession();
  const controller = useSessionController();
  const [outcome, setOutcome] = useState<Outcome>({ state: "working" });
  const sent = useRef(false); // a link works once: never post it twice

  useEffect(() => {
    if (link.state !== "found" || sent.current) return;
    sent.current = true;
    unwrap(api.POST("/auth/verify-email", { body: { token: link.token } }))
      .then(() => setOutcome({ state: "done" }))
      .catch((error: unknown) =>
        setOutcome(
          error instanceof ApiError && error.status === 400
            ? { state: "invalid" }
            : { state: "failed", message: userMessage(error) },
        ),
      );
  }, [link]);

  useEffect(() => {
    // If this browser is signed in, show the new state everywhere at once.
    if (outcome.state === "done" && session.status === "signed-in") void controller.reloadMe().catch(() => {});
  }, [outcome.state, session.status, controller]);

  const next =
    session.status === "signed-in" ? <TextLink href="/dashboard">Go to your dashboard</TextLink> : <TextLink href="/login">Log in</TextLink>;

  if (link.state === "missing" || outcome.state === "invalid") {
    return (
      <>
        <AuthHeading title="This link does not work">
          It may have expired (links last 48 hours), been used already, or been cut short when copied.
        </AuthHeading>
        <p className="text-ink-muted">
          Log in and choose <span className="text-ink">Resend the email</span> on your dashboard to get a new one.
        </p>
        <p className="mt-4">{next}</p>
      </>
    );
  }
  if (outcome.state === "done") {
    return (
      <>
        <AuthHeading title="Email confirmed">Thank you. Your business can now send booking confirmations to customers.</AuthHeading>
        <p>{next}</p>
      </>
    );
  }
  if (outcome.state === "failed") {
    return (
      <>
        <AuthHeading title="We could not confirm it yet" />
        <Notice tone="danger">{outcome.message}</Notice>
        <p className="mt-3 text-sm text-ink-muted">Open the link from the email again to retry.</p>
      </>
    );
  }
  return (
    <div role="status" className="flex items-center gap-1.5 text-ink-muted">
      <Spinner />
      Confirming your email…
    </div>
  );
}
