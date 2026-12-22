"use client";

import { useSyncExternalStore } from "react";

const never = () => () => {};

/**
 * False in the server's HTML and until React has taken the page over, then
 * true. A component first rendered in the browser gets true at once.
 */
export function useHydrated(): boolean {
  return useSyncExternalStore(never, () => true, () => false);
}
