"use client";

import { useState, type ReactNode } from "react";

import { Wordmark } from "@/components/brand/wordmark";
import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { Select } from "@/components/ui/select";
import { DataTable, type Column } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";

interface Booking {
  id: string;
  time: string;
  customer: string;
  service: string;
  price: string;
}

const bookings: Booking[] = [
  { id: "1", time: "09:30", customer: "Priya Sharma", service: "Haircut and blow-dry", price: "₹ 850" },
  { id: "2", time: "11:00", customer: "Arjun Mehta", service: "Beard trim", price: "₹ 300" },
  { id: "3", time: "14:15", customer: "Kavya Iyer", service: "Hair colour, root touch-up", price: "₹ 2,400" },
];

const columns: Column<Booking>[] = [
  { key: "time", header: "Time", cell: (b) => <span className="tabular">{b.time}</span> },
  { key: "customer", header: "Customer", cell: (b) => b.customer },
  { key: "service", header: "Service", cell: (b) => <span className="text-ink-muted">{b.service}</span> },
  { key: "price", header: "Price", cell: (b) => b.price, align: "end" },
];

const services = [
  { value: "cut", label: "Haircut" },
  { value: "colour", label: "Hair colour" },
  { value: "facial", label: "Facial", disabled: true },
];

const swatches = [
  ["paper", "bg-paper"],
  ["surface", "bg-surface"],
  ["sunken", "bg-sunken"],
  ["ink", "bg-ink"],
  ["ink-muted", "bg-ink-muted"],
  ["rule", "bg-rule"],
  ["rule-strong", "bg-rule-strong"],
  ["accent", "bg-accent"],
  ["accent-soft", "bg-accent-soft"],
  ["success", "bg-success"],
  ["warning", "bg-warning"],
  ["danger", "bg-danger"],
] as const;

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-2 border-t border-rule pt-3">
      <h2 className="font-display text-xl text-ink">{title}</h2>
      {children}
    </section>
  );
}

function Panel({ theme }: { theme: "light" | "dark" }) {
  const toast = useToast();
  const [service, setService] = useState<string | undefined>(undefined);
  return (
    <div data-theme={theme} className="flex flex-col gap-4 bg-paper p-3 text-ink">
      <div className="flex items-center justify-between">
        <Wordmark />
        <span className="text-sm text-ink-muted">{theme}</span>
      </div>

      <Section title="Type">
        <p className="font-display text-3xl">Every hour, in its place.</p>
        <p className="font-display text-2xl">Thursday, 24 December</p>
        <p className="text-lg">Bookings for today</p>
        <p className="max-w-measure">
          Body text sits at 16px with a line height of 1.5 and a measure of about 68 characters, so a paragraph reads
          comfortably on a phone and on a desk.
        </p>
        <p className="text-sm text-ink-muted">Hints and secondary text: 14px, muted ink.</p>
        <p className="tabular text-lg">09:30 · 11:00 · 14:15 · ₹ 2,400</p>
      </Section>

      <Section title="Colour">
        <div className="grid grid-cols-3 gap-1 sm:grid-cols-6">
          {swatches.map(([name, cls]) => (
            <div key={name} className="flex flex-col gap-0.5">
              <span className={`h-5 rounded-md border border-rule ${cls}`} />
              <span className="text-xs text-ink-muted">{name}</span>
            </div>
          ))}
        </div>
      </Section>

      <Section title="Buttons">
        <div className="flex flex-wrap gap-1">
          <Button>Primary</Button>
          <Button variant="secondary">Secondary</Button>
          <Button variant="ghost">Ghost</Button>
          <Button variant="danger">Cancel booking</Button>
        </div>
        <div className="flex flex-wrap items-center gap-1">
          <Button size="sm">Small</Button>
          <Button size="lg">Large</Button>
          <Button loading>Saving</Button>
          <Button variant="secondary" loading>
            Loading
          </Button>
          <Button disabled>Disabled</Button>
          <Button variant="secondary" disabled>
            Disabled
          </Button>
        </div>
      </Section>

      <Section title="Form fields">
        <FormField label="Customer name" hint="As it should appear on the booking.">
          {(control) => <Input placeholder="Priya Sharma" {...control} />}
        </FormField>
        <FormField label="Phone" error="Enter a valid phone number, with the country code." required>
          {(control) => <Input defaultValue="98765" inputMode="tel" {...control} />}
        </FormField>
        <FormField label="Disabled">
          {(control) => <Input disabled defaultValue="Cannot change" {...control} />}
        </FormField>
        <FormField label="Service" hint="Inactive services cannot be chosen.">
          {(control) => <Select options={services} value={service} onValueChange={setService} {...control} />}
        </FormField>
        <FormField label="Service (error)" error="Choose a service.">
          {(control) => <Select options={services} {...control} />}
        </FormField>
        <FormField label="Service (disabled)">{(control) => <Select options={services} disabled {...control} />}</FormField>
      </Section>

      <Section title="Notices and toasts">
        <Notice title="Public booking is on">Customers can book from your page.</Notice>
        <Notice tone="success">Booking saved.</Notice>
        <Notice tone="warning" title="Confirm your email address" action={<Button size="sm" variant="secondary">Resend</Button>}>
          Until you do, customers get no confirmations.
        </Notice>
        <Notice tone="danger">That time was just booked by someone else. Pick another slot.</Notice>
        <div className="flex flex-wrap gap-1">
          <Button variant="secondary" onClick={() => toast({ title: "Booking saved", tone: "success" })}>
            Success toast
          </Button>
          <Button variant="secondary" onClick={() => toast({ title: "Reminder scheduled", description: "Priya gets it at 8:30." })}>
            Neutral toast
          </Button>
          <Button
            variant="secondary"
            onClick={() => toast({ title: "Could not save", description: "Check your connection.", tone: "danger" })}
          >
            Danger toast
          </Button>
        </div>
      </Section>

      <Section title="Dialog">
        <Dialog>
          <DialogTrigger asChild>
            <Button variant="danger">Cancel booking…</Button>
          </DialogTrigger>
          <DialogContent
            title="Cancel Priya's 09:30?"
            description="She will get a message that her haircut is cancelled. This cannot be undone."
            footer={
              <>
                <DialogClose asChild>
                  <Button variant="secondary">Keep booking</Button>
                </DialogClose>
                <Button variant="danger">Cancel booking</Button>
              </>
            }
          />
        </Dialog>
      </Section>

      <Section title="Tables">
        <DataTable caption="Today" columns={columns} rows={bookings} rowKey={(b) => b.id} />
        <DataTable caption="Loading" columns={columns} rows={undefined} rowKey={(b) => b.id} loading />
        <DataTable
          caption="Error"
          columns={columns}
          rows={undefined}
          rowKey={(b) => b.id}
          error={{ message: "Can't reach Hourloom. Check your connection and try again.", onRetry: () => {} }}
        />
        <DataTable
          caption="Empty"
          columns={columns}
          rows={[]}
          rowKey={(b) => b.id}
          empty={{
            title: "A quiet day so far",
            description: "No bookings yet. Share your booking page, or add a walk-in.",
            action: <Button size="sm">Add a booking</Button>,
          }}
        />
      </Section>
    </div>
  );
}

export function Styleguide() {
  return (
    <main id="main" className="grid gap-px bg-rule xl:grid-cols-2">
      <Panel theme="light" />
      <Panel theme="dark" />
    </main>
  );
}
