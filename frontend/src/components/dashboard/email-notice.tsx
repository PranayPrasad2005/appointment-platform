"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { useToast } from "@/components/ui/toast";
import { api, unwrap } from "@/lib/api/client";
import { userMessage } from "@/lib/api/errors";
import { useCan, useMe } from "@/lib/session/me";

/**
 * Unconfirmed email addresses, in two degrees. While no owner has confirmed
 * theirs, the business's customers get no emails at all, and owners and managers
 * must know. Otherwise it is only this person's own address.
 * `canEmailCustomers` is undefined while the settings load.
 */
export function EmailNotice({ canEmailCustomers, onlyCustomers = false }: { canEmailCustomers: boolean | undefined; onlyCustomers?: boolean }) {
  const me = useMe();
  const can = useCan();

  if (canEmailCustomers === false && can.manage) {
    const mine = me.tenant.role === "owner" && !me.email_verified;
    return (
      <Notice tone="warning" title="Your customers get no emails yet" action={mine ? <ResendButton email={me.email} /> : undefined}>
        {mine
          ? `Booking confirmations and cancellations start once you confirm your own address, ${me.email}. The link is in the email we sent you.`
          : "Booking confirmations and cancellations start once an owner of this business confirms their email address."}
      </Notice>
    );
  }
  if (me.email_verified || onlyCustomers || canEmailCustomers === undefined) return null;
  return (
    <Notice tone="warning" title="Confirm your email address" action={<ResendButton email={me.email} />}>
      Open the link in the email we sent to {me.email}.
    </Notice>
  );
}

function ResendButton({ email }: { email: string }) {
  const toast = useToast();
  const [sending, setSending] = useState(false);

  async function resend() {
    setSending(true);
    try {
      await unwrap(api.POST("/auth/resend-verification"));
      toast({ title: "Email sent", description: `Check ${email} for the confirmation link.`, tone: "success" });
    } catch (error) {
      toast({ title: "Could not send the email", description: userMessage(error), tone: "danger" });
    } finally {
      setSending(false);
    }
  }

  return (
    <Button variant="secondary" size="sm" onClick={resend} loading={sending}>
      Resend the email
    </Button>
  );
}
