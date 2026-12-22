/**
 * The customer's details on the booking page, checked as they would be by
 * the API (CustomerDetails and PublicBookingIn): name 1-200 characters, phone
 * up to 40, optional email, note up to 1000.
 *
 * The phone is not parsed here: the API normalises it with the business's
 * country as the default (a number without + is read as local), and answers
 * 422 invalid_phone, which lands on this field.
 */
import { z } from "@/lib/forms/zod";

export const detailsSchema = z.object({
  name: z.string().trim().min(1, "Enter your name.").max(200, "At most 200 characters."),
  phone: z
    .string()
    .trim()
    .max(40, "At most 40 characters.")
    .refine((value) => value.replace(/\D/g, "").length >= 6, "Enter your phone number."),
  email: z
    .string()
    .trim()
    .max(254, "At most 254 characters.")
    .refine((value) => !value || z.email().safeParse(value).success, "Enter a valid email address, or leave it empty."),
  note: z.string().trim().max(1000, "Keep the note under 1000 characters."),
});

export type Details = z.infer<typeof detailsSchema>;

export const EMPTY_DETAILS: Details = { name: "", phone: "", email: "", note: "" };

/** API field names on the details form: customer.phone -> phone. */
export const DETAILS_FIELDS: Record<string, keyof Details> = {
  "customer.name": "name",
  "customer.phone": "phone",
  "customer.email": "email",
  note: "note",
};
