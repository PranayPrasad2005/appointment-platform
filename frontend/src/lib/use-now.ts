"use client";

import { useEffect, useState } from "react";

/**
 * The current time, updated every `everyMs` (30 seconds by default), so the
 * calendar's now-line moves and "Mark completed" appears once a booking has
 * started, without a reload.
 */
export function useNow(everyMs = 30_000): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), everyMs);
    return () => clearInterval(timer);
  }, [everyMs]);
  return now;
}
