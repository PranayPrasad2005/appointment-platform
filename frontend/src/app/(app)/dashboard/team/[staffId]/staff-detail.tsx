"use client";

import Link from "next/link";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox, CheckboxGroup } from "@/components/ui/checkbox";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { EmptyState, ErrorState } from "@/components/ui/empty-state";
import { Notice } from "@/components/ui/notice";
import { PageHeader, Section } from "@/components/ui/page-header";
import { LoadingBlock } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { ApiError, userMessage } from "@/lib/api/errors";
import { useServices } from "@/lib/api/hooks/services";
import { useBookingSettings } from "@/lib/api/hooks/settings";
import { useSetStaffServices, useStaffHours, useStaffMember, useUpcomingBookings, useUpdateStaff } from "@/lib/api/hooks/staff";
import type { Service, Staff } from "@/lib/api/types";
import { formatDateTime, formatDuration, todayKey } from "@/lib/format/datetime";
import { formatMoney } from "@/lib/format/money";
import { useCan } from "@/lib/session/me";

import { HoursEditor } from "../hours-editor";
import { StaffNameForm } from "../staff-name-form";
import { TimeOffList } from "../time-off";

export function StaffDetail({ staffId }: { staffId: string }) {
  const can = useCan();
  const member = useStaffMember(staffId);
  const settings = useBookingSettings();

  if (member.isPending) return <LoadingBlock label="Loading team member" rows={5} />;
  if (member.isError) {
    const missing = member.error instanceof ApiError && (member.error.status === 404 || member.error.status === 422);
    return (
      <>
        <BackLink />
        {missing ? (
          <EmptyState title="This team member does not exist" action={<Button asChild variant="secondary"><Link href="/dashboard/team">Back to the team</Link></Button>}>
            They may belong to another business, or the link is wrong.
          </EmptyState>
        ) : (
          <ErrorState message={userMessage(member.error)} onRetry={() => void member.refetch()} />
        )}
      </>
    );
  }

  const staff = member.data;
  const timezone = settings.data?.timezone;
  return (
    <>
      <BackLink />
      <PageHeader
        title={staff.name}
        kicker={
          <span className="flex flex-wrap items-center gap-1">
            {!staff.active && <Badge>Inactive</Badge>}
            <Badge tone={staff.user_id ? "success" : "neutral"}>{staff.user_id ? "Has a login" : "No login"}</Badge>
            {!can.manage && <span>View only</span>}
          </span>
        }
        description={
          staff.active
            ? staff.user_id
              ? "Their login sees their own bookings."
              : "They have no login of their own. Invite them under Members on the Team page, or choose a login with Edit."
            : "Inactive: customers cannot book them. Their past bookings stay."
        }
        action={can.manage ? <StaffActions staff={staff} timezone={timezone} /> : undefined}
      />

      <Section id="services" title="Services" description="What customers can book with this person.">
        <StaffServices staff={staff} readOnly={!can.manage} />
      </Section>

      <Section id="hours" title="Weekly hours" description="When this person can be booked, every week.">
        <StaffHours staffId={staff.id} timezone={timezone} readOnly={!can.manage} />
      </Section>

      <Section id="time-off" title="Time off" description="Leave and other absences. Business holidays show here too.">
        <TimeOffList staffId={staff.id} noun="time off" today={timezone ? todayKey(timezone) : undefined} timezone={timezone} readOnly={!can.manage} />
      </Section>
    </>
  );
}

function BackLink() {
  return (
    <Link href="/dashboard/team" className="-mb-2 w-fit text-sm text-ink-muted underline-offset-4 hover:text-ink hover:underline">
      ← Team
    </Link>
  );
}

function StaffActions({ staff, timezone }: { staff: Staff; timezone: string | undefined }) {
  const update = useUpdateStaff(staff.id);
  const toast = useToast();
  const [editing, setEditing] = useState(false);
  const [deactivating, setDeactivating] = useState(false);

  async function reactivate() {
    try {
      await update.mutateAsync({ active: true });
      toast({ title: `${staff.name} can be booked again`, tone: "success" });
    } catch (error) {
      toast({ title: "Could not reactivate", description: userMessage(error), tone: "danger" });
    }
  }

  return (
    <>
      <Button variant="secondary" onClick={() => setEditing(true)}>
        Edit
      </Button>
      {staff.active ? (
        <Button variant="secondary" onClick={() => setDeactivating(true)}>
          Deactivate
        </Button>
      ) : (
        <Button variant="secondary" onClick={() => void reactivate()} loading={update.isPending}>
          Reactivate
        </Button>
      )}
      <Dialog open={editing} onOpenChange={setEditing}>
        {editing && (
          <DialogContent title={`Edit ${staff.name}`}>
            <StaffNameForm
              initial={staff}
              submitLabel="Save"
              pending={update.isPending}
              onSubmit={async ({ name, user_id }) => {
                const changes = { ...(name !== staff.name ? { name } : {}), ...(user_id !== staff.user_id ? { user_id } : {}) };
                if (Object.keys(changes).length) await update.mutateAsync(changes);
                toast({ title: "Saved", tone: "success" });
                setEditing(false);
              }}
            />
          </DialogContent>
        )}
      </Dialog>
      <DeactivateStaffDialog staff={staff} timezone={timezone} open={deactivating} onOpenChange={setDeactivating} />
    </>
  );
}

/**
 * Before deactivating: how many confirmed bookings this person still has
 * coming up. Deactivating does not cancel or move them, so the owner is told
 * to reassign or cancel them first; it is still allowed (someone leaving at
 * short notice must be removable from online booking at once).
 */
function DeactivateStaffDialog({
  staff,
  timezone,
  open,
  onOpenChange,
}: {
  staff: Staff;
  timezone: string | undefined;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const update = useUpdateStaff(staff.id);
  const toast = useToast();
  const upcoming = useUpcomingBookings(staff.id, timezone, open);
  const [error, setError] = useState<string>();

  async function confirm() {
    setError(undefined);
    try {
      await update.mutateAsync({ active: false });
      toast({ title: `${staff.name} deactivated`, description: "Customers can no longer book them.", tone: "success" });
      onOpenChange(false);
    } catch (cause) {
      setError(userMessage(cause));
    }
  }

  let bookings;
  if (upcoming.isPending) bookings = <LoadingBlock label="Checking upcoming bookings" rows={1} />;
  else if (upcoming.isError) bookings = <Notice tone="warning">Could not check their upcoming bookings: {userMessage(upcoming.error)}</Notice>;
  else if (upcoming.data.count === 0) bookings = <p className="text-sm text-ink">{staff.name} has no upcoming bookings.</p>;
  else {
    const n = upcoming.data.more ? `More than ${upcoming.data.count}` : String(upcoming.data.count);
    bookings = (
      <Notice tone="warning" title={`${n} upcoming confirmed booking${upcoming.data.count === 1 && !upcoming.data.more ? "" : "s"}`}>
        {upcoming.data.first && timezone && <>The next is on {formatDateTime(upcoming.data.first.start_at, timezone)}. </>}
        Deactivating does not cancel or move them. Reassign or cancel them first in{" "}
        <Link href="/dashboard/bookings" className="underline underline-offset-4">
          Bookings
        </Link>
        , or contact those customers.
      </Notice>
    );
  }

  return (
    <ConfirmDialog
      open={open}
      onOpenChange={(next) => {
        if (!next) setError(undefined);
        onOpenChange(next);
      }}
      title={`Deactivate ${staff.name}?`}
      confirmLabel="Deactivate"
      tone="danger"
      pending={update.isPending}
      error={error}
      onConfirm={() => void confirm()}
    >
      <div className="flex flex-col gap-1.5">
        {bookings}
        <ul className="flex list-disc flex-col gap-0.5 pl-2 text-sm text-ink">
          <li>Customers can no longer book them.</li>
          <li>Their hours, services and past bookings are kept; you can reactivate them later.</li>
        </ul>
      </div>
    </ConfirmDialog>
  );
}

function StaffServices({ staff, readOnly }: { staff: Staff; readOnly: boolean }) {
  const services = useServices();
  if (services.isPending) return <LoadingBlock label="Loading services" rows={2} />;
  if (services.isError) return <ErrorState message={userMessage(services.error)} onRetry={() => void services.refetch()} />;
  if (!services.data.length) {
    return (
      <EmptyState title="No services to assign" action={<Button asChild variant="secondary"><Link href="/dashboard/services">Add services</Link></Button>}>
        Add the services your business offers first.
      </EmptyState>
    );
  }
  // Keyed by the saved list, so a save (or another tab's change) resets the ticks.
  return <ServicesPicker key={staff.service_ids.join(",")} staff={staff} services={services.data} readOnly={readOnly} />;
}

function ServicesPicker({ staff, services, readOnly }: { staff: Staff; services: Service[]; readOnly: boolean }) {
  const save = useSetStaffServices(staff.id);
  const toast = useToast();
  const [selected, setSelected] = useState(() => new Set(staff.service_ids));
  const [error, setError] = useState<string>();
  // Inactive services stay listed only while assigned, so they can be unticked.
  const shown = services.filter((s) => s.active || staff.service_ids.includes(s.id));
  const changed = selected.size !== staff.service_ids.length || staff.service_ids.some((id) => !selected.has(id));

  function toggle(id: string, on: boolean) {
    setSelected((current) => {
      const next = new Set(current);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  async function submit() {
    setError(undefined);
    try {
      await save.mutateAsync([...selected]);
      toast({ title: "Services saved", tone: "success" });
    } catch (cause) {
      setError(userMessage(cause));
    }
  }

  return (
    <div className="flex flex-col gap-2">
      <CheckboxGroup legend={`Services ${staff.name} performs`} error={error}>
        <div className="grid gap-1 sm:grid-cols-2">
          {shown.map((service) => (
            <Checkbox
              key={service.id}
              checked={selected.has(service.id)}
              onCheckedChange={(on) => toggle(service.id, on)}
              disabled={readOnly}
              label={service.name}
              hint={`${formatDuration(service.duration_minutes)} · ${formatMoney(service.price_minor, service.currency)}${service.active ? "" : " · inactive"}`}
            />
          ))}
        </div>
      </CheckboxGroup>
      {!readOnly && (
        <div className="flex flex-wrap gap-1">
          <Button onClick={() => void submit()} loading={save.isPending} disabled={!changed}>
            Save services
          </Button>
          <Button variant="ghost" disabled={!changed || save.isPending} onClick={() => setSelected(new Set(staff.service_ids))}>
            Discard changes
          </Button>
        </div>
      )}
    </div>
  );
}

function StaffHours({ staffId, timezone, readOnly }: { staffId: string; timezone: string | undefined; readOnly: boolean }) {
  const hours = useStaffHours(staffId);
  if (hours.isPending || !timezone) return <LoadingBlock label="Loading working hours" rows={4} />;
  if (hours.isError) return <ErrorState message={userMessage(hours.error)} onRetry={() => void hours.refetch()} />;
  return <HoursEditor key={JSON.stringify(hours.data)} staffId={staffId} hours={hours.data} timezone={timezone} readOnly={readOnly} />;
}
