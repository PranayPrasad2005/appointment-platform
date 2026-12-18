import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

type Tone = "info" | "success" | "warning" | "danger";

const tones: Record<Tone, string> = {
  info: "border-rule bg-surface text-ink",
  success: "border-success bg-success-soft text-ink",
  warning: "border-warning bg-warning-soft text-ink",
  danger: "border-danger bg-danger-soft text-ink",
};

const marks: Record<Tone, string> = {
  info: "bg-accent",
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-danger",
};

/**
 * A message in the page flow: a form's error above its button, a banner.
 * A thin coloured thread on the left carries the tone; the text stays ink.
 * Danger notices are announced to screen readers as soon as they appear.
 */
export function Notice({
  tone = "info",
  title,
  children,
  action,
  className,
}: {
  tone?: Tone;
  title?: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div
      role={tone === "danger" ? "alert" : "status"}
      className={cn("relative flex gap-2 overflow-hidden rounded-md border py-1.5 pr-2 pl-2.5", tones[tone], className)}
    >
      <span aria-hidden="true" className={cn("absolute inset-y-0 left-0 w-0.5", marks[tone])} />
      <div className="flex min-w-0 flex-1 flex-col gap-0.5 text-sm">
        {title && <p className="font-medium">{title}</p>}
        {children && <div className="text-ink">{children}</div>}
      </div>
      {action && <div className="shrink-0 self-center">{action}</div>}
    </div>
  );
}
