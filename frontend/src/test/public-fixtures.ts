/**
 * A public booking page for tests: Asha Salon in Asia/Kolkata (IN, +91), with
 * a one-person service and a two-person one, and helpers for availability.
 * Tests freeze the clock at NOW (Monday 21 Dec 2026, 08:30 in Kolkata).
 */
import type { PublicCreated, PublicInfo, PublicService, Slot } from "@/lib/api/types";

import { json } from "./fake-api";
import type { Call } from "./stub-fetch";

export const SLUG = "asha-salon-1a2b3c";
export const NOW = new Date("2026-12-21T03:00:00Z");

export const INFO: PublicInfo = {
  name: "Asha Salon",
  timezone: "Asia/Kolkata",
  country_code: "IN",
  calling_code: 91,
  min_lead_minutes: 60,
  booking_horizon_days: 20,
  cancel_cutoff_minutes: 1440,
  emails_customers: true,
};

export const ASHA = { id: "aaaa0000-0000-4000-8000-000000000001", name: "Asha" };
export const BEN = { id: "bbbb0000-0000-4000-8000-000000000002", name: "Ben" };

export const HAIRCUT: PublicService = {
  id: "5e000000-0000-4000-8000-000000000001",
  name: "Haircut",
  duration_minutes: 30,
  price_minor: 50000,
  currency: "INR",
  staff: [ASHA, BEN],
};

export const FACIAL: PublicService = {
  id: "5e000000-0000-4000-8000-000000000002",
  name: "Facial",
  duration_minutes: 60,
  price_minor: 120000,
  currency: "INR",
  staff: [ASHA],
};

export const SERVICES = [FACIAL, HAIRCUT];

/** A slot at a Kolkata wall time: slot("2026-12-22", "10:00"). */
export function slot(date: string, time: string, minutes = 30, staff = [ASHA.id, BEN.id]): Slot {
  const start = new Date(`${date}T${time}:00+05:30`);
  const end = new Date(start.getTime() + minutes * 60_000);
  return {
    start_at: start.toISOString().replace(".000Z", "Z"),
    end_at: end.toISOString().replace(".000Z", "Z"),
    start_local: `${date}T${time}:00+05:30`,
    staff_ids: staff,
  };
}

/** Availability that answers with the slots falling inside the asked window. */
export function availability(slots: Slot[]) {
  return (call: Call) => {
    const query = new URLSearchParams(call.search);
    const from = query.get("from")!;
    const to = query.get("to")!;
    return json(200, {
      timezone: INFO.timezone,
      slots: slots.filter((s) => s.start_local.slice(0, 10) >= from && s.start_local.slice(0, 10) <= to),
    });
  };
}

export function created(s: Slot, overrides: Partial<PublicCreated> = {}): PublicCreated {
  return {
    booking_id: "b0000000-0000-4000-8000-000000000001",
    status: "confirmed",
    service_name: "Haircut",
    staff_name: "Asha",
    start_at: s.start_at,
    end_at: s.end_at,
    start_local: s.start_local,
    cancellable_until: new Date(Date.parse(s.start_at) - 1440 * 60_000).toISOString(),
    manage_token: "tok_manage_0123456789abcdef",
    manage_url: `http://localhost:3000/book/${SLUG}/manage#t=tok_manage_0123456789abcdef`,
    ...overrides,
  };
}

export const route = (path: string) => `/public/${SLUG}${path}`;
