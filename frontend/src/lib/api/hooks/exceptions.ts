"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useMe } from "../../session/me";
import { tenantKey } from "../../query-keys";
import { api, unwrap } from "../client";
import type { AvailabilityExceptionIn } from "../types";

export function exceptionsKey(tenantId: string, ...parts: (string | Record<string, unknown>)[]) {
  return tenantKey(tenantId, "exceptions", ...parts);
}

/**
 * Time off overlapping `from` (a business-local date) onwards, or up to `to`
 * (inclusive) when given. With staffId, the API returns that person's time off
 * plus the whole-business closures; without, everyone's.
 */
export function useExceptions({ from, to, staffId }: { from: string | undefined; to?: string; staffId?: string }) {
  const me = useMe();
  return useQuery({
    queryKey: exceptionsKey(me.tenant.id, { from: from ?? null, to: to ?? null, staffId: staffId ?? null }),
    enabled: Boolean(from),
    queryFn: () =>
      unwrap(
        api.GET("/availability-exceptions", {
          params: { query: { from: from!, ...(to ? { to } : {}), ...(staffId ? { staff_id: staffId } : {}) } },
        }),
      ),
  });
}

/** Any time-off change can show on several lists (a holiday appears on every staff page): refresh them all. */
function useInvalidateExceptions() {
  const me = useMe();
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: exceptionsKey(me.tenant.id) });
}

export function useCreateException() {
  const invalidate = useInvalidateExceptions();
  return useMutation({
    mutationFn: (body: AvailabilityExceptionIn) => unwrap(api.POST("/availability-exceptions", { body })),
    onSuccess: invalidate,
  });
}

export function useDeleteException() {
  const invalidate = useInvalidateExceptions();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/availability-exceptions/{exception_id}", { params: { path: { exception_id: id } } })),
    onSuccess: invalidate,
  });
}
