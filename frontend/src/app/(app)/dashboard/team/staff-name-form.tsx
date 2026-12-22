"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { z } from "@/lib/forms/zod";

import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { applyServerErrors } from "@/lib/forms/server-errors";

const nameSchema = z.object({ name: z.string().trim().min(1, "Enter a name.").max(200, "At most 200 characters.") });
type NameValues = z.infer<typeof nameSchema>;

/** The name of a team member, as customers see it when they pick who to book with. */
export function StaffNameForm({
  initial = "",
  submitLabel,
  pending,
  onSubmit,
}: {
  initial?: string;
  submitLabel: string;
  pending: boolean;
  onSubmit: (name: string) => Promise<void>;
}) {
  const form = useForm<NameValues>({ resolver: zodResolver(nameSchema), defaultValues: { name: initial } });
  const { register, handleSubmit, formState } = form;

  const submit = handleSubmit(async ({ name }) => {
    try {
      await onSubmit(name.trim());
    } catch (error) {
      applyServerErrors(form, error);
    }
  });

  return (
    <form method="post" onSubmit={submit} noValidate className="flex flex-col gap-2">
      <FormField label="Name" hint="Customers see it when they choose who to book with." error={formState.errors.name?.message} required>
        {(c) => <Input {...c} autoComplete="off" placeholder="Asha" {...register("name")} />}
      </FormField>
      {formState.errors.root?.server && <Notice tone="danger">{formState.errors.root.server.message}</Notice>}
      <div className="flex justify-end">
        <Button type="submit" loading={pending}>
          {submitLabel}
        </Button>
      </div>
    </form>
  );
}
