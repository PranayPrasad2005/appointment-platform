/** Bookings, staff and customers for component tests, in Asia/Kolkata like SETTINGS. */
import type { Booking, Customer, Staff } from "@/lib/api/types";

import { meFor, SERVICE } from "./render-dashboard";

export const ASHA: Staff = {
  id: "5a000000-0000-4000-8000-000000000001",
  name: "Asha",
  active: true,
  user_id: meFor("staff").user_id, // the staff login in tests is linked to Asha
  service_ids: [SERVICE.id],
};

export const BEN: Staff = { id: "5a000000-0000-4000-8000-000000000002", name: "Ben", active: true, user_id: null, service_ids: [SERVICE.id] };

export const ZARA: Staff = { id: "5a000000-0000-4000-8000-000000000003", name: "Zara", active: false, user_id: null, service_ids: [SERVICE.id] };

export const CUSTOMER: Customer = {
  id: "c0000000-0000-4000-8000-000000000001",
  name: "Priya Sharma",
  phone: "+919876543210",
  email: "priya@example.com",
  whatsapp_opt_in: false,
  created_at: "2026-11-01T10:00:00Z",
  updated_at: "2026-11-01T10:00:00Z",
};

let n = 0;

/** A confirmed 30-minute booking with Asha, starting `minutesFromNow` from now (negative: in the past). */
export function bookingAt(minutesFromNow: number, overrides: Partial<Booking> = {}): Booking {
  n += 1;
  const start = new Date(Math.floor(Date.now() / 60_000) * 60_000 + minutesFromNow * 60_000);
  const end = new Date(start.getTime() + 30 * 60_000);
  return {
    id: `b0000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
    service_id: SERVICE.id,
    service_name: "Haircut",
    staff_id: ASHA.id,
    staff_name: "Asha",
    customer_id: CUSTOMER.id,
    customer_name: CUSTOMER.name,
    customer_phone: CUSTOMER.phone,
    customer_email: CUSTOMER.email,
    contact_name: null,
    contact_email: null,
    email_customer: true,
    customer_note: null,
    start_at: start.toISOString(),
    end_at: end.toISOString(),
    blocks_until: end.toISOString(),
    status: "confirmed",
    source: "staff",
    price_minor: 40000,
    currency: "INR",
    created_by_user_id: null,
    created_at: "2026-12-01T10:00:00Z",
    cancelled_at: null,
    cancelled_by: null,
    cancelled_by_user_id: null,
    cancel_reason: null,
    status_changed_at: null,
    follow_up_sent: false,
    ...overrides,
  };
}

export function page<T>(items: T[], next_cursor: string | null = null) {
  return { items, next_cursor };
}
