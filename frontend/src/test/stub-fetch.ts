/**
 * Global fetch replaced by a table of routes ("POST /bookings": handler), so
 * screens are tested through the real API clients down to the request
 * bodies and headers. Every call is recorded.
 */
import { vi } from "vitest";

import { json } from "./fake-api";

export interface Call {
  route: string;
  search: string;
  body: unknown;
  headers: Record<string, string>;
}

export type Routes = Record<string, (call: Call) => Response | Promise<Response>>;

/** Stubs global fetch with a table of routes ("POST /bookings": handler) and records every call. */
export function stubFetch(routes: Routes): Call[] {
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
  return calls;
}

