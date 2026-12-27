"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useMe } from "../../session/me";
import { tenantKey } from "../../query-keys";
import { api, unwrap } from "../client";
import type { BookingSettingsPatch } from "../types";

export function settingsKey(tenantId: string) {
  return tenantKey(tenantId, "booking-settings");
}

export function useBookingSettings() {
  const me = useMe();
  return useQuery({
    queryKey: settingsKey(me.tenant.id),
    queryFn: () => unwrap(api.GET("/booking-settings")),
  });
}

/** Timezones, countries and currencies: they change only with a backend release. */
export function useBookingOptions() {
  const me = useMe();
  return useQuery({
    queryKey: tenantKey(me.tenant.id, "booking-options"),
    queryFn: () => unwrap(api.GET("/booking-settings/options")),
    staleTime: Infinity,
    gcTime: Infinity,
  });
}

/** The currency new services get: the one of the business's country (IN: INR), or null without a country. */
export function useDefaultCurrency(): { currency: string | null; isPending: boolean } {
  const settings = useBookingSettings();
  const options = useBookingOptions();
  if (settings.isPending || options.isPending) return { currency: null, isPending: true };
  const country = settings.data?.country_code;
  const currency = options.data?.countries.find((c) => c.code === country)?.currency ?? null;
  return { currency, isPending: false };
}

export type AutomationKind = "reminder" | "review_request" | "no_show" | "daily_summary";

/** An automatic email as it would look now. `reviewLink` may be one that is not saved yet. */
export function useEmailPreview(kind: AutomationKind, reviewLink: string) {
  const me = useMe();
  const query = kind === "review_request" && reviewLink ? { review_link: reviewLink } : {};
  return useQuery({
    queryKey: tenantKey(me.tenant.id, "email-preview", kind, query),
    queryFn: () => unwrap(api.GET("/booking-settings/automations/{kind}/preview", { params: { path: { kind }, query } })),
    staleTime: 0,
  });
}

export function useUpdateSettings() {
  const me = useMe();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: BookingSettingsPatch) => unwrap(api.PATCH("/booking-settings", { body })),
    onSuccess: (settings) => queryClient.setQueryData(settingsKey(me.tenant.id), settings),
  });
}
