import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { json } from "@/test/fake-api";
import { OPTIONS, renderDashboard, SERVICE, SETTINGS } from "@/test/render-dashboard";

import { StaffDetail } from "./staff-detail";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/dashboard/team/x" }));

const STAFF = { id: "57af0000-0000-4000-8000-000000000001", name: "Asha", active: true, user_id: null, service_ids: [SERVICE.id] };
const inAnHour = new Date(Date.now() + 3600_000).toISOString();

function routes(bookings: unknown[], more = false) {
  return {
    "GET /booking-settings": () => json(200, SETTINGS),
    "GET /booking-settings/options": () => json(200, OPTIONS),
    [`GET /staff/${STAFF.id}`]: () => json(200, STAFF),
    [`GET /staff/${STAFF.id}/hours`]: () => json(200, []),
    "GET /services": () => json(200, [SERVICE]),
    "GET /availability-exceptions": () => json(200, []),
    "GET /bookings": () => json(200, { items: bookings, next_cursor: more ? "next" : null }),
  };
}

describe("StaffDetail deactivation", () => {
  it("tells the owner about upcoming bookings, and still allows deactivating", async () => {
    const booking = { id: "b1", start_at: inAnHour, status: "confirmed" };
    const { calls } = renderDashboard(<StaffDetail staffId={STAFF.id} />, {
      routes: { ...routes([booking, { ...booking, id: "b2" }]), [`PATCH /staff/${STAFF.id}`]: () => json(200, { ...STAFF, active: false }) },
    });
    await userEvent.click(await screen.findByRole("button", { name: "Deactivate" }));
    const dialog = await screen.findByRole("dialog", { name: "Deactivate Asha?" });
    expect(await within(dialog).findByText("2 upcoming confirmed bookings")).toBeInTheDocument();
    expect(within(dialog).getByText(/Reassign or cancel them first/)).toBeInTheDocument();
    const query = calls.find((call) => call.route === "GET /bookings")!.search;
    expect(query).toContain(`staff_id=${STAFF.id}`);
    expect(query).toContain("status=confirmed");

    await userEvent.click(within(dialog).getByRole("button", { name: "Deactivate" }));
    expect(calls.find((call) => call.route === `PATCH /staff/${STAFF.id}`)?.body).toEqual({ active: false });
  });

  it("says so when there is nothing booked", async () => {
    renderDashboard(<StaffDetail staffId={STAFF.id} />, { routes: routes([]) });
    await userEvent.click(await screen.findByRole("button", { name: "Deactivate" }));
    expect(await screen.findByText("Asha has no upcoming bookings.")).toBeInTheDocument();
  });

  it("shows a missing team member as not found", async () => {
    renderDashboard(<StaffDetail staffId={STAFF.id} />, {
      routes: { ...routes([]), [`GET /staff/${STAFF.id}`]: () => json(404, { detail: "not found", code: "not_found" }) },
    });
    expect(await screen.findByText("This team member does not exist")).toBeInTheDocument();
  });

  it("hides every write action from staff", async () => {
    renderDashboard(<StaffDetail staffId={STAFF.id} />, { role: "staff", routes: routes([]) });
    expect(await screen.findByRole("heading", { name: "Asha", level: 1 })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Deactivate|Rename|Save services|Add time off/ })).not.toBeInTheDocument();
  });
});
