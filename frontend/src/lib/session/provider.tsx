"use client";

/**
 * React access to the session controller and the TanStack Query client.
 *
 * In the browser there is one QueryClient and one controller per tab. On the
 * server (client components are pre-rendered there too) nothing is shared
 * between requests: each render gets its own QueryClient and the session is
 * simply "loading" until the browser takes over.
 */
import { isServer, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";

import { createAuthChannel } from "../api/broadcast";
import { api } from "../api/client";
import { refreshSession } from "../api/refresh";
import { tokenStore } from "../api/token-store";
import { createSessionController, type SessionController, type SessionState } from "./controller";

function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        // A 4xx will not fix itself; retry only network trouble and 5xx, once.
        retry: (failures, error) => failures < 1 && !(error as { status?: number }).status?.toString().startsWith("4"),
      },
    },
  });
}

let browserQueryClient: QueryClient | undefined;
let browserController: SessionController | undefined;

function getQueryClient(): QueryClient {
  if (isServer) return makeQueryClient();
  browserQueryClient ??= makeQueryClient();
  return browserQueryClient;
}

function getController(queryClient: QueryClient): SessionController | null {
  if (isServer) return null;
  browserController ??= createSessionController({
    api,
    store: tokenStore,
    refresh: refreshSession,
    queryClient,
    channel: createAuthChannel(),
  });
  return browserController;
}

const LOADING: SessionState = { status: "loading" };
const noop = () => () => {};
const SessionContext = createContext<SessionController | null>(null);
let restoreStarted = false;

export function AppProviders({ children }: { children: ReactNode }) {
  const [queryClient] = useState(getQueryClient);
  const controller = getController(queryClient);

  useEffect(() => {
    // Once per tab: pick up an existing session from the refresh cookie.
    if (!controller || restoreStarted) return;
    restoreStarted = true;
    void controller.restore();
  }, [controller]);

  return (
    <QueryClientProvider client={queryClient}>
      <SessionContext.Provider value={controller}>{children}</SessionContext.Provider>
    </QueryClientProvider>
  );
}

/** Supplies a controller directly; AppProviders uses it, and tests pass their own. */
export function SessionControllerProvider({ controller, children }: { controller: SessionController; children: ReactNode }) {
  return <SessionContext.Provider value={controller}>{children}</SessionContext.Provider>;
}

function browserOnly(): never {
  throw new Error("session actions run only in the browser");
}

/** Pages render on the server too, where there is no session: actions are only called from browser events. */
const serverController: SessionController = {
  getState: () => LOADING,
  subscribe: noop,
  restore: browserOnly,
  login: browserOnly,
  selectTenant: browserOnly,
  switchTenant: browserOnly,
  createBusiness: browserOnly,
  logout: browserOnly,
  acceptInvitationWithPassword: browserOnly,
  leaveBusiness: browserOnly,
  reloadMe: browserOnly,
  dispose: () => {},
};

export function useSessionController(): SessionController {
  return useContext(SessionContext) ?? serverController;
}

export function useSession(): SessionState {
  const controller = useContext(SessionContext);
  return useSyncExternalStore(
    controller ? controller.subscribe : noop,
    () => (controller ? controller.getState() : LOADING),
    () => LOADING,
  );
}
