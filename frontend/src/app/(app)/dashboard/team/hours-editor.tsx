"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useEffect } from "react";
import { useFieldArray, useForm, useWatch, type Control, type FieldErrors, type FieldPath, type UseFormRegister } from "react-hook-form";

import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { useToast } from "@/components/ui/toast";
import { useReplaceHours } from "@/lib/api/hooks/staff";
import type { HoursInterval } from "@/lib/api/types";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { formatDuration } from "@/lib/format/datetime";
import { dayMinutes, WEEKDAYS } from "@/lib/hours/week";

import { hoursSchema, MAX_INTERVALS_PER_DAY, nextInterval, serverFieldFor, toForm, toIntervals, type HoursValues } from "./hours-form";

/**
 * The weekly schedule of one staff member, in the business's local time.
 * Checks run as you type, so an overlap shows next to the
 * intervals concerned before Save is pressed, and Save stays disabled until
 * every day is valid. Saving replaces the whole week in one request.
 */
export function HoursEditor({ staffId, hours, timezone, readOnly }: { staffId: string; hours: HoursInterval[]; timezone: string; readOnly: boolean }) {
  const toast = useToast();
  const replace = useReplaceHours(staffId);
  const form = useForm<HoursValues>({ resolver: zodResolver(hoursSchema), defaultValues: toForm(hours), mode: "onChange" });
  const { control, register, handleSubmit, formState, setValue, getValues, reset, trigger } = form;
  const { errors, isDirty, isValid } = formState;

  // An overlap involves two intervals, but with a resolver react-hook-form only
  // updates the errors of the field that changed. Re-check the whole week on
  // every change, so both intervals show the problem at once.
  const days = useWatch({ control, name: "days" });
  useEffect(() => {
    void trigger("days");
  }, [days, trigger]);
  // Intervals with a problem, counted across the week (errors.days is a sparse array).
  let problemCount = 0;
  for (const day of Object.values(errors.days ?? {})) {
    const intervals = (day as { intervals?: Record<string, unknown> } | undefined)?.intervals;
    if (intervals) problemCount += Object.values(intervals).filter(Boolean).length;
  }

  const submit = handleSubmit(async (values) => {
    const { intervals, origin } = toIntervals(values);
    try {
      const saved = await replace.mutateAsync(intervals);
      reset(toForm(saved));
      toast({ title: "Working hours saved", tone: "success" });
    } catch (error) {
      applyServerErrors(form, error, {}, (path) => serverFieldFor(path, origin) as FieldPath<HoursValues> | undefined);
    }
  });

  function copyMondayToWeekdays() {
    const monday = getValues("days.0.intervals");
    for (let d = 1; d <= 4; d++) setValue(`days.${d}.intervals`, monday.map((iv) => ({ ...iv })), { shouldDirty: true, shouldValidate: true });
  }

  return (
    <form method="post" onSubmit={submit} noValidate className="flex flex-col gap-2">
      <p className="text-sm text-ink-muted">Local times in {timezone}. Add a second interval for a break or a split shift.</p>
      <fieldset disabled={readOnly} className="contents">
        <ol className="flex flex-col border-y border-rule">
          {WEEKDAYS.map(({ name }, d) => (
            <DayRow key={name} day={d} name={name} control={control} register={register} errors={errors} readOnly={readOnly} />
          ))}
        </ol>
      </fieldset>
      {!readOnly && (
        <div className="flex flex-col gap-1">
          {errors.root?.server && <Notice tone="danger">{errors.root.server.message}</Notice>}
          <p aria-live="polite" className="text-sm text-danger">
            {problemCount > 0 ? `Fix ${problemCount === 1 ? "1 problem" : `${problemCount} problems`} before saving.` : ""}
          </p>
          <div className="flex flex-wrap gap-1">
            <Button type="submit" loading={replace.isPending} disabled={!isDirty || !isValid}>
              Save hours
            </Button>
            <Button variant="secondary" onClick={copyMondayToWeekdays}>
              Copy Monday to Tue–Fri
            </Button>
            <Button variant="ghost" disabled={!isDirty || replace.isPending} onClick={() => reset(toForm(hours))}>
              Discard changes
            </Button>
          </div>
        </div>
      )}
    </form>
  );
}

function DayRow({
  day,
  name,
  control,
  register,
  errors,
  readOnly,
}: {
  day: number;
  name: string;
  control: Control<HoursValues>;
  register: UseFormRegister<HoursValues>;
  errors: FieldErrors<HoursValues>;
  readOnly: boolean;
}) {
  const { fields, append, remove } = useFieldArray({ control, name: `days.${day}.intervals` });
  const intervals = useWatch({ control, name: `days.${day}.intervals` }) ?? [];
  const total = dayMinutes(intervals.map((iv, j) => ({ key: String(j), ...iv })));
  const headingId = `day-${day}`;

  return (
    <li className="flex flex-col gap-1 border-b border-rule py-1.5 last:border-b-0 sm:flex-row sm:items-start sm:gap-2">
      <div className="flex items-baseline justify-between gap-1 sm:w-[9rem] sm:shrink-0 sm:flex-col sm:pt-3">
        <h3 id={headingId} className="font-medium text-ink">
          {name}
        </h3>
        <span className="tabular text-sm text-ink-muted">{fields.length ? formatDuration(total) : "Closed"}</span>
      </div>
      <div role="group" aria-labelledby={headingId} className="flex flex-1 flex-col gap-1">
        {fields.map((field, j) => {
          const fieldErrors = errors.days?.[day]?.intervals?.[j];
          return (
            <div key={field.id} className="flex items-start gap-1">
              <FormField
                className="flex-1"
                label={<><span className="sr-only">{name}, interval {j + 1}, </span>From</>}
                error={fieldErrors?.start?.message}
              >
                {(c) => <Input {...c} type="time" step={300} className="tabular" {...register(`days.${day}.intervals.${j}.start`)} />}
              </FormField>
              <FormField
                className="flex-1"
                label={<><span className="sr-only">{name}, interval {j + 1}, </span>To</>}
                error={fieldErrors?.end?.message}
              >
                {(c) => <Input {...c} type="time" step={300} className="tabular" {...register(`days.${day}.intervals.${j}.end`)} />}
              </FormField>
              {!readOnly && (
                <button
                  type="button"
                  className="mt-3 inline-flex size-5 shrink-0 items-center justify-center rounded-md text-ink-muted transition-colors duration-150 hover:bg-sunken hover:text-ink"
                  onClick={() => remove(j)}
                  aria-label={`Remove ${name} interval ${j + 1}`}
                >
                  <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true">
                    <path d="m3 3 8 8M11 3l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                  </svg>
                </button>
              )}
            </div>
          );
        })}
        {!fields.length && <p className="text-sm text-ink-muted sm:pt-3">Not working.</p>}
        {!readOnly && fields.length < MAX_INTERVALS_PER_DAY && (
          <div>
            <Button variant="ghost" size="sm" onClick={() => append(nextInterval(intervals))} aria-label={`Add hours on ${name}`}>
              + {fields.length ? "Add interval" : "Add hours"}
            </Button>
          </div>
        )}
      </div>
    </li>
  );
}
