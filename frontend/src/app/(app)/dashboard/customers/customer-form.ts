import { z } from "@/lib/forms/zod";

import type { Customer, CustomerIn, CustomerPatch } from "@/lib/api/types";

export const customerSchema = z.object({
  name: z.string().trim().min(1, "Enter the customer's name.").max(200, "At most 200 characters."),
  phone: z
    .string()
    .trim()
    .max(40, "At most 40 characters.")
    .refine((text) => text.replace(/\D/g, "").length >= 3, "Enter a phone number."),
  email: z
    .string()
    .trim()
    .max(254, "At most 254 characters.")
    .refine((text) => !text || z.email().safeParse(text).success, "Enter a valid email address, or leave it empty."),
  whatsapp: z.boolean(),
});

export type CustomerValues = z.infer<typeof customerSchema>;

export const EMPTY_CUSTOMER: CustomerValues = { name: "", phone: "", email: "", whatsapp: false };

export function toForm(customer: Customer): CustomerValues {
  return { name: customer.name, phone: customer.phone, email: customer.email ?? "", whatsapp: customer.whatsapp_opt_in };
}

export function toCreate(values: CustomerValues): CustomerIn {
  return { name: values.name, phone: values.phone, ...(values.email ? { email: values.email } : {}), whatsapp_opt_in: values.whatsapp };
}

/** Only what changed; an emptied email is sent as null (the API clears it). */
export function toPatch(values: CustomerValues, customer: Customer): CustomerPatch {
  const patch: CustomerPatch = {};
  if (values.name !== customer.name) patch.name = values.name;
  if (values.phone !== customer.phone) patch.phone = values.phone;
  if (values.email !== (customer.email ?? "")) patch.email = values.email || null;
  if (values.whatsapp !== customer.whatsapp_opt_in) patch.whatsapp_opt_in = values.whatsapp;
  return patch;
}

export const FIELD_MAP = { whatsapp_opt_in: "whatsapp" } as const;
