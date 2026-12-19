"use client";

/**
 * Bookings and availability. Every key starts with tenantKey(me.tenant.id,
 * "bookings" | "availability"), so one invalidation by prefix refreshes every
 * list, day, week and detail that could show a changed booking.
 *
 * Day-to-day screens (Today, calendar, list) refetch every 60 seconds and when
 * the window regains focus: bookings also arrive from the public page and,
 * later, WhatsApp, and the front desk should see them without reloading.
 */
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useMe } from "../../session/me";
import { tenantKey } from "../../query-keys";
import { api, unwrap } from "../client";
import type { Booking, BookingIn } from "../types";

export const LIVE = { refetchInterval: 60_000, refetchOnWindowFocus: true } as const;

/** The most pages read for one day or week (100 bookings each): a guard, not a real limit. */
const MAX_PAGES = 20;

export function bookingsKey(tenantId: string, ...parts: (string | Record<string, unknown>)[]) {
  return tenantKey(tenantId, "bookings", ...parts);
}

export function availabilityKey(tenantId: string, ...parts: (string | Record<string, unknown>)[]) {
  return tenantKey(tenantId, "availability", ...parts);
}

export interface RangeQuery {
  from: string;
  to: string;
  staffId?: string | null | undefined;
  status?: string | null | undefined;
}

function query(range: RangeQuery) {
  return {
    from: range.from,
    to: range.to,
    ...(range.staffId ? { staff_id: range.staffId } : {}),
    ...(range.status ? { status: range.status } : {}),
  };
}

/** Every booking in a range of business-local dates, following the cursor to the end. */
export async function fetchAllBookings(range: RangeQuery): Promise<Booking[]> {
  const items: Booking[] = [];
  let cursor: string | null = null;
  for (let page = 0; page < MAX_PAGES; page += 1) {
    const result: { items: Booking[]; next_cursor: string | null } = await unwrap(
      api.GET("/bookings", { params: { query: { ...query(range), limit: 100, ...(cursor ? { cursor } : {}) } } }),
    );
    items.push(...result.items);
    cursor = result.next_cursor;
    if (!cursor) break;
  }
  return items;
}

/** A day or a week of bookings, for Today and the calendar. */
export function useBookingsInRange(range: RangeQuery, enabled = true) {
  const me = useMe();
  return useQuery({
    queryKey: bookingsKey(me.tenant.id, "range", { ...range }),
    queryFn: () => fetchAllBookings(range),
    enabled,
    ...LIVE,
  });
}

/** The bookings list: one page at a time, "Load more" fetches the next. */
export function useBookingList(range: RangeQuery) {
  const me = useMe();
  return useInfiniteQuery({
    queryKey: bookingsKey(me.tenant.id, "list", { ...range }),
    queryFn: ({ pageParam }) =>
      unwrap(api.GET("/bookings", { params: { query: { ...query(range), limit: 50, ...(pageParam ? { cursor: pageParam } : {}) } } })),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    ...LIVE,
  });
}

/** A customer's bookings, newest first. */
export function useCustomerBookings(customerId: string) {
  const me = useMe();
  return useInfiniteQuery({
    queryKey: bookingsKey(me.tenant.id, "customer", customerId),
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET("/bookings", {
          params: { query: { customer_id: customerId, order: "desc", limit: 20, ...(pageParam ? { cursor: pageParam } : {}) } },
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
  });
}

export function useBooking(bookingId: string | null) {
  const me = useMe();
  return useQuery({
    queryKey: bookingsKey(me.tenant.id, "detail", bookingId ?? ""),
    queryFn: () => unwrap(api.GET("/bookings/{booking_id}", { params: { path: { booking_id: bookingId! } } })),
    enabled: Boolean(bookingId),
    ...LIVE,
  });
}

/** Open slots for one service on one business-local date (optionally one staff member). */
export function useAvailability(serviceId: string | null, date: string | null, staffId: string | null) {
  const me = useMe();
  return useQuery({
    queryKey: availabilityKey(me.tenant.id, { serviceId, date, staffId }),
    queryFn: () =>
      unwrap(
        api.GET("/availability", {
          params: { query: { service_id: serviceId!, from: date!, ...(staffId ? { staff_id: staffId } : {}) } },
        }),
      ),
    enabled: Boolean(serviceId && date),
    staleTime: 0,
    refetchOnWindowFocus: true,
  });
}

/** After any booking change: every booking view and every slot list (a cancel frees a slot, a booking takes one). */
export function useInvalidateBookings() {
  const me = useMe();
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: bookingsKey(me.tenant.id) }),
      queryClient.invalidateQueries({ queryKey: availabilityKey(me.tenant.id) }),
    ]);
}

/** One POST /bookings with the submission's Idempotency-Key (retries are BookingSubmitter's job). */
export function postBooking(body: BookingIn, key: string): Promise<Booking> {
  return unwrap(api.POST("/bookings", { body, params: { header: { "Idempotency-Key": key } } }));
}

export function useCancelBooking() {
  const invalidate = useInvalidateBookings();
  return useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string | null }) =>
      unwrap(api.POST("/bookings/{booking_id}/cancel", { params: { path: { booking_id: id } }, body: reason ? { reason } : {} })),
    onSuccess: invalidate,
  });
}

export function useSetBookingStatus() {
  const invalidate = useInvalidateBookings();
  return useMutation({
    mutationFn: ({ id, status }: { id: string; status: "completed" | "no_show" }) =>
      unwrap(api.POST("/bookings/{booking_id}/status", { params: { path: { booking_id: id } }, body: { status } })),
    onSuccess: invalidate,
  });
}
