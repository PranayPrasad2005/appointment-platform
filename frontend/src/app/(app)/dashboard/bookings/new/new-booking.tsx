"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useDeferredValue, useState } from "react";
import { Controller, useForm, useWatch, type UseFormReturn } from "react-hook-form";

import { Button } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/empty-state";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { PageHeader, Section } from "@/components/ui/page-header";
import { Select } from "@/components/ui/select";
import { LoadingBlock, Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { Textarea } from "@/components/ui/textarea";
import { useToast } from "@/components/ui/toast";
import { ApiError, userMessage } from "@/lib/api/errors";
import { postBooking, useAvailability, useInvalidateBookings } from "@/lib/api/hooks/bookings";
import { useCreateCustomer, useCustomer, useCustomerSearch } from "@/lib/api/hooks/customers";
import { useServices } from "@/lib/api/hooks/services";
import { useBookingSettings } from "@/lib/api/hooks/settings";
import { useStaffList } from "@/lib/api/hooks/staff";
import type { Staff } from "@/lib/api/types";
import { BookingSubmitter, isSlotConflict } from "@/lib/booking/submit";
import { calendarSearch, parseNewBooking } from "@/lib/calendar/url-state";
import { cn } from "@/lib/cn";
import { formatDuration, formatTime, todayKey } from "@/lib/format/datetime";
import { formatMoney } from "@/lib/format/money";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { ownStaff, useCan, useMe } from "@/lib/session/me";
import { useSearchState } from "@/lib/use-search-state";

import { ConfirmationEmail } from "./confirmation-email";
import { ANYONE, bookingSchema, emptyBooking, FIELD_MAP, groupSlots, toBookingBody, type BookingValues } from "./booking-form";

/** A booking made at the front desk or on the phone (source "staff"). */
export function NewBooking() {
  const me = useMe();
  const can = useCan();
  const settings = useBookingSettings();
  const services = useServices();
  const staff = useStaffList();
  const { params } = useSearchState();

  if (settings.isPending || services.isPending || staff.isPending) return <LoadingBlock label="Loading" />;
  const failed = settings.error ?? services.error ?? staff.error;
  if (failed || !settings.data || !services.data || !staff.data)
    return <ErrorState message={userMessage(failed)} onRetry={() => (settings.refetch(), services.refetch(), staff.refetch())} />;

  const mine = ownStaff(me, staff.data);
  const header = <PageHeader title="New booking" description="For a walk-in or a phone call." />;
  if (!can.manage && !mine)
    return (
      <>
        {header}
        <Notice tone="warning" title="Your login is not linked to a team member yet">
          Ask an owner or manager to link it on the Team screen before making bookings.
        </Notice>
      </>
    );

  const prefill = parseNewBooking(params);
  return (
    <>
      {header}
      <BookingForm
        timezone={settings.data.timezone}
        canEmail={settings.data.can_email_customers}
        services={services.data.filter((service) => service.active && (can.manage || mine!.service_ids.includes(service.id)))}
        staff={staff.data.filter((member) => member.active)}
        mine={can.manage ? null : mine}
        initial={emptyBooking(
          {
            date: prefill.date ?? todayKey(settings.data.timezone),
            staffId: can.manage ? prefill.staff : mine!.id,
            customerId: can.manage ? prefill.customer : null,
          },
          can.manage,
        )}
      />
    </>
  );
}

function BookingForm({
  timezone,
  canEmail,
  services,
  staff,
  mine,
  initial,
}: {
  timezone: string;
  /** Whether this business may email its customers (an owner has confirmed their address). */
  canEmail: boolean;
  services: { id: string; name: string; duration_minutes: number; price_minor: number; currency: string }[];
  staff: Staff[];
  /** The staff login's own staff member; null for owners and managers. */
  mine: Staff | null;
  initial: BookingValues;
}) {
  const router = useRouter();
  const toast = useToast();
  const invalidate = useInvalidateBookings();
  const createCustomer = useCreateCustomer();
  const [submitter] = useState(() => new BookingSubmitter<ReturnType<typeof toBookingBody>>());
  const [conflict, setConflict] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [duplicateOf, setDuplicateOf] = useState<string | null>(null);

  const form = useForm<BookingValues>({ resolver: zodResolver(bookingSchema), defaultValues: initial, mode: "onTouched" });
  const { control, register, setValue, formState } = form;
  const { errors, isSubmitting } = formState;
  const [serviceId, staffId, date] = useWatch({ control, name: ["serviceId", "staffId", "date"] });
  const slots = useAvailability(serviceId || null, date || null, staffId && staffId !== ANYONE ? staffId : null);
  const service = services.find((item) => item.id === serviceId);
  const performers = staff.filter((member) => !serviceId || member.service_ids.includes(serviceId));

  const resetTime = () => setValue("startAt", "", { shouldValidate: false });

  const onSubmit = form.handleSubmit(async (values) => {
    setConflict(null);
    setDuplicateOf(null);
    let customerId = values.customerMode === "existing" ? values.customerId : null;

    if (!mine && values.customerMode === "new") {
      try {
        const created = await createCustomer.mutateAsync({
          name: values.name,
          phone: values.phone,
          ...(values.email ? { email: values.email } : {}),
          whatsapp_opt_in: false,
        });
        customerId = created.id;
        // From now on this is an existing customer, so a retry does not try to create them again.
        setValue("customerMode", "existing");
        setValue("customerId", created.id);
      } catch (error) {
        if (error instanceof ApiError && error.code === "duplicate_phone" && error.detail("existing_id")) {
          setDuplicateOf(error.detail("existing_id")!);
          form.setError("phone", { type: "server", message: "A customer with this phone number already exists." });
        } else {
          applyServerErrors(form, error, { invalid_phone: "phone" });
        }
        return;
      }
    }

    try {
      const booking = await submitter.submit(toBookingBody(values, customerId), postBooking, {
        onRetry: (_attempt, wait) => setBusy(`The booking system is busy. Trying again in ${wait} second${wait === 1 ? "" : "s"}…`),
      });
      setBusy(null);
      await invalidate();
      toast({
        title: "Booking made",
        description: `${booking.customer_name}, ${booking.service_name}, ${formatTime(booking.start_at, timezone)}`,
        tone: "success",
      });
      router.push(`/dashboard/calendar${calendarSearch({ view: "day", date: values.date, staff: booking.staff_id, booking: booking.id })}`);
    } catch (error) {
      setBusy(null);
      if (isSlotConflict(error)) {
        setConflict("That time was just taken. The open times below are up to date: pick another.");
        resetTime();
        await slots.refetch();
        return;
      }
      applyServerErrors(
        form,
        error,
        { invalid_phone: "phone", staff_unavailable: "staffId", service_unavailable: "serviceId" },
        FIELD_MAP,
      );
    }
  });

  return (
    <form method="post" onSubmit={onSubmit} noValidate className="flex max-w-[44rem] flex-col gap-3">
      <Section id="customer" title="Customer">
        {mine ? (
          <NewCustomerFields form={form} />
        ) : (
          <CustomerChooser form={form} duplicateOf={duplicateOf} onUseExisting={(id) => {
            setDuplicateOf(null);
            form.clearErrors("phone");
            setValue("customerMode", "existing");
            setValue("customerId", id, { shouldValidate: true });
          }} />
        )}
      </Section>

      <Section id="when" title="Service and time">
        <div className="grid gap-2 sm:grid-cols-2">
          <FormField label="Service" required error={errors.serviceId?.message}>
            {(field) => (
              <Controller
                control={control}
                name="serviceId"
                render={({ field: { value, onChange } }) => (
                  <Select
                    {...field}
                    value={value || undefined}
                    placeholder={services.length ? "Choose a service" : "No services you can book"}
                    disabled={!services.length}
                    onValueChange={(next) => {
                      onChange(next);
                      resetTime();
                      if (staffId !== ANYONE && !staff.find((member) => member.id === staffId)?.service_ids.includes(next) && !mine)
                        setValue("staffId", ANYONE);
                    }}
                    options={services.map((item) => ({
                      value: item.id,
                      label: `${item.name} · ${formatDuration(item.duration_minutes)} · ${formatMoney(item.price_minor, item.currency)}`,
                    }))}
                  />
                )}
              />
            )}
          </FormField>
          {mine ? (
            <FormField label="With" hint="Staff book for themselves.">
              {(field) => <Input {...field} value={mine.name} readOnly disabled />}
            </FormField>
          ) : (
            <FormField label="With" error={errors.staffId?.message}>
              {(field) => (
                <Controller
                  control={control}
                  name="staffId"
                  render={({ field: { value, onChange } }) => (
                    <Select
                      {...field}
                      value={value}
                      onValueChange={(next) => {
                        onChange(next);
                        resetTime();
                      }}
                      options={[
                        { value: ANYONE, label: "Anyone available" },
                        ...performers.map((member) => ({ value: member.id, label: member.name })),
                      ]}
                    />
                  )}
                />
              )}
            </FormField>
          )}
          <FormField label="Date" required error={errors.date?.message}>
            {(field) => (
              <Input
                {...field}
                type="date"
                {...register("date", { onChange: () => resetTime() })}
              />
            )}
          </FormField>
        </div>

        {conflict && <Notice tone="warning" title="Someone else booked that time">{conflict}</Notice>}

        <FormField
          label="Time"
          required
          error={errors.startAt?.message}
          hint={service ? `${formatDuration(service.duration_minutes)}, times in the business's timezone.` : "Choose a service to see open times."}
        >
          {(field) => (
            <Controller
              control={control}
              name="startAt"
              render={({ field: { value, onChange } }) => (
                <div id={field.id} role="group" aria-label="Open times" aria-describedby={field["aria-describedby"]} className="flex flex-col gap-1.5">
                  {!serviceId ? null : slots.isPending ? (
                    <Skeleton className="h-5 w-full" />
                  ) : slots.error ? (
                    <ErrorState message={userMessage(slots.error)} onRetry={() => slots.refetch()} />
                  ) : !slots.data?.slots.length ? (
                    <p className="text-sm text-ink-muted">No open times on this day. Try another day or anyone available.</p>
                  ) : (
                    groupSlots(slots.data.slots).map((group) => (
                      <div key={group.period} role="group" aria-label={group.period} className="flex flex-col gap-0.5">
                        <span className="text-xs font-medium tracking-wide text-ink-muted uppercase">{group.period}</span>
                        <div className="flex flex-wrap gap-0.5">
                          {group.slots.map((slot) => {
                            const selected = value === slot.start_at;
                            return (
                              <button
                                key={slot.start_at}
                                type="button"
                                aria-pressed={selected}
                                onClick={() => {
                                  setConflict(null);
                                  onChange(slot.start_at);
                                }}
                                className={cn(
                                  "tabular h-4 rounded-sm border px-1 text-sm transition-colors duration-150",
                                  selected ? "border-accent bg-accent text-on-accent" : "border-rule-strong bg-surface text-ink hover:border-accent hover:bg-accent-soft",
                                )}
                              >
                                {formatTime(slot.start_at, timezone)}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    ))
                  )}
                  {slots.isFetching && !slots.isPending && (
                    <span className="flex items-center gap-0.5 text-xs text-ink-muted">
                      <Spinner /> Checking open times…
                    </span>
                  )}
                </div>
              )}
            />
          )}
        </FormField>
      </Section>

      <Section id="email" title="Confirmation email">
        <ConfirmationEmail form={form} canEmail={canEmail} phoneMayMatch={mine !== null} />
      </Section>

      <Section id="note" title="Note">
        <FormField label="Note for the booking" hint="Optional. Visible to your team." error={errors.note?.message}>
          {(field) => <Textarea {...field} rows={2} maxLength={1000} {...register("note")} />}
        </FormField>
      </Section>

      {busy && <Notice title="One moment">{busy}</Notice>}
      {errors.root?.server && <Notice tone="danger">{errors.root.server.message}</Notice>}
      <div className="flex flex-wrap gap-1">
        <Button type="submit" size="lg" loading={isSubmitting}>
          Book
        </Button>
        <Button variant="ghost" size="lg" asChild>
          <Link href="/dashboard/bookings">Back to bookings</Link>
        </Button>
      </div>
    </form>
  );
}

function NewCustomerFields({ form }: { form: UseFormReturn<BookingValues> }) {
  const { register, formState } = form;
  const { errors } = formState;
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      <FormField label="Name" required error={errors.name?.message}>
        {(field) => <Input {...field} autoComplete="off" {...register("name")} />}
      </FormField>
      <FormField label="Phone" required hint="Any format. Saved in international form, e.g. +91 98765 43210." error={errors.phone?.message}>
        {(field) => <Input {...field} type="tel" autoComplete="off" {...register("phone")} />}
      </FormField>
      <FormField label="Email" hint="Optional, for the confirmation email." error={errors.email?.message} className="sm:col-span-2">
        {(field) => <Input {...field} type="email" autoComplete="off" {...register("email")} />}
      </FormField>
    </div>
  );
}

/** Owners and managers: find a customer by name, phone or email, or add a new one. */
function CustomerChooser({
  form,
  duplicateOf,
  onUseExisting,
}: {
  form: UseFormReturn<BookingValues>;
  duplicateOf: string | null;
  onUseExisting: (id: string) => void;
}) {
  const { control, setValue, formState } = form;
  const [mode, customerId] = useWatch({ control, name: ["customerMode", "customerId"] });
  const [query, setQuery] = useState("");
  const deferred = useDeferredValue(query);
  const search = useCustomerSearch(deferred, { enabled: mode === "existing" && !customerId && deferred.trim().length >= 2, limit: 8 });
  const results = search.data?.pages.flatMap((page) => page.items) ?? [];

  if (mode === "new")
    return (
      <div className="flex flex-col gap-2">
        <NewCustomerFields form={form} />
        {duplicateOf && <DuplicateNotice id={duplicateOf} onUse={() => onUseExisting(duplicateOf)} />}
        <Button variant="ghost" size="sm" className="self-start" onClick={() => setValue("customerMode", "existing")}>
          Find an existing customer instead
        </Button>
      </div>
    );

  if (customerId)
    return (
      <SelectedCustomer
        id={customerId}
        onChange={() => {
          setValue("customerId", "");
          setQuery("");
        }}
      />
    );

  return (
    <div className="flex flex-col gap-1">
      <FormField label="Find a customer" hint="Part of a name, phone digits, or an email." error={formState.errors.customerId?.message}>
        {(field) => <Input {...field} type="search" value={query} onChange={(event) => setQuery(event.target.value)} autoComplete="off" />}
      </FormField>
      {deferred.trim().length >= 2 && (
        <div aria-live="polite" className="flex flex-col">
          {search.isPending ? (
            <Skeleton className="h-4 w-full" />
          ) : search.error ? (
            <ErrorState message={userMessage(search.error)} onRetry={() => search.refetch()} />
          ) : results.length === 0 ? (
            <p className="text-sm text-ink-muted">No customer matches “{deferred.trim()}”.</p>
          ) : (
            <ul className="flex flex-col rounded-md border border-rule bg-surface">
              {results.map((customer) => (
                <li key={customer.id} className="border-b border-rule last:border-b-0">
                  <button
                    type="button"
                    onClick={() => setValue("customerId", customer.id, { shouldValidate: true })}
                    className="flex w-full flex-col items-start px-1.5 py-1 text-left hover:bg-accent-soft"
                  >
                    <span className="font-medium text-ink">{customer.name}</span>
                    <span className="tabular text-sm text-ink-muted">
                      {customer.phone}
                      {customer.email ? ` · ${customer.email}` : ""}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      <Button variant="secondary" size="sm" className="self-start" onClick={() => setValue("customerMode", "new")}>
        Add a new customer
      </Button>
    </div>
  );
}

function SelectedCustomer({ id, onChange }: { id: string; onChange: () => void }) {
  const customer = useCustomer(id);
  return (
    <div className="flex items-center justify-between gap-2 rounded-md border border-rule bg-surface px-1.5 py-1">
      {customer.isPending ? (
        <Skeleton className="w-16" />
      ) : customer.error ? (
        <span className="text-sm text-danger">{userMessage(customer.error)}</span>
      ) : (
        <span className="flex flex-col">
          <span className="font-medium text-ink">{customer.data?.name}</span>
          <span className="tabular text-sm text-ink-muted">{customer.data?.phone}</span>
        </span>
      )}
      <Button variant="ghost" size="sm" onClick={onChange}>
        Change
      </Button>
    </div>
  );
}

function DuplicateNotice({ id, onUse }: { id: string; onUse: () => void }) {
  const customer = useCustomer(id);
  const name = customer.data?.name;
  return (
    <Notice
      tone="warning"
      title="This phone number belongs to an existing customer"
      action={
        <Button variant="secondary" size="sm" onClick={onUse}>
          {name ? `Use ${name}` : "Use that customer"}
        </Button>
      }
    >
      {name ? `${name}, ${customer.data?.phone}.` : "Book for them instead of adding a duplicate."}{" "}
      <Link href={`/dashboard/customers?customer=${id}`} className="underline underline-offset-4">
        Open their details
      </Link>
    </Notice>
  );
}
