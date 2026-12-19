/**
 * Renders a dashboard screen as a signed-in user, with the real API client
 * talking to an in-memory set of routes (global fetch is stubbed), a fresh
 * QueryClient and the toast provider. Returns every call made, with bodies.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { vi } from "vitest";

import { ToastProvider } from "@/components/ui/toast";
import type { Me, Role } from "@/lib/api/types";
import { MeProvider } from "@/lib/session/me";

import { json } from "./fake-api";

export interface Call {
  route: string;
  search: string;
  body: unknown;
  headers: Record<string, string>;
}

export type Routes = Record<string, (call: Call) => Response | Promise<Response>>;

export function meFor(role: Role = "owner"): Me {
  return {
    user_id: "11111111-0000-4000-8000-000000000000",
    email: "owner@example.com",
    email_verified: true,
    tenant: { id: "aaaaaaaa-0000-4000-8000-000000000001", name: "Asha Salon", role, slug: "asha-salon-1a2b3c" },
  };
}

export function renderDashboard(ui: ReactNode, { role = "owner", routes = {} }: { role?: Role; routes?: Routes } = {}) {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (input: Request) => {
    const url = new URL(input.url);
    const route = `${input.method} ${url.pathname}`;
    const text = input.method === "GET" ? "" : await input.clone().text();
    const call: Call = {
      route,
      search: url.search,
      body: text ? JSON.parse(text) : undefined,
      headers: Object.fromEntries(input.headers.entries()),
    };
    calls.push(call);
    const handler = routes[route];
    return handler ? handler(call) : json(404, { detail: `no test route for ${route}` });
  });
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
