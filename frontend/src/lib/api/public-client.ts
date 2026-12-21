/**
 * The API client for the public booking pages (/book/...): no login, no
 * session. Unlike `api` (client.ts) it has no token store, never refreshes
 * and sends no cookies, so a customer's browser never runs session code and
 * the refresh cookie (path /auth) is never involved.
 *
 * `fetch` is looked up on each call, so tests can stub the global.
 */
import createClient from "openapi-fetch";

import { API_URL } from "./config";
import type { paths } from "./types";

export const publicApi = createClient<paths>({
  baseUrl: API_URL,
  credentials: "omit",
  fetch: (request: Request) => fetch(request),
});

export type PublicApi = typeof publicApi;
