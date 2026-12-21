import type { ReactNode } from "react";

import { PublicFrame } from "./public-frame";

/**
 * The page for an unknown slug and for one whose public booking is off. The
 * API answers both with the same 404, and this page is the same for both too,
 * so nobody can find out which businesses exist from it.
 */
export function Unavailable({ action }: { action?: ReactNode }) {
  return (
    <PublicFrame>
      <div className="flex flex-col gap-2 pt-4">
        <div aria-hidden="true" className="flex flex-col gap-1">
          <span className="h-px w-full bg-rule" />
          <span className="h-px w-3/4 bg-rule" />
          <span className="h-px w-1/2 bg-rule" />
        </div>
        <h1 className="font-display text-3xl text-ink">This booking page isn&rsquo;t available</h1>
        <p className="text-ink-muted">
          The link may be mistyped, or the business isn&rsquo;t taking online bookings right now. Check the link with the
          business, or contact them directly.
        </p>
        {action}
      </div>
    </PublicFrame>
  );
}

/** The API could not be reached or asked us to slow down. Not the same as "unavailable". */
export function Busy() {
  return (
    <PublicFrame>
      <div className="flex flex-col gap-2 pt-4">
        <h1 className="font-display text-3xl text-ink">We couldn&rsquo;t open this page just now</h1>
        <p className="text-ink-muted">Please wait a moment and reload the page.</p>
      </div>
    </PublicFrame>
  );
}
