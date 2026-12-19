import { describe, expect, it } from "vitest";

import {
  bookingSearch,
  calendarSearch,
  customerSearch,
  newBookingHref,
  parseBookingFilters,
  parseCalendar,
  parseCustomers,
  parseNewBooking,
} from "./url-state";

const TODAY = "2026-12-20";
const STAFF = "5a000000-0000-4000-8000-000000000001";
const BOOKING = "b0000000-0000-4000-8000-000000000001";
const params = (search: string) => new URLSearchParams(search);

describe("calendar URL state", () => {
  it("round-trips view, date, staff and the open booking", () => {
    const state = { view: "week" as const, date: "2027-03-28", staff: STAFF, booking: BOOKING };
    expect(parseCalendar(params(calendarSearch(state)), TODAY)).toEqual(state);
  });

  it("falls back to today's day view for bad values", () => {
    expect(parseCalendar(params("view=month&date=2026-02-30&staff=nope&booking=1"), TODAY)).toEqual({
      view: "day",
      date: TODAY,
      staff: null,
      booking: null,
    });
  });
});

describe("bookings filters", () => {
  it("defaults to today and the next 30 days", () => {
    expect(parseBookingFilters(params(""), TODAY)).toEqual({ from: TODAY, to: "2027-01-19", staff: null, status: null, booking: null });
  });

  it("round-trips and keeps to on or after from", () => {
    const filters = { from: "2026-12-01", to: "2026-12-31", staff: STAFF, status: "no_show" as const, booking: BOOKING };
    expect(parseBookingFilters(params(bookingSearch(filters)), TODAY)).toEqual(filters);
    expect(parseBookingFilters(params("from=2026-12-10&to=2026-12-01&status=lost"), TODAY)).toMatchObject({
      from: "2026-12-10",
      to: "2026-12-10",
      status: null,
    });
  });
});

describe("customers and new booking", () => {
  it("round-trips the search and trims it", () => {
    expect(parseCustomers(params(customerSearch({ q: " priya ", customer: BOOKING })))).toEqual({ q: "priya", customer: BOOKING });
    expect(parseCustomers(params(`q=${"x".repeat(150)}`)).q).toHaveLength(100);
  });

  it("builds and reads new-booking prefills", () => {
    const href = newBookingHref({ date: "2026-12-21", staff: STAFF });
    expect(href).toBe(`/dashboard/bookings/new?date=2026-12-21&staff=${STAFF}`);
    expect(parseNewBooking(params(href.split("?")[1]!))).toEqual({ date: "2026-12-21", staff: STAFF, customer: null });
    expect(newBookingHref()).toBe("/dashboard/bookings/new");
  });
});
