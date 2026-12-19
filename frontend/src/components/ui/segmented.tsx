"use client";

import type { KeyboardEvent } from "react";

import { cn } from "@/lib/cn";

/**
 * A small set of mutually exclusive choices shown side by side (Day | Week).
 * A radio group for screen readers: arrow keys move between options.
 */
export function Segmented<V extends string>({
  label,
  value,
  options,
  onChange,
  disabled,
}: {
  label: string;
  value: V;
  options: { value: V; label: string }[];
  onChange: (value: V) => void;
  disabled?: boolean;
}) {
  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const next = options[(index + step + options.length) % options.length]!;
    onChange(next.value);
    const group = event.currentTarget.parentElement;
    requestAnimationFrame(() => group?.querySelector<HTMLButtonElement>(`[data-value="${next.value}"]`)?.focus());
  }

  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-md border border-rule-strong bg-surface p-0.5">
      {options.map((option, index) => {
        const selected = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            role="radio"
            aria-checked={selected}
            data-value={option.value}
            tabIndex={selected ? 0 : -1}
            disabled={disabled}
            onClick={() => onChange(option.value)}
            onKeyDown={(event) => onKeyDown(event, index)}
            className={cn(
              "h-3.5 rounded-sm px-1.5 text-sm font-medium transition-colors duration-150",
              selected ? "bg-accent text-on-accent" : "text-ink-muted hover:bg-sunken hover:text-ink",
              "disabled:cursor-not-allowed disabled:opacity-60",
            )}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
