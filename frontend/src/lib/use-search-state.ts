"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback } from "react";

/**
 * Read the query string and change parts of it without a new history entry
 * (`router.replace`, no scroll), so filters, the calendar view and an open
 * drawer survive a reload and can be shared as a link. Components using it sit
 * inside a <Suspense> boundary, as Next.js requires for useSearchParams.
 */
export function useSearchState() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();

  const replace = useCallback(
    (search: string) => router.replace(`${pathname}${search}`, { scroll: false }),
    [router, pathname],
  );

  const set = useCallback(
    (changes: Record<string, string | null | undefined>) => {
      const next = new URLSearchParams(params.toString());
      for (const [key, value] of Object.entries(changes)) {
        if (value) next.set(key, value);
        else next.delete(key);
      }
      const text = next.toString();
      replace(text ? `?${text}` : "");
    },
    [params, replace],
  );

  return { params, set, replace };
}
