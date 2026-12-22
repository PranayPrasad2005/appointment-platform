"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useState } from "react";
import { useForm, useWatch } from "react-hook-form";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { EmptyState, ErrorState } from "@/components/ui/empty-state";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { InputGroup } from "@/components/ui/input-group";
import { Notice } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/page-header";
import { Presets } from "@/components/ui/presets";
import { LoadingBlock } from "@/components/ui/skeleton";
import { DataTable, type Column } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { userMessage } from "@/lib/api/errors";
import { useCreateService, useServices, useUpdateService } from "@/lib/api/hooks/services";
import { useDefaultCurrency } from "@/lib/api/hooks/settings";
import type { Service } from "@/lib/api/types";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { formatDuration } from "@/lib/format/datetime";
import { currencySymbol, formatMoney } from "@/lib/format/money";
import { useCan } from "@/lib/session/me";

import {
  BUFFER_PRESETS,
  DURATION_PRESETS,
  emptyService,
  SERVER_FIELDS,
  serviceSchema,
  toCreate,
  toForm,
  toPatch,
  type ServiceValues,
} from "./service-form";

type Editing = { mode: "create" } | { mode: "edit"; service: Service } | null;

export function ServicesScreen() {
  const can = useCan();
  const services = useServices();
  const [showInactive, setShowInactive] = useState(false);
  const [editing, setEditing] = useState<Editing>(null);
  const [deactivating, setDeactivating] = useState<Service | null>(null);

  const all = services.data ?? [];
  const inactiveCount = all.filter((service) => !service.active).length;
  const rows = showInactive ? all : all.filter((service) => service.active);

  return (
    <>
      <PageHeader
        title="Services"
        description="What customers can book: how long it takes and what it costs."
        kicker={can.manage ? undefined : "View only: ask an owner or manager to change services."}
        action={can.manage && all.length > 0 ? <Button onClick={() => setEditing({ mode: "create" })}>Add a service</Button> : undefined}
      />

      {services.isPending ? (
        <LoadingBlock label="Loading services" />
      ) : services.isError ? (
        <ErrorState message={userMessage(services.error)} onRetry={() => void services.refetch()} />
      ) : all.length === 0 ? (
        <EmptyState
          title="No services yet"
          action={can.manage ? <Button onClick={() => setEditing({ mode: "create" })}>Add your first service</Button> : undefined}
        >
          Add what you offer, such as &ldquo;Haircut, 30 minutes, ₹400&rdquo;. Customers choose a service first, then a time.
        </EmptyState>
      ) : (
        <>
          {inactiveCount > 0 && (
            <Checkbox
              checked={showInactive}
              onCheckedChange={setShowInactive}
              label={`Show inactive services (${inactiveCount})`}
              hint="Inactive services cannot be booked; past bookings keep them."
            />
          )}
          <ServiceTable rows={rows} canManage={can.manage} onEdit={(service) => setEditing({ mode: "edit", service })} onDeactivate={setDeactivating} />
        </>
      )}

      <ServiceDialog editing={editing} onClose={() => setEditing(null)} />
      <DeactivateServiceDialog service={deactivating} onClose={() => setDeactivating(null)} />
    </>
  );
}

function ServiceTable({
  rows,
  canManage,
  onEdit,
  onDeactivate,
}: {
  rows: Service[];
  canManage: boolean;
  onEdit: (service: Service) => void;
  onDeactivate: (service: Service) => void;
}) {
  const update = useUpdateService();
  const toast = useToast();

  async function reactivate(service: Service) {
    try {
      await update.mutateAsync({ id: service.id, changes: { active: true } });
      toast({ title: `${service.name} can be booked again`, tone: "success" });
    } catch (error) {
      toast({ title: "Could not reactivate", description: userMessage(error), tone: "danger" });
    }
  }

  const actions = (service: Service) =>
    canManage ? (
      <div className="flex justify-end gap-0.5">
        <Button variant="ghost" size="sm" onClick={() => onEdit(service)} aria-label={`Edit ${service.name}`}>
          Edit
        </Button>
        {service.active ? (
          <Button variant="ghost" size="sm" onClick={() => onDeactivate(service)} aria-label={`Deactivate ${service.name}`}>
            Deactivate
          </Button>
        ) : (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void reactivate(service)}
            loading={update.isPending && update.variables?.id === service.id}
            aria-label={`Reactivate ${service.name}`}
          >
            Reactivate
          </Button>
        )}
      </div>
    ) : null;

  const columns: Column<Service>[] = [
    {
      key: "name",
      header: "Service",
      cell: (s) => (
        <span className="flex flex-wrap items-center gap-1">
          <span className={s.active ? "text-ink" : "text-ink-muted"}>{s.name}</span>
          {!s.active && <Badge>Inactive</Badge>}
        </span>
      ),
    },
    {
      key: "time",
      header: "Time",
      cell: (s) => (
        <span className="tabular">
          {formatDuration(s.duration_minutes)}
          {s.buffer_minutes > 0 && <span className="text-ink-muted"> + {s.buffer_minutes} min buffer</span>}
        </span>
      ),
    },
    { key: "price", header: "Price", cell: (s) => formatMoney(s.price_minor, s.currency), align: "end" },
    ...(canManage ? [{ key: "actions", header: <span className="sr-only">Actions</span>, cell: actions, align: "end" as const }] : []),
  ];

  return (
    <>
      {/* Phones: a ledger list. Wider screens: the table. */}
      <ul className="flex flex-col border-y border-rule sm:hidden" aria-label="Services">
        {rows.map((s) => (
          <li key={s.id} className="flex flex-col gap-0.5 border-b border-rule py-1.5 last:border-b-0">
            <div className="flex items-start justify-between gap-1">
              <span className="flex flex-wrap items-center gap-1">
                <span className={s.active ? "font-medium text-ink" : "text-ink-muted"}>{s.name}</span>
                {!s.active && <Badge>Inactive</Badge>}
              </span>
              <span className="tabular shrink-0 text-ink">{formatMoney(s.price_minor, s.currency)}</span>
            </div>
            <span className="tabular text-sm text-ink-muted">
              {formatDuration(s.duration_minutes)}
              {s.buffer_minutes > 0 && ` + ${s.buffer_minutes} min buffer`}
            </span>
            {actions(s) && <div className="-ml-1 [&>div]:justify-start">{actions(s)}</div>}
          </li>
        ))}
      </ul>
      <DataTable className="hidden sm:block" caption="Services" hideCaption columns={columns} rows={rows} rowKey={(s) => s.id} empty={{ title: "No active services", description: "Tick “Show inactive services” to see the others." }} />
    </>
  );
}

function ServiceDialog({ editing, onClose }: { editing: Editing; onClose: () => void }) {
  return (
    <Dialog open={editing !== null} onOpenChange={(open) => !open && onClose()}>
      {editing && (
        <DialogContent
          title={editing.mode === "create" ? "Add a service" : `Edit ${editing.service.name}`}
          description={
            editing.mode === "edit" ? "Changes apply to new bookings. Existing bookings keep their time and price." : undefined
          }
        >
          {/* Keyed, so opening another service starts from its own values. */}
          <ServiceForm key={editing.mode === "edit" ? editing.service.id : "new"} editing={editing} onDone={onClose} />
        </DialogContent>
      )}
    </Dialog>
  );
}

function ServiceForm({ editing, onDone }: { editing: NonNullable<Editing>; onDone: () => void }) {
  const toast = useToast();
  const create = useCreateService();
  const update = useUpdateService();
  const defaults = useDefaultCurrency();
  const currency = editing.mode === "edit" ? editing.service.currency : defaults.currency;

  if (editing.mode === "create" && defaults.isPending) return <LoadingBlock label="Loading" rows={4} />;
  if (!currency) {
    return (
      <Notice tone="warning" title="Choose your country first">
        New services are priced in your country&rsquo;s currency. Set your country in{" "}
        <Link href="/dashboard/settings" className="underline underline-offset-4" onClick={onDone}>
          Settings
        </Link>
        , then come back.
      </Notice>
    );
  }

  return (
    <ServiceFields
      currency={currency}
      initial={editing.mode === "edit" ? toForm(editing.service) : emptyService()}
      pending={create.isPending || update.isPending}
      submitLabel={editing.mode === "create" ? "Add service" : "Save changes"}
      onSubmit={async (values) => {
        if (editing.mode === "create") {
          const service = await create.mutateAsync(toCreate(values, currency));
          toast({ title: `${service.name} added`, description: "Assign it to your team so customers can book it.", tone: "success" });
        } else {
          const patch = toPatch(values, editing.service);
          if (Object.keys(patch).length) {
            await update.mutateAsync({ id: editing.service.id, changes: patch });
            toast({ title: "Service saved", tone: "success" });
          }
        }
        onDone();
      }}
    />
  );
}

function ServiceFields({
  currency,
  initial,
  pending,
  submitLabel,
  onSubmit,
}: {
  currency: string;
  initial: ServiceValues;
  pending: boolean;
  submitLabel: string;
  onSubmit: (values: ServiceValues) => Promise<void>;
}) {
  const form = useForm<ServiceValues>({ resolver: zodResolver(serviceSchema(currency)), defaultValues: initial, mode: "onTouched" });
  const { register, handleSubmit, formState, setValue, control } = form;
  const { errors } = formState;
  const [duration, buffer] = useWatch({ control, name: ["duration", "buffer"] });

  const submit = handleSubmit(async (values) => {
    try {
      await onSubmit(values);
    } catch (error) {
      applyServerErrors(form, error, {}, SERVER_FIELDS); // currency_required and the like land at the root
    }
  });

  return (
    <form method="post" onSubmit={submit} noValidate className="flex flex-col gap-2">
      <FormField label="Name" error={errors.name?.message} required>
        {(control_) => <Input {...control_} autoComplete="off" placeholder="Haircut and blow-dry" {...register("name")} />}
      </FormField>
      <FormField label="Price" hint={`In ${currency}. Enter 0 for a free consultation.`} error={errors.price?.message} required>
        {(control_) => (
          <InputGroup prefix={currencySymbol(currency)}>
            <Input {...control_} inputMode="decimal" autoComplete="off" placeholder="499" className="tabular" {...register("price")} />
          </InputGroup>
        )}
      </FormField>
      <FormField label="Duration" hint="How long the appointment takes." error={errors.duration?.message} required>
        {(control_) => (
          <div className="flex flex-col gap-1">
            <InputGroup suffix="min">
              <Input {...control_} type="number" inputMode="numeric" min={1} max={720} className="tabular" {...register("duration", { valueAsNumber: true })} />
            </InputGroup>
            <Presets
              label="Common durations"
              values={DURATION_PRESETS}
              current={duration}
              format={formatDuration}
              onPick={(value) => setValue("duration", value, { shouldDirty: true, shouldValidate: true })}
            />
          </div>
        )}
      </FormField>
      <FormField
        label="Buffer after"
        hint="Time to clean up or prepare before the next booking. Customers do not see it."
        error={errors.buffer?.message}
      >
        {(control_) => (
          <div className="flex flex-col gap-1">
            <InputGroup suffix="min">
              <Input {...control_} type="number" inputMode="numeric" min={0} max={240} className="tabular" {...register("buffer", { valueAsNumber: true })} />
            </InputGroup>
            <Presets
              label="Common buffers"
              values={BUFFER_PRESETS}
              current={buffer}
              format={(value) => (value ? `${value} min` : "None")}
              onPick={(value) => setValue("buffer", value, { shouldDirty: true, shouldValidate: true })}
            />
          </div>
        )}
      </FormField>
      {errors.root?.server && <Notice tone="danger">{errors.root.server.message}</Notice>}
      <div className="mt-1 flex flex-col-reverse gap-1 sm:flex-row sm:justify-end">
        <Button type="submit" loading={pending}>
          {submitLabel}
        </Button>
      </div>
    </form>
  );
}

function DeactivateServiceDialog({ service, onClose }: { service: Service | null; onClose: () => void }) {
  const update = useUpdateService();
  const toast = useToast();
  const [error, setError] = useState<string>();

  async function confirm() {
    if (!service) return;
    setError(undefined);
    try {
      await update.mutateAsync({ id: service.id, changes: { active: false } });
      toast({ title: `${service.name} deactivated`, tone: "success" });
      onClose();
    } catch (cause) {
      setError(userMessage(cause));
    }
  }

  return (
    <ConfirmDialog
      open={service !== null}
      onOpenChange={(open) => {
        if (!open) {
          setError(undefined);
          onClose();
        }
      }}
      title={`Deactivate ${service?.name ?? "this service"}?`}
      confirmLabel="Deactivate"
      tone="danger"
      onConfirm={() => void confirm()}
      pending={update.isPending}
      error={error}
    >
      <ul className="flex list-disc flex-col gap-0.5 pl-2 text-sm text-ink">
        <li>Customers can no longer book it online or by chat.</li>
        <li>Existing bookings stay as they are, with the price and duration they were booked at.</li>
        <li>You can reactivate it at any time.</li>
      </ul>
    </ConfirmDialog>
  );
}
