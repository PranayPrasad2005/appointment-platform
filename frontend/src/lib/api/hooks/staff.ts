"use client";

import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";

import { localDateKey } from "../../format/datetime";
import { useMe } from "../../session/me";
import { tenantKey } from "../../query-keys";
import { api, unwrap } from "../client";
import type { HoursInterval, StaffPatch } from "../types";

export function staffKey(tenantId: string, ...parts: string[]) {
  return tenantKey(tenantId, "staff", ...parts);
}

export function useStaffList() {
  const me = useMe();
  return useQuery({ queryKey: staffKey(me.tenant.id), queryFn: () => unwrap(api.GET("/staff")) });
}

export function useStaffMember(staffId: string) {
  const me = useMe();
  return useQuery({
    queryKey: staffKey(me.tenant.id, staffId),
    queryFn: () => unwrap(api.GET("/staff/{staff_id}", { params: { path: { staff_id: staffId } } })),
  });
}

export function useStaffHours(staffId: string) {
  const me = useMe();
  return useQuery({
    queryKey: staffKey(me.tenant.id, staffId, "hours"),
    queryFn: () => unwrap(api.GET("/staff/{staff_id}/hours", { params: { path: { staff_id: staffId } } })),
  });
}

/**
 * Working hours of several staff members at once (the calendar's columns).
 * One request per person, each cached under the same key as useStaffHours.
 */
export function useHoursFor(staffIds: string[]) {
  const me = useMe();
  return useQueries({
    queries: staffIds.map((staffId) => ({
      queryKey: staffKey(me.tenant.id, staffId, "hours"),
      queryFn: () => unwrap(api.GET("/staff/{staff_id}/hours", { params: { path: { staff_id: staffId } } })),
    })),
  });
}

/** Staff changes refresh the list and that person's detail (staffKey is a prefix of both). */
function useInvalidateStaff() {
  const me = useMe();
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: staffKey(me.tenant.id) }),
      queryClient.invalidateQueries({ queryKey: tenantKey(me.tenant.id, "members") }), // members show who they are linked to
    ]);
}

export function useCreateStaff() {
  const invalidate = useInvalidateStaff();
  return useMutation({
    mutationFn: (values: { name: string; user_id: string | null }) => unwrap(api.POST("/staff", { body: { ...values, active: true } })),
    onSuccess: invalidate,
  });
}

export function useUpdateStaff(staffId: string) {
  const invalidate = useInvalidateStaff();
  return useMutation({
    mutationFn: (changes: StaffPatch) =>
      unwrap(api.PATCH("/staff/{staff_id}", { params: { path: { staff_id: staffId } }, body: changes })),
    onSuccess: invalidate,
  });
}

export function useSetStaffServices(staffId: string) {
  const invalidate = useInvalidateStaff();
  return useMutation({
    mutationFn: (serviceIds: string[]) =>
      unwrap(api.PUT("/staff/{staff_id}/services", { params: { path: { staff_id: staffId } }, body: { service_ids: serviceIds } })),
    onSuccess: invalidate,
  });
}

export function useReplaceHours(staffId: string) {
  const me = useMe();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (intervals: HoursInterval[]) =>
      unwrap(api.PUT("/staff/{staff_id}/hours", { params: { path: { staff_id: staffId } }, body: { intervals } })),
    onSuccess: (hours) => queryClient.setQueryData(staffKey(me.tenant.id, staffId, "hours"), hours),
  });
}

/**
 * Confirmed bookings of one staff member that have not started yet, for the
 * warning before deactivating them. Reads at most 100; `more` says there are
 * more than that.
 */
export function useUpcomingBookings(staffId: string, timezone: string | undefined, enabled: boolean) {
  const me = useMe();
  return useQuery({
    queryKey: tenantKey(me.tenant.id, "bookings", { staffId, upcoming: true }),
    enabled: enabled && Boolean(timezone),
    queryFn: async () => {
      const now = new Date();
      const page = await unwrap(
        api.GET("/bookings", {
          params: { query: { staff_id: staffId, status: "confirmed", from: localDateKey(now, timezone!), limit: 100 } },
        }),
      );
      const upcoming = page.items.filter((booking) => new Date(booking.start_at) > now);
      return { count: upcoming.length, more: page.next_cursor !== null, first: upcoming[0] };
    },
    staleTime: 0,
  });
}
