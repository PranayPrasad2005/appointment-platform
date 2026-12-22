"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useDeferredValue, useState } from "react";
import { useForm } from "react-hook-form";

import { StatusBadge } from "@/components/booking/status-badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Drawer } from "@/components/ui/drawer";
import { EmptyState, ErrorState } from "@/components/ui/empty-state";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/page-header";
import { LoadingBlock, Skeleton } from "@/components/ui/skeleton";
import { DataTable, type Column } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { ApiError, userMessage } from "@/lib/api/errors";
import { useCustomerBookings } from "@/lib/api/hooks/bookings";
import { useCreateCustomer, useCustomer, useCustomerSearch, useUpdateCustomer } from "@/lib/api/hooks/customers";
import { useBookingSettings } from "@/lib/api/hooks/settings";
import type { Customer } from "@/lib/api/types";
import { bookingSearch, customerSearch, newBookingHref, parseCustomers } from "@/lib/calendar/url-state";
import { formatDate, formatTime, localDateKey } from "@/lib/format/datetime";
import { applyServerErrors } from "@/lib/forms/server-errors";
import { useCan } from "@/lib/session/me";
import { useSearchState } from "@/lib/use-search-state";

import { CustomerFields } from "./customer-fields";
import { customerSchema, EMPTY_CUSTOMER, FIELD_MAP, toCreate, toForm, toPatch, type CustomerValues } from "./customer-form";

/** The people who book with the business. Owners and managers only, as in the API. */
export function CustomersScreen() {
  const can = useCan();
  if (!can.manage)
    return (
      <>
        <PageHeader title="Customers" />
        <EmptyState title="Customers are kept by owners and managers">
          You see the name and phone of the customers on your own bookings, in the calendar and the bookings list.
        </EmptyState>
      </>
    );
  return <CustomerList />;
}

function CustomerList() {
  const { params, replace } = useSearchState();
  const state = parseCustomers(params);
  const [adding, setAdding] = useState(false);
  const query = useDeferredValue(state.q);
  const search = useCustomerSearch(query);
  const rows = search.data?.pages.flatMap((page) => page.items);
  const open = (customer: string | null) => replace(customerSearch({ ...state, customer }));

  const columns: Column<Customer>[] = [
    {
      key: "name",
      header: "Name",
      cell: (customer) => (
        <button
          type="button"
          onClick={() => open(customer.id)}
          className="text-left font-medium text-ink underline decoration-rule-strong underline-offset-4 hover:decoration-accent"
        >
          {customer.name}
        </button>
      ),
    },
    { key: "phone", header: "Phone", cell: (customer) => <span className="tabular">{customer.phone}</span> },
    { key: "email", header: "Email", cell: (customer) => customer.email ?? <span className="text-ink-muted">—</span> },
  ];

  return (
    <>
      <PageHeader
        title="Customers"
        description="Everyone who has booked, or whom you added. One customer per phone number."
        action={<Button onClick={() => setAdding(true)}>Add customer</Button>}
      />
      <FormField label="Search" hint="Part of a name, phone digits, or an email." className="max-w-[28rem]">
        {(field) => (
          <Input {...field} type="search" value={state.q} onChange={(event) => replace(customerSearch({ q: event.target.value, customer: null }))} autoComplete="off" />
        )}
      </FormField>
      <DataTable
        caption={state.q.trim() ? `Customers matching “${state.q.trim()}”` : "All customers, by name"}
        columns={columns}
        rows={rows}
        rowKey={(customer) => customer.id}
        loading={search.isPending}
        error={search.error ? { message: userMessage(search.error), onRetry: () => search.refetch() } : undefined}
        empty={
          state.q.trim()
            ? { title: "No customer matches", description: "Check the spelling, try phone digits, or add them as a new customer." }
            : {
                title: "No customers yet",
                description: "Customers are added automatically when they book, or you can add one now.",
                action: <Button variant="secondary" onClick={() => setAdding(true)}>Add customer</Button>,
              }
        }
      />
      {search.hasNextPage && (
        <Button variant="secondary" className="self-start" onClick={() => search.fetchNextPage()} loading={search.isFetchingNextPage}>
          Load more
        </Button>
      )}
      <AddCustomer open={adding} onOpenChange={setAdding} onDone={(id) => open(id)} />
      <CustomerDrawer customerId={state.customer} onClose={() => open(null)} onOpen={(id) => open(id)} />
    </>
  );
}

function AddCustomer({ open, onOpenChange, onDone }: { open: boolean; onOpenChange: (open: boolean) => void; onDone: (id: string) => void }) {
  const create = useCreateCustomer();
  const toast = useToast();
  const [duplicateOf, setDuplicateOf] = useState<string | null>(null);
  const form = useForm<CustomerValues>({ resolver: zodResolver(customerSchema), defaultValues: EMPTY_CUSTOMER, mode: "onTouched" });

  const submit = form.handleSubmit(async (values) => {
    setDuplicateOf(null);
    try {
      const customer = await create.mutateAsync(toCreate(values));
      toast({ title: "Customer added", description: `${customer.name}, ${customer.phone}`, tone: "success" });
      onOpenChange(false);
      form.reset(EMPTY_CUSTOMER);
      onDone(customer.id);
    } catch (error) {
      if (error instanceof ApiError && error.code === "duplicate_phone") {
        setDuplicateOf(error.detail("existing_id") ?? null);
        form.setError("phone", { type: "server", message: "A customer with this phone number already exists." });
        return;
      }
      applyServerErrors(form, error, { invalid_phone: "phone" }, FIELD_MAP);
    }
  });

  return (
    <Dialog open={open} onOpenChange={(next) => !form.formState.isSubmitting && onOpenChange(next)}>
      <DialogContent
        title="Add a customer"
        footer={
          <>
            <Button variant="secondary" onClick={() => onOpenChange(false)} disabled={form.formState.isSubmitting}>
              Cancel
            </Button>
            <Button type="submit" form="add-customer" loading={form.formState.isSubmitting}>
              Add customer
            </Button>
          </>
        }
      >
        <form method="post" id="add-customer" onSubmit={submit} noValidate className="flex flex-col gap-2">
          <CustomerFields
            form={form}
            duplicateOf={duplicateOf}
            onOpenDuplicate={(id) => {
              onOpenChange(false);
              onDone(id);
            }}
          />
          {form.formState.errors.root?.server && <Notice tone="danger">{form.formState.errors.root.server.message}</Notice>}
        </form>
      </DialogContent>
    </Dialog>
  );
}

function CustomerDrawer({ customerId, onClose, onOpen }: { customerId: string | null; onClose: () => void; onOpen: (id: string) => void }) {
  const customer = useCustomer(customerId);
  const [editing, setEditing] = useState(false);
  const data = customer.data;

  let body;
  if (customer.isPending) body = <LoadingBlock label="Loading the customer" />;
  else if (customer.error)
    body =
      customer.error instanceof ApiError && customer.error.status === 404 ? (
        <ErrorState title="This customer was not found." message="The link may be out of date." />
      ) : (
        <ErrorState message={userMessage(customer.error)} onRetry={() => customer.refetch()} />
      );
  else if (data)
    body = (
      <>
        {editing ? (
          <EditCustomer key={data.updated_at} customer={data} onDone={() => setEditing(false)} onOpenDuplicate={onOpen} />
        ) : (
          <dl className="flex flex-col">
            <div className="grid grid-cols-[8rem_1fr] gap-1 border-b border-rule py-1">
              <dt className="text-sm text-ink-muted">Phone</dt>
              <dd className="tabular">
                <a href={`tel:${data.phone}`} className="underline-offset-4 hover:underline">
                  {data.phone}
                </a>
              </dd>
            </div>
            <div className="grid grid-cols-[8rem_1fr] gap-1 border-b border-rule py-1">
              <dt className="text-sm text-ink-muted">Email</dt>
              <dd>{data.email ?? <span className="text-ink-muted">Not given</span>}</dd>
            </div>
            <div className="grid grid-cols-[8rem_1fr] gap-1 py-1">
              <dt className="text-sm text-ink-muted">WhatsApp</dt>
              <dd>{data.whatsapp_opt_in ? "Agreed to booking messages" : "No messages"}</dd>
            </div>
          </dl>
        )}
        <BookingHistory customerId={data.id} />
      </>
    );

  return (
    <Drawer
      open={customerId !== null}
      onOpenChange={(open) => {
        if (!open) {
          setEditing(false);
          onClose();
        }
      }}
      title={data?.name ?? "Customer"}
      footer={
        data &&
        !editing && (
          <>
            <Button asChild>
              <Link href={newBookingHref({ customer: data.id })}>New booking</Link>
            </Button>
            <Button variant="secondary" onClick={() => setEditing(true)}>
              Edit details
            </Button>
          </>
        )
      }
    >
      {body}
    </Drawer>
  );
}

function EditCustomer({ customer, onDone, onOpenDuplicate }: { customer: Customer; onDone: () => void; onOpenDuplicate: (id: string) => void }) {
  const update = useUpdateCustomer(customer.id);
  const toast = useToast();
  const [duplicateOf, setDuplicateOf] = useState<string | null>(null);
  const form = useForm<CustomerValues>({ resolver: zodResolver(customerSchema), defaultValues: toForm(customer), mode: "onTouched" });

  const submit = form.handleSubmit(async (values) => {
    setDuplicateOf(null);
    const patch = toPatch(values, customer);
    if (!Object.keys(patch).length) return onDone();
    try {
      await update.mutateAsync(patch);
      toast({ title: "Customer saved", tone: "success" });
      onDone();
    } catch (error) {
      if (error instanceof ApiError && error.code === "duplicate_phone") {
        setDuplicateOf(error.detail("existing_id") ?? null);
        form.setError("phone", { type: "server", message: "Another customer already has this phone number." });
        return;
      }
      applyServerErrors(form, error, { invalid_phone: "phone" }, FIELD_MAP);
    }
  });

  return (
    <form method="post" onSubmit={submit} noValidate className="flex flex-col gap-2">
      <CustomerFields form={form} duplicateOf={duplicateOf} onOpenDuplicate={onOpenDuplicate} />
      {form.formState.errors.root?.server && <Notice tone="danger">{form.formState.errors.root.server.message}</Notice>}
      <div className="flex gap-1">
        <Button type="submit" loading={form.formState.isSubmitting}>
          Save
        </Button>
        <Button variant="ghost" onClick={onDone} disabled={form.formState.isSubmitting}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function BookingHistory({ customerId }: { customerId: string }) {
  const settings = useBookingSettings();
  const history = useCustomerBookings(customerId);
  const tz = settings.data?.timezone;
  const items = history.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <section aria-labelledby="history-title" className="flex flex-col gap-1 border-t border-rule pt-2">
      <h3 id="history-title" className="font-display text-lg text-ink">
        Bookings
      </h3>
      {history.isPending || !tz ? (
        <Skeleton className="h-4 w-full" />
      ) : history.error ? (
        <ErrorState message={userMessage(history.error)} onRetry={() => history.refetch()} />
      ) : items.length === 0 ? (
        <p className="text-sm text-ink-muted">No bookings yet.</p>
      ) : (
        <ul className="flex flex-col">
          {items.map((booking) => {
            const day = localDateKey(booking.start_at, tz);
            return (
              <li key={booking.id} className="border-b border-rule last:border-b-0">
                <Link
                  href={`/dashboard/bookings${bookingSearch({ from: day, to: day, staff: null, status: null, booking: booking.id })}`}
                  className="flex items-start justify-between gap-1 py-1 hover:bg-sunken/60"
                >
                  <span className="flex flex-col">
                    <span className="tabular text-sm text-ink">
                      {formatDate(booking.start_at, tz)}, {formatTime(booking.start_at, tz)}
                    </span>
                    <span className="text-sm text-ink-muted">
                      {booking.service_name} · {booking.staff_name}
                    </span>
                  </span>
                  <StatusBadge status={booking.status} />
                </Link>
              </li>
            );
          })}
        </ul>
      )}
      {history.hasNextPage && (
        <Button variant="secondary" size="sm" className="self-start" onClick={() => history.fetchNextPage()} loading={history.isFetchingNextPage}>
          Show older bookings
        </Button>
      )}
    </section>
  );
}
