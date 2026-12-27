/**
 * Renders a dashboard screen as a signed-in user, with the real API client
 * talking to an in-memory set of routes (global fetch is stubbed), a fresh
 * QueryClient and the toast provider. Returns every call made, with bodies.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";

import { ToastProvider } from "@/components/ui/toast";
import type { Me, Role } from "@/lib/api/types";
import { MeProvider } from "@/lib/session/me";

import { stubFetch, type Routes } from "./stub-fetch";

export { stubFetch, type Call, type Routes } from "./stub-fetch";

export function meFor(role: Role = "owner"): Me {
  return {
    user_id: "11111111-0000-4000-8000-000000000000",
    email: "owner@example.com",
    email_verified: true,
    tenant: { id: "aaaaaaaa-0000-4000-8000-000000000001", name: "Asha Salon", role, slug: "asha-salon-1a2b3c" },
  };
}

export function renderDashboard(ui: ReactNode, { role = "owner", routes = {} }: { role?: Role; routes?: Routes } = {}) {
  const calls = stubFetch(routes);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const result = render(
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <MeProvider me={meFor(role)}>{ui}</MeProvider>
      </ToastProvider>
    </QueryClientProvider>,
  );
  return { ...result, calls, queryClient };
}

export const SETTINGS = {
  timezone: "Asia/Kolkata",
  country_code: "IN",
  min_lead_minutes: 1440,
  booking_horizon_days: 60,
  cancel_cutoff_minutes: 1440,
  slot_interval_minutes: 15,
  public_booking_enabled: true,
  owner_booking_emails: true,
  reminder_emails: true,
  daily_summary_emails: true,
  review_request_emails: false,
  no_show_emails: false,
  review_link: null,
  can_email_customers: true,
};

export const OPTIONS = {
  timezones: ["Asia/Kolkata", "Europe/London", "UTC"],
  countries: [
    { code: "GB", currency: "GBP", timezones: ["Europe/London"] },
    { code: "IN", currency: "INR", timezones: ["Asia/Kolkata"] },
  ],
};

export const SERVICE = {
  id: "5e000000-0000-4000-8000-000000000001",
  name: "Haircut",
  duration_minutes: 30,
  buffer_minutes: 0,
  price_minor: 40000,
  currency: "INR",
  active: true,
};
