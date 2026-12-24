import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ASHA, BEN, bookingAt, CUSTOMER, page } from "@/test/booking-fixtures";
import { json } from "@/test/fake-api";
import { currentUrl, setUrl } from "@/test/navigation";
import { renderDashboard, SERVICE, SETTINGS, type Call } from "@/test/render-dashboard";

import { NewBooking } from "./new-booking";

vi.mock("next/navigation", async () => (await import("@/test/navigation")).navigationModule);

const DATE = "2027-01-11";
const SLOT_10 = { start_at: "2027-01-11T04:30:00Z", end_at: "2027-01-11T05:00:00Z", start_local: "2027-01-11T10:00:00+05:30", staff_ids: [ASHA.id, BEN.id] };
const SLOT_11 = { start_at: "2027-01-11T05:30:00Z", end_at: "2027-01-11T06:00:00Z", start_local: "2027-01-11T11:00:00+05:30", staff_ids: [BEN.id] };
const SLOT_15 = { start_at: "2027-01-11T09:30:00Z", end_at: "2027-01-11T10:00:00Z", start_local: "2027-01-11T15:00:00+05:30", staff_ids: [ASHA.id] };

const base = {
  "GET /booking-settings": () => json(200, SETTINGS),
  "GET /services": () => json(200, [SERVICE]),
  "GET /staff": () => json(200, [ASHA, BEN]),
  "GET /customers": () => json(200, page([CUSTOMER])),
  [`GET /customers/${CUSTOMER.id}`]: () => json(200, CUSTOMER),
};

async function chooseOption(label: RegExp, option: RegExp) {
  const trigger = await screen.findByRole("combobox", { name: label });
  trigger.focus();
  await userEvent.keyboard("{Enter}");
  await userEvent.click(await screen.findByRole("option", { name: option }));
}

async function pickCustomerAndService() {
  await userEvent.type(await screen.findByLabelText("Find a customer"), "priya");
  await userEvent.click(await screen.findByRole("button", { name: /Priya Sharma/ }));
  await chooseOption(/Service/, /Haircut/);
}

const posts = (calls: Call[]) => calls.filter((call) => call.route === "POST /bookings");

describe("NewBooking", () => {
  beforeEach(() => setUrl(`/dashboard/bookings/new?date=${DATE}`));

  it("books an existing customer into a chosen slot with an Idempotency-Key", async () => {
    const created = bookingAt(60, { id: "b0000000-0000-4000-8000-0000000000aa", staff_id: BEN.id });
    const { calls } = renderDashboard(<NewBooking />, {
      routes: {
        ...base,
        "GET /availability": () => json(200, { timezone: "Asia/Kolkata", slots: [SLOT_10, SLOT_15] }),
        "POST /bookings": () => json(201, created),
      },
    });
    await pickCustomerAndService();
    expect(await screen.findByRole("group", { name: "Morning" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Afternoon" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "10:00 am" }));
    await userEvent.type(screen.getByLabelText("Note for the booking"), "Walk-in");
    await userEvent.click(screen.getByRole("button", { name: "Book" }));

    await waitFor(() => expect(posts(calls)).toHaveLength(1));
    const post = posts(calls)[0]!;
    expect(post.body).toEqual({
      service_id: SERVICE.id,
      start_at: SLOT_10.start_at,
      customer_id: CUSTOMER.id,
      note: "Walk-in",
      email_customer: true,
      source: "staff",
    });
    expect(post.headers["idempotency-key"]).toMatch(/^[0-9a-f-]{36}$/);
    expect(calls.find((call) => call.route === "GET /availability")?.search).toContain(`from=${DATE}`);
    await waitFor(() => expect(currentUrl().pathname).toBe("/dashboard/calendar"));
    expect(currentUrl().searchParams.get("booking")).toBe(created.id);
  });

  describe("the confirmation email", () => {
    async function toEmail(settings = {}, customer = {}) {
      const { calls } = renderDashboard(<NewBooking />, {
        routes: {
          ...base,
          "GET /booking-settings": () => json(200, { ...SETTINGS, ...settings }),
          [`GET /customers/${CUSTOMER.id}`]: () => json(200, { ...CUSTOMER, ...customer }),
          "GET /availability": () => json(200, { timezone: "Asia/Kolkata", slots: [SLOT_10] }),
          "POST /bookings": () => json(201, bookingAt(60)),
        },
      });
      await pickCustomerAndService();
      await userEvent.click(await screen.findByRole("button", { name: "10:00 am" }));
      return calls;
    }
    const send = () => userEvent.click(screen.getByRole("button", { name: "Book" }));

    it("shows the address on file and sends a changed one for this booking only", async () => {
      const calls = await toEmail();
      const field = await screen.findByLabelText("Send to");
      expect(field).toHaveValue(CUSTOMER.email);
      await userEvent.clear(field);
      await send();
      expect(await screen.findByText("Enter an address, or switch the emails off.")).toBeInTheDocument();
      await userEvent.type(field, "other@example.com");
      await send();
      await waitFor(() => expect(posts(calls)).toHaveLength(1));
      expect(posts(calls)[0]!.body).toMatchObject({ customer_id: CUSTOMER.id, contact_email: "other@example.com" });
      expect(calls.some((call) => call.route.startsWith("PATCH /customers"))).toBe(false);
    });

    it("can be switched off", async () => {
      const calls = await toEmail();
      await screen.findByLabelText("Send to");
      await userEvent.click(screen.getByRole("switch", { name: "Email the customer about this booking" }));
      expect(screen.queryByLabelText("Send to")).not.toBeInTheDocument();
      await send();
      await waitFor(() => expect(posts(calls)).toHaveLength(1));
      expect(posts(calls)[0]!.body).toMatchObject({ email_customer: false });
      expect(posts(calls)[0]!.body).not.toHaveProperty("contact_email");
    });

    it("may stay empty for a customer without an address", async () => {
      const calls = await toEmail({}, { email: null });
      expect(await screen.findByLabelText("Send to")).toHaveValue("");
      expect(screen.getByText(/has no email on file/)).toBeInTheDocument();
      await send();
      await waitFor(() => expect(posts(calls)).toHaveLength(1));
      expect(posts(calls)[0]!.body).not.toHaveProperty("contact_email");
    });

    it("follows the address typed for a new customer", async () => {
      renderDashboard(<NewBooking />, { routes: base });
      await userEvent.click(await screen.findByRole("button", { name: "Add a new customer" }));
      expect(screen.getByText("No email address entered, so nothing is sent.")).toBeInTheDocument();
      await userEvent.type(screen.getByLabelText(/^Email$/), "new@example.com");
      expect(screen.getByText("new@example.com")).toBeInTheDocument();
    });

    it("is not promised while the business cannot email customers", async () => {
      await toEmail({ can_email_customers: false });
      expect(screen.getByText("No email will be sent")).toBeInTheDocument();
      expect(screen.queryByRole("switch")).not.toBeInTheDocument();
    });
  });

  it("refreshes the slots after 409 slot_taken and keeps the rest of the form", async () => {
    let availability = [SLOT_10, SLOT_11];
    let attempt = 0;
    const { calls } = renderDashboard(<NewBooking />, {
      routes: {
        ...base,
        "GET /availability": () => json(200, { timezone: "Asia/Kolkata", slots: availability }),
        "POST /bookings": () => {
          attempt += 1;
          if (attempt === 1) {
            availability = [SLOT_11];
            return json(409, { detail: "that time was just booked by someone else", code: "slot_taken" });
          }
          return json(201, bookingAt(90));
        },
      },
    });
    await pickCustomerAndService();
    await userEvent.click(await screen.findByRole("button", { name: "10:00 am" }));
    await userEvent.click(screen.getByRole("button", { name: "Book" }));

    expect(await screen.findByText("Someone else booked that time")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("button", { name: "10:00 am" })).not.toBeInTheDocument());
    expect(calls.filter((call) => call.route === "GET /availability").length).toBeGreaterThanOrEqual(2);
    // Customer and service are still chosen.
    expect(screen.getByText("Priya Sharma")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: /Service/ })).toHaveTextContent("Haircut");

    await userEvent.click(screen.getByRole("button", { name: "11:00 am" }));
    await userEvent.click(screen.getByRole("button", { name: "Book" }));
    await waitFor(() => expect(posts(calls)).toHaveLength(2));
    const [first, second] = posts(calls);
    expect(second!.body).toMatchObject({ start_at: SLOT_11.start_at, customer_id: CUSTOMER.id });
    expect(second!.headers["idempotency-key"]).not.toBe(first!.headers["idempotency-key"]);
  });

  it("retries 503 try_again after Retry-After with the same key", async () => {
    let attempt = 0;
    const { calls } = renderDashboard(<NewBooking />, {
      routes: {
        ...base,
        "GET /availability": () => json(200, { timezone: "Asia/Kolkata", slots: [SLOT_10] }),
        "POST /bookings": () => {
          attempt += 1;
          return attempt === 1
            ? json(503, { detail: "please try again", code: "try_again" }, { "Retry-After": "0" })
            : json(201, bookingAt(60));
        },
      },
    });
    await pickCustomerAndService();
    await userEvent.click(await screen.findByRole("button", { name: "10:00 am" }));
    await userEvent.click(screen.getByRole("button", { name: "Book" }));

    await waitFor(() => expect(posts(calls)).toHaveLength(2));
    const [first, second] = posts(calls);
    expect(second!.headers["idempotency-key"]).toBe(first!.headers["idempotency-key"]);
    expect(second!.body).toEqual(first!.body);
    await waitFor(() => expect(currentUrl().pathname).toBe("/dashboard/calendar"));
  });

  it("checks the form before creating a new customer", async () => {
    const { calls } = renderDashboard(<NewBooking />, {
      routes: {
        ...base,
        "POST /customers": () =>
          json(409, { detail: "a customer with this phone number already exists", code: "duplicate_phone", existing_id: CUSTOMER.id }),
      },
    });
    await userEvent.click(await screen.findByRole("button", { name: "Add a new customer" }));
    await userEvent.type(screen.getByLabelText(/^Name/), "Priya S");
    await userEvent.type(screen.getByLabelText(/^Phone/), "98765 43210");
    await chooseOption(/Service/, /Haircut/);
    await userEvent.click(screen.getByRole("button", { name: "Book" }));
    // Validation stops at the missing time before anything is sent.
    expect(await screen.findByText("Choose a time.")).toBeInTheDocument();
    expect(calls.some((call) => call.route === "POST /customers")).toBe(false);
  });

  it("creates the customer first and switches to them on duplicate_phone", async () => {
    const { calls } = renderDashboard(<NewBooking />, {
      routes: {
        ...base,
        "GET /availability": () => json(200, { timezone: "Asia/Kolkata", slots: [SLOT_10] }),
        "POST /customers": () =>
          json(409, { detail: "a customer with this phone number already exists", code: "duplicate_phone", existing_id: CUSTOMER.id }),
      },
    });
    await userEvent.click(await screen.findByRole("button", { name: "Add a new customer" }));
    await userEvent.type(screen.getByLabelText(/^Name/), "Priya S");
    await userEvent.type(screen.getByLabelText(/^Phone/), "98765 43210");
    await chooseOption(/Service/, /Haircut/);
    await userEvent.click(await screen.findByRole("button", { name: "10:00 am" }));
    await userEvent.click(screen.getByRole("button", { name: "Book" }));

    const notice = await screen.findByText("This phone number belongs to an existing customer");
    expect(calls.find((call) => call.route === "POST /customers")?.body).toEqual({ name: "Priya S", phone: "98765 43210", whatsapp_opt_in: false });
    expect(posts(calls)).toHaveLength(0);
    await userEvent.click(within(notice.closest("[role=status]") as HTMLElement).getByRole("button", { name: "Use Priya Sharma" }));
    expect(await screen.findByRole("button", { name: "Change" })).toBeInTheDocument();
  });

  it("lets a staff login book only for themselves, with the customer's details", async () => {
    const { calls } = renderDashboard(<NewBooking />, {
      role: "staff",
      routes: {
        ...base,
        "GET /availability": () => json(200, { timezone: "Asia/Kolkata", slots: [SLOT_15] }),
        "POST /bookings": () => json(201, bookingAt(60)),
      },
    });
    expect(await screen.findByLabelText(/^Name/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Find a customer")).not.toBeInTheDocument();
    expect(screen.getByDisplayValue("Asha")).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/^Name/), "Ravi");
    await userEvent.type(screen.getByLabelText(/^Phone/), "+91 99999 00000");
    await chooseOption(/Service/, /Haircut/);
    await userEvent.click(await screen.findByRole("button", { name: "3:00 pm" }));
    await userEvent.click(screen.getByRole("button", { name: "Book" }));

    await waitFor(() => expect(posts(calls)).toHaveLength(1));
    expect(posts(calls)[0]!.body).toEqual({
      service_id: SERVICE.id,
      start_at: SLOT_15.start_at,
      staff_id: ASHA.id,
      email_customer: true,
      customer: { name: "Ravi", phone: "+91 99999 00000" },
      source: "staff",
    });
    expect(calls.some((call) => call.route.startsWith("GET /customers") || call.route === "POST /customers")).toBe(false);
    expect(calls.find((call) => call.route === "GET /availability")?.search).toContain(`staff_id=${ASHA.id}`);
  });
});
