/**
 * Client-side rules for the auth forms. They mirror backend/app/auth/schemas.py
 * so most mistakes are caught before a request; the server checks again and
 * its 422 messages land on the same fields (see server-errors.ts).
 */
import { z } from "@/lib/forms/zod";

const email = z.email({ error: "Enter an email address like name@example.com." }).max(254);

// New passwords: 10-128 characters (Password in auth/schemas.py).
const newPassword = z
  .string()
  .min(10, { error: "Use at least 10 characters." })
  .max(128, { error: "Use at most 128 characters." });

// Links and line breaks are refused by the server only (backend/app/names.py): one rule, in one place.
const businessName = z
  .string()
  .trim()
  .min(1, { error: "Enter your business name." })
  .max(80, { error: "Use at most 80 characters." });

export const signupSchema = z.object({ email, password: newPassword, business_name: businessName });
export type SignupValues = z.infer<typeof signupSchema>;

/** Another business for an existing account (BusinessIn). */
export const businessSchema = z.object({ name: businessName });
export type BusinessValues = z.infer<typeof businessSchema>;

// No minimum length at login: a short wrong password must get the same answer as any other.
export const loginSchema = z.object({
  email,
  password: z.string().min(1, { error: "Enter your password." }).max(128),
});
export type LoginValues = z.infer<typeof loginSchema>;

/** Only a password: the address is fixed by the invitation. */
export const passwordSchema = z.object({ password: loginSchema.shape.password });
export type PasswordValues = z.infer<typeof passwordSchema>;

export const forgotPasswordSchema = z.object({ email });
export type ForgotPasswordValues = z.infer<typeof forgotPasswordSchema>;

export const resetPasswordSchema = z
  .object({
    password: newPassword,
    confirm: z.string(),
  })
  .refine((values) => values.password === values.confirm, {
    path: ["confirm"],
    error: "The two passwords do not match.",
  });
export type ResetPasswordValues = z.infer<typeof resetPasswordSchema>;
