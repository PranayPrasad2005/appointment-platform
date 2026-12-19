import type { Ref, TextareaHTMLAttributes } from "react";

import { cn } from "@/lib/cn";

export interface TextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  ref?: Ref<HTMLTextAreaElement>;
}

/** Several lines of text (a booking note, a cancellation reason). Error styling follows aria-invalid. */
export function Textarea({ className, rows = 3, ...props }: TextareaProps) {
  return (
    <textarea
      rows={rows}
      className={cn(
        "block w-full min-w-0 resize-y rounded-md border border-rule-strong bg-surface px-1.5 py-1 text-base text-ink",
        "placeholder:text-ink-muted transition-[border-color] duration-150 ease-out",
        "hover:border-ink-muted focus-visible:border-accent focus-visible:outline-offset-0",
        "disabled:cursor-not-allowed disabled:bg-sunken disabled:text-ink-muted",
        "aria-invalid:border-danger aria-invalid:hover:border-danger",
        className,
      )}
      {...props}
    />
  );
}
