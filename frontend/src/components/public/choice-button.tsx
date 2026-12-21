"use client";

import type { ButtonHTMLAttributes, ReactNode, Ref } from "react";

import { cn } from "@/lib/cn";

/**
 * A large, full-width choice (a service, a person): at least 56px tall, the
 * whole row is the target. `selected` marks the current choice when the
 * customer comes back to this step.
 */
export function ChoiceButton({
  selected = false,
  title,
  detail,
  aside,
  className,
  ref,
  ...props
}: Omit<ButtonHTMLAttributes<HTMLButtonElement>, "title"> & {
  selected?: boolean;
  title: ReactNode;
  detail?: ReactNode;
  aside?: ReactNode;
  ref?: Ref<HTMLButtonElement>;
}) {
  return (
    <button
      type="button"
      ref={ref}
      aria-pressed={selected}
      className={cn(
        "flex min-h-7 w-full items-center gap-2 rounded-md border px-2 py-1.5 text-left",
        "transition-[background-color,border-color] duration-150 ease-out",
        selected ? "border-accent bg-accent-soft" : "border-rule-strong bg-surface hover:bg-sunken",
        className,
      )}
      {...props}
    >
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="text-base font-medium text-ink [overflow-wrap:anywhere]">{title}</span>
        {detail && <span className="text-sm text-ink-muted">{detail}</span>}
      </span>
      {aside && <span className="tabular shrink-0 text-base text-ink">{aside}</span>}
    </button>
  );
}
