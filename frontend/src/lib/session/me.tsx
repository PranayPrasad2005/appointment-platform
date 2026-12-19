"use client";

/**
 * The signed-in user and business, for every screen inside the dashboard.
 * The dashboard layout provides it once RequireSession has a session, so
 * screens call useMe() instead of handling the signed-out case themselves.
 */
import { createContext, useContext, type ReactNode } from "react";

import type { Me, Role } from "../api/types";

const MeContext = createContext<Me | null>(null);

export function MeProvider({ me, children }: { me: Me; children: ReactNode }) {
  return <MeContext.Provider value={me}>{children}</MeContext.Provider>;
}

export function useMe(): Me {
  const me = useContext(MeContext);
  if (!me) throw new Error("useMe() is only available inside the signed-in dashboard");
  return me;
}

export const roleNames: Record<string, string> = { owner: "Owner", manager: "Manager", staff: "Staff" };

/** Owners and managers set the business up; staff see the same screens read-only. */
export const MANAGER_ROLES: readonly Role[] = ["owner", "manager"];

/**
 * What the signed-in role may do, for showing or hiding controls only. The
 * API checks every write itself (owner/manager) and answers 403 otherwise;
 * hiding a button is a courtesy, not the protection.
 */
export function useCan(): { manage: boolean } {
  const me = useMe();
  return { manage: (MANAGER_ROLES as readonly string[]).includes(me.tenant.role) };
}
