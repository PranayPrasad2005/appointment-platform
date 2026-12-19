"use client";

import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useToast } from "@/components/ui/toast";

/** The public booking page's address (built in a later step at /book/{slug}). */
export function bookingUrl(slug: string): string {
  return `${window.location.origin}/book/${slug}`;
}

/**
 * The booking link with a Copy button. If the browser refuses the clipboard
 * (no permission, not https), the address is selected instead so the owner
 * can copy it by hand.
 */
export function BookingLink({ slug, enabled }: { slug: string; enabled: boolean | undefined }) {
  const toast = useToast();
  const text = useRef<HTMLInputElement>(null);
  const [copied, setCopied] = useState(false);
  const url = bookingUrl(slug);

  async function copy() {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
      toast({
        title: "Booking link copied",
        description: enabled === false ? "Public booking is off: switch it on before sharing." : "Paste it in WhatsApp, Instagram or Google.",
        tone: enabled === false ? "neutral" : "success",
      });
    } catch {
      text.current?.select();
      toast({ title: "Copy it from the box", description: "Your browser did not allow copying. The link is selected.", tone: "neutral" });
    }
  }

  return (
    <div className="flex flex-col gap-1 sm:flex-row sm:items-center">
      <input
        ref={text}
        readOnly
        value={url}
        aria-label="Your booking link"
        onFocus={(event) => event.target.select()}
        className="tabular h-5 w-full min-w-0 rounded-md border border-rule bg-sunken px-1.5 font-mono text-sm text-ink"
      />
      <Button variant="secondary" onClick={copy} className="shrink-0">
        {copied ? "Copied" : "Copy link"}
      </Button>
    </div>
  );
}
