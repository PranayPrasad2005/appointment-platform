/**
 * A stand-in for next/navigation in component tests, with a real address the
 * screens can read and change:
 *
 *     vi.mock("next/navigation", async () => (await import("@/test/navigation")).navigationModule);
 *     beforeEach(() => setUrl("/dashboard/calendar?view=day"));
 *     expect(currentUrl().searchParams.get("booking")).toBe(id);
 */
import { useMemo, useSyncExternalStore } from "react";
import { vi } from "vitest";

let url = new URL("http://app.test/dashboard");
const listeners = new Set<() => void>();

export function setUrl(path: string) {
  url = new URL(path, "http://app.test");
  listeners.forEach((listener) => listener());
}

export function currentUrl(): URL {
  return url;
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export const router = {
  push: vi.fn((href: string) => setUrl(href)),
  replace: vi.fn((href: string) => setUrl(href)),
  back: vi.fn(),
  forward: vi.fn(),
  refresh: vi.fn(),
  prefetch: vi.fn(),
};

export const navigationModule = {
  useRouter: () => router,
  usePathname: () => useSyncExternalStore(subscribe, () => url.pathname),
  useSearchParams: () => {
    const search = useSyncExternalStore(subscribe, () => url.search);
    return useMemo(() => new URLSearchParams(search), [search]);
  },
};
