/**
 * The session: who is signed in, to which business, and the rules that keep
 * one business's data from ever showing in another's session.
 *
 * Plain TypeScript (no React), so the tests drive it directly. The React
 * provider (provider.tsx) only renders its state.
 *
 * Rules:
 * - Any new session (login, choosing a business, a refresh that comes back
 *   for another business) clears the whole TanStack Query cache before the
 *   new data loads. Cached rows are never shown under the wrong business.
 * - Logout clears the token and cache, then tells the other tabs, which do
 *   the same and go to /login.
 * - Switching business while signed in (switchTenant) is a new session too:
 *   the server revokes the old refresh token and issues one for the chosen
 *   business, and the cache is cleared exactly as after a login.
 * - Creating a business (createBusiness) is a new session in that business,
 *   with the same steps.
 * - The selection token for "choose business", and for creating one when the
 *   user has none, stays in memory only; a reload loses it and the user logs
 *   in again.
 */
import type { QueryClient } from "@tanstack/react-query";

import type { AuthChannel, AuthMessage } from "../api/broadcast";
import { unwrap, type Api } from "../api/client";
import { ApiError } from "../api/errors";
import type { Refresh } from "../api/refresh";
import type { TokenState, TokenStore } from "../api/token-store";
import type { Me, Session, TenantChoice } from "../api/types";

export type SessionState =
  | { status: "loading" }
  /** `expired`: the time to create a first business ran out; /login says so. */
  | { status: "signed-out"; expired?: true }
  | { status: "choosing"; selectionToken: string; tenants: TenantChoice[] }
  /** The password was right, but the user belongs to no business. Not a session. */
  | { status: "no-business"; selectionToken: string }
  | { status: "signed-in"; me: Me };

export type LoginResult = "signed-in" | "choose-business" | "no-business";

export interface SessionControllerDeps {
  api: Api;
  store: TokenStore;
  refresh: Refresh;
  queryClient: QueryClient;
  channel: AuthChannel;
}

export interface SessionController {
  getState(): SessionState;
  subscribe(listener: (state: SessionState) => void): () => void;
  /** On page load: get a token from the refresh cookie, if there is a session. */
  restore(): Promise<void>;
  login(email: string, password: string): Promise<LoginResult>;
  selectTenant(tenantId: string): Promise<void>;
  /** While signed in: move this session to another of the user's businesses. */
  switchTenant(tenantId: string): Promise<void>;
  /** Create a business and move to it: while signed in, or after a login that found no business. */
  createBusiness(name: string): Promise<void>;
  logout(): Promise<void>;
  /**
   * From an invitation: log in as the invited address and join, in one request.
   * `onAccepted` runs once the server has agreed, before the session loads.
   */
  acceptInvitationWithPassword(token: string, password: string, onAccepted: () => void): Promise<void>;
  /** Leave the current business. Ends signed out, in every tab. Throws, still signed in, if refused. */
  leaveBusiness(): Promise<void>;
  /** Re-reads /auth/me, e.g. after the email address was verified. */
  reloadMe(): Promise<void>;
  dispose(): void;
}

export function createSessionController(deps: SessionControllerDeps): SessionController {
  const { api, store, refresh, queryClient, channel } = deps;
  let state: SessionState = { status: "loading" };
  const listeners = new Set<(state: SessionState) => void>();
  let meRequest = 0; // only the latest /auth/me answer may set the state

  function setState(next: SessionState) {
    state = next;
    for (const listener of listeners) listener(state);
  }

  function currentTenantId(): string | undefined {
    return state.status === "signed-in" ? state.me.tenant.id : undefined;
  }

  async function loadMe() {
    const request = ++meRequest;
    const me = await unwrap(api.GET("/auth/me"));
    if (request === meRequest && store.get()) setState({ status: "signed-in", me });
  }

  function signedOutLocally() {
    meRequest++; // drop any /auth/me still in flight
    queryClient.clear();
    if (store.get()) store.set(null); // the store listener below then sets the state
    else if (state.status !== "signed-out") setState({ status: "signed-out" });
  }

  /** A new session from login or select-tenant: new token, empty cache, fresh /auth/me. */
  async function adopt(session: Session) {
    queryClient.clear();
    setState({ status: "loading" }); // so the store listener does not load /auth/me a second time
    store.set({ token: session.access_token, tenantId: session.tenant.id });
    channel.post({ type: "session-changed", tenantId: session.tenant.id });
    await loadMe();
  }

  // Token changes from anywhere: a refresh (authFetch, restore) or a sign-out.
  const unsubscribeStore = store.subscribe((next: TokenState | null, previous: TokenState | null) => {
    if (!next) {
      queryClient.clear();
      if (state.status !== "signed-out") setState({ status: "signed-out" });
      return;
    }
    const shown = currentTenantId();
    if (previous && shown && next.tenantId !== shown) {
      // A refresh came back for another business (another tab switched): drop
      // everything cached for the old one and load who we are now.
      queryClient.clear();
      void loadMe().catch(() => signedOutLocally());
    }
  });

  const unsubscribeChannel = channel.subscribe((message: AuthMessage) => {
    if (message.type === "logout") {
      signedOutLocally();
      return;
    }
    // Another tab signed in or switched business; the shared refresh cookie now
    // belongs to that session.
    if (state.status === "signed-out") {
      void restoreQuietly();
    } else if (message.tenantId !== currentTenantId()) {
      queryClient.clear();
      void restoreQuietly();
    }
  });

  async function restoreQuietly() {
    await restore();
  }

  /** Never throws: no session, or no answer from the API, both end signed out. */
  async function restore() {
    try {
      const session = await refresh();
      if (!session) {
        signedOutLocally();
        return;
      }
      await loadMe();
    } catch {
      signedOutLocally();
    }
  }

  async function logout() {
    try {
      await unwrap(api.POST("/auth/logout"));
    } catch {
      // Signed out here either way; the server-side token expires on its own.
    } finally {
      signedOutLocally();
      channel.post({ type: "logout" });
    }
  }

  return {
    getState: () => state,
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    restore,
    async login(email, password) {
      const result = await unwrap(api.POST("/auth/login", { body: { email, password } }));
      if (result.status === "select_tenant") {
        queryClient.clear();
        setState({ status: "choosing", selectionToken: result.selection_token, tenants: result.tenants });
        return "choose-business";
      }
      if (result.status === "no_business") {
        queryClient.clear();
        setState({ status: "no-business", selectionToken: result.selection_token });
        return "no-business";
      }
      await adopt(result);
      return "signed-in";
    },
    async selectTenant(tenantId) {
      if (state.status !== "choosing") throw new Error("no business to choose: log in first");
      const session = await unwrap(
        api.POST("/auth/select-tenant", { body: { selection_token: state.selectionToken, tenant_id: tenantId } }),
      );
      await adopt(session);
    },
    async switchTenant(tenantId) {
      if (state.status !== "signed-in") throw new Error("not signed in");
      const session = await unwrap(api.POST("/auth/switch-tenant", { body: { tenant_id: tenantId } }));
      await adopt(session); // new token, empty cache, broadcast to the other tabs, fresh /auth/me
    },
    async createBusiness(name) {
      if (state.status !== "signed-in" && state.status !== "no-business") throw new Error("log in first");
      const selectionToken = state.status === "no-business" ? state.selectionToken : undefined;
      let session: Session;
      try {
        session = await unwrap(
          api.POST("/auth/businesses", {
            body: { name },
            ...(selectionToken ? { headers: { Authorization: `Bearer ${selectionToken}` } } : {}),
          }),
        );
      } catch (error) {
        // Only if nothing changed meanwhile: another tab may have signed this one in.
        const waiting = state.status === "no-business" && state.selectionToken === selectionToken;
        if (waiting && error instanceof ApiError && error.status === 401) setState({ status: "signed-out", expired: true });
        throw error;
      }
      await adopt(session);
    },
    logout,
    async acceptInvitationWithPassword(token, password, onAccepted) {
      const session = await unwrap(api.POST("/auth/invitations/accept-login", { body: { token, password } }));
      onAccepted();
      await adopt(session);
    },
    async leaveBusiness() {
      await unwrap(api.POST("/members/leave"));
      await logout(); // the server already ended the session; this drops the cookie, cache and other tabs
    },
    reloadMe: loadMe,
    dispose() {
      unsubscribeStore();
      unsubscribeChannel();
      listeners.clear();
    },
  };
}
