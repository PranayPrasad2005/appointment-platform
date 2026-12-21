/**
 * Server-side reads for the public booking pages: the business's name, rules
 * and services, rendered into the HTML (fast first paint on phones, and link
 * previews in WhatsApp read the title and description).
 *
 * Cached for 60 seconds per slug in Next's data cache. Every server-side
 * request reaches the API from the web server's address, so without a cache
 * all visitors would share one per-IP rate limit (120 reads a minute). With
 * it, the API sees about one read per slug per minute. A price change or a
 * switched-off page can show in this HTML for up to a minute; availability
 * and booking are always live and answer 404 at once when the page is off.
 *
 * Only server components import this module.
 */
import { cache } from "react";

import { API_URL } from "../api/config";
import type { PublicInfo, PublicService } from "../api/types";

export const REVALIDATE_SECONDS = 60;

export type PublicPage =
  | { kind: "ok"; info: PublicInfo; services: PublicService[] }
  | { kind: "missing" } // unknown slug or public booking switched off: the API cannot tell them apart, nor do we
  | { kind: "busy" }; // rate limited, API trouble or unreachable: try again shortly

/** Slugs are lowercase letters, digits and hyphens; anything else cannot exist, so no request is made. */
export function plausibleSlug(slug: string): boolean {
  return /^[a-z0-9][a-z0-9-]{0,99}$/.test(slug);
}

async function read<T>(slug: string, path: string): Promise<{ status: number; data?: T }> {
  const response = await fetch(`${API_URL}/public/${encodeURIComponent(slug)}${path}`, {
    headers: { Accept: "application/json" },
    next: { revalidate: REVALIDATE_SECONDS, tags: [`public:${slug}`] },
  });
  if (!response.ok) return { status: response.status };
  return { status: response.status, data: (await response.json()) as T };
}

async function load(slug: string): Promise<PublicPage> {
  if (!plausibleSlug(slug)) return { kind: "missing" };
  try {
    const [info, services] = await Promise.all([
      read<PublicInfo>(slug, ""),
      read<PublicService[]>(slug, "/services"),
    ]);
    if (info.status === 404 || services.status === 404) return { kind: "missing" };
    if (!info.data || !services.data) return { kind: "busy" };
    return { kind: "ok", info: info.data, services: services.data };
  } catch {
    return { kind: "busy" };
  }
}

/** One load per request, shared by generateMetadata and the page (React cache). */
export const getPublicPage = cache(load);
