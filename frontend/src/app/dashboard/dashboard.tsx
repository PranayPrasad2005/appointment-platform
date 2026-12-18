"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Wordmark } from "@/components/brand/wordmark";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { Spinner } from "@/components/ui/spinner";
import { useToast } from "@/components/ui/toast";
import { api, unwrap } from "@/lib/api/client";
import { userMessage } from "@/lib/api/errors";
import type { Me } from "@/lib/api/types";
import { tenantKey } from "@/lib/query-keys";
import { useSessionController } from "@/lib/session/provider";
import { RequireSession } from "@/lib/session/require-session";

const roleNames: Record<string, string> = { owner: "Owner", manager: "Manager", staff: "Staff" };

function Loading() {
  return (
    <div role="status" className="flex min-h-dvh items-center justify-center gap-1.5 text-ink-muted">
      <Spinner />
      Opening your day…
    </div>
  );
}

export function Dashboard() {
  return <RequireSession fallback={<Loading />}>{(me) => <SignedIn me={me} />}</RequireSession>;
}

function SignedIn({ me }: { me: Me }) {
  const controller = useSessionController();
  const toast = useToast();
  const [loggingOut, setLoggingOut] = useState(false);
  const [resending, setResending] = useState(false);

  const settings = useQuery({
    queryKey: tenantKey(me.tenant.id, "booking-settings"),
    queryFn: () => unwrap(api.GET("/booking-settings")),
  });

  // The public booking page arrives in the next step; its address is fixed now.
  const bookingUrl = `${window.location.origin}/book/${me.tenant.slug}`;

  async function resend() {
    setResending(true);
    try {
      await unwrap(api.POST("/auth/resend-verification"));
      toast({ title: "Email sent", description: `Check ${me.email} for the confirmation link.`, tone: "success" });
    } catch (error) {
      toast({ title: "Could not send the email", description: userMessage(error), tone: "danger" });
    } finally {
      setResending(false);
    }
  }

  async function logout() {
    setLoggingOut(true);
    await controller.logout(); // RequireSession then sends this tab, and every other tab, to /login
  }

  return (
    <div className="min-h-dvh">
      <header className="border-b border-rule">
        <div className="mx-auto flex max-w-[72rem] items-center justify-between gap-2 px-3 py-1.5">
          <Wordmark />
          <div className="flex items-center gap-2">
            <span className="hidden text-sm text-ink-muted sm:inline">{me.email}</span>
            <Button variant="ghost" size="sm" onClick={logout} loading={loggingOut}>
              Log out
            </Button>
          </div>
        </div>
      </header>
      <main id="main" className="mx-auto flex max-w-[72rem] flex-col gap-4 px-3 py-4 sm:py-6">
        <div className="flex flex-col gap-0.5">
          <p className="text-sm text-ink-muted">{roleNames[me.tenant.role] ?? me.tenant.role}</p>
          <h1 className="font-display text-2xl text-ink sm:text-3xl">{me.tenant.name}</h1>
        </div>

        {!me.email_verified && (
          <Notice
            tone="warning"
            title="Confirm your email address"
            action={
              <Button variant="secondary" size="sm" onClick={resend} loading={resending}>
                Resend the email
              </Button>
            }
          >
            Until you do, Hourloom cannot send booking confirmations to your customers.
          </Notice>
        )}

        <section aria-labelledby="booking-link" className="flex flex-col gap-1 border-t border-rule pt-3">
          <h2 id="booking-link" className="text-sm font-medium text-ink-muted">
            Your booking page
          </h2>
          <p className="tabular font-mono text-base break-all text-ink">{bookingUrl}</p>
          {settings.isPending ? (
            <p className="text-sm text-ink-muted">Checking whether it is switched on…</p>
          ) : settings.isError ? (
            <p className="text-sm text-danger">{userMessage(settings.error)}</p>
          ) : settings.data.public_booking_enabled ? (
            <p className="text-sm text-ink-muted">Customers will book here once the page is live in the next update.</p>
          ) : (
            <p className="text-sm text-warning">Public booking is switched off, so this address shows nothing.</p>
          )}
        </section>

        <section className="border-t border-rule pt-3">
          <p className="max-w-measure text-ink-muted">
            Your calendar, services and team will live here. For now, this page confirms that you are signed in to the
            right business.
          </p>
        </section>
      </main>
    </div>
  );
}
