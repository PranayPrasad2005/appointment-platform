import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { BusinessHeader, PublicFrame } from "@/components/public/public-frame";
import { Busy } from "@/components/public/unavailable";
import { formatDuration } from "@/lib/format/datetime";
import { formatMoney } from "@/lib/format/money";
import { getPublicPage } from "@/lib/public/server";
import { zoneLabel } from "@/lib/public/zone";

import { BookingFlow } from "./booking-flow";

/**
 * /book/<slug>: the business's public booking page.
 *
 * The server renders the business name and services into the HTML, and the
 * title and Open Graph tags, so the link previews well when shared on
 * WhatsApp. Everything after the first choice happens in the browser
 * (BookingFlow), against the live API.
 */
export async function generateMetadata({ params }: PageProps<"/book/[slug]">): Promise<Metadata> {
  const { slug } = await params;
  const page = await getPublicPage(slug);
  // The same generic title for unknown, switched-off and unreachable pages.
  if (page.kind !== "ok") return { title: "Booking page", robots: { index: false, follow: false } };
  const { info, services } = page;
  const title = `Book at ${info.name}`;
  const listed = services
    .slice(0, 4)
    .map((s) => `${s.name} (${formatDuration(s.duration_minutes)}, ${formatMoney(s.price_minor, s.currency)})`)
    .join(" · ");
  const description = services.length
    ? `Choose a time online. ${listed}${services.length > 4 ? " and more" : ""}.`
    : "Choose a time online.";
  return {
    title: { absolute: title },
    description,
    // Not listed by search engines for now; see "Planned" in UNDERSTANDING.md.
    robots: { index: false, follow: false },
    openGraph: { title, description, type: "website", siteName: info.name, url: `/book/${slug}` },
    twitter: { card: "summary", title, description },
  };
}

export default async function BookingPage({ params }: PageProps<"/book/[slug]">) {
  const { slug } = await params;
  const page = await getPublicPage(slug);
  if (page.kind === "missing") notFound();
  if (page.kind === "busy") return <Busy />;
  const { info, services } = page;
  return (
    <PublicFrame>
      <BusinessHeader name={info.name}>
        <p className="text-sm text-ink-muted">All times are in {zoneLabel(info.timezone)}.</p>
      </BusinessHeader>
      <BookingFlow slug={slug} info={info} services={services} />
    </PublicFrame>
  );
}
