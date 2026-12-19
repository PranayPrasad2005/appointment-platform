/**
 * A tiny in-memory stand-in for the FastAPI auth endpoints, for client tests.
 * Access tokens look like "tok-<tenant>-<n>", so /auth/me knows the business.
 */
import createClient from "openapi-fetch";

import { createAuthFetch } from "@/lib/api/client";
import { createRefresher, type Refresh } from "@/lib/api/refresh";
import { createTokenStore, type TokenStore } from "@/lib/api/token-store";
import type { paths, Session } from "@/lib/api/types";

export const API = "http://api.test";

export const tenants = {
  A: { id: "aaaaaaaa-0000-4000-8000-000000000001", name: "Asha Salon", role: "owner", slug: "asha-salon-1a2b3c" },
  B: { id: "bbbbbbbb-0000-4000-8000-000000000002", name: "Bloom Clinic", role: "staff", slug: "bloom-clinic-4d5e6f" },
};
type TenantKey = keyof typeof tenants;

/** A tenant as login and select-tenant return it (no slug: only /auth/me has that). */
function choice(key: TenantKey) {
  const { id, name, role } = tenants[key];
  return { id, name, role };
}

export function json(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

export function sessionFor(key: TenantKey, n = 1): Session {
  return { status: "authenticated", access_token: `tok-${key}-${n}`, token_type: "bearer", expires_in: 900, tenant: choice(key) };
}

export interface FakeServer {
  handle: (request: Request) => Promise<Response>;
  calls: string[];
  /** Which tenant the shared refresh cookie belongs to (null: no session). */
  cookieTenant: TenantKey | null;
}

export function fakeServer(): FakeServer {
  let issued = 0;
  const server: FakeServer = {
    calls: [],
    cookieTenant: null,
    async handle(request) {
      const url = new URL(request.url);
      const route = `${request.method} ${url.pathname}`;
      server.calls.push(route);
      const bearer = request.headers.get("Authorization")?.replace("Bearer ", "");
      const tenantOfToken = bearer?.split("-")[1] as TenantKey | undefined;

      switch (route) {
        case "POST /auth/login":
          return json(200, {
            status: "select_tenant",
            selection_token: "sel-123",
            tenants: (Object.keys(tenants) as TenantKey[]).map(choice),
          });
        case "POST /auth/select-tenant": {
          const body = (await request.json()) as { tenant_id: string };
          const key = (Object.keys(tenants) as TenantKey[]).find((k) => tenants[k].id === body.tenant_id)!;
          server.cookieTenant = key;
          return json(200, sessionFor(key, ++issued));
        }
        case "GET /auth/tenants":
          if (!tenantOfToken) return json(401, { detail: "not authenticated" });
          return json(200, (Object.keys(tenants) as TenantKey[]).map(choice));
        case "POST /auth/switch-tenant": {
          if (!tenantOfToken) return json(401, { detail: "not authenticated" });
          const body = (await request.json()) as { tenant_id: string };
          const key = (Object.keys(tenants) as TenantKey[]).find((k) => tenants[k].id === body.tenant_id);
          if (!key) return json(403, { detail: "not a member of that tenant" });
          server.cookieTenant = key;
          return json(200, sessionFor(key, ++issued));
        }
        case "POST /auth/refresh":
          return server.cookieTenant ? json(200, sessionFor(server.cookieTenant, ++issued)) : json(401, { detail: "no session" });
        case "POST /auth/logout":
          server.cookieTenant = null;
          return new Response(null, { status: 204 });
        case "GET /auth/me":
          if (!tenantOfToken) return json(401, { detail: "not authenticated" });
          return json(200, {
            user_id: "11111111-0000-4000-8000-000000000000",
            email: "owner@example.com",
            email_verified: true,
            tenant: tenants[tenantOfToken],
          });
        default:
          return json(404, { detail: "not found" });
      }
    },
  };
  return server;
}

/** The real client stack (authFetch + refresher + openapi-fetch) wired to a fake server. */
export function clientStack(server: FakeServer, store: TokenStore = createTokenStore()) {
  const refresh: Refresh = createRefresher({
    apiUrl: API,
    store,
    fetch: (input, init) => server.handle(new Request(input, init)),
    sleep: async () => {},
  });
  const api = createClient<paths>({
    baseUrl: API,
    fetch: createAuthFetch({ apiUrl: API, store, refresh, fetch: server.handle }),
  });
  return { api, store, refresh };
}
