/**
 * What may be done with a booking, mirroring the API's rules (Phase 3a):
 * - cancel: any confirmed booking, at any time (the cutoff binds customers only);
 * - completed / no-show: a confirmed booking that has started. Owners and managers
 *   may switch one to the other until a follow-up email about it was sent.
 * Hiding a button is a courtesy; the API refuses anything else (409).
 */
import type { Booking } from "../api/types";

type Timed = Pick<Booking, "status" | "start_at" | "end_at">;

export function canCancel(booking: Pick<Booking, "status">): boolean {
  return booking.status === "confirmed";
}

export function canMark(booking: Timed, now: Date): boolean {
  return booking.status === "confirmed" && new Date(booking.start_at).getTime() <= now.getTime();
}

/** The other outcome, if this person may still switch to it (4b-1); null if not. */
export function otherOutcome(booking: Pick<Booking, "status" | "follow_up_sent">, canManage: boolean): "completed" | "no_show" | null {
  if (!canManage || booking.follow_up_sent) return null;
  if (booking.status === "completed") return "no_show";
  return booking.status === "no_show" ? "completed" : null;
}

/** Confirmed and already over: the front desk should say whether the customer came. */
export function needsMarking(booking: Timed, now: Date): boolean {
  return booking.status === "confirmed" && new Date(booking.end_at).getTime() <= now.getTime();
}

export function inProgress(booking: Timed, now: Date): boolean {
  const t = now.getTime();
  return booking.status === "confirmed" && new Date(booking.start_at).getTime() <= t && t < new Date(booking.end_at).getTime();
}

/** The name typed when booking, if it differs from the customer's stored name. */
export function typedNameIfDifferent(booking: Pick<Booking, "contact_name" | "customer_name">): string | null {
  const typed = booking.contact_name?.trim();
  if (!typed) return null;
  return typed.toLocaleLowerCase() === booking.customer_name.trim().toLocaleLowerCase() ? null : typed;
}

export const STATUS_LABELS: Record<string, string> = {
  confirmed: "Booked",
  completed: "Completed",
  no_show: "No-show",
  cancelled: "Cancelled",
};

export const SOURCE_LABELS: Record<string, string> = {
  web: "Online booking page",
  staff: "Dashboard",
  chat: "WhatsApp chat",
  voice: "Phone call",
};
