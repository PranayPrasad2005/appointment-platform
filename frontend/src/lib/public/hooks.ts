"use client";

/**
 * Queries and calls of the public booking pages, through `publicApi` (no
 * session). Keys start with ["public", slug]: there is no tenant id on these
 * pages, and the slug names the business.
 */
import { useQuery } from "@tanstack/react-query";

import { publicApi } from "../api/public-client";
import type { PublicBooking, PublicBookingIn, PublicCreated } from "../api/types";
import { unwrap } from "../api/unwrap";

import type { DayWindow } from "./days";

export function availabilityKey(slug: string, serviceId?: string, staffId?: string | null, window?: DayWindow) {
  const key: unknown[] = ["public", slug, "availability"];
  if (serviceId) key.push(serviceId, staffId ?? "any");
  if (window) key.push(window.from, window.to);
  return key;
}

export function useAvailability(slug: string, serviceId: string, staffId: string | null, window: DayWindow) {
  return useQuery({
    queryKey: availabilityKey(slug, serviceId, staffId, window),
    queryFn: () =>
      unwrap(
        publicApi.GET("/public/{slug}/availability", {
          params: {
            path: { slug },
            query: { service_id: serviceId, from: window.from, to: window.to, ...(staffId ? { staff_id: staffId } : {}) },
          },
        }),
      ),
  });
}

export function createBooking(slug: string, body: PublicBookingIn, key: string): Promise<PublicCreated> {
  return unwrap(
    publicApi.POST("/public/{slug}/bookings", {
      params: { path: { slug }, header: { "Idempotency-Key": key } },
      body,
    }),
  );
}

export function readBooking(slug: string, token: string): Promise<PublicBooking> {
  return unwrap(publicApi.POST("/public/{slug}/bookings/manage", { params: { path: { slug } }, body: { token } }));
}

export function checkUnsubscribe(token: string) {
  return unwrap(publicApi.POST("/unsubscribe/check", { body: { token } }));
}

export function confirmUnsubscribe(token: string) {
  return unwrap(publicApi.POST("/unsubscribe", { body: { token } }));
}

export function cancelBooking(slug: string, token: string, reason: string): Promise<PublicBooking> {
  return unwrap(
    publicApi.POST("/public/{slug}/bookings/cancel", {
      params: { path: { slug } },
      body: { token, ...(reason ? { reason } : {}) },
    }),
  );
}
