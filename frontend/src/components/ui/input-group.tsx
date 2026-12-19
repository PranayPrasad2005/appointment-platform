import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

/**
 * An input with a fixed prefix or suffix: "₹ [ 499.50 ]", "[ 30 ] min".
 * The affix is decoration (aria-hidden); put the unit in the label or hint too.
 */
export function InputGroup({
  prefix,
  suffix,
  children,
  className,
}: {
  prefix?: ReactNode;
  suffix?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("relative flex items-center", className)}>
      {prefix && (
        <span aria-hidden="true" className="pointer-events-none absolute left-1.5 text-ink-muted">
          {prefix}
        </span>
      )}
      <div className={cn("w-full", Boolean(prefix) && "[&_input]:pl-4", Boolean(suffix) && "[&_input]:pr-6")}>{children}</div>
      {suffix && (
        <span aria-hidden="true" className="pointer-events-none absolute right-1.5 text-sm text-ink-muted">
          {suffix}
        </span>
      )}
    </div>
  );
}
