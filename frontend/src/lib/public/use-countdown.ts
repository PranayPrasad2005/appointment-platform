"use client";

import { useEffect, useState } from "react";

/**
 * Seconds left until `until` (a Date.now() value), ticking every second, 0
 * when it has passed or there is none. For "Try again in N seconds" after a
 * 429, with the button disabled until it reaches 0.
 */
export function useCountdown(until: number | null): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (until === null) return;
    const tick = () => setNow(Date.now());
    const first = setTimeout(tick, 0); // catch up at once: `now` may be from long before `until` was set
    const timer = setInterval(tick, 1000);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [until]);
  return until === null ? 0 : Math.max(0, Math.ceil((until - now) / 1000));
}
