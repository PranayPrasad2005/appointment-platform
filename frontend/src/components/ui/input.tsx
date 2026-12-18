import type { InputHTMLAttributes, Ref } from "react";

import { cn } from "@/lib/cn";

export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  ref?: Ref<HTMLInputElement>;
}

/** A text input. Error styling follows aria-invalid, which FormField sets. */
export function Input({ className, type = "text", ...props }: InputProps) {
  return (
    <input
      type={type}
      className={cn(
        "block h-5 w-full min-w-0 rounded-md border border-rule-strong bg-surface px-1.5 text-base text-ink",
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
