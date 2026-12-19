"use client";

import { DropdownMenu as RadixMenu } from "radix-ui";
import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

/**
 * A menu on Radix: arrow keys move, Enter picks, Esc closes and focus goes
 * back to the trigger. Used for the user menu (switch business, log out).
 */
export const DropdownMenu = RadixMenu.Root;
export const DropdownMenuTrigger = RadixMenu.Trigger;

export function DropdownMenuContent({
  children,
  align = "start",
  side = "bottom",
  className,
}: {
  children: ReactNode;
  align?: "start" | "center" | "end";
  side?: "top" | "bottom";
  className?: string;
}) {
  return (
    <RadixMenu.Portal>
      <RadixMenu.Content
        align={align}
        side={side}
        sideOffset={4}
        className={cn(
          "z-50 min-w-[14rem] rounded-md border border-rule bg-surface p-0.5 text-ink shadow-overlay",
          "animate-[hl-fade-in_120ms_var(--ease-out)]",
          className,
        )}
      >
        {children}
      </RadixMenu.Content>
    </RadixMenu.Portal>
  );
}

export function DropdownMenuItem({
  children,
  onSelect,
  disabled,
  tone,
}: {
  children: ReactNode;
  onSelect?: () => void;
  disabled?: boolean;
  tone?: "danger";
}) {
  return (
    <RadixMenu.Item
      onSelect={onSelect}
      disabled={disabled}
      className={cn(
        "flex min-h-4 cursor-pointer items-center gap-1 rounded-sm px-1 py-0.5 text-base outline-none select-none",
        "data-highlighted:bg-sunken data-disabled:cursor-not-allowed data-disabled:text-ink-muted",
        tone === "danger" && "text-danger",
      )}
    >
      {children}
    </RadixMenu.Item>
  );
}

export function DropdownMenuLabel({ children }: { children: ReactNode }) {
  return <RadixMenu.Label className="px-1 pt-0.5 pb-0.5 text-xs font-medium tracking-wide text-ink-muted uppercase">{children}</RadixMenu.Label>;
}

export function DropdownMenuSeparator() {
  return <RadixMenu.Separator className="my-0.5 h-px bg-rule" />;
}
