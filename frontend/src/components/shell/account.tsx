"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { useToast } from "@/components/ui/toast";
import { useMyTenants } from "@/lib/api/hooks/tenants";
import { userMessage } from "@/lib/api/errors";
import { roleNames, useMe } from "@/lib/session/me";
import { useSessionController } from "@/lib/session/provider";

/**
 * Switching or creating a business and logging out, shared by the desktop user menu and
 * the phone's "More" sheet.
 */
export function useAccountActions() {
  const me = useMe();
  const controller = useSessionController();
  const router = useRouter();
  const toast = useToast();
  const tenants = useMyTenants();
  const [busy, setBusy] = useState<"logout" | string | null>(null);

  const others = (tenants.data ?? []).filter((tenant) => tenant.id !== me.tenant.id);

  async function switchTo(tenantId: string) {
    setBusy(tenantId);
    try {
      // Leave the current page first: a page such as /dashboard/team/<id> names
      // something of this business, and would be refetched (and 404) in the next.
      router.push("/dashboard");
      // The controller clears every cached query and tells the other tabs.
      await controller.switchTenant(tenantId);
    } catch (error) {
      toast({ title: "Could not switch business", description: userMessage(error), tone: "danger" });
    } finally {
      setBusy(null);
    }
  }

  function createBusiness() {
    router.push("/create-business");
  }

  async function logout() {
    setBusy("logout");
    await controller.logout(); // RequireSession then sends this tab, and every other tab, to /login
  }

  return { me, others, tenantsLoading: tenants.isPending, busy, switchTo, createBusiness, logout, roleName: roleNames[me.tenant.role] ?? me.tenant.role };
}
