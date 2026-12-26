"use client";

import { Dialog, DialogContent } from "@/components/ui/dialog";
import { ErrorState } from "@/components/ui/empty-state";
import { LoadingBlock } from "@/components/ui/skeleton";
import { ApiError, userMessage } from "@/lib/api/errors";
import { useEmailPreview, type AutomationKind } from "@/lib/api/hooks/settings";

export interface PreviewRequest {
  kind: AutomationKind;
  /** The link in the form, saved or not; empty shows an example. */
  reviewLink: string;
}

const TITLES: Record<AutomationKind, string> = {
  reminder: "Reminder",
  review_request: "Review request",
  no_show: "Missed-visit email",
  daily_summary: "Daily summary",
};

/** The real email with an invented visit. For review requests, the website the link really opens is named. */
export function EmailPreview({ request, onClose }: { request: PreviewRequest | null; onClose: () => void }) {
  return (
    <Dialog open={request !== null} onOpenChange={(open) => !open && onClose()}>
      {request && (
        <DialogContent title={`Preview: ${TITLES[request.kind]}`} description="With an example visit. The links in it do nothing.">
          <Body request={request} />
        </DialogContent>
      )}
    </Dialog>
  );
}

function Body({ request }: { request: PreviewRequest }) {
  const preview = useEmailPreview(request.kind, request.reviewLink);
  if (preview.isPending) return <LoadingBlock label="Loading the preview" />;
  if (preview.isError) {
    const linkError = preview.error instanceof ApiError ? preview.error.fieldErrors.review_link : undefined;
    return <ErrorState title="No preview" message={linkError ?? userMessage(preview.error)} onRetry={() => void preview.refetch()} />;
  }
  const { subject, text, review_host } = preview.data;
  return (
    <div className="flex flex-col gap-2">
      {review_host && (
        <p className="text-sm text-ink">
          The review link opens <strong className="font-medium break-all">{review_host}</strong>. Check that this is the website you mean.
        </p>
      )}
      <p className="font-medium text-ink">{subject}</p>
      <p className="border-t border-rule pt-2 text-sm whitespace-pre-line text-ink [overflow-wrap:anywhere]">{text.trim()}</p>
    </div>
  );
}
