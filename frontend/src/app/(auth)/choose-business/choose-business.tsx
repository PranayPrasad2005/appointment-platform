"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AuthHeading, TextLink } from "@/components/auth/auth-heading";
import { Notice } from "@/components/ui/notice";
import { Spinner } from "@/components/ui/spinner";
import { cn } from "@/lib/cn";
import { userMessage } from "@/lib/api/errors";
import { useSession, useSessionController } from "@/lib/session/provider";

const roleNames: Record<string, string> = { owner: "Owner", manager: "Manager", staff: "Staff" };

export function ChooseBusiness() {
  const router = useRouter();
  const session = useSession();
  const controller = useSessionController();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    // The choice lives in memory only: after a reload, log in again.
    if (session.status === "signed-out") router.replace("/login");
    else if (session.status === "signed-in" && !busy) router.replace("/dashboard");
  }, [session.status, router, busy]);

  if (session.status !== "choosing") {
    return (
      <div role="status" className="flex items-center gap-1.5 text-ink-muted">
        <Spinner />
        Loading…
      </div>
    );
  }

  async function choose(tenantId: string) {
    setBusy(tenantId);
    setError(null);
    try {
      await controller.selectTenant(tenantId);
      router.replace("/dashboard");
    } catch (err) {
      setError(userMessage(err));
      setBusy(null);
    }
  }

  return (
    <>
      <AuthHeading title="Which business?">Your account works with more than one. You can switch later.</AuthHeading>
      <ul className="flex flex-col border-t border-rule">
        {session.tenants.map((tenant) => (
          <li key={tenant.id} className="border-b border-rule">
            <button
              type="button"
              onClick={() => choose(tenant.id)}
              disabled={busy !== null}
              aria-busy={busy === tenant.id || undefined}
              className={cn(
                "group flex w-full items-center justify-between gap-2 px-1 py-2 text-left transition-colors duration-150",
                "hover:bg-sunken disabled:cursor-not-allowed disabled:text-ink-muted",
              )}
            >
              <span className="flex flex-col">
                <span className="font-display text-xl text-ink group-disabled:text-ink-muted">{tenant.name}</span>
                <span className="text-sm text-ink-muted">{roleNames[tenant.role] ?? tenant.role}</span>
              </span>
              {busy === tenant.id ? (
                <Spinner className="text-accent" />
              ) : (
                <span aria-hidden="true" className="text-ink-muted transition-transform duration-150 group-hover:translate-x-0.5">
                  →
                </span>
              )}
            </button>
          </li>
        ))}
      </ul>
      {error && (
        <Notice tone="danger" className="mt-3">
          {error}
        </Notice>
      )}
      <p className="mt-4 text-sm text-ink-muted">
        Not you? <TextLink href="/login">Log in with another account</TextLink>
      </p>
    </>
  );
}
