"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";

import { AuthHeading, TextLink } from "@/components/auth/auth-heading";
import { RootError } from "@/components/auth/root-error";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { api, unwrap } from "@/lib/api/client";
import { forgotPasswordSchema, type ForgotPasswordValues } from "@/lib/forms/auth-schemas";
import { applyServerErrors } from "@/lib/forms/server-errors";

export function ForgotPasswordForm() {
  const [sent, setSent] = useState(false);
  const form = useForm<ForgotPasswordValues>({ resolver: zodResolver(forgotPasswordSchema), defaultValues: { email: "" } });
  const { errors, isSubmitting } = form.formState;

  async function onSubmit(values: ForgotPasswordValues) {
    try {
      await unwrap(api.POST("/auth/forgot-password", { body: values }));
      setSent(true);
    } catch (error) {
      applyServerErrors(form, error);
    }
  }

  if (sent) {
    return (
      <>
        <AuthHeading title="Check your email">
          If that address has an account, a link to choose a new password is on its way. It works for 30 minutes and
          only once.
        </AuthHeading>
        <p className="text-sm text-ink-muted">
          Remembered it? <TextLink href="/login">Log in</TextLink>
        </p>
      </>
    );
  }

  return (
    <>
      <AuthHeading title="Forgot your password?">Enter your email and we will send you a link to choose a new one.</AuthHeading>
      <form method="post" onSubmit={form.handleSubmit(onSubmit)} noValidate className="flex flex-col gap-3">
        <FormField label="Email" error={errors.email?.message}>
          {(control) => <Input type="email" autoComplete="email" inputMode="email" {...control} {...form.register("email")} />}
        </FormField>
        <RootError message={errors.root?.server?.message} />
        <Button type="submit" size="lg" loading={isSubmitting}>
          Send the link
        </Button>
      </form>
      <p className="mt-4 text-sm text-ink-muted">
        <TextLink href="/login">Back to log in</TextLink>
      </p>
    </>
  );
}
