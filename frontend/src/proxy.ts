/**
 * Content-Security-Policy with a fresh nonce for every page request.
 *
 * Only scripts carrying this response's nonce may run ('strict-dynamic' lets
 * them load the app's other chunks). Script injected into the page (XSS)
 * cannot know the nonce, so the browser refuses to run it. Next.js reads the
 * nonce from the request's CSP header and adds it to its own scripts.
 *
 * The other security headers do not change per request; next.config.ts sets them.
 */
import { NextResponse, type NextRequest } from "next/server";

import { randomUuid } from "@/lib/random-uuid";

const apiOrigin = new URL(process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").origin;

export function buildCsp(nonce: string, isDev: boolean, api: string = apiOrigin): string {
  return [
    "default-src 'self'",
    // 'unsafe-eval' only in development: React uses eval there to rebuild server error stacks.
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${isDev ? " 'unsafe-eval'" : ""}`,
    // Inline style attributes (Radix positions popovers with them). Styles cannot run code.
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self'", // fonts are self-hosted by next/font
    `connect-src 'self' ${api}`,
    "frame-ancestors 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "object-src 'none'",
    // Only when the site is served over https (the API then is too); on plain-http
    // localhost it would turn calls to http://localhost:8000 into failing https ones.
    ...(api.startsWith("https:") ? ["upgrade-insecure-requests"] : []),
  ].join("; ");
}

export function proxy(request: NextRequest) {
  const nonce = Buffer.from(randomUuid()).toString("base64");
  const csp = buildCsp(nonce, process.env.NODE_ENV === "development");

  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("Content-Security-Policy", csp);

  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("Content-Security-Policy", csp);
  return response;
}

export const config = {
  matcher: [
    {
      // Pages only: not static files, images or the favicon, and not link prefetches.
      source: "/((?!_next/static|_next/image|favicon.ico).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
