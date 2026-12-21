import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { bookingAt, CUSTOMER, page } from "@/test/booking-fixtures";
import { json } from "@/test/fake-api";
import { currentUrl, setUrl } from "@/test/navigation";
import { renderDashboard, SETTINGS, type Call } from "@/test/render-dashboard";

import { CustomersScreen } from "./customers-screen";
import { toPatch } from "./customer-form";

vi.mock("next/navigation", async () => (await import("@/test/navigation")).navigationModule);

const OTHER = { ...CUSTOMER, id: "c0000000-0000-4000-8000-000000000002", name: "Ravi Kumar", phone: "+919999900000", email: null };

const routes = {
  "GET /booking-settings": () => json(200, SETTINGS),
  "GET /customers": (call: Call) =>
    json(200, page(new URLSearchParams(call.search).get("q") === "ravi" ? [OTHER] : [CUSTOMER, OTHER])),
  [`GET /customers/${CUSTOMER.id}`]: () => json(200, CUSTOMER),
  [`GET /customers/${OTHER.id}`]: () => json(200, OTHER),
  "GET /bookings": () => json(200, page([bookingAt(-60 * 24, { status: "completed" })])),
};

describe("CustomersScreen", () => {
  beforeEach(() => setUrl("/dashboard/customers"));

  it("searches, keeps the search in the URL and opens a customer with their history", async () => {
    const { calls } = renderDashboard(<CustomersScreen />, { routes });
    expect(await screen.findByRole("button", { name: "Priya Sharma" })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Search"), "ravi");
    expect(currentUrl().searchParams.get("q")).toBe("ravi");
    await waitFor(() => expect(screen.queryByRole("button", { name: "Priya Sharma" })).not.toBeInTheDocument());

    await userEvent.click(screen.getByRole("button", { name: "Ravi Kumar" }));
    const drawer = await screen.findByRole("dialog", { name: "Ravi Kumar" });
    expect(await within(drawer).findByText("Completed")).toBeInTheDocument();
    const history = calls.find((call) => call.route === "GET /bookings")!;
    expect(history.search).toContain(`customer_id=${OTHER.id}`);
    expect(history.search).toContain("order=desc");
    expect(within(drawer).getByRole("link", { name: "New booking" })).toHaveAttribute("href", `/dashboard/bookings/new?customer=${OTHER.id}`);
  });

  it("offers the existing customer when an edit hits a duplicate phone", async () => {
    setUrl(`/dashboard/customers?customer=${OTHER.id}`);
    const { calls } = renderDashboard(<CustomersScreen />, {
      routes: {
        ...routes,
        [`PATCH /customers/${OTHER.id}`]: () =>
          json(409, { detail: "a customer with this phone number already exists", code: "duplicate_phone", existing_id: CUSTOMER.id }),
      },
    });
    const drawer = await screen.findByRole("dialog", { name: "Ravi Kumar" });
    await userEvent.click(within(drawer).getByRole("button", { name: "Edit details" }));
    const phone = within(drawer).getByLabelText(/^Phone/);
    await userEvent.clear(phone);
    await userEvent.type(phone, "+919876543210");
    await userEvent.click(within(drawer).getByRole("button", { name: "Save" }));

    expect(await within(drawer).findByText("Another customer already has this phone number.")).toBeInTheDocument();
    expect(calls.find((call) => call.route === `PATCH /customers/${OTHER.id}`)?.body).toEqual({ phone: "+919876543210" });
    await userEvent.click(within(drawer).getByRole("button", { name: "Open the customer who has this number" }));
    expect(currentUrl().searchParams.get("customer")).toBe(CUSTOMER.id);
    expect(await screen.findByRole("dialog", { name: "Priya Sharma" })).toBeInTheDocument();
  });

  it("tells staff that customers are for owners and managers, without calling the API", async () => {
    const { calls } = renderDashboard(<CustomersScreen />, { role: "staff", routes });
    expect(await screen.findByText("Customers are kept by owners and managers")).toBeInTheDocument();
    expect(calls.some((call) => call.route.startsWith("GET /customers"))).toBe(false);
  });
});

describe("toPatch", () => {
  it("sends only changes, and an emptied email as null", () => {
    expect(toPatch({ name: CUSTOMER.name, phone: CUSTOMER.phone, email: "", whatsapp: true }, CUSTOMER)).toEqual({ email: null, whatsapp_opt_in: true });
  });
});
