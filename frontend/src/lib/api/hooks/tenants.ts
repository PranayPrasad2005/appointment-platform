"use client";

import { useQuery } from "@tanstack/react-query";

import { useMe } from "../../session/me";
import { tenantKey } from "../../query-keys";
import { api, unwrap } from "../client";

/** The businesses this user belongs to, for the switcher. */
export function useMyTenants() {
  const me = useMe();
  return useQuery({
    queryKey: tenantKey(me.tenant.id, "my-tenants"),
    queryFn: () => unwrap(api.GET("/auth/tenants")),
    staleTime: 5 * 60_000,
  });
}
