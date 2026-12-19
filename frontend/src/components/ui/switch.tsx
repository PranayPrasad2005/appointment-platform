"use client";

import { Switch as RadixSwitch } from "radix-ui";
import type { Ref } from "react";

import { cn } from "@/lib/cn";

export interface SwitchProps {
  checked?: boolean;
  onCheckedChange?: (checked: boolean) => void;
  disabled?: boolean;
  id?: string;
  name?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: true;
  "aria-required"?: true;
  className?: string;
  ref?: Ref<HTMLButtonElement>;
}

/**
 * An on/off switch (role="switch"; Space toggles it). It takes FormField's
 * control props, so the label names it. With react-hook-form, use a Controller.
 */
export function Switch({ className, ref, ...props }: SwitchProps) {
  return (
    <RadixSwitch.Root
      ref={ref}
      className={cn(
        "group relative inline-flex h-3 w-6 shrink-0 cursor-pointer items-center rounded-full border border-rule-strong bg-sunken",
        "transition-[background-color,border-color] duration-150 ease-out hover:border-ink-muted",
        "data-[state=checked]:border-accent data-[state=checked]:bg-accent",
        "disabled:cursor-not-allowed disabled:opacity-60",
        className,
      )}
      {...props}
    >
      <RadixSwitch.Thumb
        className={cn(
          "block size-2 translate-x-0.5 rounded-full bg-ink-muted transition-transform duration-150 ease-out",
          "data-[state=checked]:translate-x-[26px] data-[state=checked]:bg-on-accent",
        )}
      />
    </RadixSwitch.Root>
  );
}
