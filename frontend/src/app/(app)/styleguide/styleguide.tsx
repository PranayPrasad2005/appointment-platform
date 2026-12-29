"use client";

import { useState, type ReactNode } from "react";

import { Wordmark } from "@/components/brand/wordmark";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox, CheckboxGroup } from "@/components/ui/checkbox";
import { Combobox } from "@/components/ui/combobox";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Dialog, DialogClose, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Drawer } from "@/components/ui/drawer";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { Select } from "@/components/ui/select";
import { EmptyState, ErrorState } from "@/components/ui/empty-state";
import { InputGroup } from "@/components/ui/input-group";
import { PageHeader } from "@/components/ui/page-header";
import { Presets } from "@/components/ui/presets";
import { Segmented } from "@/components/ui/segmented";
import { LoadingBlock } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { DataTable, type Column } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { PRODUCT_NAME } from "@/lib/product";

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

const zones = [
  { value: "Asia/Kolkata", label: "Kolkata (Asia)", detail: "GMT+5:30 · India", keywords: "India" },
  { value: "Asia/Dubai", label: "Dubai (Asia)", detail: "GMT+4 · United Arab Emirates", keywords: "UAE" },
  { value: "Europe/London", label: "London (Europe)", detail: "GMT · United Kingdom", keywords: "UK Britain" },
  { value: "America/New_York", label: "New York (America)", detail: "GMT-5 · United States", keywords: "USA" },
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
  const [zone, setZone] = useState<string>("Asia/Kolkata");
  const [online, setOnline] = useState(true);
  const [ticked, setTicked] = useState(true);
  const [duration, setDuration] = useState(30);
  const [confirming, setConfirming] = useState(false);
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

      <Section title="Daily work">
        <DailyWork />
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


      <Section title="Setup controls">
        <PageHeader title="Services" kicker="Page header" description="A serif title, a line of context and the main action." action={<Button>Add a service</Button>} />
        <FormField label="Timezone" hint="Combobox: type to filter, arrows to move, Enter to choose.">
          {(control) => (
            <Combobox
              {...control}
              options={zones}
              value={zone}
              onChange={setZone}
              suggested={["Asia/Kolkata"]}
              suggestedLabel="In India"
            />
          )}
        </FormField>
        <FormField label="Combobox, disabled">
          {(control) => <Combobox {...control} options={zones} value="Europe/London" onChange={() => {}} disabled />}
        </FormField>
        <FormField label="Accept online bookings" hint={online ? "On" : "Off"}>
          {(control) => <Switch {...control} checked={online} onCheckedChange={setOnline} />}
        </FormField>
        <FormField label="Switch, disabled">{(control) => <Switch {...control} checked disabled />}</FormField>
        <CheckboxGroup legend="Services Asha performs" hint="A group of checkboxes is a fieldset with a legend.">
          <Checkbox checked={ticked} onCheckedChange={setTicked} label="Haircut" hint="30 min · ₹400.00" />
          <Checkbox checked={false} onCheckedChange={() => {}} label="Hair colour (disabled)" disabled />
        </CheckboxGroup>
        <FormField label="Price" hint="Input group with a prefix">
          {(control) => (
            <InputGroup prefix="₹">
              <Input {...control} inputMode="decimal" defaultValue="499.50" className="tabular" />
            </InputGroup>
          )}
        </FormField>
        <FormField label="Duration" hint="Presets fill in the field; the field stays the control.">
          {(control) => (
            <div className="flex flex-col gap-1">
              <InputGroup suffix="min">
                <Input {...control} type="number" value={duration} onChange={(e) => setDuration(Number(e.target.value))} className="tabular" />
              </InputGroup>
              <Presets label="Common durations" values={[15, 30, 45, 60]} current={duration} onPick={setDuration} />
            </div>
          )}
        </FormField>
        <div className="flex flex-wrap gap-1">
          <Badge>Inactive</Badge>
          <Badge tone="accent">Owner</Badge>
          <Badge tone="success">Has a login</Badge>
          <Badge tone="warning">Business closed</Badge>
          <Badge tone="danger">Cancelled</Badge>
        </div>
        <Button variant="secondary" onClick={() => setConfirming(true)}>
          Open a confirmation
        </Button>
        <ConfirmDialog
          open={confirming}
          onOpenChange={setConfirming}
          title="Deactivate Haircut?"
          confirmLabel="Deactivate"
          tone="danger"
          onConfirm={() => setConfirming(false)}
        >
          <p className="text-sm">Existing bookings stay as they are.</p>
        </ConfirmDialog>
      </Section>

      <Section title="Loading, empty and error">
        <LoadingBlock label="Loading services" />
        <EmptyState title="No services yet" action={<Button size="sm">Add your first service</Button>}>
          Add what you offer, such as &ldquo;Haircut, 30 minutes, ₹400&rdquo;.
        </EmptyState>
        <ErrorState message={`Can't reach ${PRODUCT_NAME}. Check your connection and try again.`} onRetry={() => {}} />
      </Section>

      <Section title="Tables">
        <DataTable caption="Today" columns={columns} rows={bookings} rowKey={(b) => b.id} />
        <DataTable caption="Loading" columns={columns} rows={undefined} rowKey={(b) => b.id} loading />
        <DataTable
          caption="Error"
          columns={columns}
          rows={undefined}
          rowKey={(b) => b.id}
          error={{ message: `Can't reach ${PRODUCT_NAME}. Check your connection and try again.`, onRetry: () => {} }}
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

function DailyWork() {
  const [view, setView] = useState<"day" | "week">("day");
  const [open, setOpen] = useState(false);
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <Segmented label="Calendar view" value={view} options={[{ value: "day", label: "Day" }, { value: "week", label: "Week" }]} onChange={setView} />
        <Segmented label="Disabled" value="day" options={[{ value: "day", label: "Day" }, { value: "week", label: "Week" }]} onChange={() => {}} disabled />
      </div>
      <FormField label="Note for the booking" hint="Optional. Visible to your team.">
        {(control) => <Textarea {...control} rows={2} placeholder="Prefers a short fringe" />}
      </FormField>
      <FormField label="Reason" error="Keep the reason under 500 characters.">
        {(control) => <Textarea {...control} rows={2} defaultValue="…" />}
      </FormField>
      <div className="flex flex-wrap gap-0.5" role="group" aria-label="Open times">
        {["9:30 am", "10:00 am", "10:30 am"].map((time, index) => (
          <button
            key={time}
            type="button"
            aria-pressed={index === 1}
            className={
              index === 1
                ? "tabular h-4 rounded-sm border border-accent bg-accent px-1 text-sm text-on-accent"
                : "tabular h-4 rounded-sm border border-rule-strong bg-surface px-1 text-sm text-ink hover:border-accent hover:bg-accent-soft"
            }
          >
            {time}
          </button>
        ))}
      </div>
      <div>
        <Button variant="secondary" onClick={() => setOpen(true)}>
          Open a booking drawer
        </Button>
      </div>
      <Drawer
        open={open}
        onOpenChange={setOpen}
        title="Priya Sharma"
        description="Haircut · Mon, 21 Dec, 2026, 10:00 am"
        footer={
          <>
            <Button variant="secondary">Completed</Button>
            <Button variant="secondary">No-show</Button>
            <Button variant="ghost">Cancel booking</Button>
          </>
        }
      >
        <p className="text-ink-muted">Details of the booking go here, one ruled row per fact.</p>
      </Drawer>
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
