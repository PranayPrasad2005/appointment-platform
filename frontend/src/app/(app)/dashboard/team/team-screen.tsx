"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { EmptyState, ErrorState } from "@/components/ui/empty-state";
import { PageHeader, Section } from "@/components/ui/page-header";
import { LoadingBlock } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { userMessage } from "@/lib/api/errors";
import { useServices } from "@/lib/api/hooks/services";
import { useBookingSettings } from "@/lib/api/hooks/settings";
import { useCreateStaff, useStaffList } from "@/lib/api/hooks/staff";
import type { Staff } from "@/lib/api/types";
import { todayKey } from "@/lib/format/datetime";
import { useCan } from "@/lib/session/me";

import { MembersSection } from "./members-section";
import { StaffNameForm } from "./staff-name-form";
import { TimeOffList } from "./time-off";

export function TeamScreen() {
  const can = useCan();
  const staff = useStaffList();
  const services = useServices();
  const settings = useBookingSettings();
  const [adding, setAdding] = useState(false);
  const [showInactive, setShowInactive] = useState(false);

  const all = staff.data ?? [];
  const inactiveCount = all.filter((member) => !member.active).length;
  const rows = showInactive ? all : all.filter((member) => member.active);
  const activeServiceIds = new Set((services.data ?? []).filter((s) => s.active).map((s) => s.id));
  const timezone = settings.data?.timezone;

  return (
    <>
      <PageHeader
        title="Team"
        description="The people customers can book, the services each one does, and when they work."
        kicker={can.manage ? undefined : "View only: ask an owner or manager to change the team."}
        action={can.manage && all.length > 0 ? <Button onClick={() => setAdding(true)}>Add a team member</Button> : undefined}
      />

      <Section id="people" title="People">
        {staff.isPending ? (
          <LoadingBlock label="Loading the team" />
        ) : staff.isError ? (
          <ErrorState message={userMessage(staff.error)} onRetry={() => void staff.refetch()} />
        ) : all.length === 0 ? (
          <EmptyState title="No one on the team yet" action={can.manage ? <Button onClick={() => setAdding(true)}>Add the first person</Button> : undefined}>
            Customers book a person, so add yourself too if you take appointments. Then choose their services and hours.
          </EmptyState>
        ) : (
          <>
            {inactiveCount > 0 && (
              <Checkbox checked={showInactive} onCheckedChange={setShowInactive} label={`Show inactive team members (${inactiveCount})`} />
            )}
            <ul className="flex flex-col border-y border-rule">
              {rows.map((member) => (
                <StaffRow key={member.id} member={member} activeServiceCount={member.service_ids.filter((id) => activeServiceIds.has(id)).length} />
              ))}
            </ul>
          </>
        )}
      </Section>

      <Section
        id="holidays"
        title="Business holidays"
        description="Days when the whole business is closed. Nobody can be booked, whatever their hours."
      >
        <TimeOffList noun="holiday" today={timezone ? todayKey(timezone) : undefined} timezone={timezone} readOnly={!can.manage} />
      </Section>

      <MembersSection />

      <AddStaffDialog open={adding} onOpenChange={setAdding} />
    </>
  );
}

function StaffRow({ member, activeServiceCount }: { member: Staff; activeServiceCount: number }) {
  return (
    <li className="border-b border-rule last:border-b-0">
      <Link
        href={`/dashboard/team/${member.id}`}
        className="flex items-center justify-between gap-2 px-0.5 py-1.5 transition-colors duration-150 hover:bg-sunken"
      >
        <span className="flex min-w-0 flex-col gap-0.5">
          <span className="flex flex-wrap items-center gap-1">
            <span className={member.active ? "font-medium text-ink" : "text-ink-muted"}>{member.name}</span>
            {!member.active && <Badge>Inactive</Badge>}
          </span>
          <span className="text-sm text-ink-muted">
            {activeServiceCount === 0 ? "No services yet" : activeServiceCount === 1 ? "1 service" : `${activeServiceCount} services`}
            {" · "}
            {member.user_id ? "Has a login" : "No login"}
          </span>
        </span>
        <span aria-hidden="true" className="text-ink-muted">
          →
        </span>
      </Link>
    </li>
  );
}

function AddStaffDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const create = useCreateStaff();
  const router = useRouter();
  const toast = useToast();
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {open && (
        <DialogContent title="Add a team member" description="Next, you choose their services and working hours.">
          <StaffNameForm
            submitLabel="Add and set up"
            pending={create.isPending}
            onSubmit={async (values) => {
              const member = await create.mutateAsync(values);
              toast({ title: `${member.name} added`, tone: "success" });
              onOpenChange(false);
              router.push(`/dashboard/team/${member.id}`);
            }}
          />
        </DialogContent>
      )}
    </Dialog>
  );
}
