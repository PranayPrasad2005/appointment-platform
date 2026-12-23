import { describe, expect, it, vi } from "vitest";

import { API, json, sessionFor } from "@/test/fake-api";

import { createAuthFetch, unwrap } from "./client";
import { createRefresher, type Refresh } from "./refresh";
import { createTokenStore } from "./token-store";

function request(path: string, init?: RequestInit) {
  return new Request(`${API}${path}`, init);
}

/** A server where only the token "fresh" works. */
function setup() {
  const store = createTokenStore();
  store.set({ token: "stale", tenantId: "t" });
  const send = vi.fn(async (req: Request) =>
    req.headers.get("Authorization") === "Bearer fresh" ? json(200, { ok: await req.text() }) : json(401, { detail: "expired" }),
  );
  let release!: () => void;
  const gate = new Promise<void>((resolve) => (release = resolve));
  const refresh = vi.fn<Refresh>(async () => {
    await gate;
    store.set({ token: "fresh", tenantId: "t" });
    return { ...sessionFor("A"), access_token: "fresh" };
  });
  const authFetch = createAuthFetch({ apiUrl: API, store, refresh, fetch: send });
  return { store, send, refresh, authFetch, release };
}

describe("authFetch", () => {
  it("sends the access token from memory and the cookie", async () => {
    const { authFetch, send, store } = setup();
    store.set({ token: "fresh", tenantId: "t" });
    expect((await authFetch(request("/staff"))).status).toBe(200);
    const sent = send.mock.calls[0]![0];
    expect(sent.headers.get("Authorization")).toBe("Bearer fresh");
    expect(sent.credentials).toBe("include");
  });

  it("five parallel 401s cause exactly one POST /auth/refresh, and every request is retried with the new token", async () => {
    const store = createTokenStore();
    store.set({ token: "stale", tenantId: "t" });
    const send = vi.fn(async (req: Request) =>
      req.headers.get("Authorization") === "Bearer tok-A-1" ? json(200, { ok: await req.text() }) : json(401, { detail: "expired" }),
    );
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    const refreshCalls = vi.fn(async () => {
      await gate; // hold the refresh open until all five 401s have arrived
      return json(200, sessionFor("A", 1));
    });
    const refresh = createRefresher({ apiUrl: API, store, fetch: refreshCalls });
    const authFetch = createAuthFetch({ apiUrl: API, store, refresh, fetch: send });

    const pending = [1, 2, 3, 4, 5].map((n) => authFetch(request(`/items/${n}`, { method: "POST", body: `body-${n}` })));
    await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(5));
    release();
    const responses = await Promise.all(pending);

    expect(refreshCalls).toHaveBeenCalledTimes(1);
    expect(responses.map((r) => r.status)).toEqual([200, 200, 200, 200, 200]);
    // Each retry carried its own original body.
    const bodies = await Promise.all(responses.map((r) => r.json()));
    expect(bodies.map((b: { ok: string }) => b.ok)).toEqual(["body-1", "body-2", "body-3", "body-4", "body-5"]);
    expect(send).toHaveBeenCalledTimes(10);
  });

  it("sends a request with its own Authorization header as it is, and never refreshes for it", async () => {
    const { authFetch, send, refresh, store } = setup();
    const response = await authFetch(request("/auth/businesses", { method: "POST", headers: { Authorization: "Bearer selection" } }));
    expect(response.status).toBe(401);
    expect(send).toHaveBeenCalledTimes(1);
    expect(send.mock.calls[0]![0].headers.get("Authorization")).toBe("Bearer selection");
    expect(send.mock.calls[0]![0].credentials).toBe("include"); // the server revokes the cookie sent along
    expect(refresh).not.toHaveBeenCalled();
    expect(store.get()?.token).toBe("stale");
  });

  it("does not refresh again when another request already got a new token", async () => {
    const { authFetch, refresh, store, send } = setup();
    send.mockImplementationOnce(async () => {
      store.set({ token: "fresh", tenantId: "t" }); // a parallel refresh finished meanwhile
      return json(401, { detail: "expired" });
    });
    expect((await authFetch(request("/staff"))).status).toBe(200);
    expect(refresh).not.toHaveBeenCalled();
  });

  it("returns the 401 when there is no session any more", async () => {
    const store = createTokenStore();
    store.set({ token: "stale", tenantId: "t" });
    const refresh = vi.fn<Refresh>(async () => {
      store.set(null);
      return null;
    });
    const authFetch = createAuthFetch({ apiUrl: API, store, refresh, fetch: async () => json(401, {}) });
    expect((await authFetch(request("/staff"))).status).toBe(401);
    expect(store.get()).toBeNull();
  });

  it.each(["/auth/login", "/auth/select-tenant", "/auth/refresh", "/auth/reset-password", "/public/some-salon/services"])(
    "never refreshes on a 401 from %s",
    async (path) => {
      const { authFetch, refresh } = setup();
      expect((await authFetch(request(path, { method: "POST" }))).status).toBe(401);
      expect(refresh).not.toHaveBeenCalled();
    },
  );

  it("does refresh for /auth/me and other endpoints that need login", async () => {
    const { authFetch, refresh, release } = setup();
    release();
    expect((await authFetch(request("/auth/me"))).status).toBe(200);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("works when the API is served under a path prefix", async () => {
    const store = createTokenStore();
    const refresh = vi.fn<Refresh>(async () => null);
    const authFetch = createAuthFetch({ apiUrl: "http://x.test/api", store, refresh, fetch: async () => json(401, {}) });
    await authFetch(new Request("http://x.test/api/auth/login", { method: "POST" }));
    expect(refresh).not.toHaveBeenCalled();
  });

  it("keeps the token out of every browser storage", async () => {
    const { authFetch, store, release } = setup();
    release();
    await authFetch(request("/staff"));
    expect(store.get()?.token).toBe("fresh");
    const everything = [
      JSON.stringify({ ...localStorage }),
      JSON.stringify({ ...sessionStorage }),
      document.cookie,
    ].join(" ");
    expect(everything).not.toContain("fresh");
    expect(everything).not.toContain("stale");
  });
});

describe("unwrap", () => {
  it("returns data or throws an ApiError built from the response", async () => {
    const ok = Promise.resolve({ data: { a: 1 }, response: json(200, { a: 1 }) });
    expect(await unwrap(ok)).toEqual({ a: 1 });
    const failed = Promise.resolve({ error: { detail: "nope", code: "slot_taken" }, response: json(409, {}) });
    await expect(unwrap(failed)).rejects.toMatchObject({ code: "slot_taken", status: 409, message: "Nope." });
    await expect(unwrap(Promise.reject(new TypeError("Failed to fetch")))).rejects.toMatchObject({ code: "network_error" });
  });
});
