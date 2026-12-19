"use client";

import { cn } from "@/lib/cn";

/**
 * Shortcut values under a number field ("15 · 30 · 45 · 60 min"). The field
 * stays the real control; these only fill it in. aria-pressed tells screen
 * readers which preset matches the current value.
 */
export function Presets({
  label,
  values,
  current,
  onPick,
  format = String,
  disabled,
}: {
  label: string;
  values: readonly number[];
  current: number | undefined;
  onPick: (value: number) => void;
  format?: (value: number) => string;
  disabled?: boolean;
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap gap-0.5">
      {values.map((value) => {
        const selected = current === value;
        return (
          <button
            key={value}
            type="button"
            aria-pressed={selected}
            disabled={disabled}
            onClick={() => onPick(value)}
            className={cn(
              "tabular h-3 rounded-sm border px-1 text-sm transition-colors duration-150",
              selected ? "border-accent bg-accent-soft text-ink" : "border-rule text-ink-muted hover:border-rule-strong hover:text-ink",
              "disabled:cursor-not-allowed disabled:opacity-60",
            )}
          >
            {format(value)}
          </button>
        );
      })}
    </div>
  );
}
