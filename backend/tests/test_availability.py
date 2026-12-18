"""Slot computation: DST in Europe/London, Asia/Kolkata, buffers, lead time, horizon, time off.

Most tests call the pure open_slots() with a fixed window, so they need no
database and no clock. The last group runs find_slots() against real rows.
"""
import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from app.booking.availability import (
    STAFF_PAST_GRACE,
    Busy,
    ServiceUnavailable,
    TimeOff,
    WorkingInterval,
    booking_window,
    find_slots,
    local_to_utc,
    open_slots,
)
from app.db import tenant_session
from booking_factories import (
    add_booking,
    add_customer,
    add_exception,
    add_hours,
    add_service,
    add_staff,
    cancel,
    link,
)

LONDON = ZoneInfo("Europe/London")
KOLKATA = ZoneInfo("Asia/Kolkata")
A, B = uuid.UUID(int=1), uuid.UUID(int=2)
ALWAYS = datetime(2000, 1, 1, tzinfo=UTC)  # an earliest bound that excludes nothing

# Clock changes used below (Sundays): London springs forward at 01:00 GMT on
# 28 March 2027 and falls back at 02:00 BST on 25 October 2026.
SPRING = date(2027, 3, 28)
AUTUMN = date(2026, 10, 25)


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def every_day(staff, start, end):
    return [WorkingInterval(staff, d, time.fromisoformat(start), time.fromisoformat(end)) for d in range(1, 8)]


def slots(
    *,
    hours,
    first,
    last=None,
    tz=LONDON,
    minutes=60,
    buffer=0,
    step=60,
    staff=(A,),
    time_off=(),
    busy=(),
    earliest=ALWAYS,
    latest=None,
):
    return open_slots(
        tz=tz,
        first_day=first,
        last_day=last or first,
        duration=timedelta(minutes=minutes),
        buffer=timedelta(minutes=buffer),
        step=timedelta(minutes=step),
        staff_ids=staff,
        hours=hours,
        time_off=time_off,
        busy=busy,
        earliest=earliest,
        latest=latest,
    )


def starts(result):
    return [s.start_at for s in result]


def locals_(result):
    return [s.start_local for s in result]


# --- local_to_utc ---------------------------------------------------------------

def test_local_to_utc_on_ordinary_days():
    assert local_to_utc(datetime(2027, 1, 11, 9, 0), LONDON) == utc(2027, 1, 11, 9, 0)
    assert local_to_utc(datetime(2027, 7, 12, 9, 0), LONDON) == utc(2027, 7, 12, 8, 0)
    assert local_to_utc(datetime(2027, 1, 11, 9, 0), KOLKATA) == utc(2027, 1, 11, 3, 30)


def test_time_in_the_spring_gap_moves_forward_by_the_gap():
    # 01:30 does not exist on 28 March 2027: it becomes 02:30 BST = 01:30 UTC.
    assert local_to_utc(datetime(2027, 3, 28, 1, 30), LONDON) == utc(2027, 3, 28, 1, 30)
    assert local_to_utc(datetime(2027, 3, 28, 1, 30), LONDON, latest=True) == utc(2027, 3, 28, 1, 30)


def test_repeated_autumn_time_picks_first_or_second_occurrence():
    # 01:30 happens twice on 25 October 2026: 00:30 UTC (BST), then 01:30 UTC (GMT).
    assert local_to_utc(datetime(2026, 10, 25, 1, 30), LONDON) == utc(2026, 10, 25, 0, 30)
    assert local_to_utc(datetime(2026, 10, 25, 1, 30), LONDON, latest=True) == utc(2026, 10, 25, 1, 30)


# --- Europe/London across DST -----------------------------------------------------

def test_day_shift_keeps_local_times_when_the_offset_changes():
    result = slots(hours=every_day(A, "09:00", "17:00"), first=SPRING - timedelta(days=1), last=SPRING)
    saturday = [s for s in result if s.start_at.date() == date(2027, 3, 27)]
    sunday = [s for s in result if s.start_at.date() == SPRING]
    assert len(saturday) == len(sunday) == 8
    assert saturday[0].start_at == utc(2027, 3, 27, 9, 0)  # GMT
    assert sunday[0].start_at == utc(2027, 3, 28, 8, 0)  # BST: 09:00 local is 08:00 UTC
    assert saturday[0].start_local == "2027-03-27T09:00:00+00:00"
    assert sunday[0].start_local == "2027-03-28T09:00:00+01:00"
    assert sunday[-1].start_local == "2027-03-28T16:00:00+01:00"


def test_day_shift_after_autumn_change():
    result = slots(hours=every_day(A, "09:00", "17:00"), first=AUTUMN - timedelta(days=1), last=AUTUMN)
    assert result[0].start_at == utc(2026, 10, 24, 8, 0)  # still BST on Saturday
    assert result[8].start_at == utc(2026, 10, 25, 9, 0)  # GMT on Sunday
    assert locals_(result)[8] == "2026-10-25T09:00:00+00:00"


def test_night_shift_on_spring_day_has_three_real_hours():
    result = slots(hours=[WorkingInterval(A, 7, time(0, 0), time(4, 0))], first=SPRING)
    assert starts(result) == [utc(2027, 3, 28, 0, 0), utc(2027, 3, 28, 1, 0), utc(2027, 3, 28, 2, 0)]
    assert locals_(result) == [
        "2027-03-28T00:00:00+00:00",
        "2027-03-28T02:00:00+01:00",  # 01:00 local never happens
        "2027-03-28T03:00:00+01:00",
    ]
    # Every slot lasts 60 real minutes, including the one that spans the change.
    assert all(s.end_at - s.start_at == timedelta(minutes=60) for s in result)


def test_night_shift_on_autumn_day_has_five_real_hours():
    result = slots(hours=[WorkingInterval(A, 7, time(0, 0), time(4, 0))], first=AUTUMN)
    assert starts(result) == [
        utc(2026, 10, 24, 23, 0),
        utc(2026, 10, 25, 0, 0),
        utc(2026, 10, 25, 1, 0),
        utc(2026, 10, 25, 2, 0),
        utc(2026, 10, 25, 3, 0),
    ]
    assert locals_(result) == [
        "2026-10-25T00:00:00+01:00",
        "2026-10-25T01:00:00+01:00",
        "2026-10-25T01:00:00+00:00",  # 01:00 happens twice
        "2026-10-25T02:00:00+00:00",
        "2026-10-25T03:00:00+00:00",
    ]


def test_working_interval_starting_in_the_gap_starts_after_it():
    result = slots(hours=[WorkingInterval(A, 7, time(1, 30), time(3, 0))], first=SPRING, minutes=30, step=15)
    assert locals_(result) == ["2027-03-28T02:30:00+01:00"]


def test_time_off_in_the_repeated_hour_covers_both_occurrences():
    result = slots(
        hours=[WorkingInterval(A, 7, time(0, 0), time(4, 0))],
        first=AUTUMN,
        time_off=[TimeOff(A, datetime(2026, 10, 25, 1, 0), datetime(2026, 10, 25, 2, 0))],
    )
    assert locals_(result) == ["2026-10-25T00:00:00+01:00", "2026-10-25T02:00:00+00:00", "2026-10-25T03:00:00+00:00"]


# --- Asia/Kolkata -----------------------------------------------------------------

def test_kolkata_normal_day():
    monday = date(2027, 1, 11)
    result = slots(hours=[WorkingInterval(A, 1, time(9, 0), time(17, 0))], first=monday, tz=KOLKATA, minutes=30, step=15)
    assert result[0].start_at == utc(2027, 1, 11, 3, 30)
    assert result[0].start_local == "2027-01-11T09:00:00+05:30"
    assert result[-1].start_local == "2027-01-11T16:30:00+05:30"  # last 30-minute slot ends at 17:00
    assert len(result) == 31
    assert result[1].start_at - result[0].start_at == timedelta(minutes=15)


def test_weekday_numbers_are_iso():
    monday = date(2027, 1, 11)
    hours = [WorkingInterval(A, 7, time(9, 0), time(10, 0))]  # Sunday only
    assert slots(hours=hours, first=monday, last=monday + timedelta(days=5)) == []
    assert len(slots(hours=hours, first=monday + timedelta(days=6))) == 1


# --- buffers ------------------------------------------------------------------------

MON = date(2027, 1, 11)  # London is on GMT, so local time equals UTC in these tests
MON_HOURS = [WorkingInterval(A, 1, time(9, 0), time(17, 0))]


def test_existing_bookings_buffer_blocks_until_it_ends():
    busy = [Busy(A, utc(2027, 1, 11, 10, 0), utc(2027, 1, 11, 10, 45))]  # 30 min + 15 buffer
    result = starts(slots(hours=MON_HOURS, first=MON, minutes=30, step=15, busy=busy))
    assert utc(2027, 1, 11, 10, 30) not in result
    assert utc(2027, 1, 11, 10, 45) in result
    assert utc(2027, 1, 11, 9, 30) in result  # ends exactly when the booking starts


def test_new_bookings_buffer_must_not_run_into_the_next_booking():
    busy = [Busy(A, utc(2027, 1, 11, 11, 0), utc(2027, 1, 11, 11, 30))]
    result = starts(slots(hours=MON_HOURS, first=MON, minutes=30, buffer=15, step=15, busy=busy))
    assert utc(2027, 1, 11, 10, 15) in result  # blocks until 11:00
    assert utc(2027, 1, 11, 10, 30) not in result  # blocks until 11:15


def test_buffer_may_run_past_closing_time_but_the_service_may_not():
    result = starts(slots(hours=MON_HOURS, first=MON, minutes=30, buffer=15, step=15))
    assert result[-1] == utc(2027, 1, 11, 16, 30)


# --- lead time, horizon and the staff window --------------------------------------------

def test_lead_time_hides_slots_too_soon():
    now = utc(2027, 1, 11, 9, 50)
    earliest, latest = booking_window(now, customer_facing=True, min_lead_minutes=60, booking_horizon_days=60)
    result = starts(slots(hours=MON_HOURS, first=MON, earliest=earliest, latest=latest))
    assert result[0] == utc(2027, 1, 11, 11, 0)  # 10:00 is only 10 minutes away


def test_horizon_hides_slots_too_far_ahead():
    now = utc(2027, 1, 4, 12, 0)
    earliest, latest = booking_window(now, customer_facing=True, min_lead_minutes=0, booking_horizon_days=7)
    result = starts(slots(hours=MON_HOURS, first=MON, earliest=earliest, latest=latest))
    assert result == [utc(2027, 1, 11, h, 0) for h in (9, 10, 11, 12)]  # up to now + 7 days


def test_staff_window_allows_15_minutes_in_the_past_and_no_horizon():
    now = utc(2027, 1, 11, 10, 10)
    earliest, latest = booking_window(now, customer_facing=False, min_lead_minutes=60, booking_horizon_days=1)
    assert (earliest, latest) == (now - STAFF_PAST_GRACE, None)
    result = starts(slots(hours=MON_HOURS, first=MON, minutes=30, step=15, earliest=earliest, latest=latest))
    assert result[0] == utc(2027, 1, 11, 10, 0)  # 10 minutes ago: allowed
    assert utc(2027, 1, 11, 9, 45) not in result  # 25 minutes ago: not


# --- time off, split shifts, several staff ---------------------------------------------

def test_business_holiday_closes_every_staff_member():
    hours = MON_HOURS + [WorkingInterval(B, 1, time(9, 0), time(17, 0))]
    holiday = [TimeOff(None, datetime(2027, 1, 11), datetime(2027, 1, 12))]
    assert slots(hours=hours, first=MON, staff=(A, B), time_off=holiday) == []


def test_partial_time_off_removes_only_that_staff_member():
    hours = MON_HOURS + [WorkingInterval(B, 1, time(9, 0), time(17, 0))]
    dentist = [TimeOff(A, datetime(2027, 1, 11, 13, 0), datetime(2027, 1, 11, 15, 0))]
    result = {s.start_at: s.staff_ids for s in slots(hours=hours, first=MON, staff=(A, B), time_off=dentist)}
    assert result[utc(2027, 1, 11, 12, 0)] == (A, B)
    assert result[utc(2027, 1, 11, 13, 0)] == (B,)
    assert result[utc(2027, 1, 11, 14, 0)] == (B,)
    assert result[utc(2027, 1, 11, 15, 0)] == (A, B)


def test_split_shift_offers_nothing_across_the_break():
    hours = [WorkingInterval(A, 1, time(9, 0), time(12, 0)), WorkingInterval(A, 1, time(14, 0), time(17, 0))]
    result = starts(slots(hours=hours, first=MON, step=30))
    assert utc(2027, 1, 11, 11, 0) in result
    assert utc(2027, 1, 11, 11, 30) not in result  # would end at 12:30
    assert utc(2027, 1, 11, 13, 30) not in result
    assert utc(2027, 1, 11, 14, 0) in result


def test_staff_outside_the_candidate_list_are_ignored():
    hours = MON_HOURS + [WorkingInterval(B, 1, time(9, 0), time(17, 0))]
    assert all(s.staff_ids == (A,) for s in slots(hours=hours, first=MON, staff=(A,)))


# --- find_slots against the database -------------------------------------------------

@pytest.fixture()
def salon(app_engine, make_tenant):
    tid = make_tenant()
    with tenant_session(tid, bind=app_engine) as s:
        s.execute(text("UPDATE tenants SET timezone = 'Asia/Kolkata', slot_interval_minutes = 30"))
    service = add_service(app_engine, tid, duration=30, buffer=0)
    asha, ben = add_staff(app_engine, tid, "Asha"), add_staff(app_engine, tid, "Ben")
    for staff in (asha, ben):
        link(app_engine, tid, staff, service)
        add_hours(app_engine, tid, staff, 1, "09:00", "12:00")
    return {"tid": tid, "service": service, "asha": asha, "ben": ben}


def db_slots(engine, salon, **kwargs):
    kwargs.setdefault("now", utc(2027, 1, 1))
    kwargs.setdefault("customer_facing", True)
    with tenant_session(salon["tid"], bind=engine) as s:
        return find_slots(s, service_id=salon["service"], first_day=MON, last_day=MON, **kwargs)


def test_find_slots_merges_staff_in_the_tenant_timezone(app_engine, salon):
    result = db_slots(app_engine, salon)
    assert len(result) == 6
    assert result[0].start_at == utc(2027, 1, 11, 3, 30)
    assert set(result[0].staff_ids) == {salon["asha"], salon["ben"]}


def test_find_slots_honours_bookings_but_not_cancelled_ones(app_engine, salon):
    tid = salon["tid"]
    customer = add_customer(app_engine, tid)
    nine = utc(2027, 1, 11, 3, 30)
    kept = add_booking(app_engine, tid, salon["asha"], salon["service"], customer, nine)
    gone = add_booking(app_engine, tid, salon["ben"], salon["service"], customer, nine)
    cancel(app_engine, tid, gone)
    first = db_slots(app_engine, salon)[0]
    assert first.start_at == nine and first.staff_ids == (salon["ben"],)
    assert kept


def test_find_slots_filters_by_staff(app_engine, salon):
    assert all(s.staff_ids == (salon["ben"],) for s in db_slots(app_engine, salon, staff_id=salon["ben"]))


def test_inactive_or_unlinked_staff_are_not_offered(app_engine, salon):
    tid = salon["tid"]
    with tenant_session(tid, bind=app_engine) as s:
        s.execute(text("UPDATE staff_members SET active = false WHERE id = :id"), {"id": salon["ben"]})
    carl = add_staff(app_engine, tid, "Carl")  # works Mondays but does not perform the service
    add_hours(app_engine, tid, carl, 1, "09:00", "12:00")
    assert {s.staff_ids for s in db_slots(app_engine, salon)} == {(salon["asha"],)}


def test_inactive_service_is_not_bookable(app_engine, salon):
    with tenant_session(salon["tid"], bind=app_engine) as s:
        s.execute(text("UPDATE services SET active = false"))
    with pytest.raises(ServiceUnavailable):
        db_slots(app_engine, salon)


def test_another_tenants_service_is_unavailable(app_engine, make_tenant, salon):
    other = make_tenant()
    with pytest.raises(ServiceUnavailable), tenant_session(other, bind=app_engine) as s:
        find_slots(
            s, service_id=salon["service"], first_day=MON, last_day=MON, now=utc(2027, 1, 1), customer_facing=True
        )


def test_find_slots_applies_business_holiday_in_local_time(app_engine, salon):
    add_exception(app_engine, salon["tid"], "2027-01-11 00:00", "2027-01-12 00:00")
    assert db_slots(app_engine, salon) == []


def test_find_slots_applies_lead_time_from_settings(app_engine, salon):
    now = utc(2027, 1, 11, 4, 0)  # 09:30 IST; default lead time is 60 minutes
    result = db_slots(app_engine, salon, now=now)
    assert result[0].start_local == "2027-01-11T10:30:00+05:30"


def test_tanishq_saturday_slots_are_dropped_only_by_the_empty_window():
    """Regression trace for tenant tanishq-92b69e (2026-12-18 bug report).

    Asia/Kolkata, weekday 6 (Saturday) 09:00-18:00, a 45 + 15 minute service on a
    5 minute grid: hours, weekday mapping and timezone give 100 Saturday slots.
    The stored lead of 43200 minutes with a 1-day horizon removed all of them;
    the settings PATCH now refuses that pair (test_booking_setup_api.py).
    """
    staff = uuid.UUID("48970ccf-1256-44e6-a302-7d473e9e76d8")
    now = datetime(2026, 12, 18, 15, 19, tzinfo=UTC)
    common = dict(
        tz=ZoneInfo("Asia/Kolkata"), first_day=date(2026, 12, 19), last_day=date(2026, 12, 19),
        duration=timedelta(minutes=45), buffer=timedelta(minutes=15), step=timedelta(minutes=5),
        staff_ids=[staff], hours=[WorkingInterval(staff, 6, time(9), time(18))], time_off=[], busy=[],
    )

    def slots(lead_minutes, horizon_days):
        earliest, latest = booking_window(
            now, customer_facing=True, min_lead_minutes=lead_minutes, booking_horizon_days=horizon_days
        )
        return open_slots(**common, earliest=earliest, latest=latest)

    good = slots(60, 1)
    assert len(good) == 100
    assert (good[0].start_local, good[-1].start_local) == ("2026-12-19T09:00:00+05:30", "2026-12-19T17:15:00+05:30")
    assert good[0].start_at == datetime(2026, 12, 19, 3, 30, tzinfo=UTC)
    assert slots(43200, 1) == []  # earliest 2027-01-17 is after latest 2026-12-19
