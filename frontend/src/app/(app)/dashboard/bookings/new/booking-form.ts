/**
 * The new-booking form's rules, apart from the screen so they are tested alone.
 *
 * The customer is either an existing one (customer_id) or new details. Owners
 * and managers create a new customer first (POST /customers, which reports a
 * duplicate phone); staff cannot read or create customers, so their booking
 * carries the details and the API matches the phone to an existing customer.
 */
import { z } from "@/lib/forms/zod";

import type { BookingIn, Slot } from "@/lib/api/types";
import { isDateKey } from "@/lib/format/zoned";

export const ANYONE = "any";

export const bookingSchema = z
  .object({
    customerMode: z.enum(["existing", "new"]),
    customerId: z.string(),
    name: z.string().trim().max(200, "At most 200 characters."),
    phone: z.string().trim().max(40, "At most 40 characters."),
    email: z.string().trim().max(254, "At most 254 characters."),
    serviceId: z.string().min(1, "Choose a service."),
    staffId: z.string().min(1),
    date: z.string().refine(isDateKey, "Choose a date."),
    startAt: z.string().min(1, "Choose a time."),
    note: z.string().trim().max(1000, "Keep the note under 1000 characters."),
    sendEmail: z.boolean(),
    /** For a customer on file: where this booking's emails go, and the address on file it started from. */
    contactEmail: z.string().trim().max(254, "At most 254 characters."),
    storedEmail: z.string(),
  })
  .superRefine((values, ctx) => {
    if (values.customerMode === "existing" && !values.customerId)
      ctx.addIssue({ code: "custom", path: ["customerId"], message: "Find the customer, or add a new one." });
    if (values.customerMode === "existing" && values.sendEmail) {
      if (values.contactEmail && !z.email().safeParse(values.contactEmail).success)
        ctx.addIssue({ code: "custom", path: ["contactEmail"], message: "Enter a valid email address." });
      if (!values.contactEmail && values.storedEmail)
        ctx.addIssue({ code: "custom", path: ["contactEmail"], message: "Enter an address, or switch the emails off." });
    }
    if (values.customerMode === "new") {
      if (!values.name) ctx.addIssue({ code: "custom", path: ["name"], message: "Enter the customer's name." });
      if (values.phone.replace(/\D/g, "").length < 3) ctx.addIssue({ code: "custom", path: ["phone"], message: "Enter a phone number." });
      if (values.email && !z.email().safeParse(values.email).success)
        ctx.addIssue({ code: "custom", path: ["email"], message: "Enter a valid email address, or leave it empty." });
    }
  });

export type BookingValues = z.infer<typeof bookingSchema>;

export function emptyBooking(prefill: { date: string; staffId?: string | null; customerId?: string | null }, canSearch: boolean): BookingValues {
  return {
    customerMode: prefill.customerId || canSearch ? "existing" : "new",
    customerId: prefill.customerId ?? "",
    name: "",
    phone: "",
    email: "",
    serviceId: "",
    staffId: prefill.staffId ?? ANYONE,
    date: prefill.date,
    startAt: "",
    note: "",
    sendEmail: true,
    contactEmail: "",
    storedEmail: "",
  };
}

/** The POST /bookings body. `customerId` wins (a customer created a moment ago); else the typed details. */
export function toBookingBody(values: BookingValues, customerId: string | null): BookingIn {
  const customer = customerId
    ? { customer_id: customerId }
    : { customer: { name: values.name, phone: values.phone, ...(values.email ? { email: values.email } : {}) } };
  // Only an address that differs: otherwise the one on file is used, corrections included.
  const otherEmail = values.customerMode === "existing" && values.contactEmail.toLowerCase() !== values.storedEmail.toLowerCase();
  return {
    service_id: values.serviceId,
    start_at: values.startAt,
    ...(values.staffId !== ANYONE ? { staff_id: values.staffId } : {}),
    ...customer,
    ...(values.note ? { note: values.note } : {}),
    email_customer: values.sendEmail,
    ...(values.sendEmail && otherEmail && values.contactEmail ? { contact_email: values.contactEmail } : {}),
    source: "staff",
  };
}

/** Server field paths on the form's fields. */
export const FIELD_MAP: Record<string, keyof BookingValues> = {
  "customer.name": "name",
  "customer.phone": "phone",
  "customer.email": "email",
  contact_email: "contactEmail",
  start_at: "startAt",
  service_id: "serviceId",
  staff_id: "staffId",
  customer_id: "customerId",
};

export type Period = "Morning" | "Afternoon" | "Evening";

/** Slots by part of the day, from the local hour in `start_local` ("2026-12-21T14:30:00+05:30"). */
export function groupSlots(slots: Slot[]): { period: Period; slots: Slot[] }[] {
  const groups: Record<Period, Slot[]> = { Morning: [], Afternoon: [], Evening: [] };
  for (const slot of slots) {
    const hour = Number(slot.start_local.slice(11, 13));
    groups[hour < 12 ? "Morning" : hour < 17 ? "Afternoon" : "Evening"].push(slot);
  }
  return (Object.keys(groups) as Period[]).filter((period) => groups[period].length).map((period) => ({ period, slots: groups[period] }));
}
