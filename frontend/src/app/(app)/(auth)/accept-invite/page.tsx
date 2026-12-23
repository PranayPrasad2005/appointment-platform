import type { Metadata } from "next";

import { AcceptInvite } from "./accept-invite";

export const metadata: Metadata = { title: "Accept your invitation", referrer: "no-referrer" };

export default function AcceptInvitePage() {
  return <AcceptInvite />;
}
