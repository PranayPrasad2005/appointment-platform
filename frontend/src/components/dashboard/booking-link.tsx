"use client";

import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useToast } from "@/components/ui/toast";

/** The public booking page's address. */
export function bookingUrl(slug: string): string {
  return `${window.location.origin}/book/${slug}`;
}

/**
 * A wa.me link that opens WhatsApp (app or web) with the text ready to send,
 * to a chat the owner picks. No number: wa.me/?text= leaves the choice to them.
 */
export function whatsappShareUrl(name: string, url: string): string {
  return `https://wa.me/?text=${encodeURIComponent(`Book your appointment at ${name}: ${url}`)}`;
}

/**
 * The booking link with a Copy button. If the browser refuses the clipboard
 * (no permission, not https), the address is selected instead so the owner
 * can copy it by hand. "Share on WhatsApp" opens WhatsApp with the link in a
 * ready-made message; it opens with noopener and noreferrer, so WhatsApp gets
 * neither a handle on this tab nor the dashboard's address.
 */
export function BookingLink({ slug, name, enabled }: { slug: string; name: string; enabled: boolean | undefined }) {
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
      <div className="flex shrink-0 gap-1">
        <Button variant="secondary" onClick={copy}>
          {copied ? "Copied" : "Copy link"}
        </Button>
        <Button variant="secondary" asChild>
          <a href={whatsappShareUrl(name, url)} target="_blank" rel="noopener noreferrer">
            Share on WhatsApp
          </a>
        </Button>
      </div>
    </div>
  );
}
