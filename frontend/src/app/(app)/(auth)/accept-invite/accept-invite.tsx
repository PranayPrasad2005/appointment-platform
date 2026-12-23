"use client";

/**
 * The page an invitation email links to. The token comes from the fragment
 * (read once, then removed from the address) and goes only into POST bodies.
 *
 * What it shows depends on who is here:
 * - logged in as the invited address: one Accept button;
 * - logged in as someone else: a refusal, and Log out;
 * - not logged in, the address has an account: its password, which logs in and accepts together;
 * - not logged in, no account: choose a password.
 */
import { zodResolver } from "@hookform/resolvers/zod";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";

import { AuthHeading, TextLink } from "@/components/auth/auth-heading";
import { RootError } from "@/components/auth/root-error";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { Spinner } from "@/components/ui/spinner";
import { api, unwrap } from "@/lib/api/client";
import { ApiError, userMessage } from "@/lib/api/errors";
import type { InvitationLookup } from "@/lib/api/types";
import { passwordSchema, resetPasswordSchema, type PasswordValues, type ResetPasswordValues } from "@/lib/forms/auth-schemas";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { useSession, useSessionController } from "@/lib/session/provider";
import { useFragmentToken } from "@/lib/use-fragment-token";

type View =
  | { state: "looking" }
  | { state: "open"; invitation: InvitationLookup }
  | { state: "invalid" }
  | { state: "member" }
  | { state: "failed"; message: string }
  | { state: "created"; email: string }
  | { state: "entering" };

const asRole = (role: string) => (role === "manager" ? "a manager" : "a staff member");
const sameAddress = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

export function AcceptInvite() {
  const link = useFragmentToken();
  const session = useSession();
  const router = useRouter();
  const [view, setView] = useState<View>({ state: "looking" });
  const token = link.state === "found" ? link.token : null;

  useEffect(() => {
    if (!token) return;
    let current = true;
    unwrap(api.POST("/auth/invitations/lookup", { body: { token } }))
      .then((invitation) => current && setView({ state: "open", invitation }))
      .catch((error: unknown) => current && setView(refusal(error) ?? { state: "failed", message: userMessage(error) }));
    return () => {
      current = false;
    };
  }, [token]);

  useEffect(() => {
    if (view.state === "entering" && session.status === "signed-in") router.replace("/dashboard");
  }, [view.state, session.status, router]);

  if (link.state === "missing" || view.state === "invalid") {
    return (
      <>
        <AuthHeading title="This invitation does not work">
          Invitations last 7 days and work once. A newer email replaces the older one. Ask the person who invited you to send it again.
        </AuthHeading>
        <p>
          <TextLink href="/login">Log in</TextLink>
        </p>
      </>
    );
  }
  if (view.state === "failed") {
    return (
      <>
        <AuthHeading title="We could not open your invitation" />
        <Notice tone="danger">{view.message}</Notice>
        <p className="mt-3 text-sm text-ink-muted">Open the link from the email again to retry.</p>
      </>
    );
  }
  if (view.state === "member") {
    return (
      <>
        <AuthHeading title="You already belong to this business">Nothing has changed, and your role is the same.</AuthHeading>
        <p>{session.status === "signed-in" ? <TextLink href="/dashboard">Go to your dashboard</TextLink> : <TextLink href="/login">Log in</TextLink>}</p>
      </>
    );
  }
  if (view.state === "created") {
    return (
      <>
        <AuthHeading title="You have joined the team">
          Your account is ready. Log in as <span className="text-ink">{view.email}</span> with the password you just chose.
        </AuthHeading>
        <p>
          <TextLink href="/login">Log in</TextLink>
        </p>
      </>
    );
  }
  if (!token || view.state !== "open" || session.status === "loading") {
    return (
      <div role="status" className="flex items-center gap-1.5 text-ink-muted">
        <Spinner />
        Opening your invitation…
      </div>
    );
  }

  const { invitation } = view;
  const props = { token, invitation, setView };
  if (session.status === "signed-in") {
    return sameAddress(session.me.email, invitation.email) ? <AcceptNow {...props} /> : <WrongAccount invited={invitation.email} current={session.me.email} />;
  }
  return invitation.has_account ? <LogInAndAccept {...props} /> : <ChoosePassword {...props} />;
}

/** Refusals that end the page, whichever step meets them. */
function refusal(error: unknown): View | null {
  if (!(error instanceof ApiError)) return null;
  if (error.code === "invalid_invitation") return { state: "invalid" };
  if (error.code === "already_member") return { state: "member" };
  return null;
}

interface StepProps {
  token: string;
  invitation: InvitationLookup;
  setView: (view: View) => void;
}

function Heading({ invitation, children }: { invitation: InvitationLookup; children: string }) {
  return (
    <AuthHeading title={`Join ${invitation.business_name}`}>
      You are invited as {asRole(invitation.role)}. {children}
    </AuthHeading>
  );
}

/** Shown, not editable. The "username" hint lets password managers save the right pair. */
function InvitedEmail({ email }: { email: string }) {
  return <FormField label="Email">{(control) => <Input type="email" autoComplete="username" readOnly value={email} {...control} />}</FormField>;
}

function AcceptNow({ token, invitation, setView }: StepProps) {
  const controller = useSessionController();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();

  async function accept() {
    setPending(true);
    setError(undefined);
    try {
      const tenant = await unwrap(api.POST("/auth/invitations/accept", { body: { token } }));
      setView({ state: "entering" });
      // They have joined whatever happens next: if the switch fails, they land in
      // their current business and the switcher lists the new one.
      await controller.switchTenant(tenant.id).catch(() => {});
    } catch (cause) {
      const final = refusal(cause);
      if (final) return setView(final);
      setError(userMessage(cause));
      setPending(false);
    }
  }

  return (
    <>
      <Heading invitation={invitation}>{`You are logged in as ${invitation.email}.`}</Heading>
      <div className="flex flex-col gap-3">
        <RootError message={error} />
        <Button size="lg" loading={pending} onClick={() => void accept()}>
          Accept invitation
        </Button>
      </div>
    </>
  );
}

function WrongAccount({ invited, current }: { invited: string; current: string }) {
  const controller = useSessionController();
  const [pending, setPending] = useState(false);
  return (
    <>
      <AuthHeading title="This invitation is for someone else">
        It was sent to <span className="text-ink">{invited}</span>, but you are logged in as <span className="text-ink">{current}</span>.
      </AuthHeading>
      <Button
        size="lg"
        loading={pending}
        onClick={() => {
          setPending(true);
          void controller.logout(); // this page stays, and offers the form for the invited address
        }}
      >
        Log out and continue
      </Button>
    </>
  );
}

function LogInAndAccept({ token, invitation, setView }: StepProps) {
  const controller = useSessionController();
  const form = useForm<PasswordValues>({ resolver: zodResolver(passwordSchema), defaultValues: { password: "" } });
  const { errors, isSubmitting } = form.formState;

  async function onSubmit({ password }: PasswordValues) {
    try {
      await controller.acceptInvitationWithPassword(token, password, () => setView({ state: "entering" }));
    } catch (error) {
      const final = refusal(error);
      if (final) setView(final);
      else applyServerErrors(form, error, { wrong_password: "password" });
    }
  }

  return (
    <>
      <Heading invitation={invitation}>You already have an account, so log in to accept.</Heading>
      <form method="post" onSubmit={form.handleSubmit(onSubmit)} noValidate className="flex flex-col gap-3">
        <InvitedEmail email={invitation.email} />
        <FormField label="Password" error={errors.password?.message}>
          {(control) => <Input type="password" autoComplete="current-password" {...control} {...form.register("password")} />}
        </FormField>
        <p className="-mt-1 text-sm text-ink-muted">
          <TextLink href="/forgot-password">Forgot your password?</TextLink> After you reset it, open the invitation email again: its link still
          works.
        </p>
        <RootError message={errors.root?.server?.message} />
        <Button type="submit" size="lg" loading={isSubmitting}>
          Log in and accept
        </Button>
      </form>
    </>
  );
}

function ChoosePassword({ token, invitation, setView }: StepProps) {
  const form = useForm<ResetPasswordValues>({ resolver: zodResolver(resetPasswordSchema), defaultValues: { password: "", confirm: "" } });
  const { errors, isSubmitting } = form.formState;

  async function onSubmit({ password }: ResetPasswordValues) {
    try {
      await unwrap(api.POST("/auth/invitations/accept-new", { body: { token, password } }));
      setView({ state: "created", email: invitation.email });
    } catch (error) {
      const final = refusal(error);
      if (final) setView(final);
      // They signed up in the meantime: ask for that password instead.
      else if (error instanceof ApiError && error.code === "account_exists") setView({ state: "open", invitation: { ...invitation, has_account: true } });
      else applyServerErrors(form, error);
    }
  }

  return (
    <>
      <Heading invitation={invitation}>Choose a password to create your account.</Heading>
      <form method="post" onSubmit={form.handleSubmit(onSubmit)} noValidate className="flex flex-col gap-3">
        <InvitedEmail email={invitation.email} />
        <FormField label="New password" hint="At least 10 characters. A short sentence works well." error={errors.password?.message}>
          {(control) => <Input type="password" autoComplete="new-password" {...control} {...form.register("password")} />}
        </FormField>
        <FormField label="Type it again" error={errors.confirm?.message}>
          {(control) => <Input type="password" autoComplete="new-password" {...control} {...form.register("confirm")} />}
        </FormField>
        <RootError message={errors.root?.server?.message} />
        <Button type="submit" size="lg" loading={isSubmitting}>
          Create account and join
        </Button>
      </form>
    </>
  );
}
