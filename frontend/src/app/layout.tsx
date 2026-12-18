import type { Metadata, Viewport } from "next";
import { Anek_Latin, Instrument_Serif } from "next/font/google";
import { connection } from "next/server";

import { ToastProvider } from "@/components/ui/toast";
import { AppProviders } from "@/lib/session/provider";

import "./globals.css";

// Self-hosted by next/font: downloaded at build time, served from this app,
// so no request goes to a font CDN and the CSP can stay font-src 'self'.
const display = Instrument_Serif({
  weight: "400",
  subsets: ["latin", "latin-ext"],
  variable: "--font-instrument",
  display: "swap",
});

const text = Anek_Latin({
  subsets: ["latin", "latin-ext"],
  variable: "--font-anek",
  display: "swap",
});

export const metadata: Metadata = {
  title: { default: "Hourloom", template: "%s · Hourloom" },
  description: "Appointments for salons and clinics.",
  robots: { index: false, follow: false }, // the dashboard and auth pages are not for search engines
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f7f4ee" },
    { media: "(prefers-color-scheme: dark)", color: "#151716" },
  ],
};

export default async function RootLayout({ children }: LayoutProps<"/">) {
  // Render every page per request: the CSP nonce (src/proxy.ts) is new each time.
  await connection();
  return (
    <html lang="en" className={`${display.variable} ${text.variable}`}>
      <body className="antialiased">
        <a
          href="#main"
          className="sr-only rounded-md bg-surface px-2 py-1 text-ink focus:not-sr-only focus:fixed focus:top-1 focus:left-1 focus:z-[70]"
        >
          Skip to content
        </a>
        <AppProviders>
          <ToastProvider>{children}</ToastProvider>
        </AppProviders>
      </body>
    </html>
  );
}
