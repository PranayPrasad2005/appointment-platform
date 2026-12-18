import { describe, expect, it, vi } from "vitest";

import { json, sessionFor } from "@/test/fake-api";

import { ApiError } from "./errors";
import { createRefresher } from "./refresh";
import { createTokenStore } from "./token-store";

function setup(responses: (() => Response | Promise<Response>)[]) {
  const store = createTokenStore();
  const fetch = vi.fn(async () => {
    const next = responses.shift();
    if (!next) throw new Error("unexpected extra refresh");
    return next();
  });
  const sleep = vi.fn(async () => {});
  const refresh = createRefresher({ apiUrl: "http://api.test", fetch, store, sleep, retryDelayMs: 300 });
  return { store, fetch, sleep, refresh };
}

describe("refresh", () => {
  it("posts with credentials and stores the new token and tenant", async () => {
    const { store, fetch, refresh } = setup([() => json(200, sessionFor("A", 7))]);
    const session = await refresh();
    expect(session?.access_token).toBe("tok-A-7");
    expect(store.get()).toEqual({ token: "tok-A-7", tenantId: sessionFor("A").tenant.id });
    expect(fetch).toHaveBeenCalledWith("http://api.test/auth/refresh", { method: "POST", credentials: "include" });
  });

  it("is single flight: parallel callers share one request", async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    const { fetch, refresh } = setup([
      async () => {
        await gate;
        return json(200, sessionFor("A"));
      },
      () => json(200, sessionFor("A", 2)),
    ]);
    const all = Promise.all([refresh(), refresh(), refresh(), refresh(), refresh()]);
    release();
    const sessions = await all;
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(new Set(sessions.map((s) => s?.access_token))).toEqual(new Set(["tok-A-1"]));
    // Once settled, the next call is a new refresh.
    expect((await refresh())?.access_token).toBe("tok-A-2");
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("retries once after 409 refresh_in_progress, with a short wait", async () => {
    const { fetch, sleep, refresh, store } = setup([
      () => json(409, { code: "refresh_in_progress" }),
      () => json(200, sessionFor("A", 3)),
    ]);
    expect((await refresh())?.access_token).toBe("tok-A-3");
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(sleep).toHaveBeenCalledWith(300);
    expect(store.get()?.token).toBe("tok-A-3");
  });

  it("fails cleanly on a second 409, keeping any token it had", async () => {
    const { fetch, refresh, store } = setup([
      () => json(409, { code: "refresh_in_progress" }),
      () => json(409, { code: "refresh_in_progress" }),
    ]);
    store.set({ token: "old", tenantId: "t" });
    await expect(refresh()).rejects.toMatchObject({ code: "refresh_in_progress", status: 409 });
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(store.get()?.token).toBe("old"); // not a logout: another tab holds the session
  });

  it("returns null and clears the token when there is no session", async () => {
    const { refresh, store } = setup([() => json(401, { detail: "missing refresh token" })]);
    store.set({ token: "old", tenantId: "t" });
    expect(await refresh()).toBeNull();
    expect(store.get()).toBeNull();
  });

  it("turns a network failure into an ApiError", async () => {
    const { refresh } = setup([
      () => {
        throw new TypeError("Failed to fetch");
      },
    ]);
    const error = await refresh().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ code: "network_error", status: 0 });
  });
});
