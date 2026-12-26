// @vitest-environment node
import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";

import nextConfig from "../next.config";
import { buildCsp, proxy } from "./proxy";

function directives(csp: string): Record<string, string> {
  return Object.fromEntries(
    csp.split(";").map((part) => {
      const [name, ...values] = part.trim().split(/\s+/);
      return [name!, values.join(" ")];
    }),
  );
}

describe("Content-Security-Policy", () => {
  it("allows only scripts with this response's nonce in production", () => {
    const csp = directives(buildCsp("abc123", false, "https://api.hourloom.in"));
    expect(csp["script-src"]).toBe("'self' 'nonce-abc123' 'strict-dynamic'");
    expect(csp["script-src"]).not.toContain("unsafe-inline");
    expect(csp["script-src"]).not.toContain("unsafe-eval");
    expect(csp["frame-ancestors"]).toBe("'none'");
    expect(csp["object-src"]).toBe("'none'");
    expect(csp["base-uri"]).toBe("'none'");
    expect(csp["connect-src"]).toBe("'self' https://api.hourloom.in");
    expect(csp["default-src"]).toBe("'self'");
    expect("upgrade-insecure-requests" in csp).toBe(true);
  });

  it("adds 'unsafe-eval' only in development", () => {
    expect(directives(buildCsp("n", true))["script-src"]).toContain("'unsafe-eval'");
  });

  it("upgrades insecure requests only when the API is on https", () => {
    expect("upgrade-insecure-requests" in directives(buildCsp("n", false, "https://api.hourloom.in"))).toBe(true);
    expect("upgrade-insecure-requests" in directives(buildCsp("n", false, "http://localhost:8000"))).toBe(false);
    expect(directives(buildCsp("n", false))["connect-src"]).toBe("'self' http://localhost:8000"); // the default
  });

  it("uses a fresh nonce on every request and passes it to Next.js", () => {
    const nonces = [1, 2].map(() => {
      const response = proxy(new NextRequest("http://localhost:3000/login"));
      const csp = response.headers.get("Content-Security-Policy")!;
      const nonce = /'nonce-([^']+)'/.exec(csp)![1]!;
      expect(response.headers.get("x-middleware-request-x-nonce")).toBe(nonce);
      return nonce;
    });
    expect(nonces[0]).not.toBe(nonces[1]);
  });
});

describe("static security headers (next.config.ts)", () => {
  async function headersFor(path: string): Promise<Record<string, string>> {
    const rules = await nextConfig.headers!();
    const result: Record<string, string> = {};
    for (const rule of rules) {
      // Next.js path patterns: "/:path*" is everything, ":name" one segment.
      const pattern = new RegExp(`^${rule.source.replace("/:path*", "(/.*)?").replace(/:\w+/g, "[^/]+")}$`);
      const matches = pattern.test(path);
      if (matches) for (const { key, value } of rule.headers) result[key] = value; // later rules win, as in Next.js
    }
    return result;
  }

  it("sets the defaults on every page", async () => {
    const headers = await headersFor("/login");
    expect(headers).toMatchObject({
      "Referrer-Policy": "strict-origin-when-cross-origin",
      "X-Content-Type-Options": "nosniff",
      "X-Frame-Options": "DENY",
    });
    expect(headers["Permissions-Policy"]).toContain("camera=()");
    expect(nextConfig.poweredByHeader).toBe(false);
  });

  it.each(["/reset-password", "/verify-email", "/accept-invite", "/unsubscribe", "/book/asha-salon-1a2b3c/manage"])("sends no referrer from %s", async (path) => {
    expect((await headersFor(path))["Referrer-Policy"]).toBe("no-referrer");
  });

  it("keeps the default referrer policy on the booking page itself", async () => {
    expect((await headersFor("/book/asha-salon-1a2b3c"))["Referrer-Policy"]).toBe("strict-origin-when-cross-origin");
  });
});
