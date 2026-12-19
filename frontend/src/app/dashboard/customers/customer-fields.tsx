"use client";

import { Controller, type UseFormReturn } from "react-hook-form";

import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";

import type { CustomerValues } from "./customer-form";

/** Name, phone, email and WhatsApp consent, for adding and editing a customer. */
export function CustomerFields({
  form,
  duplicateOf,
  onOpenDuplicate,
}: {
  form: UseFormReturn<CustomerValues>;
  duplicateOf: string | null;
  onOpenDuplicate: (id: string) => void;
}) {
  const { register, control, formState } = form;
  const { errors } = formState;
  return (
    <div className="flex flex-col gap-2">
      <FormField label="Name" required error={errors.name?.message}>
        {(field) => <Input {...field} autoComplete="off" {...register("name")} />}
      </FormField>
      <FormField label="Phone" required hint="Any format. Saved in international form, e.g. +91 98765 43210." error={errors.phone?.message}>
        {(field) => <Input {...field} type="tel" autoComplete="off" {...register("phone")} />}
      </FormField>
      {duplicateOf && (
        <Button variant="secondary" size="sm" className="self-start" onClick={() => onOpenDuplicate(duplicateOf)}>
          Open the customer who has this number
        </Button>
      )}
      <FormField label="Email" hint="Optional, for confirmation emails." error={errors.email?.message}>
        {(field) => <Input {...field} type="email" autoComplete="off" {...register("email")} />}
      </FormField>
      <FormField label="WhatsApp messages" hint="Only if the customer agreed to receive booking messages on WhatsApp.">
        {(field) => (
          <Controller
            control={control}
            name="whatsapp"
            render={({ field: { value, onChange, ref } }) => <Switch {...field} ref={ref} checked={value} onCheckedChange={onChange} />}
          />
        )}
      </FormField>
    </div>
  );
}
