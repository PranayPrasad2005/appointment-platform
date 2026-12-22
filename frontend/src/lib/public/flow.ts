/**
 * The booking page's steps as a pure reducer, so the order and what each
 * step keeps are tested without a browser:
 *
 *     service -> staff -> time -> details -> review -> done
 *
 * - The staff step is skipped when the service has one person.
 * - Choosing another service clears the person and time; another person
 *   clears the time. The details always stay.
 * - A slot conflict (409) goes back to the time step with a notice and keeps
 *   service, person and details, and remembers the lost time so that the
 *   step can open on the same day.
 * - A reload with an unfinished attempt restores straight to review.
 */
import type { PublicBookingIn, PublicCreated, PublicService } from "../api/types";

import type { Details } from "./details-form";

export type Step = "service" | "staff" | "time" | "details" | "review" | "done";

export interface ChosenTime {
  start_at: string;
  end_at: string;
}

export interface FlowState {
  step: Step;
  serviceId: string | null;
  /** null: "Any available" (staff_id left out of the request). */
  staffId: string | null;
  skipStaff: boolean;
  time: ChosenTime | null;
  /** The time someone else just booked, until another choice is made. */
  lostTime: ChosenTime | null;
  details: Details | null;
  /** A message for the current step, e.g. after a conflict or a restore. */
  notice: string | null;
  /** An error from the server to show on the details form (e.g. invalid_phone). */
  detailsError: unknown;
  created: PublicCreated | null;
}

export type FlowAction =
  | { type: "service"; service: PublicService }
  | { type: "staff"; staffId: string | null }
  | { type: "time"; time: ChosenTime }
  | { type: "details"; details: Details }
  | { type: "back" }
  | { type: "goto"; step: Exclude<Step, "done"> }
  | { type: "conflict"; notice: string }
  | { type: "detailsRejected"; error: unknown }
  | { type: "booked"; created: PublicCreated }
  | { type: "restore"; state: FlowState }
  | { type: "startOver" };

export const INITIAL: FlowState = {
  step: "service",
  serviceId: null,
  staffId: null,
  skipStaff: false,
  time: null,
  lostTime: null,
  details: null,
  notice: null,
  detailsError: null,
  created: null,
};

export const STEP_ORDER: Exclude<Step, "done">[] = ["service", "staff", "time", "details", "review"];

/** The steps this booking goes through (without the staff step when it is skipped). */
export function visibleSteps(state: Pick<FlowState, "skipStaff">): Exclude<Step, "done">[] {
  return STEP_ORDER.filter((step) => step !== "staff" || !state.skipStaff);
}

function previous(state: FlowState): Step {
  const steps = visibleSteps(state);
  const index = steps.indexOf(state.step as Exclude<Step, "done">);
  return index > 0 ? steps[index - 1]! : state.step;
}

export function flowReducer(state: FlowState, action: FlowAction): FlowState {
  const fresh = { notice: null, detailsError: null, lostTime: null };
  switch (action.type) {
    case "service": {
      const skipStaff = action.service.staff.length <= 1;
      const same = state.serviceId === action.service.id;
      return {
        ...state,
        ...fresh,
        serviceId: action.service.id,
        skipStaff,
        staffId: same ? state.staffId : null,
        time: same ? state.time : null,
        step: skipStaff ? "time" : "staff",
      };
    }
    case "staff":
      return {
        ...state,
        ...fresh,
        staffId: action.staffId,
        time: state.staffId === action.staffId ? state.time : null,
        step: "time",
      };
    case "time":
      return { ...state, ...fresh, time: action.time, step: "details" };
    case "details":
      return { ...state, ...fresh, details: action.details, step: "review" };
    case "back":
      return { ...state, ...fresh, step: previous(state) };
    case "goto":
      return { ...state, ...fresh, step: action.step };
    case "conflict":
      return { ...state, notice: action.notice, detailsError: null, time: null, lostTime: state.time, step: "time" };
    case "detailsRejected":
      return { ...state, notice: null, detailsError: action.error, step: "details" };
    case "booked":
      return { ...state, ...fresh, created: action.created, step: "done" };
    case "restore":
      return action.state;
    case "startOver":
      return INITIAL;
  }
}

/** The request body. Keys always in the same order, so an unchanged booking serialises identically. */
export function bookingBody(state: FlowState): PublicBookingIn | null {
  if (!state.serviceId || !state.time || !state.details) return null;
  const { name, phone, email, note } = state.details;
  return {
    service_id: state.serviceId,
    start_at: state.time.start_at,
    ...(state.staffId ? { staff_id: state.staffId } : {}),
    customer: { name, phone, ...(email ? { email } : {}) },
    ...(note ? { note } : {}),
  };
}

const MINUTE = 60_000;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * The state for an unfinished attempt (its saved body), or null when the body
 * no longer fits the page (the service or person is gone).
 */
export function restoredState(bodyText: string, services: PublicService[], notice: string): FlowState | null {
  let body: unknown;
  try {
    body = JSON.parse(bodyText);
  } catch {
    return null;
  }
  if (!isRecord(body) || !isRecord(body.customer)) return null;
  const { service_id, start_at, staff_id, note, customer } = body;
  const service = services.find((s) => s.id === service_id);
  if (!service || typeof start_at !== "string" || Number.isNaN(Date.parse(start_at))) return null;
  if (staff_id !== undefined && !service.staff.some((s) => s.id === staff_id)) return null;
  if (typeof customer.name !== "string" || typeof customer.phone !== "string") return null;
  const end = new Date(Date.parse(start_at) + service.duration_minutes * MINUTE).toISOString().replace(".000Z", "Z");
  return {
    ...INITIAL,
    step: "review",
    serviceId: service.id,
    staffId: typeof staff_id === "string" ? staff_id : null,
    skipStaff: service.staff.length <= 1,
    time: { start_at, end_at: end },
    details: {
      name: customer.name,
      phone: customer.phone,
      email: typeof customer.email === "string" ? customer.email : "",
      note: typeof note === "string" ? note : "",
    },
    notice,
  };
}
