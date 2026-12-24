import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ASHA, BEN, bookingAt, page, ZARA } from "@/test/booking-fixtures";
import { json } from "@/test/fake-api";
import { currentUrl, setUrl } from "@/test/navigation";
import { renderDashboard, SERVICE, SETTINGS, type Call } from "@/test/render-dashboard";

import { countDay, nextBooking, Today } from "./today";

vi.mock("next/navigation", async () => (await import("@/test/navigation")).navigationModule);

const recentQuery = (call: Call) => call.search.includes("status=confirmed");

function routes(day: unknown[], recent: unknown[] = [], extra = {}) {
  return {
    "GET /booking-settings": () => json(200, SETTINGS),
    "GET /services": () => json(200, [SERVICE]),
    "GET /staff": () => json(200, [ASHA, BEN, ZARA]),
    "GET /bookings": (call: Call) => json(200, page(recentQuery(call) ? recent : day)),
    ...extra,
  };
}

describe("Today", () => {
  beforeEach(() => setUrl("/dashboard"));

  it("groups the day by staff, highlights the next booking and keeps an inactive member's bookings", async () => {
    const done = bookingAt(-120, { status: "completed" });
    const next = bookingAt(30, { staff_id: BEN.id, staff_name: "Ben", customer_name: "Ravi" });
    const later = bookingAt(90);
    const zaras = bookingAt(60, { staff_id: ZARA.id, staff_name: "Zara", customer_name: "Meera" });
    renderDashboard(<Today />, { routes: routes([done, next, later, zaras]) });

    const ben = await screen.findByRole("region", { name: "Ben" });
    const highlighted = within(ben).getByRole("button", { current: true });
    expect(highlighted).toHaveTextContent("Ravi");
    expect(highlighted).toHaveTextContent("Next");
    const zara = screen.getByRole("region", { name: "Zara" });
    expect(within(zara).getByText("Inactive")).toBeInTheDocument();
    expect(within(zara).getByText("Meera")).toBeInTheDocument();
    expect(screen.getByText("4 booked · 3 still to come · 1 completed.")).toBeInTheDocument();

    await userEvent.click(highlighted);
    expect(currentUrl().searchParams.get("booking")).toBe(next.id);
  });

  it("warns owners while customers get no emails, and nobody once an owner has confirmed", async () => {
    const settings = (can: boolean) => ({ "GET /booking-settings": () => json(200, { ...SETTINGS, can_email_customers: can }) });
    const first = renderDashboard(<Today />, { routes: routes([], [], settings(false)) });
    expect(await screen.findByText("Your customers get no emails yet")).toBeInTheDocument();
    first.unmount();
    const second = renderDashboard(<Today />, { role: "staff", routes: routes([], [], settings(false)) });
    await screen.findByText("Nothing booked today");
    expect(screen.queryByText("Your customers get no emails yet")).not.toBeInTheDocument();
    second.unmount();
    renderDashboard(<Today />, { routes: routes([], [], settings(true)) });
    await screen.findByText("Nothing booked today");
    expect(screen.queryByText("Your customers get no emails yet")).not.toBeInTheDocument();
  });

  it("shows a clear empty state with the next step", async () => {
    renderDashboard(<Today />, { routes: routes([]) });
    expect(await screen.findByText("Nothing booked today")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Add a booking" })).toHaveAttribute("href", expect.stringContaining("/dashboard/bookings/new?date="));
  });

  it("lists finished bookings not marked yet and marks a no-show after confirming", async () => {
    const yesterday = bookingAt(-26 * 60, { customer_name: "Kiran" });
    const upcoming = bookingAt(45);
    const { calls } = renderDashboard(<Today />, {
      routes: routes([upcoming], [yesterday, upcoming], {
        [`POST /bookings/${yesterday.id}/status`]: () => json(200, { ...yesterday, status: "no_show" }),
      }),
    });
    const section = await screen.findByRole("region", { name: "Not marked yet" });
    expect(within(section).getByText("Kiran")).toBeInTheDocument();
    expect(within(section).queryByText("Priya Sharma")).not.toBeInTheDocument(); // not over yet
    await waitFor(() => expect(calls.some((call) => recentQuery(call) && call.search.includes("from="))).toBe(true));

    await userEvent.click(within(section).getByRole("button", { name: /^No-show: Kiran/ }));
    const dialog = await screen.findByRole("dialog", { name: "Mark as a no-show?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Mark no-show" }));
    await waitFor(() => expect(calls.find((call) => call.route === `POST /bookings/${yesterday.id}/status`)?.body).toEqual({ status: "no_show" }));
  });

  it("starts a new business's setup with its timezone and country, and keeps that step until both are set", async () => {
    const setup = async (settings: object) => {
      const view = renderDashboard(<Today />, {
        routes: routes([], [], {
          "GET /booking-settings": () => json(200, { ...SETTINGS, ...settings }),
          "GET /services": () => json(200, []),
          "GET /staff": () => json(200, []),
        }),
      });
      const steps = within(await screen.findByRole("region", { name: "Get ready for bookings" })).getAllByRole("listitem");
      const first = steps[0]!;
      expect(within(first).getByRole("link", { name: "Check your timezone and country" })).toHaveAttribute("href", "/dashboard/settings");
      const text = first.textContent;
      view.unmount();
      return text;
    };
    // What every new business has, from signup or from "Create a business".
    const fresh = await setup({ timezone: "UTC", country_code: null });
    expect(fresh).toContain("Now UTC, no country.");
    expect(fresh).toContain("Not done yet");
    expect(await setup({ timezone: "UTC", country_code: "IN" })).toContain("Not done yet");
    expect(await setup({ timezone: "Asia/Kolkata", country_code: null })).toContain("Not done yet");
    expect(await setup({})).not.toContain("Not done yet");
  });

  it("tells an unlinked staff login what to do", async () => {
    renderDashboard(<Today />, {
      role: "staff",
      routes: { ...routes([]), "GET /staff": () => json(200, [BEN]) },
    });
    expect(await screen.findByText("Your login is not linked to a team member yet")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "New booking" })).not.toBeInTheDocument();
  });
});

describe("day maths", () => {
  it("counts statuses and prefers a booking in progress as the next one", () => {
    const now = new Date();
    const running = bookingAt(-10);
    const soon = bookingAt(20);
    const gone = bookingAt(40, { status: "cancelled" });
    expect(countDay([running, soon, gone], now)).toEqual({ booked: 2, toCome: 1, completed: 0, noShow: 0, cancelled: 1 });
    expect(nextBooking([soon, running, gone], now)?.id).toBe(running.id);
    expect(nextBooking([gone], now)).toBeUndefined();
  });
});
