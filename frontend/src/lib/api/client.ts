/**
 * The typed API client: openapi-fetch over the generated `paths`, with a fetch
 * that adds the access token and recovers from an expired one.
 *
 * On a 401 from an endpoint that needs login, authFetch refreshes (single
 * flight, see refresh.ts) and repeats the request once with the new token. If
 * there is no session any more, it clears the token store; the session layer
 * then shows the signed-out state.
 */
import createClient from "openapi-fetch";

import { API_URL } from "./config";
import { ApiError, apiErrorFrom, networkError } from "./errors";
import { refreshSession, type Refresh } from "./refresh";
import { tokenStore, type TokenStore } from "./token-store";
import type { paths } from "./types";

/** Endpoints where a 401 means "wrong credentials or link", never "token expired". */
const NO_REFRESH = [
  "/auth/signup",
  "/auth/login",
  "/auth/select-tenant",
  "/auth/refresh",
  "/auth/logout",
  "/auth/verify-email",
  "/auth/forgot-password",
  "/auth/reset-password",
  "/public/",
];

/** The request's path relative to the API, e.g. "/auth/login" (also when the API lives under a prefix). */
function apiPath(url: string, apiUrl: string): string {
  const path = new URL(url).pathname;
  const prefix = new URL(apiUrl).pathname.replace(/\/+$/, "");
  return prefix && path.startsWith(prefix) ? path.slice(prefix.length) : path;
}

function needsLogin(url: string, apiUrl: string): boolean {
  const path = apiPath(url, apiUrl);
  return !NO_REFRESH.some((entry) => (entry.endsWith("/") ? path.startsWith(entry) : path === entry));
}

export interface AuthFetchOptions {
  apiUrl?: string;
  fetch?: (input: Request) => Promise<Response>;
  store?: TokenStore;
  refresh?: Refresh;
}

export function createAuthFetch(options: AuthFetchOptions = {}): (input: Request) => Promise<Response> {
  const apiUrl = options.apiUrl ?? API_URL;
  const store = options.store ?? tokenStore;
  const refresh = options.refresh ?? refreshSession;
  const send = options.fetch ?? ((request: Request) => fetch(request));

  async function sendWith(request: Request, token: string | undefined): Promise<Response> {
    const attempt = new Request(request, { credentials: "include" });
    if (token) attempt.headers.set("Authorization", `Bearer ${token}`);
    else attempt.headers.delete("Authorization");
    return send(attempt);
  }

  return async (request: Request) => {
    const original = request.clone(); // a body can be read once; keep a copy for the retry
    const used = store.get()?.token;
    const first = await sendWith(request, used);
    if (first.status !== 401 || !needsLogin(request.url, apiUrl)) return first;

    // Another request may have refreshed while this one was in flight.
    let token = store.get()?.token;
    if (!token || token === used) {
      const session = await refresh(); // throws ApiError on network trouble or a second 409
      if (!session) return first; // signed out; refresh() already cleared the store
      token = session.access_token;
    }
    return sendWith(original, token);
  };
}

export const api = createClient<paths>({ baseUrl: API_URL, fetch: createAuthFetch() });
export type Api = typeof api;

/**
 * Await an openapi-fetch call and return its data, or throw an ApiError.
 *     const me = await unwrap(api.GET("/auth/me"));
 */
export async function unwrap<D>(call: Promise<{ data?: D; error?: unknown; response: Response }>): Promise<D> {
  let result: { data?: D; error?: unknown; response: Response };
  try {
    result = await call;
  } catch (cause) {
    throw cause instanceof ApiError ? cause : networkError(cause);
  }
  if (!result.response.ok) throw apiErrorFrom(result.response.status, result.error, result.response.headers);
  return result.data as D;
}
