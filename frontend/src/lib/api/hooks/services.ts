"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useMe } from "../../session/me";
import { tenantKey } from "../../query-keys";
import { api, unwrap } from "../client";
import type { ServiceIn, ServicePatch } from "../types";

export function servicesKey(tenantId: string) {
  return tenantKey(tenantId, "services");
}

export function useServices() {
  const me = useMe();
  return useQuery({
    queryKey: servicesKey(me.tenant.id),
    queryFn: () => unwrap(api.GET("/services")),
  });
}

/**
 * After any service change: the services list, and staff too, because staff
 * show the services they perform (inactive ones are greyed out there).
 */
function useInvalidateServices() {
  const me = useMe();
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: servicesKey(me.tenant.id) }),
      queryClient.invalidateQueries({ queryKey: tenantKey(me.tenant.id, "staff") }),
    ]);
}

export function useCreateService() {
  const invalidate = useInvalidateServices();
  return useMutation({
    mutationFn: (body: ServiceIn) => unwrap(api.POST("/services", { body })),
    onSuccess: invalidate,
  });
}

export function useUpdateService() {
  const invalidate = useInvalidateServices();
  return useMutation({
    mutationFn: ({ id, changes }: { id: string; changes: ServicePatch }) =>
      unwrap(api.PATCH("/services/{service_id}", { params: { path: { service_id: id } }, body: changes })),
    onSuccess: invalidate,
  });
}
