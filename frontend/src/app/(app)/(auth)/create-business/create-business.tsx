"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { useForm } from "react-hook-form";

import { AuthHeading, TextLink } from "@/components/auth/auth-heading";
import { RootError } from "@/components/auth/root-error";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { Spinner } from "@/components/ui/spinner";
import { ApiError } from "@/lib/api/errors";
import { businessSchema, type BusinessValues } from "@/lib/forms/auth-schemas";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { useSession, useSessionController } from "@/lib/session/provider";

/**
 * Create a business with an account that exists already. Reached two ways:
 * after a login that found no business, and from the account menu.
 */
export function CreateBusiness() {
  const router = useRouter();
  const session = useSession();
  const controller = useSessionController();
  const [refusal, setRefusal] = useState<ReactNode>(null);
  const form = useForm<BusinessValues>({ resolver: zodResolver(businessSchema), defaultValues: { name: "" } });
  const { errors, isSubmitting } = form.formState;

  useEffect(() => {
    // Not logged in, or the login timed out (then /login says so). A reload loses
    // the token of someone with no business, so they log in again too.
    if (session.status === "signed-out") router.replace("/login");
    else if (session.status === "choosing") router.replace("/choose-business");
  }, [session.status, router]);

  if (session.status !== "no-business" && session.status !== "signed-in") {
    return (
      <div role="status" className="flex items-center gap-1.5 text-ink-muted">
        <Spinner />
        Loading…
      </div>
    );
  }
  const noBusiness = session.status === "no-business";

  async function onSubmit({ name }: BusinessValues) {
    setRefusal(null);
    try {
      await controller.createBusiness(name);
      router.replace("/dashboard"); // Today opens with the setup steps
    } catch (error) {
      const code = error instanceof ApiError ? error.code : undefined;
      if (code === "business_name_taken" && noBusiness) {
        // They owned nothing when they logged in, so an earlier try most likely
        // worked and only its answer was lost.
        setRefusal(
          <Notice tone="warning" title="This business may already have been created">
            An earlier try may have worked without its answer reaching you. <TextLink href="/login">Log in again</TextLink> to
            open it.
          </Notice>,
        );
      } else if (code === "email_not_verified") {
        setRefusal(
          <Notice tone="danger" title="Confirm your email address first">
            Open the link in the email we sent when you signed up.{" "}
            {noBusiness ? (
              <>
                If you cannot find it, <TextLink href="/forgot-password">reset your password</TextLink>: that confirms your address
                too.
              </>
            ) : (
              <>
                You can ask for a new one on <TextLink href="/dashboard">Today</TextLink>.
              </>
            )}
          </Notice>,
        );
      } else if (code === "rate_limited") {
        form.setError("root.server", { message: "You can create 3 businesses a day. Try again tomorrow." });
      } else {
        applyServerErrors(form, error, { business_name_taken: "name" });
      }
    }
  }

  return (
    <>
      <AuthHeading title="Create a business">
        {noBusiness
          ? "You do not belong to a business at the moment. Create your own here, and you will be its owner."
          : "It is separate from your other businesses, with its own team, customers and bookings. You will be its owner."}
      </AuthHeading>
      <form method="post" onSubmit={form.handleSubmit(onSubmit)} noValidate className="flex flex-col gap-3">
        <FormField label="Business name" hint="As customers know it, e.g. Tanishq Hair Studio." error={errors.name?.message}>
          {(control) => <Input autoComplete="organization" {...control} {...form.register("name")} />}
        </FormField>
        {refusal}
        <RootError message={errors.root?.server?.message} />
        <Button type="submit" size="lg" loading={isSubmitting}>
          Create business
        </Button>
      </form>
      <p className="mt-4 text-sm text-ink-muted">
        {noBusiness ? (
          <>
            Expected to join someone else&rsquo;s? Ask its owner or a manager to invite you again, and open the link in that email.
            Not you? <TextLink href="/login">Log in with another account</TextLink>
          </>
        ) : (
          <TextLink href="/dashboard">Back to your dashboard</TextLink>
        )}
      </p>
    </>
  );
}
