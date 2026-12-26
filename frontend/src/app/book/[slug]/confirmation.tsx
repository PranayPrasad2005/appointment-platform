"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import type { PublicCreated, PublicInfo } from "@/lib/api/types";
import { formatDate, formatDateTime, formatTime } from "@/lib/format/datetime";
import { buildIcs, downloadIcs } from "@/lib/public/ics";
import { zoneLabel } from "@/lib/public/zone";

/**
 * "You're booked": what, when, with whom; the manage link (shown once: only
 * its hash is stored); a calendar file. An email is promised only if the
 * customer typed an address and the business can send one.
 */
export function Confirmation({
  slug,
  info,
  created,
  email,
  onBookAnother,
}: {
  slug: string;
  info: PublicInfo;
  created: PublicCreated;
  /** What the customer typed a moment ago, or "". Never an address from the server. */
  email: string;
  onBookAnother: () => void;
}) {
  const tz = info.timezone;
  const heading = useRef<HTMLHeadingElement>(null);
  const linkBox = useRef<HTMLInputElement>(null);
  const [copy, setCopy] = useState<"idle" | "copied" | "manual">("idle");

  useEffect(() => heading.current?.focus(), []);

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(created.manage_url);
      setCopy("copied");
      setTimeout(() => setCopy("idle"), 2000);
    } catch {
      linkBox.current?.select(); // the browser refused: the link is selected for copying by hand
      setCopy("manual");
    }
  }

  function addToCalendar() {
    const text = buildIcs({
      uid: created.booking_id,
      start: created.start_at,
      end: created.end_at,
      timezone: tz,
      summary: `${created.service_name} at ${info.name}`,
      description: `${created.service_name} with ${created.staff_name} at ${info.name}. To change or cancel, use the link from your booking confirmation.`,
      location: info.name,
      url: `${window.location.origin}/book/${slug}`,
    });
    downloadIcs(text, "booking.ics");
  }

  return (
    <section aria-labelledby="done-heading" className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <span aria-hidden="true" className="h-0.5 w-6 rounded-full bg-accent" />
        <h2 id="done-heading" ref={heading} tabIndex={-1} className="font-display text-3xl text-ink">
          You&rsquo;re booked
        </h2>
      </div>

      <dl className="flex flex-col border-t border-rule">
        <Row label="Service">{created.service_name}</Row>
        <Row label="With">{created.staff_name}</Row>
        <Row label="When">
          {formatDate(created.start_at, tz)}
          <span className="tabular block">
            {formatTime(created.start_at, tz)} – {formatTime(created.end_at, tz)}
          </span>
          <span className="block text-sm text-ink-muted">{zoneLabel(tz, new Date(created.start_at))}</span>
        </Row>
        <Row label="Cancel by">{formatDateTime(created.cancellable_until, tz)}</Row>
      </dl>

      <div className="flex flex-col gap-1">
        <h3 className="text-base font-medium text-ink">Your link to manage this booking</h3>
        <p className="text-sm text-ink-muted">
          Keep it to see or cancel this booking online. Anyone with the link can cancel it.
        </p>
        <input
          ref={linkBox}
          readOnly
          value={created.manage_url}
          aria-label="Manage link"
          onFocus={(event) => event.target.select()}
          className="h-6 w-full min-w-0 rounded-md border border-rule bg-sunken px-1.5 font-mono text-sm text-ink"
        />
        <div className="flex flex-col gap-1 sm:flex-row">
          <Button size="lg" onClick={() => void copyLink()} className="sm:flex-1">
            {copy === "copied" ? "Copied" : "Copy link"}
          </Button>
          <Button size="lg" variant="secondary" onClick={addToCalendar} className="sm:flex-1">
            Add to calendar
          </Button>
        </div>
        <p aria-live="polite" className="text-sm text-ink-muted">
          {copy === "copied" ? "Link copied." : copy === "manual" ? "Your browser did not allow copying. The link is selected: copy it by hand." : ""}
        </p>
      </div>

      {email && info.emails_customers ? (
        <Notice title="A confirmation email is on its way">
          We&rsquo;re sending it to <span className="font-medium break-all">{email}</span>, with a link to cancel. If it
          does not arrive, the link above works too. WhatsApp confirmations are coming soon.
        </Notice>
      ) : (
        <Notice title="Save the link above">
          You won&rsquo;t get a confirmation by email. Save the link or add the booking to your calendar. WhatsApp
          confirmations are coming soon.
        </Notice>
      )}

      <Button variant="ghost" onClick={onBookAnother} className="self-start">
        Book another appointment
      </Button>
    </section>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-start gap-2 border-b border-rule py-1.5">
      <dt className="w-10 shrink-0 text-sm text-ink-muted">{label}</dt>
      <dd className="min-w-0 flex-1 text-base text-ink">{children}</dd>
    </div>
  );
}
