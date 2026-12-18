import type { NextConfig } from "next";

// Headers that are the same on every response. The Content-Security-Policy
// needs a fresh nonce per request, so src/proxy.ts sets it instead.
const securityHeaders = [
  // Send only the origin to other sites, nothing on downgrade to http.
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  // frame-ancestors 'none' in the CSP does this for modern browsers; this covers old ones.
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=()" },
];

// Pages that receive a secret token in the URL fragment. Browsers never send
// the fragment anyway; no-referrer also keeps the page's address out of any
// request it makes, belt and braces.
const tokenPages = ["/verify-email", "/reset-password"];

const nextConfig: NextConfig = {
  poweredByHeader: false,
  reactStrictMode: true,
  // No cacheComponents / partial prerendering: a nonce-based CSP needs every page
  // rendered per request, and a prerendered static shell cannot carry a nonce.
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async headers() {
    return [
      { source: "/:path*", headers: securityHeaders },
      // Later entries win for the same header key.
      ...tokenPages.map((source) => ({
        source,
        headers: [{ key: "Referrer-Policy", value: "no-referrer" }],
      })),
    ];
  },
};

export default nextConfig;
