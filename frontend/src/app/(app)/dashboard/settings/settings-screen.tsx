"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useEffect, useMemo, useState } from "react";
import { Controller, useForm, useWatch } from "react-hook-form";

import { BookingLink } from "@/components/dashboard/booking-link";
import { EmailNotice } from "@/components/dashboard/email-notice";
import { Button } from "@/components/ui/button";
import { Combobox } from "@/components/ui/combobox";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { ErrorState } from "@/components/ui/empty-state";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { InputGroup } from "@/components/ui/input-group";
import { Notice } from "@/components/ui/notice";
import { PageHeader, Section } from "@/components/ui/page-header";
import { Select } from "@/components/ui/select";
import { LoadingBlock } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/components/ui/toast";
import { userMessage } from "@/lib/api/errors";
import { useBookingOptions, useBookingSettings, useUpdateSettings, type AutomationKind } from "@/lib/api/hooks/settings";
import type { BookingOptions, BookingSettings } from "@/lib/api/types";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { formatDateTime } from "@/lib/format/datetime";
import { countryName, countryOptions, timezoneOptions } from "@/lib/format/places";
import { cn } from "@/lib/cn";
import { PRODUCT_NAME } from "@/lib/product";
import { useCan, useMe } from "@/lib/session/me";

import { EmailPreview, type PreviewRequest } from "./email-preview";
import {
  SERVER_CODES,
  SERVER_FIELDS,
  SLOT_INTERVALS,
  settingsSchema,
  toForm,
  toPatch,
  type SettingsValues,
} from "./settings-form";

/** The emails that go out by themselves, in the order a customer would get them. */
const AUTOMATIC_EMAILS: { kind: AutomationKind; name: "reminderEmails" | "reviewEmails" | "noShowEmails" | "summaryEmails"; label: string; hint: string }[] = [
  { kind: "reminder", name: "reminderEmails", label: "Remind customers", hint: "The day before a booking, 24 hours ahead." },
  {
    kind: "review_request",
    name: "reviewEmails",
    label: "Ask for a review",
    hint: "2 hours after you mark a visit completed. Every customer is asked alike, at most once in 90 days.",
  },
  {
    kind: "no_show",
    name: "noShowEmails",
    label: "Write after a missed visit",
    hint: "The morning after you mark a no-show, unless the customer has booked again.",
  },
  { kind: "daily_summary", name: "summaryEmails", label: "Daily summary for owners", hint: "At 8 in the morning: how many bookings today, and how many visits are not marked yet." },
];

export function SettingsScreen() {
  const settings = useBookingSettings();
  const options = useBookingOptions();
  const can = useCan();

  return (
    <>
      <PageHeader
        title="Settings"
        description="How and when customers can book with you."
        kicker={can.manage ? undefined : "View only: ask an owner or manager to change these."}
      />
      {settings.isPending || options.isPending ? (
        <LoadingBlock label="Loading settings" rows={6} />
      ) : settings.isError || options.isError ? (
        <ErrorState
          message={userMessage(settings.error ?? options.error)}
          onRetry={() => {
            void settings.refetch();
            void options.refetch();
          }}
        />
      ) : (
        <SettingsForm settings={settings.data} options={options.data} readOnly={!can.manage} />
      )}
    </>
  );
}

function SettingsForm({ settings, options, readOnly }: { settings: BookingSettings; options: BookingOptions; readOnly: boolean }) {
  const me = useMe();
  const toast = useToast();
  const update = useUpdateSettings();
  const [confirmTimezone, setConfirmTimezone] = useState<SettingsValues | null>(null);

  const [preview, setPreview] = useState<PreviewRequest | null>(null);

  const form = useForm<SettingsValues>({
    resolver: zodResolver(settingsSchema),
    defaultValues: toForm(settings),
    mode: "onTouched",
  });
  const { register, control, handleSubmit, formState, reset, setValue } = form;
  const { errors, isDirty } = formState;

  // Another tab or a refetch changed the stored settings: show them, unless the owner is mid-edit.
  useEffect(() => {
    if (!form.formState.isDirty) reset(toForm(settings));
  }, [settings, reset, form]);

  const [country, timezone, leadUnit, publicBooking] = useWatch({ control, name: ["country_code", "timezone", "leadUnit", "publicBooking"] });
  const countryChoices = useMemo(() => countryOptions(options), [options]);
  const zoneChoices = useMemo(() => timezoneOptions(options, settings.timezone), [options, settings.timezone]);
  const countryZones = options.countries.find((c) => c.code === country)?.timezones ?? [];
  const suggestedZone = countryZones.length === 1 && countryZones[0] !== timezone ? countryZones[0] : undefined;
  const unitOptions = [
    ...(leadUnit === "minutes" ? [{ value: "minutes", label: "minutes" }] : []),
    { value: "hours", label: "hours" },
    { value: "days", label: "days" },
  ];

  async function save(values: SettingsValues) {
    const patch = toPatch(values, settings);
    if (!Object.keys(patch).length) {
      reset(values);
      return;
    }
    try {
      const saved = await update.mutateAsync(patch);
      reset(toForm(saved));
      setConfirmTimezone(null);
      toast({ title: "Settings saved", tone: "success" });
    } catch (error) {
      setConfirmTimezone(null);
      applyServerErrors(form, error, SERVER_CODES, SERVER_FIELDS);
    }
  }

  async function openPreview(kind: AutomationKind) {
    // A link with a mistake in it gets its message in the form, not in the preview.
    if (kind === "review_request" && !(await form.trigger("reviewLink")) && form.getValues("reviewLink")) return;
    setPreview({ kind, reviewLink: form.getValues("reviewLink").trim() });
  }

  const submit = handleSubmit((values) => {
    // A new timezone changes how working hours are read: say so before saving.
    if (values.timezone !== settings.timezone) setConfirmTimezone(values);
    else void save(values);
  });

  return (
    <form method="post" onSubmit={submit} noValidate className="flex flex-col gap-4">
      <EmailNotice canEmailCustomers={settings.can_email_customers} onlyCustomers />
      <fieldset disabled={readOnly} className="contents">
        <Section id="place" title="Where you are" description={`Dates and times everywhere in ${PRODUCT_NAME} use this timezone, whatever your phone is set to.`}>
          <div className="grid gap-2 sm:grid-cols-2">
            <FormField
              label="Country"
              hint="Sets the phone number format and the currency of new services."
              error={errors.country_code?.message}
            >
              {(control_) => (
                <Controller
                  control={control}
                  name="country_code"
                  render={({ field }) => (
                    <Combobox
                      {...control_}
                      ref={field.ref}
                      options={countryChoices}
                      value={field.value}
                      onChange={field.onChange}
                      placeholder="Type a country"
                      disabled={readOnly}
                    />
                  )}
                />
              )}
            </FormField>
            <FormField label="Timezone" hint="Type a city or country, e.g. Kolkata or India." error={errors.timezone?.message} required>
              {(control_) => (
                <Controller
                  control={control}
                  name="timezone"
                  render={({ field }) => (
                    <Combobox
                      {...control_}
                      ref={field.ref}
                      options={zoneChoices}
                      value={field.value}
                      onChange={field.onChange}
                      suggested={countryZones}
                      suggestedLabel={country ? `In ${countryName(country)}` : "Suggested"}
                      placeholder="Type a city"
                      disabled={readOnly}
                    />
                  )}
                />
              )}
            </FormField>
          </div>
          {suggestedZone && !readOnly && (
            <Notice
              tone="info"
              action={
                <Button variant="secondary" size="sm" onClick={() => setValue("timezone", suggestedZone, { shouldDirty: true, shouldValidate: true })}>
                  Use {suggestedZone}
                </Button>
              }
            >
              {countryName(country)} uses {suggestedZone}.
            </Notice>
          )}
        </Section>

        <Section id="window" title="When customers can book" description="Online bookings only. From the dashboard you can always book, even at short notice.">
          <div className="grid gap-2 sm:grid-cols-2">
            <FormField
              label="Lead time"
              hint="How much notice you need before an online booking."
              error={errors.leadValue?.message}
            >
              {(control_) => (
                <div className="flex gap-1">
                  <div className="min-w-0 flex-1">
                    <Input {...control_} type="number" inputMode="decimal" min={0} step="any" className="tabular" {...register("leadValue", { valueAsNumber: true })} />
                  </div>
                  <div className="w-[7.5rem] shrink-0">
                    <Controller
                      control={control}
                      name="leadUnit"
                      render={({ field }) => (
                        <Select aria-label="Lead time unit" options={unitOptions} value={field.value} onValueChange={field.onChange} disabled={readOnly} />
                      )}
                    />
                  </div>
                </div>
              )}
            </FormField>
            <FormField
              label="Book ahead up to"
              hint="How far into the future customers can book."
              error={errors.horizonDays?.message}
            >
              {(control_) => (
                <InputGroup suffix="days">
                  <Input {...control_} type="number" inputMode="numeric" min={1} step={1} className="tabular" {...register("horizonDays", { valueAsNumber: true })} />
                </InputGroup>
              )}
            </FormField>
            <FormField
              label="Cancellation cutoff"
              hint="Customers can cancel online until this long before the start. Up to 168 hours (7 days)."
              error={errors.cutoffHours?.message}
            >
              {(control_) => (
                <InputGroup suffix="hours">
                  <Input {...control_} type="number" inputMode="decimal" min={0} max={168} step={0.25} className="tabular" {...register("cutoffHours", { valueAsNumber: true })} />
                </InputGroup>
              )}
            </FormField>
            <FormField label="Start times every" hint="Slots offered to customers: 9:00, 9:15, 9:30…" error={errors.slotInterval?.message}>
              {(control_) => (
                <Controller
                  control={control}
                  name="slotInterval"
                  render={({ field }) => (
                    <Select
                      {...control_}
                      ref={field.ref}
                      options={SLOT_INTERVALS.map((minutes) => ({ value: String(minutes), label: minutes === 60 ? "60 minutes (on the hour)" : `${minutes} minutes` }))}
                      value={field.value}
                      onValueChange={field.onChange}
                      disabled={readOnly}
                    />
                  )}
                />
              )}
            </FormField>
          </div>
        </Section>

        <Section id="public" title="Online booking" description="Your booking page, where customers book without calling you.">
          <FormField
            label="Accept online bookings"
            hint={publicBooking ? "On: customers can book from your link." : "Off: your link shows “not found”."}
            error={errors.publicBooking?.message}
          >
            {(control_) => (
              <Controller
                control={control}
                name="publicBooking"
                render={({ field }) => (
                  <Switch {...control_} ref={field.ref} checked={field.value} onCheckedChange={field.onChange} disabled={readOnly} />
                )}
              />
            )}
          </FormField>
          {!publicBooking && (
            <Notice tone="warning" title="Online booking is off">
              Anyone who opens your booking link sees a &ldquo;not found&rdquo; page, and no one can book online. Bookings you
              add from the dashboard still work.{settings.public_booking_enabled ? " Save to switch it off." : ""}
            </Notice>
          )}
          <div className="flex flex-col gap-0.5">
            <p className="text-sm font-medium text-ink">Your booking link</p>
            <BookingLink slug={me.tenant.slug} name={me.tenant.name} enabled={settings.public_booking_enabled} />
          </div>
          <FormField
            label="Email owners about online bookings"
            hint="Each owner with a confirmed address gets a message when a customer books or cancels online."
            error={errors.ownerEmails?.message}
          >
            {(control_) => (
              <Controller
                control={control}
                name="ownerEmails"
                render={({ field }) => (
                  <Switch {...control_} ref={field.ref} checked={field.value} onCheckedChange={field.onChange} disabled={readOnly} />
                )}
              />
            )}
          </FormField>
        </Section>

        <Section
          id="automatic"
          title="Automatic emails"
          description="Sent for you at the right time. Review requests and missed-visit emails are never sent between 9 at night and 9 in the morning, and customers can unsubscribe from them."
        >
          {AUTOMATIC_EMAILS.map(({ kind, name, label, hint }) => (
            <div key={kind} className="flex flex-col gap-2">
              <div className="flex items-start justify-between gap-2">
                <FormField label={label} hint={hint} error={errors[name]?.message}>
                  {(control_) => (
                    <Controller
                      control={control}
                      name={name}
                      render={({ field }) => (
                        <Switch {...control_} ref={field.ref} checked={field.value} onCheckedChange={field.onChange} disabled={readOnly} />
                      )}
                    />
                  )}
                </FormField>
                {!readOnly && (
                  <Button variant="secondary" size="sm" aria-label={`Preview: ${label}`} onClick={() => void openPreview(kind)}>
                    Preview
                  </Button>
                )}
              </div>
              {kind === "review_request" && (
                <FormField
                  label="Review link"
                  hint="Where customers can review you, e.g. your Google review link. Customers see the full address."
                  error={errors.reviewLink?.message}
                >
                  {(control_) => <Input {...control_} type="url" inputMode="url" placeholder="https://" {...register("reviewLink")} />}
                </FormField>
              )}
            </div>
          ))}
        </Section>
      </fieldset>

      {!readOnly && (
        // Sticks above the phone's tab bar (and the bottom of the window) only while there is something to save.
        <div className={cn("flex flex-col gap-1 border-t border-rule bg-paper py-2", isDirty && "sticky bottom-7 z-10 lg:bottom-0")}>
          {errors.root?.server && <Notice tone="danger">{errors.root.server.message}</Notice>}
          <div className="flex flex-wrap items-center gap-1">
            <Button type="submit" loading={update.isPending} disabled={!isDirty}>
              Save settings
            </Button>
            <Button variant="ghost" disabled={!isDirty || update.isPending} onClick={() => reset(toForm(settings))}>
              Discard changes
            </Button>
            {!isDirty && <span className="text-sm text-ink-muted">No unsaved changes.</span>}
          </div>
        </div>
      )}

      <EmailPreview request={preview} onClose={() => setPreview(null)} />

      <ConfirmDialog
        open={confirmTimezone !== null}
        onOpenChange={(open) => !open && setConfirmTimezone(null)}
        title={`Change the timezone to ${confirmTimezone?.timezone ?? ""}?`}
        confirmLabel="Change timezone"
        pending={update.isPending}
        onConfirm={() => confirmTimezone && void save(confirmTimezone)}
      >
        <TimezoneChangeExplainer from={settings.timezone} to={confirmTimezone?.timezone ?? settings.timezone} />
      </ConfirmDialog>
    </form>
  );
}

function TimezoneChangeExplainer({ from, to }: { from: string; to: string }) {
  // A fixed example moment, so the explanation shows real clock times in both zones.
  const example = new Date();
  example.setUTCHours(4, 30, 0, 0);
  return (
    <div className="flex flex-col gap-1 text-sm text-ink">
      <p>
        <span className="font-medium">Existing bookings keep their times.</span> Each is a fixed moment, so it now shows at the clock
        time of the new zone: a booking at {formatDateTime(example, from)} in {from} shows as {formatDateTime(example, to)} in {to}.
      </p>
      <p>
        <span className="font-medium">Working hours and time off are read in the new zone.</span> They are local clock times, so
        09:00&ndash;17:00 stays 09:00&ndash;17:00, now in {to}, and the open slots move with them.
      </p>
    </div>
  );
}
