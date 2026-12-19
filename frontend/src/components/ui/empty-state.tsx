import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

import { Button } from "./button";

/**
 * An empty page of the ledger: three short ruled lines, a serif title, and
 * the next step. Used when a list has nothing yet and for screens to come.
 */
export function EmptyState({
  title,
  children,
  action,
  className,
}: {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-start gap-1 py-4", className)}>
      <span aria-hidden="true" className="flex flex-col gap-0.5">
        <span className="h-px w-6 bg-rule-strong" />
        <span className="h-px w-4 bg-rule" />
        <span className="h-px w-5 bg-rule" />
      </span>
      <p className="mt-1 font-display text-xl text-ink">{title}</p>
      {children && <div className="max-w-measure text-sm text-ink-muted">{children}</div>}
      {action && <div className="mt-1">{action}</div>}
    </div>
  );
}

/** A section that could not load, with a retry. */
export function ErrorState({ message, onRetry, title = "This could not be loaded." }: { message: string; onRetry?: () => void; title?: string }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-1 py-3">
      <p className="font-medium text-ink">{title}</p>
      <p className="text-sm text-ink-muted">{message}</p>
      {onRetry && (
        <Button variant="secondary" size="sm" onClick={onRetry} className="mt-0.5">
          Try again
        </Button>
      )}
    </div>
  );
}
