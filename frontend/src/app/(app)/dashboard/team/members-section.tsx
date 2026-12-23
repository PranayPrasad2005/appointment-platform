"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { Controller, useForm, useWatch } from "react-hook-form";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { ErrorState } from "@/components/ui/empty-state";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { Section } from "@/components/ui/page-header";
import { Select } from "@/components/ui/select";
import { LoadingBlock } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { userMessage } from "@/lib/api/errors";
import {
  inviteErrorMessage,
  useChangeRole,
  useInvitations,
  useMembers,
  useRemoveMember,
  useResendInvitation,
  useRevokeInvitation,
} from "@/lib/api/hooks/members";
import { useBookingSettings } from "@/lib/api/hooks/settings";
import { useStaffList } from "@/lib/api/hooks/staff";
import type { Invitation, Member } from "@/lib/api/types";
import { formatDate } from "@/lib/format/datetime";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { z } from "@/lib/forms/zod";
import { roleNames, useCan, useMe } from "@/lib/session/me";
import { useSessionController } from "@/lib/session/provider";

import { InviteDialog } from "./invite-dialog";

/**
 * Who can log in to this business: members, open invitations, and leaving.
 * Buttons follow the API's rules (owners manage everyone but themselves,
 * managers manage staff), and the API checks each one again.
 */
export function MembersSection() {
  const can = useCan();
  return can.manage ? <ManageMembers /> : <OwnAccess />;
}

/** Staff cannot see the list; they can only leave. */
function OwnAccess() {
  const me = useMe();
  return (
    <Section id="members" title="Your access" description={`You are logged in as ${me.email}, with the ${roleNames[me.tenant.role] ?? me.tenant.role} role.`}>
      <LeaveBusiness lastOwner={false} />
    </Section>
  );
}

function ManageMembers() {
  const me = useMe();
  const members = useMembers();
  const invitations = useInvitations();
  const staff = useStaffList();
  const settings = useBookingSettings();
  const [inviting, setInviting] = useState(false);
  const [changing, setChanging] = useState<Member | null>(null);
  const [removing, setRemoving] = useState<Member | null>(null);
  const timezone = settings.data?.timezone;
  const isOwner = me.tenant.role === "owner";
  const owners = (members.data ?? []).filter((member) => member.role === "owner").length;

  return (
    <Section
      id="members"
      title="Members"
      description="People who can log in to this business, and what they may do."
      action={me.email_verified ? <Button onClick={() => setInviting(true)}>Invite someone</Button> : undefined}
    >
      {!me.email_verified && <Notice>Confirm your own email address before inviting others. The link is in the email we sent you.</Notice>}
      {members.isPending ? (
        <LoadingBlock label="Loading members" rows={2} />
      ) : members.isError ? (
        <ErrorState message={userMessage(members.error)} onRetry={() => void members.refetch()} />
      ) : (
        <ul aria-label="Members" className="flex flex-col border-y border-rule">
          {members.data.map((member) => {
            const self = member.user_id === me.user_id;
            return (
              <li key={member.user_id} className="flex flex-col gap-1 border-b border-rule py-1.5 last:border-b-0 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex min-w-0 flex-col gap-0.5">
                  <span className="flex flex-wrap items-center gap-1">
                    <span className="font-medium break-all text-ink">{member.email}</span>
                    <Badge tone={member.role === "owner" ? "accent" : "neutral"}>{roleNames[member.role]}</Badge>
                    {self && <Badge>You</Badge>}
                  </span>
                  <span className="text-sm text-ink-muted">
                    {member.staff_name ? `Team member: ${member.staff_name}` : "Not linked to a team member"}
                    {timezone && ` · joined ${formatDate(member.joined_at, timezone)}`}
                  </span>
                </div>
                {!self && (
                  <div className="flex shrink-0 gap-1">
                    {isOwner && (
                      <Button variant="ghost" size="sm" onClick={() => setChanging(member)} aria-label={`Change role of ${member.email}`}>
                        Change role
                      </Button>
                    )}
                    {(isOwner || member.role === "staff") && (
                      <Button variant="ghost" size="sm" onClick={() => setRemoving(member)} aria-label={`Remove ${member.email}`}>
                        Remove
                      </Button>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {invitations.isError ? (
        <ErrorState title="Invitations could not be loaded." message={userMessage(invitations.error)} onRetry={() => void invitations.refetch()} />
      ) : (
        !!invitations.data?.length && (
          <div className="flex flex-col gap-1">
            <h3 className="font-medium text-ink">Invitations</h3>
            <ul aria-label="Invitations" className="flex flex-col border-y border-rule">
              {invitations.data.map((invitation) => (
                <InvitationRow key={invitation.id} invitation={invitation} timezone={timezone} mayManage={isOwner || invitation.role === "staff"} />
              ))}
            </ul>
          </div>
        )
      )}

      {members.data && <LeaveBusiness lastOwner={isOwner && owners === 1} />}
      <InviteDialog open={inviting} onOpenChange={setInviting} staff={staff.data ?? []} />
      {changing && <ChangeRoleDialog member={changing} onClose={() => setChanging(null)} />}
      {removing && <RemoveDialog member={removing} onClose={() => setRemoving(null)} />}
    </Section>
  );
}

function InvitationRow({ invitation, timezone, mayManage }: { invitation: Invitation; timezone: string | undefined; mayManage: boolean }) {
  const toast = useToast();
  const resend = useResendInvitation();
  const revoke = useRevokeInvitation();
  const [revoking, setRevoking] = useState(false);
  const [error, setError] = useState<string>();
  const expired = invitation.status === "expired";

  return (
    <li className="flex flex-col gap-1 border-b border-rule py-1.5 last:border-b-0 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex min-w-0 flex-col gap-0.5">
        <span className="flex flex-wrap items-center gap-1">
          <span className="break-all text-ink">{invitation.email}</span>
          <Badge>{roleNames[invitation.role]}</Badge>
          <Badge tone={expired ? "warning" : "accent"}>{expired ? "Expired" : "Pending"}</Badge>
        </span>
        <span className="text-sm text-ink-muted">
          {invitation.staff_name ? `For ${invitation.staff_name}` : "Not linked to a team member"}
          {timezone && ` · ${expired ? "expired" : "works until"} ${formatDate(invitation.expires_at, timezone)}`}
        </span>
      </div>
      {mayManage && (
        <div className="flex shrink-0 gap-1">
          <Button
            variant="ghost"
            size="sm"
            loading={resend.isPending}
            aria-label={`Resend the invitation to ${invitation.email}`}
            onClick={() =>
              resend.mutate(invitation.id, {
                onSuccess: () => toast({ title: "Invitation sent again", description: "The earlier link no longer works.", tone: "success" }),
                onError: (cause) => toast({ title: "Could not resend", description: inviteErrorMessage(cause), tone: "danger" }),
              })
            }
          >
            Resend
          </Button>
          <Button variant="ghost" size="sm" onClick={() => setRevoking(true)} aria-label={`Revoke the invitation to ${invitation.email}`}>
            Revoke
          </Button>
        </div>
      )}
      <ConfirmDialog
        open={revoking}
        onOpenChange={(open) => {
          setError(undefined);
          setRevoking(open);
        }}
        title="Revoke this invitation?"
        description={invitation.email}
        confirmLabel="Revoke"
        tone="danger"
        pending={revoke.isPending}
        error={error}
        onConfirm={() =>
          revoke.mutate(invitation.id, {
            onSuccess: () => toast({ title: "Invitation revoked", tone: "success" }),
            onError: (cause) => setError(userMessage(cause)),
          })
        }
      >
        <p className="text-sm text-ink">The link in their email stops working. You can invite them again later.</p>
      </ConfirmDialog>
    </li>
  );
}

/** Making someone an owner needs a password; leaving an owner as they are does not. */
const roleSchema = (current: string) =>
  z
    .object({ role: z.enum(["owner", "manager", "staff"]), password: z.string().max(128) })
    .refine((v) => v.role !== "owner" || current === "owner" || v.password.length > 0, { path: ["password"], error: "Enter your password." });
type RoleValues = z.infer<ReturnType<typeof roleSchema>>;

const CONSEQUENCES: Record<RoleValues["role"], string> = {
  owner: "Owners can do everything you can, including changing your role and removing you.",
  manager: "Managers set up the business, see every booking and invite staff. They cannot change roles.",
  staff: "Staff see only the bookings of the team member they are linked to.",
};

function ChangeRoleDialog({ member, onClose }: { member: Member; onClose: () => void }) {
  const toast = useToast();
  const change = useChangeRole(member.user_id);
  const form = useForm<RoleValues>({ resolver: zodResolver(roleSchema(member.role)), defaultValues: { role: member.role, password: "" } });
  const { control, register, formState } = form;
  const { errors } = formState;
  const role = useWatch({ control, name: "role" });
  const promoting = role === "owner" && member.role !== "owner";

  const submit = form.handleSubmit(async (values) => {
    if (values.role === member.role) return onClose();
    try {
      await change.mutateAsync({ role: values.role, ...(values.role === "owner" ? { current_password: values.password } : {}) });
      toast({ title: `${member.email} is now ${roleNames[values.role]}`, tone: "success" });
      onClose();
    } catch (error) {
      applyServerErrors(form, error, { wrong_password: "password", password_required: "password" }, { current_password: "password" });
    }
  });

  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title="Change role"
      description={member.email}
      confirmLabel={promoting ? "Make owner" : "Change role"}
      tone={promoting ? "danger" : "primary"}
      pending={change.isPending}
      error={errors.root?.server?.message}
      onConfirm={() => void submit()}
    >
      <form method="post" onSubmit={submit} noValidate className="flex flex-col gap-2">
        <FormField label="Role" error={errors.role?.message}>
          {(c) => (
            <Controller
              control={control}
              name="role"
              render={({ field }) => (
                <Select
                  {...c}
                  value={field.value}
                  onValueChange={field.onChange}
                  options={["owner", "manager", "staff"].map((value) => ({ value, label: roleNames[value]! }))}
                />
              )}
            />
          )}
        </FormField>
        <p className="text-sm text-ink">{CONSEQUENCES[role]}</p>
        {promoting && (
          <FormField label="Your password" hint="To be sure it is you making someone an owner." error={errors.password?.message} required>
            {(c) => <Input {...c} type="password" autoComplete="current-password" {...register("password")} />}
          </FormField>
        )}
      </form>
    </ConfirmDialog>
  );
}

function RemoveDialog({ member, onClose }: { member: Member; onClose: () => void }) {
  const toast = useToast();
  const remove = useRemoveMember();
  const [error, setError] = useState<string>();
  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title="Remove this person?"
      description={member.email}
      confirmLabel="Remove"
      tone="danger"
      pending={remove.isPending}
      error={error}
      onConfirm={() =>
        remove.mutate(member.user_id, {
          onSuccess: () => {
            toast({ title: "Removed", description: `${member.email} can no longer open this business.`, tone: "success" });
            onClose();
          },
          onError: (cause) => setError(userMessage(cause)),
        })
      }
    >
      <ul className="flex list-disc flex-col gap-0.5 pl-2 text-sm text-ink">
        <li>They lose access at once, on every device.</li>
        {member.staff_name && <li>{member.staff_name} stays on your team, with their bookings, but without a login.</li>}
        <li>Open invitations they sent are cancelled.</li>
      </ul>
    </ConfirmDialog>
  );
}

function LeaveBusiness({ lastOwner }: { lastOwner: boolean }) {
  const me = useMe();
  const controller = useSessionController();
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string>();

  if (lastOwner) return <p className="text-sm text-ink-muted">You are the only owner. To leave, make someone else an owner first.</p>;

  async function leave() {
    setError(undefined);
    setPending(true);
    try {
      await controller.leaveBusiness(); // ends signed out; RequireSession then shows the login page
    } catch (cause) {
      setError(userMessage(cause));
      setPending(false);
    }
  }

  return (
    <div>
      <Button variant="secondary" onClick={() => setOpen(true)}>
        Leave this business
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={(next) => {
          setError(undefined);
          setOpen(next);
        }}
        title={`Leave ${me.tenant.name}?`}
        confirmLabel="Leave"
        tone="danger"
        pending={pending}
        error={error}
        onConfirm={() => void leave()}
      >
        <p className="text-sm text-ink">You are logged out and lose access at once. To come back, you need a new invitation.</p>
      </ConfirmDialog>
    </div>
  );
}
