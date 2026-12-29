import type { ReactNode } from "react";

import { Wordmark } from "@/components/brand/wordmark";

/**
 * The frame of every public page: one calm column, phone first. The business
 * is the headline; our own name stays small at the foot of the page.
 */
export function PublicFrame({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col">
      <main id="main" className="mx-auto flex w-full max-w-[34rem] flex-1 flex-col gap-3 px-2 pt-4 pb-6 sm:px-3">
        {children}
      </main>
      <footer className="border-t border-rule px-2 py-2 text-center text-sm text-ink-muted">
        <span className="inline-flex items-center gap-1">
          Booking by <Wordmark className="text-ink-muted" />
        </span>
      </footer>
    </div>
  );
}

/** The business name in the display face, with a line under it (the ledger's ruled header). */
export function BusinessHeader({ name, children }: { name: string; children?: ReactNode }) {
  return (
    <header className="flex flex-col gap-1 border-b border-rule pb-2">
      <p className="text-sm text-ink-muted">Book an appointment at</p>
      <h1 className="font-display text-3xl leading-tight text-ink [overflow-wrap:anywhere]">{name}</h1>
      {children}
    </header>
  );
}
