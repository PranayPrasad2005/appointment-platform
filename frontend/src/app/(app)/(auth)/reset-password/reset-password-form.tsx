"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";

import { AuthHeading, TextLink } from "@/components/auth/auth-heading";
import { RootError } from "@/components/auth/root-error";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import { api, unwrap } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { resetPasswordSchema, type ResetPasswordValues } from "@/lib/forms/auth-schemas";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { useFragmentToken } from "@/lib/use-fragment-token";

function LinkProblem() {
  return (
    <>
      <AuthHeading title="This link does not work">
        Reset links last 30 minutes and work once. Ask for a new one and use the newest email.
      </AuthHeading>
      <p>
        <TextLink href="/forgot-password">Send a new link</TextLink>
      </p>
    </>
  );
}

export function ResetPasswordForm() {
  const link = useFragmentToken();
  const [result, setResult] = useState<"changed" | "invalid" | null>(null);
  const form = useForm<ResetPasswordValues>({
    resolver: zodResolver(resetPasswordSchema),
    defaultValues: { password: "", confirm: "" },
  });
  const { errors, isSubmitting } = form.formState;

  if (link.state === "reading") {
    return (
      <div role="status" className="flex items-center gap-1.5 text-ink-muted">
        <Spinner />
        Opening your link…
      </div>
    );
  }
  if (link.state === "missing" || result === "invalid") return <LinkProblem />;
  if (result === "changed") {
    return (
      <>
        <AuthHeading title="Password changed">
          You have been logged out everywhere, including other devices. Log in with your new password.
        </AuthHeading>
        <p>
          <TextLink href="/login">Log in</TextLink>
        </p>
      </>
    );
  }

  const token = link.token;
  async function onSubmit(values: ResetPasswordValues) {
    try {
      await unwrap(api.POST("/auth/reset-password", { body: { token, password: values.password } }));
      setResult("changed");
    } catch (error) {
      if (error instanceof ApiError && error.status === 400) setResult("invalid");
      else applyServerErrors(form, error);
    }
  }

  return (
    <>
      <AuthHeading title="Choose a new password">This logs you out on every device.</AuthHeading>
      <form method="post" onSubmit={form.handleSubmit(onSubmit)} noValidate className="flex flex-col gap-3">
        <FormField label="New password" hint="At least 10 characters." error={errors.password?.message}>
          {(control) => <Input type="password" autoComplete="new-password" {...control} {...form.register("password")} />}
        </FormField>
        <FormField label="Type it again" error={errors.confirm?.message}>
          {(control) => <Input type="password" autoComplete="new-password" {...control} {...form.register("confirm")} />}
        </FormField>
        <RootError message={errors.root?.server?.message} />
        <Button type="submit" size="lg" loading={isSubmitting}>
          Save new password
        </Button>
      </form>
    </>
  );
}
