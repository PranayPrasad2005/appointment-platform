import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { json } from "@/test/fake-api";
import { OPTIONS, renderDashboard, SETTINGS } from "@/test/render-dashboard";

import { toForm, toPatch } from "./settings-form";
import { SettingsScreen } from "./settings-screen";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/dashboard/settings" }));

const routes = {
  "GET /booking-settings": () => json(200, SETTINGS),
  "GET /booking-settings/options": () => json(200, OPTIONS),
};

describe("settings form model", () => {
  it("shows minutes in hours and days and sends back only what changed, in minutes", () => {
    const values = toForm(SETTINGS);
    expect(values).toMatchObject({ leadValue: 1, leadUnit: "days", horizonDays: 60, cutoffHours: 24, slotInterval: "15" });
    expect(toPatch({ ...values, leadValue: 3, leadUnit: "hours", cutoffHours: 2.5 }, SETTINGS)).toEqual({
      min_lead_minutes: 180,
      cancel_cutoff_minutes: 150,
    });
    expect(toPatch(values, SETTINGS)).toEqual({});
  });
});

describe("SettingsScreen", () => {
  it("checks lead time against the horizon before sending anything", async () => {
    const { calls } = renderDashboard(<SettingsScreen />, { routes });
    const lead = await screen.findByLabelText("Lead time");
    fireEvent.change(lead, { target: { value: "90" } }); // 90 days, with the horizon at 60
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText(/At most 30 days/)).toBeInTheDocument();
    fireEvent.change(lead, { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText("Book ahead up to"), { target: { value: "3" } });
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText(/The lead time must be shorter/)).toBeInTheDocument();
    expect(screen.getByText(/Customers must be able to book further ahead/)).toBeInTheDocument();
    expect(calls.some((call) => call.route === "PATCH /booking-settings")).toBe(false);
  });

  it("puts the API's combination errors next to the fields concerned", async () => {
    const { calls } = renderDashboard(<SettingsScreen />, {
      routes: {
        ...routes,
        // The stored values (changed in another tab, say) make the window empty.
        "PATCH /booking-settings": () => json(422, { detail: "the lead time must be shorter than the horizon", code: "empty_booking_window" }),
      },
    });
    fireEvent.change(await screen.findByLabelText("Lead time"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Book ahead up to"), { target: { value: "3" } });
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));

    await waitFor(() => expect(screen.getByLabelText("Lead time")).toHaveAttribute("aria-invalid", "true"));
    expect(screen.getByLabelText("Book ahead up to")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText(/The lead time must be shorter/)).toBeInTheDocument();
    const patch = calls.find((call) => call.route === "PATCH /booking-settings");
    expect(patch?.body).toEqual({ min_lead_minutes: 2880, booking_horizon_days: 3 });
  });

  it("maps cancel_cutoff_beyond_horizon onto the cutoff", async () => {
    renderDashboard(<SettingsScreen />, {
      routes: { ...routes, "PATCH /booking-settings": () => json(422, { detail: "too long", code: "cancel_cutoff_beyond_horizon" }) },
    });
    fireEvent.change(await screen.findByLabelText("Cancellation cutoff"), { target: { value: "48" } });
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(screen.getByLabelText("Cancellation cutoff")).toHaveAttribute("aria-invalid", "true"));
    expect(screen.getByText(/The cutoff cannot be longer/)).toBeInTheDocument();
  });

  it("warns as soon as public booking is switched off", async () => {
    renderDashboard(<SettingsScreen />, { routes });
    await userEvent.click(await screen.findByRole("switch", { name: "Accept online bookings" }));
    expect(screen.getByText("Online booking is off")).toBeInTheDocument();
    expect(screen.getByText(/sees a “not found” page/)).toBeInTheDocument();
  });

  it("switches the owners' emails off", async () => {
    const { calls } = renderDashboard(<SettingsScreen />, {
      routes: { ...routes, "PATCH /booking-settings": () => json(200, { ...SETTINGS, owner_booking_emails: false }) },
    });
    await userEvent.click(await screen.findByRole("switch", { name: "Email owners about online bookings" }));
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(calls.find((call) => call.route === "PATCH /booking-settings")?.body).toEqual({ owner_booking_emails: false }));
  });

  it("needs a review link before review requests go on, and saves both", async () => {
    const { calls } = renderDashboard(<SettingsScreen />, {
      routes: {
        ...routes,
        "PATCH /booking-settings": () => json(200, { ...SETTINGS, review_request_emails: true, review_link: "https://g.page/r/asha" }),
      },
    });
    await userEvent.click(await screen.findByRole("switch", { name: "Ask for a review" }));
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText(/Add your review link/)).toBeInTheDocument();
    const link = screen.getByLabelText("Review link");
    for (const bad of ["http://g.page/r/asha", "https://google.com@evil.example/", "g.page"]) {
      fireEvent.change(link, { target: { value: bad } });
      await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
      expect(await screen.findByText(/starts with https/)).toBeInTheDocument();
    }
    expect(calls.some((call) => call.route === "PATCH /booking-settings")).toBe(false);

    fireEvent.change(link, { target: { value: " https://g.page/r/asha " } });
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() =>
      expect(calls.find((call) => call.route === "PATCH /booking-settings")?.body).toEqual({
        review_request_emails: true,
        review_link: "https://g.page/r/asha",
      }),
    );
  });

  it("previews with the unsaved link and names the website it really opens", async () => {
    const { calls } = renderDashboard(<SettingsScreen />, {
      routes: {
        ...routes,
        "GET /booking-settings/automations/review_request/preview": () =>
          json(200, { subject: "How was your visit?", text: "Hello,\nplease review us.", review_host: "xn--ggle-55da.com" }),
      },
    });
    const link = "https://g\u043e\u043egle.com/r"; // Cyrillic letters that look like "oo"
    fireEvent.change(await screen.findByLabelText("Review link"), { target: { value: link } });
    await userEvent.click(screen.getByRole("button", { name: "Preview: Ask for a review" }));
    const dialog = await screen.findByRole("dialog", { name: "Preview: Review request" });
    expect(await within(dialog).findByText("How was your visit?")).toBeInTheDocument();
    expect(within(dialog).getByText("xn--ggle-55da.com")).toBeInTheDocument();
    expect(new URLSearchParams(calls.at(-1)!.search).get("review_link")).toBe(link);
    expect(calls.some((call) => call.route === "PATCH /booking-settings")).toBe(false);
  });

  it("warns that customers get no emails yet", async () => {
    renderDashboard(<SettingsScreen />, {
      routes: { ...routes, "GET /booking-settings": () => json(200, { ...SETTINGS, can_email_customers: false }) },
    });
    expect(await screen.findByText("Your customers get no emails yet")).toBeInTheDocument();
  });

  it("asks before changing the timezone and explains what moves", async () => {
    const { calls } = renderDashboard(<SettingsScreen />, {
      routes: { ...routes, "PATCH /booking-settings": () => json(200, { ...SETTINGS, timezone: "Europe/London" }) },
    });
    const zone = await screen.findByRole("combobox", { name: /Timezone/ });
    await userEvent.clear(zone);
    await userEvent.type(zone, "london");
    expect(screen.getByRole("option", { name: /London/ })).toBeInTheDocument();
    await userEvent.keyboard("{Enter}");
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByRole("dialog", { name: "Change the timezone to Europe/London?" })).toBeInTheDocument();
    expect(screen.getByText(/Existing bookings keep their times/)).toBeInTheDocument();
    expect(screen.getByText(/Working hours and time off are read in the new zone/)).toBeInTheDocument();
    expect(calls.some((call) => call.route === "PATCH /booking-settings")).toBe(false);

    await userEvent.click(screen.getByRole("button", { name: "Change timezone" }));
    await waitFor(() => expect(calls.find((call) => call.route === "PATCH /booking-settings")?.body).toEqual({ timezone: "Europe/London" }));
  });

  it("is read-only for staff", async () => {
    renderDashboard(<SettingsScreen />, { role: "staff", routes });
    expect(await screen.findByLabelText("Lead time")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save settings" })).not.toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Remind customers" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: /^Preview/ })).not.toBeInTheDocument();
    expect(screen.getByText(/View only/)).toBeInTheDocument();
  });
});
