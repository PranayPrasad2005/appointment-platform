import { cn } from "@/lib/cn";

/** A placeholder bar while data loads. Hidden from screen readers: the region says "loading" instead. */
export function Skeleton({ className }: { className?: string }) {
  return (
    <span aria-hidden="true" className={cn("block h-2 animate-[hl-pulse_1.4s_ease-in-out_infinite] rounded-sm bg-sunken", className)} />
  );
}

/** A loading region: a few skeleton rows and a label for screen readers. */
export function LoadingBlock({ label = "Loading", rows = 3 }: { label?: string; rows?: number }) {
  return (
    <div role="status" aria-live="polite" className="flex flex-col gap-1.5 py-1">
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className={i % 3 === 0 ? "w-3/4" : i % 3 === 1 ? "w-1/2" : "w-2/3"} />
      ))}
    </div>
  );
}
