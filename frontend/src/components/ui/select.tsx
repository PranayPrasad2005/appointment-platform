"use client";

import { Select as RadixSelect } from "radix-ui";
import type { Ref } from "react";

import { cn } from "@/lib/cn";

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface SelectProps {
  options: SelectOption[];
  value?: string | undefined;
  defaultValue?: string;
  onValueChange?: (value: string) => void;
  placeholder?: string;
  disabled?: boolean;
  name?: string;
  id?: string;
  required?: boolean;
  "aria-label"?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: true;
  "aria-required"?: true;
  className?: string;
  ref?: Ref<HTMLButtonElement>;
}

/**
 * A select on Radix: full keyboard support (arrows, type-ahead, Esc), and it
 * takes FormField's control props like any input. With react-hook-form, use
 * it inside a <Controller>.
 */
export function Select({ options, placeholder = "Choose…", className, ref, ...props }: SelectProps) {
  const {
    id,
    "aria-label": label,
    "aria-describedby": describedBy,
    "aria-invalid": invalid,
    "aria-required": ariaRequired,
    ...root
  } = props;
  return (
    <RadixSelect.Root {...root}>
      <RadixSelect.Trigger
        ref={ref}
        id={id}
        aria-label={label}
        aria-describedby={describedBy}
        aria-invalid={invalid}
        aria-required={ariaRequired}
        className={cn(
          "flex h-5 w-full min-w-0 items-center justify-between gap-1 rounded-md border border-rule-strong bg-surface px-1.5 text-left text-base text-ink",
          "transition-[border-color] duration-150 ease-out hover:border-ink-muted focus-visible:border-accent focus-visible:outline-offset-0",
          "data-placeholder:text-ink-muted disabled:cursor-not-allowed disabled:bg-sunken disabled:text-ink-muted",
          "aria-invalid:border-danger",
          className,
        )}
      >
        <RadixSelect.Value placeholder={placeholder} />
        <RadixSelect.Icon aria-hidden="true" className="text-ink-muted">
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
            <path d="M3 4.5 6 7.5 9 4.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </RadixSelect.Icon>
      </RadixSelect.Trigger>
      <RadixSelect.Portal>
        <RadixSelect.Content
          position="popper"
          sideOffset={4}
          className={cn(
            "z-50 max-h-(--radix-select-content-available-height) min-w-(--radix-select-trigger-width) overflow-hidden",
            "rounded-md border border-rule bg-surface text-ink shadow-overlay animate-[hl-rise_150ms_var(--ease-out)]",
          )}
        >
          <RadixSelect.Viewport className="p-0.5">
            {options.map((option) => (
              <RadixSelect.Item
                key={option.value}
                value={option.value}
                disabled={option.disabled ?? false}
                className={cn(
                  "relative flex h-4 cursor-default items-center rounded-sm pr-1.5 pl-3 text-base outline-none select-none",
                  "data-highlighted:bg-accent-soft data-disabled:text-ink-muted data-disabled:opacity-70",
                )}
              >
                <RadixSelect.ItemIndicator className="absolute left-1 inline-flex text-accent" aria-hidden="true">
                  <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
                    <path d="m2.5 6.5 2.5 2.5 4.5-6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </RadixSelect.ItemIndicator>
                <RadixSelect.ItemText>{option.label}</RadixSelect.ItemText>
              </RadixSelect.Item>
            ))}
          </RadixSelect.Viewport>
        </RadixSelect.Content>
      </RadixSelect.Portal>
    </RadixSelect.Root>
  );
}
