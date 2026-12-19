"use client";

import { Checkbox as RadixCheckbox } from "radix-ui";
import { useId, type ReactNode } from "react";

import { cn } from "@/lib/cn";

export interface CheckboxProps {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  label: ReactNode;
  hint?: ReactNode;
  disabled?: boolean;
  className?: string;
}

/** A checkbox with its own label (the whole row is clickable). */
export function Checkbox({ checked, onCheckedChange, label, hint, disabled, className }: CheckboxProps) {
  const id = useId();
  return (
    <div className={cn("flex items-start gap-1", className)}>
      <RadixCheckbox.Root
        id={id}
        checked={checked}
        onCheckedChange={(value) => onCheckedChange(value === true)}
        disabled={disabled}
        aria-describedby={hint ? `${id}-hint` : undefined}
        className={cn(
          "mt-0.5 inline-flex size-2.5 shrink-0 items-center justify-center rounded-sm border border-rule-strong bg-surface",
          "transition-[background-color,border-color] duration-150 ease-out hover:border-ink-muted",
          "data-[state=checked]:border-accent data-[state=checked]:bg-accent data-[state=checked]:text-on-accent",
          "disabled:cursor-not-allowed disabled:opacity-60",
        )}
      >
        <RadixCheckbox.Indicator>
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true">
            <path d="m2.5 6.5 2.25 2L9.5 3.5" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </RadixCheckbox.Indicator>
      </RadixCheckbox.Root>
      <div className="flex flex-col">
        <label htmlFor={id} className={cn("cursor-pointer text-base text-ink", disabled && "cursor-not-allowed text-ink-muted")}>
          {label}
        </label>
        {hint && (
          <span id={`${id}-hint`} className="text-sm text-ink-muted">
            {hint}
          </span>
        )}
      </div>
    </div>
  );
}

/** A group of checkboxes under one legend (a fieldset), e.g. the services a staff member performs. */
export function CheckboxGroup({
  legend,
  hint,
  error,
  children,
  className,
}: {
  legend: ReactNode;
  hint?: ReactNode;
  error?: string | undefined;
  children: ReactNode;
  className?: string;
}) {
  const id = useId();
  return (
    <fieldset
      className={cn("flex flex-col gap-1", className)}
      aria-describedby={[hint ? `${id}-hint` : "", error ? `${id}-error` : ""].filter(Boolean).join(" ") || undefined}
    >
      <legend className="mb-0.5 text-sm font-medium text-ink">{legend}</legend>
      {hint && (
        <p id={`${id}-hint`} className="-mt-0.5 text-sm text-ink-muted">
          {hint}
        </p>
      )}
      {children}
      {error && (
        <p id={`${id}-error`} className="text-sm text-danger">
          {error}
        </p>
      )}
    </fieldset>
  );
}
