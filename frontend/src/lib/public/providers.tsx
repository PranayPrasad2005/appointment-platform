"use client";

/**
 * The public pages' only provider: a TanStack Query client for availability
 * and the booking calls. No session controller, no token store, no refresh:
 * a customer is never signed in here (compare AppProviders in
 * src/lib/session/provider.tsx, used only under src/app/(app)).
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        // A 4xx will not fix itself; retry network trouble and 5xx once.
        retry: (failures, error) => failures < 1 && !(error as { status?: number }).status?.toString().startsWith("4"),
      },
    },
  });
}

export function PublicProviders({ children }: { children: ReactNode }) {
  const [client] = useState(makeQueryClient);
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}
