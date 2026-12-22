import { z } from "@/lib/forms/zod";

import type { Service, ServiceIn, ServicePatch } from "@/lib/api/types";
import { fromMinor, isAmount, toMinor } from "@/lib/format/money";

export const DURATION_PRESETS = [15, 30, 45, 60, 90, 120] as const;
export const BUFFER_PRESETS = [0, 5, 10, 15, 30] as const;

const whole = (what: string) => z.number({ error: `Enter the ${what} in minutes.` }).int("Use whole minutes.");

export function serviceSchema(currency: string) {
  return z.object({
    name: z.string().trim().min(1, "Give the service a name.").max(200, "At most 200 characters."),
    price: z
      .string()
      .trim()
      .min(1, "Enter a price (0 for free).")
      .refine((text) => isAmount(text, currency), "Enter an amount like 499 or 499.50."),
    duration: whole("duration").min(1, "At least 1 minute.").max(720, "At most 720 minutes (12 hours)."),
    buffer: whole("buffer").min(0, "The buffer cannot be negative.").max(240, "At most 240 minutes (4 hours)."),
  });
}

export type ServiceValues = z.infer<ReturnType<typeof serviceSchema>>;

export function emptyService(): ServiceValues {
  return { name: "", price: "", duration: 30, buffer: 0 };
}

export function toForm(service: Service): ServiceValues {
  return {
    name: service.name,
    price: fromMinor(service.price_minor, service.currency),
    duration: service.duration_minutes,
    buffer: service.buffer_minutes,
  };
}

/** A new service. No currency: the API applies the business's default (IN: INR). */
export function toCreate(values: ServiceValues, currency: string): ServiceIn {
  return {
    name: values.name.trim(),
    price_minor: toMinor(values.price, currency),
    duration_minutes: values.duration,
    buffer_minutes: values.buffer,
    active: true,
  };
}

/** Only the fields that changed. */
export function toPatch(values: ServiceValues, service: Service): ServicePatch {
  const patch: ServicePatch = {};
  if (values.name.trim() !== service.name) patch.name = values.name.trim();
  const price = toMinor(values.price, service.currency);
  if (price !== service.price_minor) patch.price_minor = price;
  if (values.duration !== service.duration_minutes) patch.duration_minutes = values.duration;
  if (values.buffer !== service.buffer_minutes) patch.buffer_minutes = values.buffer;
  return patch;
}

export const SERVER_FIELDS: Record<string, keyof ServiceValues> = {
  name: "name",
  price_minor: "price",
  duration_minutes: "duration",
  buffer_minutes: "buffer",
};
