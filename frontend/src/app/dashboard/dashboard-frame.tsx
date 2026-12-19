"use client";

import type { ReactNode } from "react";

import { AppShell } from "@/components/shell/app-shell";
import { Spinner } from "@/components/ui/spinner";
import { MeProvider } from "@/lib/session/me";
import { RequireSession } from "@/lib/session/require-session";

function Loading() {
  return (
    <div role="status" className="flex min-h-dvh items-center justify-center gap-1.5 text-ink-muted">
      <Spinner />
      Opening your day…
    </div>
  );
}

/** Every dashboard page: signed in (else /login), with `useMe()` available, inside the app shell. */
export function DashboardFrame({ children }: { children: ReactNode }) {
  return (
    <RequireSession fallback={<Loading />}>
      {(me) => (
        // Keyed by business: a switch remounts every screen, so no local state
        // (a half-filled form, an open dialog) carries over to the other business.
        <MeProvider key={me.tenant.id} me={me}>
          <AppShell>{children}</AppShell>
        </MeProvider>
      )}
    </RequireSession>
  );
}
