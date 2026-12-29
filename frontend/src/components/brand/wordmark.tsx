import { cn } from "@/lib/cn";
import { PRODUCT_NAME } from "@/lib/product";

/**
 * The product's mark: a clock face crossed by three threads, the middle one dyed
 * indigo: the hours of a day, woven in a steady rhythm. The word is set in the display serif.
 */
export function Wordmark({ className, size = "md" }: { className?: string; size?: "md" | "lg" }) {
  const box = size === "lg" ? 32 : 24;
  return (
    <span className={cn("inline-flex items-center gap-1 text-ink", className)}>
      <svg width={box} height={box} viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <circle cx="12" cy="12" r="10.25" stroke="currentColor" strokeWidth="1.5" />
        <path d="M4 8.5h16M3 12h18M4 15.5h16" stroke="currentColor" strokeWidth="1" strokeLinecap="round" opacity="0.55" />
        <path d="M3 12h18" stroke="var(--color-accent)" strokeWidth="1.75" strokeLinecap="round" />
      </svg>
      <span className={cn("font-display leading-none", size === "lg" ? "text-2xl" : "text-xl")}>{PRODUCT_NAME}</span>
    </span>
  );
}
