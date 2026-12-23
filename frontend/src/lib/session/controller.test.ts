// @vitest-environment node
import { QueryClient } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createAuthChannel, type AuthChannel } from "@/lib/api/broadcast";
import { clientStack, fakeServer, json, sessionFor, tenants, type FakeServer } from "@/test/fake-api";

import { createSessionController, type SessionController } from "./controller";

const opened: { controller: SessionController; channel: AuthChannel }[] = [];

/** One browser tab: its own token store, query cache and controller, sharing `server` (the cookie). */
function tab(server: FakeServer, channelName: string) {
  const { api, store, refresh } = clientStack(server);
  const queryClient = new QueryClient();
  const channel = createAuthChannel(channelName);
  const controller = createSessionController({ api, store, refresh, queryClient, channel });
  opened.push({ controller, channel });
  return { controller, store, queryClient };
}

afterEach(() => {
  for (const { controller, channel } of opened.splice(0)) {
    controller.dispose();
    channel.close();
  }
});

const uniqueChannel = () => `test-${Math.random()}`;

async function signInTo(t: ReturnType<typeof tab>, key: keyof typeof tenants) {
  expect(await t.controller.login("owner@example.com", "a long password")).toBe("choose-business");
  await t.controller.selectTenant(tenants[key].id);
}

describe("session controller", () => {
  it("logs in through choose-business and loads /auth/me for the chosen business", async () => {
    const t = tab(fakeServer(), uniqueChannel());
    expect(await t.controller.login("owner@example.com", "a long password")).toBe("choose-business");
    const choosing = t.controller.getState();
    expect(choosing.status).toBe("choosing");
    if (choosing.status === "choosing") expect(choosing.tenants.map((x) => x.name)).toEqual(["Asha Salon", "Bloom Clinic"]);
    await t.controller.selectTenant(tenants.B.id);
    const state = t.controller.getState();
    expect(state.status).toBe("signed-in");
    if (state.status === "signed-in") expect(state.me.tenant).toMatchObject({ id: tenants.B.id, slug: tenants.B.slug });
  });

  it("clears every cached query when switching from business A to business B", async () => {
    const t = tab(fakeServer(), uniqueChannel());
    await signInTo(t, "A");
    t.queryClient.setQueryData(["tenant", tenants.A.id, "customers"], [{ name: "Priya (customer of A)" }]);
    t.queryClient.setQueryData(["unscoped-by-mistake"], { secret: "A's data" });

    await signInTo(t, "B");

    expect(t.queryClient.getQueryData(["tenant", tenants.A.id, "customers"])).toBeUndefined();
    expect(t.queryClient.getQueryData(["unscoped-by-mistake"])).toBeUndefined();
    expect(t.queryClient.getQueryCache().getAll()).toHaveLength(0);
    const state = t.controller.getState();
    expect(state.status === "signed-in" && state.me.tenant.id).toBe(tenants.B.id);
  });

  it("switchTenant moves a signed-in session to another business, clears the cache and tells other tabs", async () => {
    const server = fakeServer();
    const name = uniqueChannel();
    const here = tab(server, name);
    const other = tab(server, name);
    await signInTo(here, "A");
    await other.controller.restore();
    here.queryClient.setQueryData(["tenant", tenants.A.id, "services"], ["Haircut"]);
    other.queryClient.setQueryData(["tenant", tenants.A.id, "services"], ["Haircut"]);

    await here.controller.switchTenant(tenants.B.id);

    expect(server.calls).toContain("POST /auth/switch-tenant");
    expect(here.store.get()?.tenantId).toBe(tenants.B.id);
    expect(here.queryClient.getQueryCache().getAll()).toHaveLength(0);
    const state = here.controller.getState();
    expect(state.status === "signed-in" && state.me.tenant.id).toBe(tenants.B.id);
    await vi.waitFor(() => {
      const otherState = other.controller.getState();
      expect(otherState.status === "signed-in" && otherState.me.tenant.id).toBe(tenants.B.id);
    });
    expect(other.queryClient.getQueryData(["tenant", tenants.A.id, "services"])).toBeUndefined();
  });

  it("a refused switch keeps the current session and cache", async () => {
    const t = tab(fakeServer(), uniqueChannel());
    await signInTo(t, "A");
    t.queryClient.setQueryData(["tenant", tenants.A.id, "services"], ["Haircut"]);
    await expect(t.controller.switchTenant("cccccccc-0000-4000-8000-000000000003")).rejects.toMatchObject({ status: 403 });
    const state = t.controller.getState();
    expect(state.status === "signed-in" && state.me.tenant.id).toBe(tenants.A.id);
    expect(t.queryClient.getQueryData(["tenant", tenants.A.id, "services"])).toEqual(["Haircut"]);
  });

  it("clears the cache when a refresh comes back for another business (another tab switched)", async () => {
    const server = fakeServer();
    const t = tab(server, uniqueChannel());
    await signInTo(t, "A");
    t.queryClient.setQueryData(["tenant", tenants.A.id, "bookings"], ["A's bookings"]);

    server.cookieTenant = "B"; // the shared cookie now belongs to B
    await clientStack(server, t.store).refresh(); // e.g. authFetch refreshing after a 401

    await vi.waitFor(() => {
      const state = t.controller.getState();
      expect(state.status === "signed-in" && state.me.tenant.id).toBe(tenants.B.id);
    });
    expect(t.queryClient.getQueryData(["tenant", tenants.A.id, "bookings"])).toBeUndefined();
  });

  it("logout revokes the cookie, clears token and cache, and ends signed out", async () => {
    const server = fakeServer();
    const t = tab(server, uniqueChannel());
    await signInTo(t, "A");
    t.queryClient.setQueryData(["tenant", tenants.A.id, "services"], ["Haircut"]);

    await t.controller.logout();

    expect(server.calls).toContain("POST /auth/logout");
    expect(server.cookieTenant).toBeNull();
    expect(t.store.get()).toBeNull();
    expect(t.queryClient.getQueryCache().getAll()).toHaveLength(0);
    expect(t.controller.getState()).toEqual({ status: "signed-out" });
  });

  it("logout still signs out locally when the API cannot be reached", async () => {
    const server = fakeServer();
    const t = tab(server, uniqueChannel());
    await signInTo(t, "A");
    server.handle = async () => {
      throw new TypeError("Failed to fetch");
    };
    await t.controller.logout();
    expect(t.store.get()).toBeNull();
    expect(t.controller.getState()).toEqual({ status: "signed-out" });
  });

  it("logout in one tab signs out the other tabs: token and cache cleared", async () => {
    const server = fakeServer();
    const name = uniqueChannel();
    const first = tab(server, name);
    const second = tab(server, name);
    await signInTo(first, "A");
    await second.controller.restore(); // the second tab picks up the shared cookie
    expect(second.controller.getState().status).toBe("signed-in");
    second.queryClient.setQueryData(["tenant", tenants.A.id, "customers"], ["Priya"]);

    await first.controller.logout();

    await vi.waitFor(() => expect(second.controller.getState()).toEqual({ status: "signed-out" }));
    expect(second.store.get()).toBeNull();
    expect(second.queryClient.getQueryCache().getAll()).toHaveLength(0);
  });

  it("a business switch in one tab clears the other tab's cache and moves it to the new business", async () => {
    const server = fakeServer();
    const name = uniqueChannel();
    const first = tab(server, name);
    const second = tab(server, name);
    await signInTo(first, "A");
    await second.controller.restore();
    second.queryClient.setQueryData(["tenant", tenants.A.id, "customers"], ["Priya"]);

    await signInTo(first, "B");

    await vi.waitFor(() => {
      const state = second.controller.getState();
      expect(state.status === "signed-in" && state.me.tenant.id).toBe(tenants.B.id);
    });
    expect(second.queryClient.getQueryData(["tenant", tenants.A.id, "customers"])).toBeUndefined();
  });

  it("a removed member is signed out, with the cache cleared, at the next request", async () => {
    const server = fakeServer();
    const t = tab(server, uniqueChannel());
    await signInTo(t, "A");
    t.queryClient.setQueryData(["tenant", tenants.A.id, "customers"], ["Priya"]);
    // Removal: the API refuses the unexpired access token, and the refresh token is gone.
    const handle = server.handle;
    server.handle = async (request) =>
      new URL(request.url).pathname === "/services" ? json(401, { detail: "no longer a member of this tenant" }) : handle(request);
    server.cookieTenant = null;

    const { api } = clientStack(server, t.store);
    expect((await api.GET("/services")).response.status).toBe(401);

    expect(t.store.get()).toBeNull();
    expect(t.queryClient.getQueryCache().getAll()).toHaveLength(0);
    expect(t.controller.getState()).toEqual({ status: "signed-out" });
  });

  it("accepting an invitation with the password starts a session in that business, with an empty cache", async () => {
    const server = fakeServer();
    const handle = server.handle;
    let sent: unknown;
    server.handle = async (request) => {
      if (new URL(request.url).pathname !== "/auth/invitations/accept-login") return handle(request);
      sent = await request.json();
      server.cookieTenant = "B";
      return json(200, sessionFor("B"));
    };
    const t = tab(server, uniqueChannel());
    t.queryClient.setQueryData(["left over"], "x");
    const accepted = vi.fn();
    await t.controller.acceptInvitationWithPassword("tok", "a long password", accepted);
    expect(sent).toEqual({ token: "tok", password: "a long password" });
    expect(accepted).toHaveBeenCalledOnce();
    expect(t.queryClient.getQueryCache().getAll()).toHaveLength(0);
    const state = t.controller.getState();
    expect(state.status === "signed-in" && state.me.tenant.id).toBe(tenants.B.id);
  });

  it("a wrong password for an invitation is not sent twice and does not touch the session", async () => {
    const server = fakeServer();
    const handle = server.handle;
    let tries = 0;
    server.handle = async (request) => {
      if (new URL(request.url).pathname !== "/auth/invitations/accept-login") return handle(request);
      tries++;
      return json(403, { detail: "that password is not right", code: "wrong_password" });
    };
    const t = tab(server, uniqueChannel());
    const accepted = vi.fn();
    await expect(t.controller.acceptInvitationWithPassword("tok", "nope", accepted)).rejects.toMatchObject({ code: "wrong_password" });
    expect(tries).toBe(1);
    expect(accepted).not.toHaveBeenCalled();
    expect(server.calls).not.toContain("POST /auth/refresh");
  });

  it("leaving a business signs out every tab; a refusal keeps the session", async () => {
    const server = fakeServer();
    const handle = server.handle;
    let answer = json(409, { detail: "a business needs an owner", code: "last_owner" });
    server.handle = async (request) => (new URL(request.url).pathname === "/members/leave" ? answer : handle(request));
    const name = uniqueChannel();
    const first = tab(server, name);
    const second = tab(server, name);
    await signInTo(first, "A");
    await second.controller.restore();

    await expect(first.controller.leaveBusiness()).rejects.toMatchObject({ code: "last_owner" });
    expect(first.controller.getState().status).toBe("signed-in");

    answer = new Response(null, { status: 204 });
    await first.controller.leaveBusiness();
    expect(first.controller.getState()).toEqual({ status: "signed-out" });
    await vi.waitFor(() => expect(second.controller.getState()).toEqual({ status: "signed-out" }));
  });

  it("restore ends signed out when there is no session, or no answer", async () => {
    const server = fakeServer();
    const t = tab(server, uniqueChannel());
    await t.controller.restore();
    expect(t.controller.getState()).toEqual({ status: "signed-out" });

    const offline = fakeServer();
    offline.handle = async () => {
      throw new TypeError("Failed to fetch");
    };
    const u = tab(offline, uniqueChannel());
    await u.controller.restore();
    expect(u.controller.getState()).toEqual({ status: "signed-out" });
  });

  it("ignores messages on the channel that are not auth messages", async () => {
    const name = uniqueChannel();
    const t = tab(fakeServer(), name);
    await signInTo(t, "A");
    const stranger = new BroadcastChannel(name);
    stranger.postMessage({ type: "logout-everyone-please", evil: true });
    stranger.postMessage("logout");
    await new Promise((resolve) => setTimeout(resolve, 20));
    stranger.close();
    expect(t.controller.getState().status).toBe("signed-in");
  });
});
