"use client";

import { Dialog as RadixDialog } from "radix-ui";
import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

/**
 * A side sheet for details (a booking, a customer): slides over the right edge
 * on wide screens and rises from the bottom on phones. It is a Radix dialog, so
 * focus moves in and is trapped, Esc closes it, and focus returns to the button
 * that opened it (the calendar block, the table row).
 */
export function Drawer({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <RadixDialog.Root open={open} onOpenChange={onOpenChange}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="fixed inset-0 z-40 bg-overlay animate-[hl-fade-in_150ms_var(--ease-out)]" />
        <RadixDialog.Content
          {...(description ? {} : { "aria-describedby": undefined })}
          className={cn(
            "fixed inset-x-0 bottom-0 z-50 flex max-h-[90dvh] flex-col rounded-t-md border border-rule bg-surface text-ink shadow-overlay",
            "animate-[hl-rise_180ms_var(--ease-out)] sm:inset-y-0 sm:right-0 sm:left-auto sm:max-h-none sm:w-full sm:max-w-[28rem] sm:rounded-none sm:border-y-0 sm:border-r-0",
          )}
        >
          <div className="flex items-start justify-between gap-2 border-b border-rule p-3">
            <div className="flex min-w-0 flex-col gap-0.5">
              <RadixDialog.Title className="font-display text-xl text-ink">{title}</RadixDialog.Title>
              {description && <RadixDialog.Description className="text-sm text-ink-muted">{description}</RadixDialog.Description>}
            </div>
            <RadixDialog.Close
              className="-mt-0.5 -mr-1 inline-flex size-4 shrink-0 items-center justify-center rounded-md text-ink-muted hover:bg-sunken hover:text-ink"
              aria-label="Close"
            >
              <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true">
                <path d="m3 3 8 8M11 3l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
            </RadixDialog.Close>
          </div>
          <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto p-3">{children}</div>
          {footer && <div className="flex flex-wrap gap-1 border-t border-rule p-3">{footer}</div>}
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}
