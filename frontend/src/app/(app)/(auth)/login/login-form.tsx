"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { useForm } from "react-hook-form";

import { AuthHeading, TextLink } from "@/components/auth/auth-heading";
import { RootError } from "@/components/auth/root-error";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { ApiError } from "@/lib/api/errors";
import { loginSchema, type LoginValues } from "@/lib/forms/auth-schemas";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { useSession, useSessionController } from "@/lib/session/provider";

export function LoginForm() {
  const router = useRouter();
  const session = useSession();
  const controller = useSessionController();
  const form = useForm<LoginValues>({ resolver: zodResolver(loginSchema), defaultValues: { email: "", password: "" } });
  const { errors, isSubmitting } = form.formState;

  useEffect(() => {
    if (session.status === "signed-in") router.replace("/dashboard");
  }, [session.status, router]);

  async function onSubmit(values: LoginValues) {
    try {
      const result = await controller.login(values.email, values.password);
      router.replace(result === "signed-in" ? "/dashboard" : "/choose-business");
    } catch (error) {
      // Right password, but no business: they were removed from it, or left it.
      if (error instanceof ApiError && error.status === 403)
        form.setError("root.server", { message: "You do not belong to a business at the moment. Ask its owner to invite you again." });
      else applyServerErrors(form, error);
    }
  }

  return (
    <>
      <AuthHeading title="Welcome back">Log in to see today&rsquo;s bookings.</AuthHeading>
      <form method="post" onSubmit={form.handleSubmit(onSubmit)} noValidate className="flex flex-col gap-3">
        <FormField label="Email" error={errors.email?.message}>
          {(control) => <Input type="email" autoComplete="email" inputMode="email" {...control} {...form.register("email")} />}
        </FormField>
        <FormField label="Password" error={errors.password?.message}>
          {(control) => <Input type="password" autoComplete="current-password" {...control} {...form.register("password")} />}
        </FormField>
        <div className="-mt-1 text-sm">
          <Link href="/forgot-password" className="text-accent underline underline-offset-4 hover:text-accent-hover">
            Forgot your password?
          </Link>
        </div>
        <RootError message={errors.root?.server?.message} />
        <Button type="submit" size="lg" loading={isSubmitting}>
          Log in
        </Button>
      </form>
      <p className="mt-4 text-sm text-ink-muted">
        New to Hourloom? <TextLink href="/signup">Create an account</TextLink>
      </p>
    </>
  );
}
