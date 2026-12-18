import { cn } from "@/lib/cn";

/** A small ring that spins (and simply shows under reduced motion). Decorative: say what is loading in text. */
export function Spinner({ className }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-block size-2 shrink-0 animate-[hl-spin_0.8s_linear_infinite] rounded-full border-2 border-current border-r-transparent",
        className,
      )}
    />
  );
}
