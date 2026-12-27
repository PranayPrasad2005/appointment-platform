import type { Metadata } from "next";

import { PublicFrame } from "@/components/public/public-frame";

import { Unsubscribe } from "./unsubscribe";

/**
 * /unsubscribe#t=<token>, from the foot of review and no-show emails. Never
 * indexed, and sends Referrer-Policy: no-referrer (next.config.ts).
 */
export const metadata: Metadata = {
  title: { absolute: "Unsubscribe" },
  robots: { index: false, follow: false },
};

export default function UnsubscribePage() {
  return (
    <PublicFrame>
      <Unsubscribe />
    </PublicFrame>
  );
}
