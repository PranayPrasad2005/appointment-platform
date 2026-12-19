import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { json } from "@/test/fake-api";
import { OPTIONS, renderDashboard, SERVICE, SETTINGS } from "@/test/render-dashboard";

import { ServicesScreen } from "./services-screen";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/dashboard/services" }));

const base = {
  "GET /booking-settings": () => json(200, SETTINGS),
  "GET /booking-settings/options": () => json(200, OPTIONS),
};

describe("ServicesScreen", () => {
  it("takes the price in rupees and sends paise, leaving the currency to the business default", async () => {
    let services: unknown[] = [];
    const { calls } = renderDashboard(<ServicesScreen />, {
      routes: {
        ...base,
        "GET /services": () => json(200, services),
        "POST /services": (call) => {
          const created = { ...SERVICE, ...(call.body as object), currency: "INR" };
          services = [created];
          return json(201, created);
        },
      },
    });
    await userEvent.click(await screen.findByRole("button", { name: "Add your first service" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a service" });
    expect(within(dialog).getByText("₹")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText(/Name/), "Haircut and blow-dry");
    await userEvent.type(within(dialog).getByLabelText(/Price/), "19.99");
    await userEvent.click(within(dialog).getByRole("button", { name: "45 min" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Add service" }));

    await waitFor(() =>
      expect(calls.find((call) => call.route === "POST /services")?.body).toEqual({
        name: "Haircut and blow-dry",
        price_minor: 1999,
        duration_minutes: 45,
        buffer_minutes: 0,
        active: true,
      }),
    );
    expect((await screen.findAllByText("₹19.99")).length).toBeGreaterThan(0);
  });

  it("refuses a price with too many decimals before sending", async () => {
    const { calls } = renderDashboard(<ServicesScreen />, { routes: { ...base, "GET /services": () => json(200, []) } });
    await userEvent.click(await screen.findByRole("button", { name: "Add your first service" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Name/), "Trim");
    await userEvent.type(within(dialog).getByLabelText(/Price/), "12.345");
    await userEvent.click(within(dialog).getByRole("button", { name: "Add service" }));
    expect(await within(dialog).findByText("Enter an amount like 499 or 499.50.")).toBeInTheDocument();
    expect(calls.some((call) => call.route === "POST /services")).toBe(false);
  });

  it("asks the owner to set a country when there is no default currency", async () => {
    renderDashboard(<ServicesScreen />, {
      routes: { ...base, "GET /booking-settings": () => json(200, { ...SETTINGS, country_code: null }), "GET /services": () => json(200, []) },
    });
    await userEvent.click(await screen.findByRole("button", { name: "Add your first service" }));
    expect(await screen.findByText("Choose your country first")).toBeInTheDocument();
  });

  it("deactivates only after confirming", async () => {
    const { calls } = renderDashboard(<ServicesScreen />, {
      routes: {
        ...base,
        "GET /services": () => json(200, [SERVICE]),
        [`PATCH /services/${SERVICE.id}`]: () => json(200, { ...SERVICE, active: false }),
      },
    });
    await userEvent.click((await screen.findAllByRole("button", { name: "Deactivate Haircut" }))[0]!);
    const dialog = await screen.findByRole("dialog", { name: "Deactivate Haircut?" });
    expect(within(dialog).getByText(/Existing bookings stay as they are/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Deactivate" }));
    await waitFor(() => expect(calls.find((call) => call.route === `PATCH /services/${SERVICE.id}`)?.body).toEqual({ active: false }));
  });

  it("shows staff the list without any write action", async () => {
    renderDashboard(<ServicesScreen />, { role: "staff", routes: { ...base, "GET /services": () => json(200, [SERVICE]) } });
    expect((await screen.findAllByText("Haircut")).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: /Add a service|Edit|Deactivate/ })).not.toBeInTheDocument();
    expect(screen.getByText(/View only/)).toBeInTheDocument();
  });
});
