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
import { Notice } from "@/components/ui/notice";
import { loginSchema, type LoginValues } from "@/lib/forms/auth-schemas";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { PRODUCT_NAME } from "@/lib/product";
import { useSession, useSessionController } from "@/lib/session/provider";

const NEXT_PAGE = {
  "signed-in": "/dashboard",
  "choose-business": "/choose-business",
  "no-business": "/create-business", // right password, but they were removed from their business, or left it
} as const;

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
      router.replace(NEXT_PAGE[await controller.login(values.email, values.password)]);
    } catch (error) {
      applyServerErrors(form, error);
    }
  }

  return (
    <>
      <AuthHeading title="Welcome back">Log in to see today&rsquo;s bookings.</AuthHeading>
      {session.status === "signed-out" && session.expired && (
        <Notice tone="warning" title="Your login timed out" className="mb-3">
          Log in again to continue creating your business.
        </Notice>
      )}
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
        New to {PRODUCT_NAME}? <TextLink href="/signup">Create an account</TextLink>
      </p>
    </>
  );
}
