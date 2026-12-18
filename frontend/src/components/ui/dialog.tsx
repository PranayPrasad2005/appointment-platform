"use client";

import { Dialog as RadixDialog } from "radix-ui";
import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

/**
 * A modal dialog on Radix: focus moves in and is trapped, Esc and the close
 * button close it, focus returns to whatever opened it, and the page behind
 * cannot scroll. Every dialog has a title (read out when it opens).
 *
 *     <Dialog open={open} onOpenChange={setOpen}>
 *       <DialogTrigger asChild><Button>Cancel booking</Button></DialogTrigger>
 *       <DialogContent title="Cancel this booking?" description="..." footer={...} />
 *     </Dialog>
 */
export const Dialog = RadixDialog.Root;
export const DialogTrigger = RadixDialog.Trigger;
export const DialogClose = RadixDialog.Close;

export function DialogContent({
  title,
  description,
  children,
  footer,
  className,
}: {
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  className?: string;
}) {
  return (
    <RadixDialog.Portal>
      <RadixDialog.Overlay className="fixed inset-0 z-40 bg-overlay animate-[hl-fade-in_150ms_var(--ease-out)]" />
      <RadixDialog.Content
        {...(description ? {} : { "aria-describedby": undefined })}
        className={cn(
          "fixed inset-x-2 bottom-2 z-50 flex max-h-[85dvh] flex-col gap-2 overflow-y-auto rounded-md border border-rule bg-surface p-3 text-ink shadow-overlay",
          "animate-[hl-rise_180ms_var(--ease-out)] sm:inset-x-auto sm:top-1/2 sm:bottom-auto sm:left-1/2 sm:w-full sm:max-w-[30rem] sm:-translate-x-1/2 sm:-translate-y-1/2",
          className,
        )}
      >
        <div className="flex items-start justify-between gap-2">
          <div className="flex flex-col gap-0.5">
            <RadixDialog.Title className="font-display text-xl text-ink">{title}</RadixDialog.Title>
            {description && (
              <RadixDialog.Description className="text-sm text-ink-muted">{description}</RadixDialog.Description>
            )}
          </div>
          <RadixDialog.Close
            className="-mt-0.5 -mr-1 inline-flex size-4 items-center justify-center rounded-md text-ink-muted hover:bg-sunken hover:text-ink"
            aria-label="Close"
          >
            <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true">
              <path d="m3 3 8 8M11 3l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </RadixDialog.Close>
        </div>
        {children}
        {footer && <div className="mt-1 flex flex-col-reverse gap-1 sm:flex-row sm:justify-end">{footer}</div>}
      </RadixDialog.Content>
    </RadixDialog.Portal>
  );
}
