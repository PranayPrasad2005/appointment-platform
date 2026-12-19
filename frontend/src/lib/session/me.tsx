"use client";

/**
 * The signed-in user and business, for every screen inside the dashboard.
 * The dashboard layout provides it once RequireSession has a session, so
 * screens call useMe() instead of handling the signed-out case themselves.
 */
import { createContext, useContext, type ReactNode } from "react";

import type { Me, Role, Staff } from "../api/types";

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

/**
 * For a staff login: the staff member it is linked to (`staff_members.user_id`),
 * or null when it is not linked yet. The API limits staff to that person's
 * bookings; screens use this to preselect them and hide what they cannot do.
 */
export function ownStaff(me: Me, staff: Staff[] | undefined): Staff | null {
  return staff?.find((member) => member.user_id === me.user_id) ?? null;
}
