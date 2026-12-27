import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { bookingAt } from "@/test/booking-fixtures";
import { json } from "@/test/fake-api";
import { meFor, renderDashboard } from "@/test/render-dashboard";

import { BookingDrawer } from "./booking-drawer";

vi.mock("next/navigation", async () => (await import("@/test/navigation")).navigationModule);

const TZ = "Asia/Kolkata";

function show(booking: ReturnType<typeof bookingAt>, role: "owner" | "staff" = "owner", extra = {}) {
  return renderDashboard(<BookingDrawer bookingId={booking.id} timezone={TZ} onClose={() => {}} />, {
    role,
    routes: { [`GET /bookings/${booking.id}`]: () => json(200, booking), ...extra },
  });
}

describe("BookingDrawer", () => {
  it("shows the details, the name the customer typed, and no status actions before the start", async () => {
    const booking = bookingAt(120, { contact_name: "Priya S", customer_note: "Short fringe", source: "web" });
    show(booking);
    const drawer = await screen.findByRole("dialog", { name: "Priya Sharma" });
    expect(within(drawer).getByText("Haircut")).toBeInTheDocument();
    expect(within(drawer).getByText("₹400.00")).toBeInTheDocument();
    expect(within(drawer).getByText("Online booking page")).toBeInTheDocument();
    expect(within(drawer).getByText("Priya S")).toBeInTheDocument();
    expect(within(drawer).getByText("Short fringe")).toBeInTheDocument();
    expect(within(drawer).getByRole("link", { name: "Priya Sharma" })).toHaveAttribute("href", `/dashboard/customers?customer=${booking.customer_id}`);
    expect(within(drawer).queryByRole("button", { name: /^Completed/ })).not.toBeInTheDocument();
    expect(within(drawer).queryByRole("button", { name: /^No-show/ })).not.toBeInTheDocument();
    expect(within(drawer).getByRole("button", { name: "Cancel booking" })).toBeInTheDocument();
  });

  it("shows the address given for this booking, or that its emails are off", async () => {
    show(bookingAt(120, { contact_email: "other@example.com" }));
    expect(await screen.findByText("other@example.com")).toBeInTheDocument();
    expect(screen.queryByText("Off for this booking")).not.toBeInTheDocument();
  });

  it("says when the customer's emails are off", async () => {
    show(bookingAt(120, { email_customer: false }));
    expect(await screen.findByText("Off for this booking")).toBeInTheDocument();
  });

  it("cancels with a reason after confirming", async () => {
    const booking = bookingAt(120);
    const { calls } = show(booking, "owner", {
      [`POST /bookings/${booking.id}/cancel`]: () => json(200, { ...booking, status: "cancelled" }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Cancel booking" }));
    const dialog = await screen.findByRole("dialog", { name: "Cancel this booking?" });
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Customer called");
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel booking" }));
    await waitFor(() =>
      expect(calls.find((call) => call.route === `POST /bookings/${booking.id}/cancel`)?.body).toEqual({ reason: "Customer called" }),
    );
  });

  it("marks a started booking completed after confirming", async () => {
    const booking = bookingAt(-10);
    const { calls } = show(booking, "owner", {
      [`POST /bookings/${booking.id}/status`]: () => json(200, { ...booking, status: "completed" }),
    });
    await userEvent.click(await screen.findByRole("button", { name: /^Completed/ }));
    const dialog = await screen.findByRole("dialog", { name: "Mark as completed?" });
    expect(within(dialog).getByText(/You can change this until a follow-up email/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Mark completed" }));
    await waitFor(() => expect(calls.find((call) => call.route === `POST /bookings/${booking.id}/status`)?.body).toEqual({ status: "completed" }));
  });

  it("lets an owner change the outcome until a follow-up was sent", async () => {
    const booking = bookingAt(-60, { status: "completed" });
    const { calls } = show(booking, "owner", {
      [`POST /bookings/${booking.id}/status`]: () =>
        json(409, { detail: "a follow-up email about this visit was already sent", code: "follow_up_sent" }),
    });
    await userEvent.click(await screen.findByRole("button", { name: /^Change to no-show/ }));
    const dialog = await screen.findByRole("dialog", { name: "Mark as a no-show?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Mark no-show" }));
    expect(await within(dialog).findByText(/follow-up email about this visit was already sent/)).toBeInTheDocument();
    expect(calls.find((call) => call.route === `POST /bookings/${booking.id}/status`)?.body).toEqual({ status: "no_show" });
  });

  it("offers no change once the follow-up was sent", async () => {
    show(bookingAt(-60, { status: "no_show", follow_up_sent: true }));
    expect(await screen.findByText(/the outcome is final/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Change to/ })).not.toBeInTheDocument();
  });

  it("does not let staff change an outcome", async () => {
    show(bookingAt(-60, { status: "completed" }), "staff");
    await screen.findByRole("dialog", { name: "Priya Sharma" });
    expect(screen.queryByRole("button", { name: /Change to/ })).not.toBeInTheDocument();
  });

  it("gives staff the actions on their booking but no link to the customer list", async () => {
    show(bookingAt(-10), "staff");
    const drawer = await screen.findByRole("dialog", { name: "Priya Sharma" });
    expect(within(drawer).queryByRole("link", { name: "Priya Sharma" })).not.toBeInTheDocument();
    expect(within(drawer).getByRole("button", { name: /^No-show/ })).toBeInTheDocument();
  });

  it("shows who cancelled and why, with no actions", async () => {
    const booking = bookingAt(60, {
      status: "cancelled",
      cancelled_at: new Date().toISOString(),
      cancelled_by: "user",
      cancelled_by_user_id: meFor().user_id,
      cancel_reason: "Sick",
    });
    show(booking);
    const drawer = await screen.findByRole("dialog", { name: "Priya Sharma" });
    expect(within(drawer).getByText(/by you/)).toBeInTheDocument();
    expect(within(drawer).getByText("“Sick”")).toBeInTheDocument();
    expect(within(drawer).queryByRole("button", { name: /Cancel booking|Completed|No-show/ })).not.toBeInTheDocument();
  });

  it("says when a booking is not available (another person's, for staff)", async () => {
    renderDashboard(<BookingDrawer bookingId="b0000000-0000-4000-8000-00000000dead" timezone={TZ} onClose={() => {}} />, { role: "staff" });
    expect(await screen.findByText("This booking is not available.")).toBeInTheDocument();
  });
});
