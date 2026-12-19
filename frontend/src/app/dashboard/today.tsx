"use client";

import Link from "next/link";
import { useState } from "react";

import { BookingLink } from "@/components/dashboard/booking-link";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { PageHeader, Section } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { api, unwrap } from "@/lib/api/client";
import { userMessage } from "@/lib/api/errors";
import { useServices } from "@/lib/api/hooks/services";
import { useBookingSettings } from "@/lib/api/hooks/settings";
import { useStaffList } from "@/lib/api/hooks/staff";
import { cn } from "@/lib/cn";
import { formatDate } from "@/lib/format/datetime";
import { useCan, useMe } from "@/lib/session/me";

/** Today: for now the setup checklist and the booking link; the day's bookings arrive with the calendar. */
export function Today() {
  const me = useMe();
  const can = useCan();
  const settings = useBookingSettings();
  const services = useServices();
  const staff = useStaffList();

  const activeServices = services.data?.filter((service) => service.active) ?? [];
  const activeStaff = staff.data?.filter((member) => member.active) ?? [];
  const staffWithServices = activeStaff.filter((member) => member.service_ids.length > 0);

  const steps = [
    {
      done: Boolean(settings.data && settings.data.country_code && settings.data.timezone !== "UTC"),
      loading: settings.isPending,
      title: "Check your timezone and country",
      detail: settings.data ? `Now ${settings.data.timezone}${settings.data.country_code ? `, ${settings.data.country_code}` : ", no country"}.` : "",
      href: "/dashboard/settings",
    },
    {
      done: activeServices.length > 0,
      loading: services.isPending,
      title: "Add the services you offer",
      detail: activeServices.length ? `${activeServices.length} active.` : "With price and duration.",
      href: "/dashboard/services",
    },
    {
      done: staffWithServices.length > 0,
      loading: staff.isPending,
      title: "Add your team, their services and hours",
      detail: activeStaff.length ? `${activeStaff.length} active, ${staffWithServices.length} with services.` : "Customers book a person.",
      href: "/dashboard/team",
    },
    {
      done: settings.data?.public_booking_enabled === true,
      loading: settings.isPending,
      title: "Switch public booking on",
      detail: settings.data?.public_booking_enabled ? "Customers can book online." : "Your booking link shows nothing until then.",
      href: "/dashboard/settings",
    },
  ];
  const remaining = steps.filter((step) => !step.done && !step.loading).length;

  return (
    <>
      <PageHeader
        kicker={settings.data ? formatDate(new Date(), settings.data.timezone) : <Skeleton className="w-12" />}
        title="Today"
        description="Your bookings for the day will appear here once the calendar arrives in the next update."
      />

      {!me.email_verified && <VerifyEmailNotice email={me.email} />}

      <Section
        id="setup"
        title={remaining ? "Get ready for bookings" : "Ready for bookings"}
        description={remaining ? `${remaining} of ${steps.length} steps left.` : "Everything customers need to book is in place."}
      >
        <ol className="flex flex-col">
          {steps.map((step, index) => (
            <li key={step.title} className="flex items-start gap-1.5 border-b border-rule py-1.5 last:border-b-0">
              <span
                aria-hidden="true"
                className={cn(
                  "tabular mt-0.5 inline-flex size-3 shrink-0 items-center justify-center rounded-full border text-xs",
                  step.done ? "border-success bg-success-soft text-success" : "border-rule-strong text-ink-muted",
                )}
              >
                {step.done ? "✓" : index + 1}
              </span>
              <div className="flex min-w-0 flex-1 flex-col">
                <Link href={step.href} className="w-fit text-ink underline decoration-rule-strong underline-offset-4 hover:decoration-accent">
                  {step.title}
                </Link>
                {step.loading ? <Skeleton className="mt-0.5 w-10" /> : <span className="text-sm text-ink-muted">{step.detail}</span>}
              </div>
              <span className="sr-only">{step.done ? "Done" : "Not done yet"}</span>
            </li>
          ))}
        </ol>
        {!can.manage && <p className="text-sm text-ink-muted">An owner or manager completes these steps.</p>}
      </Section>

      <Section id="link" title="Your booking link" description="Share it wherever customers find you.">
        <BookingLink slug={me.tenant.slug} enabled={settings.data?.public_booking_enabled} />
        {settings.data && !settings.data.public_booking_enabled && (
          <Notice tone="warning" title="Public booking is switched off">
            The link shows &ldquo;not found&rdquo; to customers until you switch it on in{" "}
            <Link href="/dashboard/settings" className="underline underline-offset-4">
              Settings
            </Link>
            .
          </Notice>
        )}
      </Section>
    </>
  );
}

function VerifyEmailNotice({ email }: { email: string }) {
  const toast = useToast();
  const [sending, setSending] = useState(false);

  async function resend() {
    setSending(true);
    try {
      await unwrap(api.POST("/auth/resend-verification"));
      toast({ title: "Email sent", description: `Check ${email} for the confirmation link.`, tone: "success" });
    } catch (error) {
      toast({ title: "Could not send the email", description: userMessage(error), tone: "danger" });
    } finally {
      setSending(false);
    }
  }

  return (
    <Notice
      tone="warning"
      title="Confirm your email address"
      action={
        <Button variant="secondary" size="sm" onClick={resend} loading={sending}>
          Resend the email
        </Button>
      }
    >
      Until you do, Hourloom cannot send booking confirmations to your customers.
    </Notice>
  );
}
