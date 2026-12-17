"""Open booking slots: which start times can a service be booked at, and with whom.

Working hours and exceptions are local wall-clock times; bookings are UTC. This
module turns each local working interval into a UTC interval for one specific
date (so the tenant's DST changes are applied per day), then steps through it.

Rules for local times that the clock skips or repeats:
- A time inside a spring-forward gap does not exist. It is moved forward by the
  length of the gap (01:30 on the London change day becomes 02:30 BST), which
  is also what PostgreSQL does.
- A time inside a fall-back hour happens twice. A working interval or time off
  starts at the first occurrence and ends at the second, so it is never
  shortened by the ambiguity.

Slots step by the slot interval in real elapsed time from the start of each
working interval, so a 60-minute service always lasts 60 real minutes, also on
a night the clocks change.

open_slots() is pure (no database, no clock) so it can be tested exactly;
find_slots() loads the data for one tenant and calls it.
"""
import bisect
import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from .errors import ServiceUnavailable

# Dashboard bookings may start this far in the past (a walk-in being entered late).
STAFF_PAST_GRACE = timedelta(minutes=15)


@dataclass(frozen=True)
class WorkingInterval:
    staff_id: uuid.UUID
    weekday: int  # ISO: 1 = Monday ... 7 = Sunday
    start: time
    end: time


@dataclass(frozen=True)
class TimeOff:
    """Local wall-clock range; staff_id None closes the whole business."""
    staff_id: uuid.UUID | None
    starts_at: datetime
    ends_at: datetime


@dataclass(frozen=True)
class Busy:
    """An existing non-cancelled booking: UTC [start_at, blocks_until)."""
    staff_id: uuid.UUID
    start_at: datetime
    blocks_until: datetime


@dataclass(frozen=True)
class Slot:
    start_at: datetime  # UTC
    end_at: datetime  # UTC, without the buffer
    start_local: str  # ISO 8601 with the tenant's offset, e.g. 2027-03-28T09:00:00+01:00
    staff_ids: tuple[uuid.UUID, ...]


def local_to_utc(local: datetime, tz: ZoneInfo, *, latest: bool = False) -> datetime:
    """Convert a naive local time to UTC (see the module docstring for gaps and repeats).

    latest=True picks the second occurrence of a repeated time: use it for the
    end of a range, so the range covers the whole repeated hour.
    """
    first = local.replace(tzinfo=tz, fold=0).astimezone(UTC)
    if first.astimezone(tz).replace(tzinfo=None) != local:
        return first  # in a gap: fold=0 uses the offset before the change, i.e. moves forward
    if latest:
        return local.replace(tzinfo=tz, fold=1).astimezone(UTC)
    return first


class _Blocked:
    """Disjoint, sorted UTC intervals with a fast overlap test."""

    def __init__(self, intervals: Iterable[tuple[datetime, datetime]]):
        merged: list[list[datetime]] = []
        for start, end in sorted(intervals):
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        self._starts = [m[0] for m in merged]
        self._ends = [m[1] for m in merged]

    def overlaps(self, start: datetime, end: datetime) -> bool:
        """Does [start, end) overlap any interval? Intervals are disjoint, so only one can be the candidate."""
        i = bisect.bisect_left(self._starts, end)  # intervals [0, i) start before `end`
        return i > 0 and self._ends[i - 1] > start


def booking_window(
    now: datetime, *, customer_facing: bool, min_lead_minutes: int, booking_horizon_days: int
) -> tuple[datetime, datetime | None]:
    """Earliest and latest allowed start. Lead time and horizon bind customers only."""
    if customer_facing:
        return now + timedelta(minutes=min_lead_minutes), now + timedelta(days=booking_horizon_days)
    return now - STAFF_PAST_GRACE, None


def open_slots(
    *,
    tz: ZoneInfo,
    first_day: date,
    last_day: date,
    duration: timedelta,
    buffer: timedelta,
    step: timedelta,
    staff_ids: Iterable[uuid.UUID],
    hours: Iterable[WorkingInterval],
    time_off: Iterable[TimeOff],
    busy: Iterable[Busy],
    earliest: datetime,
    latest: datetime | None,
) -> list[Slot]:
    """Every start time in [first_day, last_day] (local dates) at which some staff member is free.

    A start t is open for a staff member when:
    - [t, t + duration) lies inside one of their working intervals that day;
    - [t, t + duration) does not overlap their time off or a business closure;
    - [t, t + duration + buffer) does not overlap any of their bookings'
      [start_at, blocks_until): the same rule as the bookings_no_overlap
      constraint, so a slot offered here is one the database will accept;
    - earliest <= t, and t <= latest when there is a latest.
    The buffer may run past closing time; the service itself may not.
    """
    staff = set(staff_ids)
    hours_by_staff_day: dict[tuple[uuid.UUID, int], list[WorkingInterval]] = defaultdict(list)
    for h in hours:
        if h.staff_id in staff:
            hours_by_staff_day[(h.staff_id, h.weekday)].append(h)

    off_utc: dict[uuid.UUID | None, list[tuple[datetime, datetime]]] = defaultdict(list)
    for off in time_off:
        off_utc[off.staff_id].append((local_to_utc(off.starts_at, tz), local_to_utc(off.ends_at, tz, latest=True)))
    busy_utc: dict[uuid.UUID, list[tuple[datetime, datetime]]] = defaultdict(list)
    for b in busy:
        busy_utc[b.staff_id].append((b.start_at, b.blocks_until))

    blocked_off = {s: _Blocked(off_utc[s] + off_utc[None]) for s in staff}
    blocked_busy = {s: _Blocked(busy_utc[s]) for s in staff}

    found: dict[datetime, set[uuid.UUID]] = defaultdict(set)
    day = first_day
    while day <= last_day:
        for staff_id in staff:
            for interval in hours_by_staff_day.get((staff_id, day.isoweekday()), []):
                work_start = local_to_utc(datetime.combine(day, interval.start), tz)
                work_end = local_to_utc(datetime.combine(day, interval.end), tz, latest=True)
                t = work_start
                while t + duration <= work_end:
                    if latest is not None and t > latest:
                        break
                    if (
                        t >= earliest
                        and not blocked_off[staff_id].overlaps(t, t + duration)
                        and not blocked_busy[staff_id].overlaps(t, t + duration + buffer)
                    ):
                        found[t].add(staff_id)
                    t += step
        day += timedelta(days=1)

    return [
        Slot(
            start_at=t,
            end_at=t + duration,
            start_local=t.astimezone(tz).isoformat(),
            staff_ids=tuple(sorted(found[t], key=str)),
        )
        for t in sorted(found)
    ]


# --- loading from the database ---------------------------------------------------


@dataclass(frozen=True)
class ServiceInfo:
    id: uuid.UUID
    name: str
    duration: timedelta
    buffer: timedelta
    price_minor: int
    currency: str


@dataclass(frozen=True)
class TenantRules:
    tz: ZoneInfo
    slot_interval: timedelta
    min_lead_minutes: int
    booking_horizon_days: int
    cancel_cutoff: timedelta


def load_rules(s: Session) -> TenantRules:
    """The current tenant's booking settings (RLS leaves exactly its own row)."""
    row = s.execute(
        text(
            "SELECT timezone, slot_interval_minutes, min_lead_minutes, booking_horizon_days, cancel_cutoff_minutes "
            "FROM tenants"
        )
    ).one()
    return TenantRules(
        tz=ZoneInfo(row.timezone),
        slot_interval=timedelta(minutes=row.slot_interval_minutes),
        min_lead_minutes=row.min_lead_minutes,
        booking_horizon_days=row.booking_horizon_days,
        cancel_cutoff=timedelta(minutes=row.cancel_cutoff_minutes),
    )


def load_service(s: Session, service_id: uuid.UUID) -> ServiceInfo:
    """An active service of the current tenant; ServiceUnavailable otherwise."""
    row = s.execute(
        text(
            "SELECT id, name, duration_minutes, buffer_minutes, price_minor, currency "
            "FROM services WHERE id = :id AND active"
        ),
        {"id": service_id},
    ).first()
    if row is None:
        raise ServiceUnavailable
    return ServiceInfo(
        id=row.id,
        name=row.name,
        duration=timedelta(minutes=row.duration_minutes),
        buffer=timedelta(minutes=row.buffer_minutes),
        price_minor=row.price_minor,
        currency=row.currency,
    )


def candidate_staff(s: Session, service_id: uuid.UUID, staff_id: uuid.UUID | None = None) -> list[uuid.UUID]:
    """Active staff who perform the service (optionally just one of them), in a stable order."""
    rows = s.execute(
        text(
            "SELECT m.id FROM staff_members m "
            "JOIN staff_services ss ON ss.tenant_id = m.tenant_id AND ss.staff_id = m.id "
            "WHERE ss.service_id = :service AND m.active AND (CAST(:staff AS uuid) IS NULL OR m.id = :staff) "
            "ORDER BY m.id"
        ),
        {"service": service_id, "staff": staff_id},
    ).scalars()
    return list(rows)


def find_slots(
    s: Session,
    *,
    service_id: uuid.UUID,
    first_day: date,
    last_day: date,
    now: datetime,
    customer_facing: bool,
    staff_id: uuid.UUID | None = None,
    rules: TenantRules | None = None,
) -> list[Slot]:
    """Open slots for one service in the current tenant. Raises ServiceUnavailable."""
    if last_day < first_day:
        raise ValueError("last_day is before first_day")
    rules = rules or load_rules(s)
    service = load_service(s, service_id)
    staff = candidate_staff(s, service_id, staff_id)
    if not staff:
        return []

    # Generous UTC bounds around the local dates: any offset is within a day.
    lo = datetime.combine(first_day, time.min, tzinfo=UTC) - timedelta(days=1)
    hi = datetime.combine(last_day, time.min, tzinfo=UTC) + timedelta(days=2)
    params = {"staff": staff, "lo": lo, "hi": hi}
    hours = [
        WorkingInterval(r.staff_id, r.weekday, r.start_time, r.end_time)
        for r in s.execute(
            text(
                "SELECT staff_id, weekday, start_time, end_time FROM staff_working_hours "
                "WHERE staff_id = ANY(:staff)"
            ),
            params,
        )
    ]
    time_off = [
        TimeOff(r.staff_id, r.starts_at, r.ends_at)
        for r in s.execute(
            text(
                "SELECT staff_id, starts_at, ends_at FROM availability_exceptions "
                "WHERE (staff_id IS NULL OR staff_id = ANY(:staff)) "
                "AND ends_at > CAST(:lo AS timestamp) AND starts_at < CAST(:hi AS timestamp)"
            ),
            {**params, "lo": lo.replace(tzinfo=None), "hi": hi.replace(tzinfo=None)},
        )
    ]
    busy = [
        Busy(r.staff_id, r.start_at, r.blocks_until)
        for r in s.execute(
            text(
                "SELECT staff_id, start_at, blocks_until FROM bookings "
                "WHERE staff_id = ANY(:staff) AND status <> 'cancelled' "
                "AND blocks_until > :lo AND start_at < :hi"
            ),
            params,
        )
    ]
    earliest, latest = booking_window(
        now,
        customer_facing=customer_facing,
        min_lead_minutes=rules.min_lead_minutes,
        booking_horizon_days=rules.booking_horizon_days,
    )
    return open_slots(
        tz=rules.tz,
        first_day=first_day,
        last_day=last_day,
        duration=service.duration,
        buffer=service.buffer,
        step=rules.slot_interval,
        staff_ids=staff,
        hours=hours,
        time_off=time_off,
        busy=busy,
        earliest=earliest,
        latest=latest,
    )
