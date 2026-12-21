import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ASHA, BEN, bookingAt, page, ZARA } from "@/test/booking-fixtures";
import { json } from "@/test/fake-api";
import { currentUrl, setUrl } from "@/test/navigation";
import { renderDashboard, SETTINGS, type Call } from "@/test/render-dashboard";

import { CalendarScreen } from "./calendar-screen";

vi.mock("next/navigation", async () => (await import("@/test/navigation")).navigationModule);

const DATE = "2027-01-11"; // a Monday
const HOURS = [1, 2, 3, 4, 5, 6, 7].map((weekday) => ({ weekday, start_time: "09:00:00", end_time: "17:00:00" }));

const at10 = bookingAt(0, { start_at: "2027-01-11T04:30:00Z", end_at: "2027-01-11T05:00:00Z", blocks_until: "2027-01-11T05:15:00Z" });
const zaras = bookingAt(0, {
  staff_id: ZARA.id,
  staff_name: "Zara",
  customer_name: "Meera",
  start_at: "2027-01-11T06:30:00Z",
  end_at: "2027-01-11T07:00:00Z",
  blocks_until: "2027-01-11T07:00:00Z",
});

function routes(bookings: unknown[], settings = SETTINGS) {
  return {
    "GET /booking-settings": () => json(200, settings),
    "GET /staff": () => json(200, [ASHA, BEN, ZARA]),
    "GET /bookings": (call: Call) => {
      const staff = new URLSearchParams(call.search).get("staff_id");
      return json(200, page((bookings as { staff_id: string }[]).filter((booking) => !staff || booking.staff_id === staff)));
    },
    "GET /availability-exceptions": () => json(200, []),
    [`GET /staff/${ASHA.id}/hours`]: () => json(200, HOURS),
    [`GET /staff/${BEN.id}/hours`]: () => json(200, HOURS),
    [`GET /staff/${ZARA.id}/hours`]: () => json(200, []),
    [`GET /bookings/${at10.id}`]: () => json(200, at10),
  };
}

describe("CalendarScreen", () => {
  beforeEach(() => setUrl(`/dashboard/calendar?view=day&date=${DATE}`));

  it("shows a column per staff member, keeps an inactive one with bookings, and opens a booking", async () => {
    renderDashboard(<CalendarScreen />, { routes: routes([at10, zaras]) });

    const booking = await screen.findByRole("button", { name: /^Priya Sharma, Haircut, 10:00 am to 10:30 am, with Asha, Booked$/ });
    expect(booking).toHaveStyle({ top: `${600 * 1.2}px`, height: `${30 * 1.2}px` });
    expect(screen.getByRole("button", { name: /^Meera, Haircut, 12:00 pm/ })).toBeInTheDocument();
    for (const name of ["Asha", "Ben", "Zara"]) expect(screen.getAllByText(name).length).toBeGreaterThan(0);
    expect(screen.getByText("Inactive")).toBeInTheDocument();

    await userEvent.click(booking);
    expect(currentUrl().searchParams.get("booking")).toBe(at10.id);
    expect(await screen.findByRole("dialog", { name: "Priya Sharma" })).toBeInTheDocument();
  });

  it("keeps view, date and staff in the URL", async () => {
    renderDashboard(<CalendarScreen />, { routes: routes([at10]) });
    await screen.findByRole("button", { name: /^Priya Sharma/ });

    await userEvent.click(screen.getByRole("button", { name: "Next day" }));
    expect(currentUrl().searchParams.get("date")).toBe("2027-01-12");

    await userEvent.click(screen.getByRole("radio", { name: "Week" }));
    expect(currentUrl().searchParams.get("view")).toBe("week");
    expect(currentUrl().searchParams.get("staff")).toBe(ASHA.id);
    expect(await screen.findByText("Mon, 11 Jan")).toBeInTheDocument();
    expect(screen.getByText("Sun, 17 Jan")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Previous week" }));
    expect(currentUrl().searchParams.get("date")).toBe("2027-01-05");
  });

  it("shows one staff column at a time on phones, chosen with the switcher (staff in the URL)", async () => {
    setUrl(`/dashboard/calendar?view=day&date=${DATE}&staff=${BEN.id}`);
    renderDashboard(<CalendarScreen />, { routes: routes([at10]) });
    await screen.findByRole("button", { name: /^Priya Sharma/ });
    const heading = (name: string) => screen.getAllByText(name).find((el) => el.closest(".sticky"))!.closest(".sticky")!;
    expect(heading("Ben")).toHaveClass("flex");
    expect(heading("Ben")).not.toHaveClass("hidden");
    expect(heading("Asha")).toHaveClass("hidden", "sm:flex");
    expect(screen.getByRole("combobox", { name: /Team member/ })).toHaveTextContent("Ben");
  });

  it("marks the London clock change in the week view", async () => {
    setUrl(`/dashboard/calendar?view=week&date=2027-03-28&staff=${ASHA.id}`);
    renderDashboard(<CalendarScreen />, { routes: routes([], { ...SETTINGS, timezone: "Europe/London" }) });
    expect(await screen.findByText("Clocks go forward: 23-hour day")).toBeInTheDocument();
  });

  it("shows a staff login only their own column", async () => {
    const { calls } = renderDashboard(<CalendarScreen />, { role: "staff", routes: routes([at10]) });
    await screen.findByRole("button", { name: /^Priya Sharma/ });
    expect(screen.queryByText("Ben")).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: /Team member/ })).not.toBeInTheDocument();
    await waitFor(() => expect(calls.find((call) => call.route === "GET /bookings")?.search).toContain(`staff_id=${ASHA.id}`));
  });

  it("asks the owner to add a team when there is nobody to show", async () => {
    renderDashboard(<CalendarScreen />, { routes: { ...routes([]), "GET /staff": () => json(200, []) } });
    expect(await screen.findByText("No team members yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Add your team" })).toHaveAttribute("href", "/dashboard/team");
  });
});
