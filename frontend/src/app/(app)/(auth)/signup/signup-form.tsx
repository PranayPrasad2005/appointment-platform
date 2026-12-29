"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";

import { AuthHeading, TextLink } from "@/components/auth/auth-heading";
import { RootError } from "@/components/auth/root-error";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { api, unwrap } from "@/lib/api/client";
import { signupSchema, type SignupValues } from "@/lib/forms/auth-schemas";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { PRODUCT_NAME } from "@/lib/product";

export function SignupForm() {
  const [sentTo, setSentTo] = useState<string | null>(null);
  const form = useForm<SignupValues>({
    resolver: zodResolver(signupSchema),
    defaultValues: { email: "", password: "", business_name: "" },
  });
  const { errors, isSubmitting } = form.formState;

  async function onSubmit(values: SignupValues) {
    try {
      await unwrap(api.POST("/auth/signup", { body: values }));
      setSentTo(values.email);
    } catch (error) {
      applyServerErrors(form, error);
    }
  }

  if (sentTo) {
    // The same answer whether or not the address already has an account (the backend's rule).
    return (
      <>
        <AuthHeading title="Check your email">
          If <span className="text-ink">{sentTo}</span> can be used, a link to confirm it is on its way. It works
          for 48 hours.
        </AuthHeading>
        <Notice title="Nothing arrived?">
          Look in spam or promotions, or check the address and <TextLink href="/signup">try again</TextLink>.
        </Notice>
        <p className="mt-4 text-sm text-ink-muted">
          Already confirmed? <TextLink href="/login">Log in</TextLink>
        </p>
      </>
    );
  }

  return (
    <>
      <AuthHeading title={`Create your ${PRODUCT_NAME} account`}>Set up your business in a minute. You can add services and staff next.</AuthHeading>
      <form method="post" onSubmit={form.handleSubmit(onSubmit)} noValidate className="flex flex-col gap-3">
        <FormField label="Business name" hint="As customers know it, e.g. Tanishq Hair Studio." error={errors.business_name?.message}>
          {(control) => <Input autoComplete="organization" {...control} {...form.register("business_name")} />}
        </FormField>
        <FormField label="Email" error={errors.email?.message}>
          {(control) => <Input type="email" autoComplete="email" inputMode="email" {...control} {...form.register("email")} />}
        </FormField>
        <FormField label="Password" hint="At least 10 characters. A short sentence works well." error={errors.password?.message}>
          {(control) => <Input type="password" autoComplete="new-password" {...control} {...form.register("password")} />}
        </FormField>
        <RootError message={errors.root?.server?.message} />
        <Button type="submit" size="lg" loading={isSubmitting}>
          Create account
        </Button>
      </form>
      <p className="mt-4 text-sm text-ink-muted">
        Already have an account? <TextLink href="/login">Log in</TextLink>
      </p>
    </>
  );
}
