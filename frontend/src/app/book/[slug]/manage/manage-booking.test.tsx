import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { json } from "@/test/fake-api";
import { INFO, NOW, route, slot, SLUG } from "@/test/public-fixtures";
import { stubFetch, type Routes } from "@/test/stub-fetch";

import { ManageBooking } from "./manage-booking";

const TOKEN = "tok_manage_0123456789abcdef";
const TEN = slot("2026-12-24", "10:00"); // three days ahead: before the 24-hour cutoff

function booking(overrides: Record<string, unknown> = {}) {
  return {
    booking_id: "b1",
    status: "confirmed",
    service_name: "Haircut",
    staff_name: "Asha",
    start_at: TEN.start_at,
    end_at: TEN.end_at,
    start_local: TEN.start_local,
    cancellable_until: "2026-12-23T04:30:00Z", // 10:00 on 23 Dec in Kolkata
    ...overrides,
  };
}

function setup(routes: Routes, hash = `#t=${TOKEN}`) {
  window.history.replaceState(null, "", `/book/${SLUG}/manage${hash}`);
  const calls = stubFetch(routes);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ManageBooking slug={SLUG} info={INFO} />
    </QueryClientProvider>,
  );
  return { calls, user: userEvent.setup() };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => vi.useRealTimers());

describe("ManageBooking", () => {
  it("reads #t=, keeps it in the address, and sends it only in the POST body", async () => {
    const { calls } = setup({ [`POST ${route("/bookings/manage")}`]: () => json(200, booking()) });
    expect(await screen.findByRole("heading", { name: "Haircut" })).toBeInTheDocument();
    expect(window.location.hash).toBe(`#t=${TOKEN}`); // the link stays reusable
    expect(calls).toHaveLength(1);
    expect(calls[0]!.body).toEqual({ token: TOKEN });
    expect(calls[0]!.search).toBe("");
    expect(calls.every((c) => !c.route.includes(TOKEN))).toBe(true);
  });

  it("shows the time and the cancellation deadline in the business's timezone", async () => {
    setup({ [`POST ${route("/bookings/manage")}`]: () => json(200, booking()) });
    expect(await screen.findByText("Thu, 24 Dec, 2026")).toBeInTheDocument();
    expect(screen.getByText("Wed, 23 Dec, 2026, 10:00 am")).toBeInTheDocument();
    expect(screen.getByText(/Kolkata time/)).toBeInTheDocument();
  });

  it("cancels with a reason and shows the cancelled booking", async () => {
    const { calls, user } = setup({
      [`POST ${route("/bookings/manage")}`]: () => json(200, booking()),
      [`POST ${route("/bookings/cancel")}`]: () => json(200, booking({ status: "cancelled" })),
    });
    await user.click(await screen.findByRole("button", { name: "Cancel booking" }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText(/Reason/), "Feeling unwell");
    await user.click(within(dialog).getByRole("button", { name: "Cancel booking" }));
    expect(await screen.findByText("Your booking is cancelled")).toBeInTheDocument();
    expect(screen.getByText("Cancelled")).toBeInTheDocument();
    expect(calls.at(-1)!.body).toEqual({ token: TOKEN, reason: "Feeling unwell" });
    expect(screen.queryByRole("button", { name: "Cancel booking" })).not.toBeInTheDocument();
  });

  it("explains a too_late refusal and to contact the business", async () => {
    const { user } = setup({
      [`POST ${route("/bookings/manage")}`]: () => json(200, booking()),
      [`POST ${route("/bookings/cancel")}`]: () =>
        json(409, { detail: "it is too late to cancel this booking online; please contact the business", code: "too_late" }),
    });
    await user.click(await screen.findByRole("button", { name: "Cancel booking" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Cancel booking" }));
    expect(await screen.findByText("It's too late to cancel online")).toBeInTheDocument();
    expect(screen.getByText(/up to 1 day before/)).toHaveTextContent(/Please contact Asha Salon/);
    expect(screen.queryByRole("button", { name: "Cancel booking" })).not.toBeInTheDocument();
  });

  it("past the cutoff offers no Cancel button at all", async () => {
    setup({ [`POST ${route("/bookings/manage")}`]: () => json(200, booking({ cancellable_until: "2026-12-21T02:00:00Z" })) });
    expect(await screen.findByText("It's too late to cancel online")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel booking" })).not.toBeInTheDocument();
  });

  it("says when a link no longer works", async () => {
    setup({ [`POST ${route("/bookings/manage")}`]: () => json(400, { detail: "invalid or expired link", code: "invalid_link" }) });
    expect(await screen.findByText("This link no longer works")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Make a new booking" })).toHaveAttribute("href", `/book/${SLUG}`);
  });

  it("asks for the full link when #t= is missing, without calling the API", async () => {
    const { calls } = setup({}, "");
    expect(await screen.findByText("This link is incomplete")).toBeInTheDocument();
    expect(calls).toHaveLength(0);
  });
});
