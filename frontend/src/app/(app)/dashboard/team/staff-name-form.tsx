"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Controller, useForm } from "react-hook-form";
import { z } from "@/lib/forms/zod";

import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { Select } from "@/components/ui/select";
import { useMembers } from "@/lib/api/hooks/members";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { roleNames } from "@/lib/session/me";

const NO_LOGIN = "none"; // a Radix select item cannot have an empty value

const staffSchema = z.object({
  name: z.string().trim().min(1, "Enter a name.").max(200, "At most 200 characters."),
  login: z.string(),
});
type FormValues = z.infer<typeof staffSchema>;
export interface StaffValues {
  name: string;
  user_id: string | null;
}

/**
 * A team member's name, as customers see it, and the login that belongs to
 * them. The picker offers members not linked to anyone, plus the current one.
 */
export function StaffNameForm({
  initial = { name: "", user_id: null },
  submitLabel,
  pending,
  onSubmit,
}: {
  initial?: StaffValues;
  submitLabel: string;
  pending: boolean;
  onSubmit: (values: StaffValues) => Promise<void>;
}) {
  const members = useMembers();
  const form = useForm<FormValues>({
    resolver: zodResolver(staffSchema),
    defaultValues: { name: initial.name, login: initial.user_id ?? NO_LOGIN },
  });
  const { control, register, handleSubmit, formState } = form;
  const { errors } = formState;
  const offered = (members.data ?? []).filter((member) => !member.staff_id || member.user_id === initial.user_id);

  const submit = handleSubmit(async ({ name, login }) => {
    try {
      await onSubmit({ name: name.trim(), user_id: login === NO_LOGIN ? null : login });
    } catch (error) {
      applyServerErrors(form, error, { staff_user_taken: "login" }, { user_id: "login" });
    }
  });

  return (
    <form method="post" onSubmit={submit} noValidate className="flex flex-col gap-2">
      <FormField label="Name" hint="Customers see it when they choose who to book with." error={errors.name?.message} required>
        {(c) => <Input {...c} autoComplete="off" placeholder="Asha" {...register("name")} />}
      </FormField>
      <FormField
        label="Login"
        hint={members.isError ? "The members could not be loaded, so this cannot be changed now." : "The member whose bookings these are. Invite them first if they are not listed."}
        error={errors.login?.message}
      >
        {(c) => (
          <Controller
            control={control}
            name="login"
            render={({ field }) => (
              <Select
                {...c}
                value={field.value}
                onValueChange={field.onChange}
                disabled={!members.data}
                placeholder={members.isPending ? "Loading members…" : "Has a login"}
                options={[
                  { value: NO_LOGIN, label: "No login" },
                  ...offered.map((member) => ({ value: member.user_id, label: `${member.email} (${roleNames[member.role]})` })),
                ]}
              />
            )}
          />
        )}
      </FormField>
      {errors.root?.server && <Notice tone="danger">{errors.root.server.message}</Notice>}
      <div className="flex justify-end">
        <Button type="submit" loading={pending}>
          {submitLabel}
        </Button>
      </div>
    </form>
  );
}
