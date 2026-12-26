"use client";

/**
 * Asks the API which business the link is about, then waits for the button:
 * opening the page changes nothing, because mail scanners open links too.
 * The address itself is never shown; the token does not contain it.
 */
import { useMutation, useQuery } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/empty-state";
import { Notice } from "@/components/ui/notice";
import { LoadingBlock } from "@/components/ui/skeleton";
import { ApiError, userMessage } from "@/lib/api/errors";
import { checkUnsubscribe, confirmUnsubscribe } from "@/lib/public/hooks";
import { useLinkToken } from "@/lib/public/use-link-token";

export function Unsubscribe() {
  const link = useLinkToken();
  if (link.state === "reading") return <LoadingBlock label="Opening your link" />;
  if (link.state === "missing") return <BadLink />;
  return <Confirm key={link.token} token={link.token} />;
}

function BadLink() {
  return (
    <div className="flex flex-col gap-2 pt-4">
      <h1 className="font-display text-3xl text-ink">This link doesn&rsquo;t work</h1>
      <p className="text-ink-muted">Open the full unsubscribe link from the email. If you copied it, check that nothing after the # is missing.</p>
    </div>
  );
}

function Confirm({ token }: { token: string }) {
  const business = useQuery({ queryKey: ["public", "unsubscribe", token], queryFn: () => checkUnsubscribe(token) });
  const confirm = useMutation({ mutationFn: () => confirmUnsubscribe(token) });

  if (business.isPending) return <LoadingBlock label="Opening your link" />;
  if (business.isError) {
    if (business.error instanceof ApiError && ["invalid_link", "validation_error"].includes(business.error.code)) return <BadLink />;
    return <ErrorState title="This page could not be opened." message={userMessage(business.error)} onRetry={() => void business.refetch()} />;
  }
  const name = business.data.business_name;

  return (
    <div className="flex flex-col gap-2 pt-4">
      <h1 className="font-display text-3xl leading-tight text-ink [overflow-wrap:anywhere]">
        {confirm.isSuccess ? "You are unsubscribed" : `Unsubscribe from ${name}?`}
      </h1>
      {confirm.isSuccess ? (
        <Notice tone="success">
          {name} will not send you any more review requests or missed-visit emails. You still get confirmations and reminders for your
          bookings.
        </Notice>
      ) : (
        <>
          <p className="text-ink">
            You will get no more review requests or missed-visit emails from {name}. Confirmations and reminders for your bookings still
            come, and other businesses are not affected.
          </p>
          {confirm.isError && <Notice tone="danger">{userMessage(confirm.error)}</Notice>}
          <Button size="lg" className="w-full" loading={confirm.isPending} onClick={() => confirm.mutate()}>
            Unsubscribe
          </Button>
        </>
      )}
    </div>
  );
}
