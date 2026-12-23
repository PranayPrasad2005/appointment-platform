"use client";

import { useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import type { Me } from "../api/types";
import { useSession } from "./provider";

/**
 * Renders its children only for a signed-in user. The token lives in browser
 * memory, so the server cannot check it; this guard runs in the browser and
 * sends everyone else to /login (or /choose-business, or /create-business). The API still checks
 * every request: this only decides what to show.
 */
export function RequireSession({ children, fallback }: { children: (me: Me) => ReactNode; fallback: ReactNode }) {
  const session = useSession();
  const router = useRouter();

  useEffect(() => {
    if (session.status === "signed-out") router.replace("/login");
    else if (session.status === "choosing") router.replace("/choose-business");
    else if (session.status === "no-business") router.replace("/create-business");
  }, [session.status, router]);

  return session.status === "signed-in" ? children(session.me) : fallback;
}
