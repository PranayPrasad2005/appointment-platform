import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { BusinessHeader, PublicFrame } from "@/components/public/public-frame";
import { Busy } from "@/components/public/unavailable";
import { getPublicPage } from "@/lib/public/server";
import { zoneLabel } from "@/lib/public/zone";

import { ManageBooking } from "./manage-booking";

/**
 * /book/<slug>/manage#t=<token>: a customer's own booking. The token is in
 * the fragment, which never reaches this server; the browser reads it and
 * posts it to the API. This page is never indexed and sends
 * Referrer-Policy: no-referrer (next.config.ts).
 */
export const metadata: Metadata = {
  title: { absolute: "Your booking" },
  robots: { index: false, follow: false },
};

export default async function ManagePage({ params }: PageProps<"/book/[slug]/manage">) {
  const { slug } = await params;
  const page = await getPublicPage(slug);
  if (page.kind === "missing") notFound();
  if (page.kind === "busy") return <Busy />;
  const { info } = page;
  return (
    <PublicFrame>
      <BusinessHeader name={info.name}>
        <p className="text-sm text-ink-muted">All times are in {zoneLabel(info.timezone)}.</p>
      </BusinessHeader>
      <ManageBooking slug={slug} info={info} />
    </PublicFrame>
  );
}
