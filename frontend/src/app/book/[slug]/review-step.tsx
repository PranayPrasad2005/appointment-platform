"use client";

import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import type { PublicInfo, PublicService } from "@/lib/api/types";
import { formatDate, formatTime } from "@/lib/format/datetime";
import { formatMoney } from "@/lib/format/money";
import { describeMinutes } from "@/lib/format/units";
import type { Details } from "@/lib/public/details-form";
import type { ChosenTime, Step } from "@/lib/public/flow";
import { useCountdown } from "@/lib/public/use-countdown";
import { zoneLabel } from "@/lib/public/zone";

import { StepHeading } from "./step-heading";

type EditStep = Exclude<Step, "done" | "review">;

export function ReviewStep({
  info,
  service,
  staffId,
  time,
  details,
  notice,
  error,
  busyMessage,
  retryUntil,
  pending,
  focus,
  onEdit,
  onConfirm,
}: {
  info: PublicInfo;
  service: PublicService;
  staffId: string | null;
  time: ChosenTime;
  details: Details;
  notice: string | null;
  error: string | null;
  busyMessage: string | null;
  retryUntil: number | null;
  pending: boolean;
  focus: boolean;
  onEdit: (step: EditStep) => void;
  onConfirm: () => void;
}) {
  const tz = info.timezone;
  const wait = useCountdown(retryUntil);
  const person = staffId ? (service.staff.find((s) => s.id === staffId)?.name ?? "") : null;
  const single = service.staff.length === 1 ? service.staff[0]!.name : null;

  return (
    <div className="flex flex-col gap-2">
      <StepHeading focus={focus}>Check and confirm</StepHeading>
      {notice && <Notice tone="warning">{notice}</Notice>}
      <dl className="flex flex-col border-t border-rule">
        <Row label="Service" onEdit={() => onEdit("service")} editLabel="Change service">
          {service.name}
          <span className="block text-sm text-ink-muted">{formatMoney(service.price_minor, service.currency)}</span>
        </Row>
        {service.staff.length > 1 ? (
          <Row label="With" onEdit={() => onEdit("staff")} editLabel="Change person">
            {person ?? "Any available"}
          </Row>
        ) : (
          single && <Row label="With">{single}</Row>
        )}
        <Row label="When" onEdit={() => onEdit("time")} editLabel="Change date and time">
          {formatDate(time.start_at, tz)}
          <span className="tabular block">
            {formatTime(time.start_at, tz)} – {formatTime(time.end_at, tz)}
          </span>
          <span className="block text-sm text-ink-muted">{zoneLabel(tz, new Date(time.start_at))}</span>
        </Row>
        <Row label="Your details" onEdit={() => onEdit("details")} editLabel="Change your details">
          <span className="block [overflow-wrap:anywhere]">{details.name}</span>
          <span className="tabular block">{details.phone}</span>
          {details.email && <span className="block [overflow-wrap:anywhere]">{details.email}</span>}
          {details.note && <span className="block text-sm text-ink-muted [overflow-wrap:anywhere]">“{details.note}”</span>}
        </Row>
      </dl>

      {busyMessage && <Notice>{busyMessage}</Notice>}
      {wait > 0 ? (
        <Notice tone="warning">
          Too many attempts. Try again in {wait} second{wait === 1 ? "" : "s"}.
        </Notice>
      ) : (
        error && <Notice tone="danger">{error}</Notice>
      )}
      <Button size="lg" className="w-full" onClick={onConfirm} loading={pending} disabled={wait > 0}>
        Confirm booking
      </Button>
      <p className="text-sm text-ink-muted">
        You can cancel online until {info.cancel_cutoff_minutes ? `${describeMinutes(info.cancel_cutoff_minutes)} before` : "the start of"} your
        appointment.
      </p>
    </div>
  );
}

function Row({ label, children, onEdit, editLabel }: { label: string; children: ReactNode; onEdit?: () => void; editLabel?: string }) {
  return (
    <div className="flex items-start gap-2 border-b border-rule py-1.5">
      <dt className="w-10 shrink-0 text-sm text-ink-muted">{label}</dt>
      {/* The button is inside the dd: in a <dl>, a row may hold only dt and dd. */}
      <dd className="flex min-w-0 flex-1 items-start gap-2 text-base text-ink">
        <div className="min-w-0 flex-1">{children}</div>
        {onEdit && (
          <button
            type="button"
            onClick={onEdit}
            aria-label={editLabel}
            className="inline-flex min-h-6 shrink-0 items-center rounded-md px-1 text-sm text-accent hover:bg-sunken"
          >
            Change
          </button>
        )}
      </dd>
    </div>
  );
}
