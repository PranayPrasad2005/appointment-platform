"use client";

/** Customers (owners and managers only: the API answers 403 to staff, so staff screens never call these). */
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useMe } from "../../session/me";
import { tenantKey } from "../../query-keys";
import { api, unwrap } from "../client";
import type { CustomerIn, CustomerPatch } from "../types";

export function customersKey(tenantId: string, ...parts: (string | Record<string, unknown>)[]) {
  return tenantKey(tenantId, "customers", ...parts);
}

export function useCustomerSearch(q: string, { enabled = true, limit = 50 }: { enabled?: boolean; limit?: number } = {}) {
  const me = useMe();
  const term = q.trim();
  return useInfiniteQuery({
    queryKey: customersKey(me.tenant.id, "search", { q: term, limit }),
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/customers", {
          params: { query: { limit, ...(term ? { q: term } : {}), ...(pageParam ? { cursor: pageParam } : {}) } },
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    enabled,
  });
}

export function useCustomer(customerId: string | null) {
  const me = useMe();
  return useQuery({
    queryKey: customersKey(me.tenant.id, "detail", customerId ?? ""),
    queryFn: () => unwrap(api.GET("/customers/{customer_id}", { params: { path: { customer_id: customerId! } } })),
    enabled: Boolean(customerId),
  });
}

/** Customer changes refresh customers and bookings too: bookings show the customer's name and phone. */
function useInvalidateCustomers() {
  const me = useMe();
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: customersKey(me.tenant.id) }),
      queryClient.invalidateQueries({ queryKey: tenantKey(me.tenant.id, "bookings") }),
    ]);
}

export function useCreateCustomer() {
  const invalidate = useInvalidateCustomers();
  return useMutation({
    mutationFn: (body: CustomerIn) => unwrap(api.POST("/customers", { body })),
    onSuccess: invalidate,
  });
}

export function useUpdateCustomer(customerId: string) {
  const invalidate = useInvalidateCustomers();
  return useMutation({
    mutationFn: (changes: CustomerPatch) =>
      unwrap(api.PATCH("/customers/{customer_id}", { params: { path: { customer_id: customerId } }, body: changes })),
    onSuccess: invalidate,
  });
}
