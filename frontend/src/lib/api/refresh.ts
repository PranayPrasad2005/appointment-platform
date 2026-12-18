/**
 * Getting a new access token from the HttpOnly refresh cookie.
 *
 * Single flight: however many callers ask at once (five requests that all got
 * a 401, or React running an effect twice), only one POST /auth/refresh goes
 * out and every caller gets its result. That matters because each refresh
 * rotates the cookie; parallel refreshes from one tab would trip the backend's
 * reuse detection.
 *
 * 409 refresh_in_progress: another tab of this browser rotated the shared
 * cookie moments ago. Its response is setting the new cookie, so wait briefly
 * and try once more with that cookie. A second 409 is an error, not a logout.
 */
import { API_URL } from "./config";
import { ApiError, apiErrorFromResponse, networkError } from "./errors";
import { tokenStore, type TokenStore } from "./token-store";
import type { Session } from "./types";

export interface RefresherOptions {
  apiUrl?: string;
  fetch?: typeof fetch;
  store?: TokenStore;
  retryDelayMs?: number;
  sleep?: (ms: number) => Promise<void>;
}

/** Resolves to the new session, or null when there is none (401: cookie missing, expired or revoked). */
export type Refresh = () => Promise<Session | null>;

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

export function createRefresher(options: RefresherOptions = {}): Refresh {
  const apiUrl = options.apiUrl ?? API_URL;
  const store = options.store ?? tokenStore;
  const retryDelayMs = options.retryDelayMs ?? 300;
  const sleep = options.sleep ?? defaultSleep;
  const doFetch = options.fetch ?? ((input, init) => fetch(input, init));
  let inflight: Promise<Session | null> | null = null;

  async function attempt(): Promise<Response> {
    try {
      return await doFetch(`${apiUrl}/auth/refresh`, { method: "POST", credentials: "include" });
    } catch (cause) {
      throw networkError(cause);
    }
  }

  async function run(): Promise<Session | null> {
    for (let tries = 1; ; tries++) {
      const response = await attempt();
      if (response.ok) {
        const session = (await response.json()) as Session;
        store.set({ token: session.access_token, tenantId: session.tenant.id });
        return session;
      }
      if (response.status === 401) {
        store.set(null);
        return null;
      }
      const error = await apiErrorFromResponse(response);
      if (error.code === "refresh_in_progress" && tries === 1) {
        await sleep(retryDelayMs);
        continue;
      }
      throw error;
    }
  }

  return () => {
    inflight ??= run().finally(() => {
      inflight = null;
    });
    return inflight;
  };
}

export const refreshSession: Refresh = createRefresher();

export function isRefreshInProgress(error: unknown): boolean {
  return error instanceof ApiError && error.code === "refresh_in_progress";
}
