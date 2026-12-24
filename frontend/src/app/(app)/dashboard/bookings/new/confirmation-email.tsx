"use client";

import { useEffect } from "react";
import { Controller, useWatch, type UseFormReturn } from "react-hook-form";

import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { Switch } from "@/components/ui/switch";
import { useCustomer } from "@/lib/api/hooks/customers";

import type { BookingValues } from "./booking-form";

/**
 * Where this booking's emails go, before it is made. For a customer on file the
 * address can be changed for this booking only; for a new one it is the address
 * typed above. `phoneMayMatch`: a staff login cannot look customers up, so the
 * phone number may turn out to be someone's on file.
 */
export function ConfirmationEmail({
  form,
  canEmail,
  phoneMayMatch,
}: {
  form: UseFormReturn<BookingValues>;
  canEmail: boolean;
  phoneMayMatch: boolean;
}) {
  const { control, register, setValue, formState } = form;
  const [mode, customerId, email, send] = useWatch({ control, name: ["customerMode", "customerId", "email", "sendEmail"] });
  const existing = mode === "existing";
  const customer = useCustomer(existing && customerId ? customerId : null).data;
  const id = customer?.id;
  const stored = customer?.email ?? "";

  // A customer was chosen (or their record changed): start from the address on file.
  useEffect(() => {
    setValue("storedEmail", stored);
    setValue("contactEmail", stored);
  }, [id, stored, setValue]);

  if (!canEmail)
    return (
      <Notice tone="warning" title="No email will be sent">
        Customers get emails once an owner of this business has confirmed their own email address.
      </Notice>
    );

  return (
    <>
      <FormField label="Email the customer about this booking" hint="A confirmation now, and a message if it is cancelled.">
        {(field) => (
          <Controller
            control={control}
            name="sendEmail"
            render={({ field: { value, onChange, ref } }) => <Switch {...field} ref={ref} checked={value} onCheckedChange={onChange} />}
          />
        )}
      </FormField>
      {send && existing && id && (
        <FormField
          label="Send to"
          hint={
            stored
              ? "Changing it here affects this booking only, not the customer's details."
              : "This customer has no email on file. Add one for this booking, or leave it empty to send nothing."
          }
          error={formState.errors.contactEmail?.message}
        >
          {(field) => <Input {...field} type="email" autoComplete="off" {...register("contactEmail")} />}
        </FormField>
      )}
      {send && !existing && (
        <p aria-live="polite" className="text-sm text-ink-muted">
          {email.trim() ? (
            <>
              Goes to <span className="font-medium break-all text-ink">{email.trim()}</span>.
            </>
          ) : phoneMayMatch ? (
            "No email address entered. If this phone number is already on file with an address, the confirmation goes there."
          ) : (
            "No email address entered, so nothing is sent."
          )}
        </p>
      )}
    </>
  );
}
