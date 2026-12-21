"use client";

import { useEffect, useRef, type ReactNode } from "react";

/**
 * Each step's heading. When the customer moves to a step, focus lands here,
 * so a screen reader reads the new step and the next Tab goes to its first
 * choice. On first load focus stays where the browser put it.
 */
export function StepHeading({ focus, children }: { focus: boolean; children: ReactNode }) {
  const ref = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (focus) ref.current?.focus();
  }, [focus]);
  return (
    <h2 id="step-heading" ref={ref} tabIndex={-1} className="font-display text-2xl text-ink">
      {children}
    </h2>
  );
}

/** "← Back" in the same place on every step. */
export function BackButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex min-h-6 items-center gap-0.5 self-start rounded-md px-1 text-base text-accent hover:bg-sunken"
    >
      <span aria-hidden="true">←</span> Back
    </button>
  );
}
