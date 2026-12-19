/**
 * Screen state kept in the address bar, so a reload, the back button or a
 * shared link shows the same view. Parsing never throws: anything unknown or
 * malformed falls back to a default, because the URL is user input.
 *
 *     /dashboard/calendar?view=week&date=2026-12-21&staff=<id>&booking=<id>
 *     /dashboard/bookings?from=2026-12-20&to=2027-01-19&status=confirmed&booking=<id>
 *     /dashboard/customers?q=priya&customer=<id>
 */
import { addDays } from "../format/datetime";
import { isDateKey } from "../format/zoned";

type Params = Pick<URLSearchParams, "get">;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function id(params: Params, key: string): string | null {
  const value = params.get(key);
  return value && UUID.test(value) ? value.toLowerCase() : null;
}

function date(params: Params, key: string): string | null {
  const value = params.get(key);
  return value && isDateKey(value) ? value : null;
}

function build(entries: [string, string | null | undefined][]): string {
  const search = new URLSearchParams();
  for (const [key, value] of entries) if (value) search.set(key, value);
  const text = search.toString();
  return text ? `?${text}` : "";
}

// --- calendar ------------------------------------------------------------------------------

export type CalendarView = "day" | "week";

export interface CalendarState {
  view: CalendarView;
  date: string;
  /** The staff member for the week view, and the column shown on phones. */
  staff: string | null;
  booking: string | null;
}

export function parseCalendar(params: Params, today: string): CalendarState {
  return {
    view: params.get("view") === "week" ? "week" : "day",
    date: date(params, "date") ?? today,
    staff: id(params, "staff"),
    booking: id(params, "booking"),
  };
}

export function calendarSearch(state: CalendarState): string {
  return build([
    ["view", state.view],
    ["date", state.date],
    ["staff", state.staff],
    ["booking", state.booking],
  ]);
}

// --- bookings list ---------------------------------------------------------------------------

export const STATUSES = ["confirmed", "completed", "no_show", "cancelled"] as const;
export type BookingStatus = (typeof STATUSES)[number];

/** The list's default window: today and the next 30 days. */
export const DEFAULT_RANGE_DAYS = 30;

export interface BookingFilters {
  from: string;
  to: string;
  staff: string | null;
  status: BookingStatus | null;
  booking: string | null;
}

export function parseBookingFilters(params: Params, today: string): BookingFilters {
  const from = date(params, "from") ?? today;
  let to = date(params, "to") ?? addDays(from, DEFAULT_RANGE_DAYS);
  if (to < from) to = from;
  const status = params.get("status");
  return {
    from,
    to,
    staff: id(params, "staff"),
    status: (STATUSES as readonly string[]).includes(status ?? "") ? (status as BookingStatus) : null,
    booking: id(params, "booking"),
  };
}

export function bookingSearch(filters: BookingFilters): string {
  return build([
    ["from", filters.from],
    ["to", filters.to],
    ["staff", filters.staff],
    ["status", filters.status],
    ["booking", filters.booking],
  ]);
}

// --- customers -------------------------------------------------------------------------------

export interface CustomerState {
  q: string;
  customer: string | null;
}

export function parseCustomers(params: Params): CustomerState {
  return { q: (params.get("q") ?? "").slice(0, 100), customer: id(params, "customer") };
}

export function customerSearch(state: CustomerState): string {
  return build([
    ["q", state.q.trim()],
    ["customer", state.customer],
  ]);
}

// --- new booking -----------------------------------------------------------------------------

export interface NewBookingState {
  date: string | null;
  staff: string | null;
  customer: string | null;
}

/** Prefills for /dashboard/bookings/new (from the calendar or a customer's page). */
export function parseNewBooking(params: Params): NewBookingState {
  return { date: date(params, "date"), staff: id(params, "staff"), customer: id(params, "customer") };
}

export function newBookingHref(state: Partial<NewBookingState> = {}): string {
  return `/dashboard/bookings/new${build([
    ["date", state.date],
    ["staff", state.staff],
    ["customer", state.customer],
  ])}`;
}
