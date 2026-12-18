import Link from "next/link";

import { Wordmark } from "@/components/brand/wordmark";

/**
 * The frame for every sign-in screen: the loom on the left (a ruled sheet with
 * one indigo thread), the form on the right. On phones the loom becomes a
 * narrow band above the form.
 */
export default function AuthLayout({ children }: LayoutProps<"/">) {
  return (
    <div className="grid min-h-dvh lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <aside className="relative flex flex-col justify-between overflow-hidden border-b border-rule px-3 py-3 lg:border-r lg:border-b-0 lg:px-6 lg:py-6">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 opacity-70"
          style={{
            backgroundImage:
              "repeating-linear-gradient(to bottom, transparent 0, transparent 31px, var(--color-rule) 31px, var(--color-rule) 32px)",
          }}
        />
        {/* The one dyed thread. It sits on a ledger line, a little below the middle. */}
        <div aria-hidden="true" className="pointer-events-none absolute inset-x-0 top-[calc(32px*9-1px)] hidden h-0.5 bg-accent lg:block" />
        <Link href="/" className="relative w-fit rounded-md">
          <Wordmark size="lg" />
        </Link>
        <div className="relative mt-3 hidden max-w-[26rem] lg:block">
          <p className="font-display text-3xl text-ink">Every hour of the day, in its place.</p>
          <p className="mt-2 text-ink-muted">
            Bookings, reminders and your team&rsquo;s day for salons and clinics, kept on one calm page.
          </p>
        </div>
        <p className="relative mt-3 hidden text-sm text-ink-muted lg:block">Made in India for appointment-led businesses.</p>
      </aside>
      <main id="main" className="flex items-start justify-center px-3 py-4 sm:py-8 lg:items-center lg:px-8">
        <div className="w-full max-w-[26rem]">{children}</div>
      </main>
    </div>
  );
}
