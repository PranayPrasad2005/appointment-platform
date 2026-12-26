"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useEffect } from "react";
import { useForm, useWatch } from "react-hook-form";

import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { InputGroup } from "@/components/ui/input-group";
import { Notice } from "@/components/ui/notice";
import { Textarea } from "@/components/ui/textarea";
import type { PublicInfo } from "@/lib/api/types";
import { countryName } from "@/lib/format/places";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { DETAILS_FIELDS, detailsSchema, EMPTY_DETAILS, type Details } from "@/lib/public/details-form";

import { BackButton, StepHeading } from "./step-heading";

/**
 * Name, phone, optional email and note. The phone field shows the business's
 * calling code ("+91"): a number typed without + is read as a number of that
 * country by the API. A number from elsewhere starts with + and its own code,
 * and then the prefix disappears.
 */
export function DetailsStep({
  info,
  initial,
  serverError,
  focus,
  onSubmit,
  onBack,
}: {
  info: PublicInfo;
  initial: Details | null;
  serverError: unknown;
  focus: boolean;
  onSubmit: (details: Details) => void;
  onBack: () => void;
}) {
  const form = useForm<Details>({ resolver: zodResolver(detailsSchema), defaultValues: initial ?? EMPTY_DETAILS });
  const {
    register,
    handleSubmit,
    control,
    formState: { errors },
  } = form;

  // The API refused these details at Confirm (invalid_phone, a field too long): show it on the field.
  useEffect(() => {
    if (serverError) applyServerErrors(form, serverError, { invalid_phone: "phone" }, DETAILS_FIELDS);
  }, [form, serverError]);

  const phone = useWatch({ control, name: "phone" });
  const prefix = info.calling_code && !phone.trim().startsWith("+") ? `+${info.calling_code}` : undefined;
  const country = info.country_code ? countryName(info.country_code) : null;

  return (
    <form method="post" noValidate onSubmit={handleSubmit((values) => onSubmit(detailsSchema.parse(values)))} className="flex flex-col gap-2">
      <BackButton onClick={onBack} />
      <StepHeading focus={focus}>Your details</StepHeading>
      <p className="text-sm text-ink-muted">The business uses these to confirm or change your booking.</p>

      {/* Inputs 48px tall here: comfortable on a phone. */}
      <div className="flex flex-col gap-2 [&_input]:h-6">
        <FormField label="Name" required error={errors.name?.message}>
          {(control) => <Input {...control} autoComplete="name" {...register("name")} />}
        </FormField>
        <FormField
          label="Phone"
          required
          hint={
            country && info.calling_code
              ? `${country} (+${info.calling_code}) unless you start with + and another country code.`
              : "Include your country code, starting with +."
          }
          error={errors.phone?.message}
        >
          {(control) => (
            <InputGroup prefix={prefix}>
              <Input {...control} type="tel" inputMode="tel" autoComplete="tel" {...register("phone")} />
            </InputGroup>
          )}
        </FormField>
        <FormField label="Email (optional)" hint={info.emails_customers ? "For your confirmation, with a link to cancel." : undefined} error={errors.email?.message}>
          {(control) => <Input {...control} type="email" inputMode="email" autoComplete="email" {...register("email")} />}
        </FormField>
        <FormField label="Note for the business (optional)" hint="Anything they should know before you arrive." error={errors.note?.message}>
          {(control) => <Textarea {...control} rows={3} {...register("note")} />}
        </FormField>
      </div>
      {errors.root?.server && <Notice tone="danger">{errors.root.server.message}</Notice>}
      <Button type="submit" size="lg" className="w-full">
        Continue
      </Button>
    </form>
  );
}
