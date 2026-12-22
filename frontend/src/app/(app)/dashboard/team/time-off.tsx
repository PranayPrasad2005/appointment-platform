"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { Controller, useForm, useWatch } from "react-hook-form";
import { z } from "@/lib/forms/zod";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { EmptyState, ErrorState } from "@/components/ui/empty-state";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { LoadingBlock } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { userMessage } from "@/lib/api/errors";
import { useCreateException, useDeleteException, useExceptions } from "@/lib/api/hooks/exceptions";
import type { AvailabilityException } from "@/lib/api/types";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { addDays, describeWallRange } from "@/lib/format/datetime";

const timeOffSchema = z
  .object({
    allDay: z.boolean(),
    startDate: z.string().min(1, "Choose the first day."),
    endDate: z.string().min(1, "Choose the last day."),
    startTime: z.string(),
    endTime: z.string(),
    reason: z.string().max(200, "At most 200 characters."),
  })
  .superRefine((v, ctx) => {
    if (!v.startDate || !v.endDate) return;
    if (v.allDay) {
      if (v.endDate < v.startDate) ctx.addIssue({ code: "custom", path: ["endDate"], message: "The last day cannot be before the first." });
      return;
    }
    if (!v.startTime) ctx.addIssue({ code: "custom", path: ["startTime"], message: "Choose a start time." });
    if (!v.endTime) ctx.addIssue({ code: "custom", path: ["endTime"], message: "Choose an end time." });
    if (v.startTime && v.endTime && `${v.endDate}T${v.endTime}` <= `${v.startDate}T${v.startTime}`) {
      ctx.addIssue({ code: "custom", path: ["endTime"], message: "The end must be after the start." });
    }
  });

type TimeOffValues = z.infer<typeof timeOffSchema>;

/** Local wall-clock times, as the API expects them (no offset): whole days are midnight to the next midnight. */
export function toExceptionTimes(v: TimeOffValues): { starts_at: string; ends_at: string } {
  return v.allDay
    ? { starts_at: `${v.startDate}T00:00:00`, ends_at: `${addDays(v.endDate, 1)}T00:00:00` }
    : { starts_at: `${v.startDate}T${v.startTime}:00`, ends_at: `${v.endDate}T${v.endTime}:00` };
}

/**
 * A list of time off from today on, with add and delete. With `staffId`, it
 * shows that person's time off and, read-only, the closures of the whole
 * business (which the API returns with it). Without, it is the business
 * holidays list.
 */
export function TimeOffList({
  staffId,
  today,
  timezone,
  readOnly,
  noun,
}: {
  staffId?: string;
  today: string | undefined;
  timezone: string | undefined;
  readOnly: boolean;
  noun: "time off" | "holiday";
}) {
  const exceptions = useExceptions({ from: today, ...(staffId ? { staffId } : {}) });
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState<AvailabilityException | null>(null);

  const rows = (exceptions.data ?? []).filter((ex) => (staffId ? true : ex.staff_id === null));
  const addLabel = noun === "holiday" ? "Add a holiday" : "Add time off";

  let body;
  if (exceptions.isPending) body = <LoadingBlock label={`Loading ${noun}`} rows={2} />;
  else if (exceptions.isError) body = <ErrorState message={userMessage(exceptions.error)} onRetry={() => void exceptions.refetch()} />;
  else if (!rows.length)
    body = (
      <EmptyState title={noun === "holiday" ? "No holidays coming up" : "No time off coming up"}>
        {noun === "holiday"
          ? "Close the whole business for a festival or a day off: nobody can be booked then."
          : "Leave, a doctor's appointment, a training day: no bookings are offered in that time."}
      </EmptyState>
    );
  else
    body = (
      <ul className="flex flex-col border-y border-rule">
        {rows.map((ex) => {
          const range = describeWallRange(ex.starts_at, ex.ends_at);
          const businessWide = ex.staff_id === null;
          const canDelete = !readOnly && (noun === "holiday" || !businessWide);
          return (
            <li key={ex.id} className="flex items-start justify-between gap-1 border-b border-rule py-1.5 last:border-b-0">
              <div className="flex min-w-0 flex-col gap-0.5">
                <span className="tabular text-ink">{range.text}</span>
                <span className="flex flex-wrap items-center gap-1 text-sm text-ink-muted">
                  {staffId && businessWide && <Badge tone="warning">Business closed</Badge>}
                  {range.allDay && <span>All day</span>}
                  {ex.reason && <span>{ex.reason}</span>}
                </span>
              </div>
              {canDelete && (
                <Button variant="ghost" size="sm" onClick={() => setDeleting(ex)} aria-label={`Delete ${noun} on ${range.text}`}>
                  Delete
                </Button>
              )}
            </li>
          );
        })}
      </ul>
    );

  return (
    <div className="flex flex-col gap-2">
      {body}
      {!readOnly && (
        <div>
          <Button variant="secondary" onClick={() => setAdding(true)} disabled={!today}>
            {addLabel}
          </Button>
        </div>
      )}
      <Dialog open={adding} onOpenChange={setAdding}>
        {adding && today && (
          <DialogContent
            title={addLabel}
            description={`In the business's local time${timezone ? ` (${timezone})` : ""}. Existing bookings are not cancelled.`}
          >
            <TimeOffForm staffId={staffId} today={today} defaultAllDay noun={noun} onDone={() => setAdding(false)} />
          </DialogContent>
        )}
      </Dialog>
      <DeleteTimeOffDialog exception={deleting} noun={noun} onClose={() => setDeleting(null)} />
    </div>
  );
}

function TimeOffForm({
  staffId,
  today,
  defaultAllDay,
  noun,
  onDone,
}: {
  staffId: string | undefined;
  today: string;
  defaultAllDay: boolean;
  noun: "time off" | "holiday";
  onDone: () => void;
}) {
  const toast = useToast();
  const create = useCreateException();
  const form = useForm<TimeOffValues>({
    resolver: zodResolver(timeOffSchema),
    defaultValues: { allDay: defaultAllDay, startDate: today, endDate: today, startTime: "13:00", endTime: "17:00", reason: "" },
    mode: "onTouched",
  });
  const { register, handleSubmit, control, formState } = form;
  const { errors } = formState;
  const allDay = useWatch({ control, name: "allDay" });

  const submit = handleSubmit(async (values) => {
    try {
      await create.mutateAsync({ ...(staffId ? { staff_id: staffId } : {}), ...toExceptionTimes(values), reason: values.reason.trim() || null });
      toast({ title: noun === "holiday" ? "Holiday added" : "Time off added", tone: "success" });
      onDone();
    } catch (error) {
      applyServerErrors(form, error, {}, { starts_at: "startDate", ends_at: "endDate", reason: "reason" });
    }
  });

  return (
    <form method="post" onSubmit={submit} noValidate className="flex flex-col gap-2">
      <Controller
        control={control}
        name="allDay"
        render={({ field }) => <Checkbox checked={field.value} onCheckedChange={field.onChange} label="Whole days" />}
      />
      <div className="grid grid-cols-2 gap-1">
        <FormField label={allDay ? "First day" : "From"} error={errors.startDate?.message} required>
          {(c) => <Input {...c} type="date" min={today} {...register("startDate")} />}
        </FormField>
        <FormField label={allDay ? "Last day" : "Until"} error={errors.endDate?.message} required>
          {(c) => <Input {...c} type="date" min={today} {...register("endDate")} />}
        </FormField>
        {!allDay && (
          <>
            <FormField label="Start time" error={errors.startTime?.message} required>
              {(c) => <Input {...c} type="time" step={300} className="tabular" {...register("startTime")} />}
            </FormField>
            <FormField label="End time" error={errors.endTime?.message} required>
              {(c) => <Input {...c} type="time" step={300} className="tabular" {...register("endTime")} />}
            </FormField>
          </>
        )}
      </div>
      <FormField label="Reason" hint="Optional. Only your team sees it." error={errors.reason?.message}>
        {(c) => <Input {...c} autoComplete="off" placeholder={noun === "holiday" ? "Diwali" : "Annual leave"} {...register("reason")} />}
      </FormField>
      {errors.root?.server && <Notice tone="danger">{errors.root.server.message}</Notice>}
      <div className="flex justify-end">
        <Button type="submit" loading={create.isPending}>
          {noun === "holiday" ? "Add holiday" : "Add time off"}
        </Button>
      </div>
    </form>
  );
}

function DeleteTimeOffDialog({ exception, noun, onClose }: { exception: AvailabilityException | null; noun: string; onClose: () => void }) {
  const remove = useDeleteException();
  const toast = useToast();
  const [error, setError] = useState<string>();

  return (
    <ConfirmDialog
      open={exception !== null}
      onOpenChange={(open) => {
        if (!open) {
          setError(undefined);
          onClose();
        }
      }}
      title={`Delete this ${noun}?`}
      description={exception ? describeWallRange(exception.starts_at, exception.ends_at).text : undefined}
      confirmLabel="Delete"
      tone="danger"
      pending={remove.isPending}
      error={error}
      onConfirm={() => {
        if (!exception) return;
        remove.mutate(exception.id, {
          onSuccess: () => {
            toast({ title: "Deleted", description: "Those hours can be booked again.", tone: "success" });
            onClose();
          },
          onError: (cause) => setError(userMessage(cause)),
        });
      }}
    >
      <p className="text-sm text-ink">Customers will be able to book that time again, within working hours.</p>
    </ConfirmDialog>
  );
}
