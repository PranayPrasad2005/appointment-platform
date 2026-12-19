"use client";

import Link from "next/link";

import { BookingDrawer } from "@/components/booking/booking-drawer";
import { StatusBadge } from "@/components/booking/status-badge";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/page-header";
import { Select } from "@/components/ui/select";
import { LoadingBlock } from "@/components/ui/skeleton";
import { DataTable, type Column } from "@/components/ui/table";
import { userMessage } from "@/lib/api/errors";
import { useBookingList } from "@/lib/api/hooks/bookings";
import { useBookingSettings } from "@/lib/api/hooks/settings";
import { useStaffList } from "@/lib/api/hooks/staff";
import type { Booking } from "@/lib/api/types";
import { STATUS_LABELS } from "@/lib/booking/rules";
import { visibleStaff } from "@/lib/calendar/layout";
import { bookingSearch, newBookingHref, parseBookingFilters, STATUSES, type BookingFilters } from "@/lib/calendar/url-state";
import { formatDate, formatTime, formatWallDate, todayKey } from "@/lib/format/datetime";
import { formatMoney } from "@/lib/format/money";
import { isDateKey } from "@/lib/format/zoned";
import { ownStaff, useCan, useMe } from "@/lib/session/me";
import { useSearchState } from "@/lib/use-search-state";

const ALL = "all";

/** Every booking in a date range, filtered by staff and status, a page at a time. */
export function BookingsScreen() {
  const me = useMe();
  const can = useCan();
  const { params, replace } = useSearchState();
  const settings = useBookingSettings();
  const staff = useStaffList();
  const tz = settings.data?.timezone;

  if (!tz) return <LoadingBlock label="Loading bookings" />;
  const filters = parseBookingFilters(params, todayKey(tz));
  const go = (changes: Partial<BookingFilters>) => replace(bookingSearch({ ...filters, ...changes }));
  const mine = ownStaff(me, staff.data);

  return (
    <>
      <PageHeader
        title="Bookings"
        description={can.manage ? "Every booking, upcoming and past." : "Your bookings, upcoming and past."}
        action={
          (can.manage || mine) && (
            <Button asChild>
              <Link href={newBookingHref({ staff: can.manage ? null : (mine?.id ?? null) })}>New booking</Link>
            </Button>
          )
        }
      />
      <BookingList filters={filters} timezone={tz} go={go} />
      <BookingDrawer bookingId={filters.booking} timezone={tz} onClose={() => go({ booking: null })} />
    </>
  );
}

function BookingList({ filters, timezone, go }: { filters: BookingFilters; timezone: string; go: (changes: Partial<BookingFilters>) => void }) {
  const can = useCan();
  const staff = useStaffList();
  const list = useBookingList({ from: filters.from, to: filters.to, staffId: filters.staff, status: filters.status });
  const rows = list.data?.pages.flatMap((page) => page.items);
  // Keep the filtered person in the list even when inactive and with nothing on this page.
  const staffOptions = visibleStaff(staff.data ?? [], [...(rows ?? []), ...(filters.staff ? [{ staff_id: filters.staff, status: "confirmed" }] : [])]);

  const columns: Column<Booking>[] = [
    {
      key: "when",
      header: "When",
      cell: (booking) => (
        <span className="tabular flex flex-col">
          <span>{formatDate(booking.start_at, timezone)}</span>
          <span className="text-sm text-ink-muted">
            {formatTime(booking.start_at, timezone)} – {formatTime(booking.end_at, timezone)}
          </span>
        </span>
      ),
    },
    {
      key: "customer",
      header: "Customer",
      cell: (booking) => (
        <button
          type="button"
          onClick={() => go({ booking: booking.id })}
          className="text-left font-medium text-ink underline decoration-rule-strong underline-offset-4 hover:decoration-accent"
          aria-label={`Open booking: ${booking.customer_name}, ${formatDate(booking.start_at, timezone)} ${formatTime(booking.start_at, timezone)}`}
        >
          {booking.customer_name}
        </button>
      ),
    },
    { key: "service", header: "Service", cell: (booking) => booking.service_name },
    ...(can.manage ? [{ key: "staff", header: "With", cell: (booking: Booking) => booking.staff_name }] : []),
    { key: "status", header: "Status", cell: (booking) => <StatusBadge status={booking.status} /> },
    { key: "price", header: "Price", align: "end", cell: (booking) => formatMoney(booking.price_minor, booking.currency) },
  ];

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-end gap-2" role="group" aria-label="Filters">
        <FormField label="From" className="w-20">
          {(control) => (
            <Input {...control} type="date" value={filters.from} onChange={(e) => isDateKey(e.target.value) && go({ from: e.target.value, booking: null })} />
          )}
        </FormField>
        <FormField label="To" className="w-20">
          {(control) => (
            <Input {...control} type="date" value={filters.to} min={filters.from} onChange={(e) => isDateKey(e.target.value) && go({ to: e.target.value, booking: null })} />
          )}
        </FormField>
        {can.manage && (
          <FormField label="Team member" className="w-24">
            {(control) => (
              <Select
                {...control}
                value={filters.staff ?? ALL}
                onValueChange={(value) => go({ staff: value === ALL ? null : value, booking: null })}
                options={[
                  { value: ALL, label: "Everyone" },
                  ...staffOptions.map((member) => ({ value: member.id, label: member.active ? member.name : `${member.name} (inactive)` })),
                ]}
              />
            )}
          </FormField>
        )}
        <FormField label="Status" className="w-20">
          {(control) => (
            <Select
              {...control}
              value={filters.status ?? ALL}
              onValueChange={(value) => go({ status: value === ALL ? null : (value as BookingFilters["status"]), booking: null })}
              options={[{ value: ALL, label: "Any status" }, ...STATUSES.map((status) => ({ value: status, label: STATUS_LABELS[status]! }))]}
            />
          )}
        </FormField>
      </div>

      <DataTable
        caption={`Bookings from ${formatWallDate(filters.from)} to ${formatWallDate(filters.to)}`}
        columns={columns}
        rows={rows}
        rowKey={(booking) => booking.id}
        loading={list.isPending}
        error={list.error ? { message: userMessage(list.error), onRetry: () => list.refetch() } : undefined}
        empty={{
          title: "No bookings match",
          description: "Try a wider date range or another status.",
        }}
      />
      {list.hasNextPage && (
        <Button variant="secondary" className="self-start" onClick={() => list.fetchNextPage()} loading={list.isFetchingNextPage}>
          Load more
        </Button>
      )}
    </div>
  );
}
