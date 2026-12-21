import Link from "next/link";

import { Wordmark } from "@/components/brand/wordmark";

/**
 * The frame for every sign-in screen: the loom on the left (a ruled sheet with
 * one indigo thread), the form on the right. On phones the loom becomes a
 * narrow band above the form.
 *
 * The sheet is ruled every 32px, from the top of the aside. Everything in it
 * keeps that rhythm, so text sits on the rules the way it does in a ledger:
 * - padding and gaps are multiples of 32px;
 * - the headline is two rules per line (64px), the body text one (32px);
 * - each text element is nudged down (`top`, which does not move the layout)
 *   so its baseline lands just above a rule.
 * The thread is drawn inside the text block, on the rule above the headline,
 * so it moves with the text and never runs through letters, whatever the
 * window height or however the headline wraps.
 */
export default function AuthLayout({ children }: LayoutProps<"/">) {
  return (
    <div className="grid min-h-dvh grid-rows-[auto_1fr] lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:grid-rows-1">
      <aside className="relative overflow-hidden border-b border-rule px-3 pt-4 pb-[31px] lg:border-r lg:border-b-0 lg:px-6 lg:pb-4">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 opacity-70"
          style={{
            backgroundImage:
              "repeating-linear-gradient(to bottom, transparent 0, transparent 31px, var(--color-rule) 31px, var(--color-rule) 32px)",
          }}
        />
        <div className="relative top-[6px] flex h-4 items-center">
          <Link href="/" className="w-fit rounded-md">
            <Wordmark size="lg" />
          </Link>
        </div>
        <div className="relative mt-16 hidden max-w-[26rem] lg:block">
          {/* The one dyed thread, laid over the rule the headline starts under. */}
          <div aria-hidden="true" className="pointer-events-none absolute top-[-2px] right-[-100vw] left-[-100vw] h-[2px] bg-accent" />
          <p className="relative top-[14px] font-display text-3xl leading-8 text-ink">Every hour of the day, in its place.</p>
          <p className="relative top-[8px] mt-4 leading-4 text-ink-muted">
            Bookings, reminders and your team&rsquo;s day for salons and clinics, kept on one calm page.
          </p>
          <p className="relative top-[8px] mt-8 text-sm leading-4 text-ink-muted">
            Made in India for appointment-led businesses.
          </p>
        </div>
      </aside>
      <main id="main" className="flex items-start justify-center px-3 py-4 sm:py-8 lg:items-center lg:px-8">
        <div className="w-full max-w-[26rem]">{children}</div>
      </main>
    </div>
  );
}
