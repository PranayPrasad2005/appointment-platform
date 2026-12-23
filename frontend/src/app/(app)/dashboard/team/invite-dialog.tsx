"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Controller, useForm } from "react-hook-form";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";
import { ApiError } from "@/lib/api/errors";
import { inviteErrorMessage, useInvite } from "@/lib/api/hooks/members";
import type { Staff } from "@/lib/api/types";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { z } from "@/lib/forms/zod";
import { useMe } from "@/lib/session/me";

const NOBODY = "none"; // a Radix select item cannot have an empty value

const inviteSchema = z.object({
  email: z.email({ error: "Enter an email address like name@example.com." }).max(254),
  role: z.enum(["staff", "manager"]),
  staffId: z.string(),
});
type InviteValues = z.infer<typeof inviteSchema>;

export function InviteDialog({ open, onOpenChange, staff }: { open: boolean; onOpenChange: (open: boolean) => void; staff: Staff[] }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {open && (
        <DialogContent title="Invite someone" description="They get an email with a link that works for 7 days.">
          <InviteForm staff={staff} onDone={() => onOpenChange(false)} />
        </DialogContent>
      )}
    </Dialog>
  );
}

function InviteForm({ staff, onDone }: { staff: Staff[]; onDone: () => void }) {
  const me = useMe();
  const toast = useToast();
  const invite = useInvite();
  const form = useForm<InviteValues>({ resolver: zodResolver(inviteSchema), defaultValues: { email: "", role: "staff", staffId: NOBODY } });
  const { control, register, handleSubmit, formState } = form;
  const { errors } = formState;
  const unlinked = staff.filter((member) => member.active && !member.user_id);

  const submit = handleSubmit(async ({ email, role, staffId }) => {
    try {
      await invite.mutateAsync({ email, role, staff_id: staffId === NOBODY ? null : staffId });
      toast({ title: "Invitation sent", description: email, tone: "success" });
      onDone();
    } catch (error) {
      if (error instanceof ApiError && error.status === 429) form.setError("root.server", { message: inviteErrorMessage(error) });
      else applyServerErrors(form, error, { already_member: "email", invitation_pending: "email", staff_user_taken: "staffId" }, { staff_id: "staffId" });
    }
  });

  return (
    <form method="post" onSubmit={submit} noValidate className="flex flex-col gap-2">
      <FormField label="Email" error={errors.email?.message} required>
        {(c) => <Input {...c} type="email" inputMode="email" autoComplete="off" {...register("email")} />}
      </FormField>
      <FormField
        label="Role"
        hint={
          me.tenant.role === "owner"
            ? "Staff see their own bookings. Managers run the business with you, but cannot change roles."
            : "Staff see their own bookings. Only an owner can invite a manager."
        }
        error={errors.role?.message}
      >
        {(c) => (
          <Controller
            control={control}
            name="role"
            render={({ field }) => (
              <Select
                {...c}
                value={field.value}
                onValueChange={field.onChange}
                options={[{ value: "staff", label: "Staff" }, ...(me.tenant.role === "owner" ? [{ value: "manager", label: "Manager" }] : [])]}
              />
            )}
          />
        )}
      </FormField>
      <FormField label="Team member" hint="Whose bookings this login shows. You can also choose later." error={errors.staffId?.message}>
        {(c) => (
          <Controller
            control={control}
            name="staffId"
            render={({ field }) => (
              <Select
                {...c}
                value={field.value}
                onValueChange={field.onChange}
                options={[{ value: NOBODY, label: "Nobody yet" }, ...unlinked.map((member) => ({ value: member.id, label: member.name }))]}
              />
            )}
          />
        )}
      </FormField>
      {errors.root?.server && <Notice tone="danger">{errors.root.server.message}</Notice>}
      <div className="flex justify-end">
        <Button type="submit" loading={invite.isPending}>
          Send invitation
        </Button>
      </div>
    </form>
  );
}
