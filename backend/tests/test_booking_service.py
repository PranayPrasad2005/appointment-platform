"""Booking service: create, idempotency, concurrency, cancel, cutoff, status, manage links, outbox.

Fixed clock: NOW is a week before Monday 11 January 2027, in a salon in
Asia/Kolkata (09:00 IST = 03:30 UTC). Each test calls the service inside its
own tenant_session, just as a route will.
"""
import json
import secrets
import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.booking import service
from app.booking.customers import CustomerInput
from app.booking.errors import (
    IdempotencyKeyReused,
    InvalidIdempotencyKey,
    InvalidLink,
    InvalidPhone,
    InvalidTransition,
    NotFound,
    ServiceUnavailable,
    SlotTaken,
    SlotUnavailable,
    StaffUnavailable,
    TooLate,
    TryAgain,
)
from app.booking.phones import normalize_phone
from app.booking.service import NewBooking
from app.db import tenant_session
from booking_factories import add_hours, add_service, add_staff, link, random_phone

NOW = datetime(2027, 1, 4, 6, 0, tzinfo=UTC)
NINE = datetime(2027, 1, 11, 3, 30, tzinfo=UTC)  # Monday 09:00 IST
TEN = NINE + timedelta(hours=1)


@pytest.fixture()
def salon(app_engine, make_tenant):
    tid = make_tenant()
    with tenant_session(tid, bind=app_engine) as s:
        s.execute(text("UPDATE tenants SET timezone = 'Asia/Kolkata', country_code = 'IN', slot_interval_minutes = 30"))
    svc = add_service(app_engine, tid, duration=30)
    asha, ben = add_staff(app_engine, tid, "Asha"), add_staff(app_engine, tid, "Ben")
    for staff in (asha, ben):
        link(app_engine, tid, staff, svc)
        add_hours(app_engine, tid, staff, 1, "09:00", "12:00")
    return {"tid": tid, "service": svc, "asha": asha, "ben": ben}


def request(salon, start=NINE, staff=None, source="web", phone=None, name="Priya", **kw):
    return NewBooking(
        service_id=salon["service"],
        start_at=start,
        source=source,
        staff_id=salon[staff] if staff else None,
        customer=CustomerInput(name=name, phone=phone or random_phone()),
        **kw,
    )


def create(engine, salon, req=None, now=NOW, **kw):
    with tenant_session(salon["tid"], bind=engine) as s:
        return service.create_booking(s, req or request(salon), now=now, **kw)


def create_retrying(engine, salon, req, **kw):
    """create() with the deadlock retry of the booking routes. Bookings made at the same time need it:
    PostgreSQL may abort one of them as a deadlock victim, which is no answer to the customer."""
    return service.run_booking_transaction(
        lambda: tenant_session(salon["tid"], bind=engine),
        lambda s: service.create_booking(s, req, now=NOW, **kw),
    )


def query(engine, salon, sql, **params):
    with tenant_session(salon["tid"], bind=engine) as s:
        return s.execute(text(sql), params).all()


def count(engine, salon, table):
    return query(engine, salon, f"SELECT count(*) FROM {table}")[0][0]


# --- creating --------------------------------------------------------------------

def test_create_books_a_slot_and_writes_one_outbox_event(app_engine, salon):
    created = create(app_engine, salon, request(salon, phone="98765 43210", note="first visit"))
    b = created.booking
    assert (b.start_at, b.end_at, b.status, b.source) == (NINE, NINE + timedelta(minutes=30), "confirmed", "web")
    assert b.customer_phone == "+919876543210"  # local number, tenant country IN
    assert (b.contact_name, b.customer_note, b.price_minor, b.currency) == ("Priya", "first visit", 50000, "INR")
    assert created.replayed is False and created.manage_token is None
    events = query(app_engine, salon, "SELECT event_type, aggregate_id, payload FROM outbox_events")
    assert [(e.event_type, e.aggregate_id) for e in events] == [("booking.created", b.id)]
    assert events[0].payload["start_at"] == NINE.isoformat()


def test_outbox_payload_holds_no_personal_data(app_engine, salon):
    create(app_engine, salon, request(salon, phone="+919876543210", name="Priya Sharma"))
    payload = query(app_engine, salon, "SELECT payload FROM outbox_events")[0][0]
    assert set(payload) == {
        "booking_id", "service_id", "staff_id", "customer_id", "start_at", "end_at", "status", "source", "cancelled_by",
    }
    dumped = json.dumps(payload)
    assert "9876543210" not in dumped and "Priya" not in dumped


def test_existing_customer_is_matched_by_phone_and_never_overwritten(app_engine, salon):
    first = create(app_engine, salon, request(salon, phone="+919876543210", name="Priya")).booking
    second = create(app_engine, salon, request(salon, start=TEN, phone="98765-43210", name="Mallory")).booking
    assert second.customer_id == first.customer_id
    assert second.customer_name == "Priya"  # the stored name is unchanged ...
    assert second.contact_name == "Mallory"  # ... and the typed one stays on the booking
    assert count(app_engine, salon, "customers") == 1


def test_invalid_phone_is_refused_and_nothing_is_written(app_engine, salon):
    with pytest.raises(InvalidPhone):
        create(app_engine, salon, request(salon, phone="12345"))
    assert count(app_engine, salon, "bookings") == count(app_engine, salon, "customers") == 0


@pytest.mark.parametrize(
    "raw,region",
    [("9876543210", None), ("+91 98765", None), ("+91 98765 432101", None), ("abc", "IN"), ("+44 7700 900123", None), ("", "IN")],
)
def test_normalize_phone_rejects_bad_numbers(raw, region):
    with pytest.raises(InvalidPhone):
        normalize_phone(raw, region)


def test_normalize_phone_uses_the_default_region():
    assert normalize_phone("020 7946 0018", "GB") == "+442079460018"
    assert normalize_phone("+91 98765 43210", "GB") == "+919876543210"


@pytest.mark.parametrize(
    "start",
    [NINE + timedelta(minutes=10), NINE - timedelta(hours=1), NINE + timedelta(hours=3)],
    ids=["off-grid", "before-hours", "after-hours"],
)
def test_time_that_is_not_an_open_slot_is_refused(app_engine, salon, start):
    with pytest.raises(SlotUnavailable):
        create(app_engine, salon, request(salon, start=start))


def test_staff_who_does_not_offer_the_service_is_refused(app_engine, salon):
    salon["carl"] = add_staff(app_engine, salon["tid"], "Carl")
    with pytest.raises(StaffUnavailable):
        create(app_engine, salon, request(salon, staff="carl"))


def test_inactive_service_is_refused(app_engine, salon):
    with tenant_session(salon["tid"], bind=app_engine) as s:
        s.execute(text("UPDATE services SET active = false"))
    with pytest.raises(ServiceUnavailable):
        create(app_engine, salon, request(salon))


# --- lead time, horizon and the dashboard window -----------------------------------------

def test_lead_time_binds_customers_but_not_staff(app_engine, salon):
    now = NINE - timedelta(minutes=30)  # default lead time is 60 minutes
    with pytest.raises(SlotUnavailable):
        create(app_engine, salon, request(salon, source="web"), now=now)
    with pytest.raises(SlotUnavailable):
        create(app_engine, salon, request(salon, source="chat"), now=now)
    assert create(app_engine, salon, request(salon, source="staff"), now=now).booking.source == "staff"


def test_horizon_binds_customers_but_not_staff(app_engine, salon):
    now = NINE - timedelta(days=61)  # default horizon is 60 days
    with pytest.raises(SlotUnavailable):
        create(app_engine, salon, request(salon, source="voice"), now=now)
    assert create(app_engine, salon, request(salon, source="staff"), now=now)


def test_dashboard_booking_may_start_at_most_15_minutes_in_the_past(app_engine, salon):
    assert create(app_engine, salon, request(salon, source="staff"), now=NINE + timedelta(minutes=15))
    with pytest.raises(SlotUnavailable):
        create(app_engine, salon, request(salon, start=TEN, source="staff"), now=TEN + timedelta(minutes=16))


# --- choosing staff and concurrency ---------------------------------------------------------

def test_without_a_staff_member_the_least_busy_one_is_chosen(app_engine, salon):
    create(app_engine, salon, request(salon, start=TEN, staff="asha"))
    assert create(app_engine, salon, request(salon)).booking.staff_id == salon["ben"]


def test_without_a_staff_member_bookings_fill_every_staff_then_refuse(app_engine, salon):
    staff = {create(app_engine, salon).booking.staff_id, create(app_engine, salon).booking.staff_id}
    assert staff == {salon["asha"], salon["ben"]}
    with pytest.raises(SlotUnavailable):  # the slot is no longer open for anyone
        create(app_engine, salon)


def run_concurrently(n, fn):
    barrier = threading.Barrier(n)
    results, lock = [], threading.Lock()

    def worker():
        barrier.wait()
        try:
            outcome = fn()
        except Exception as exc:  # the test inspects the type
            outcome = exc
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)
    assert len(results) == n
    return results


def test_concurrent_bookings_of_one_staff_slot_exactly_one_succeeds(app_engine, salon):
    results = run_concurrently(6, lambda: create_retrying(app_engine, salon, request(salon, staff="asha")))
    booked = [r for r in results if isinstance(r, service.Created)]
    assert len(booked) == 1
    assert all(isinstance(r, (SlotTaken, SlotUnavailable)) for r in results if r not in booked)
    assert count(app_engine, salon, "bookings") == 1
    assert count(app_engine, salon, "outbox_events") == 1


def test_concurrent_bookings_without_staff_use_each_free_staff_member_once(app_engine, salon):
    results = run_concurrently(5, lambda: create_retrying(app_engine, salon, request(salon)))
    booked = [r.booking.staff_id for r in results if isinstance(r, service.Created)]
    assert sorted(booked) == sorted([salon["asha"], salon["ben"]])
    assert all(isinstance(r, (SlotTaken, SlotUnavailable)) for r in results if not isinstance(r, service.Created))


# --- idempotency ------------------------------------------------------------------------------

KEY = "a3f1c2d4-9b8e-4f70-8c11-6d2e5b7a9c00"


def test_retry_with_the_same_key_returns_the_same_booking(app_engine, salon):
    req = request(salon)
    first = create(app_engine, salon, req, idempotency_key=KEY)
    retry = create(app_engine, salon, req, idempotency_key=KEY)
    assert retry.booking.id == first.booking.id
    assert (first.replayed, retry.replayed) == (False, True)
    assert count(app_engine, salon, "bookings") == count(app_engine, salon, "outbox_events") == 1


def test_same_key_with_a_different_request_is_refused(app_engine, salon):
    create(app_engine, salon, request(salon), idempotency_key=KEY)
    with pytest.raises(IdempotencyKeyReused):
        create(app_engine, salon, request(salon, start=TEN), idempotency_key=KEY)


def test_concurrent_retries_with_one_key_make_one_booking(app_engine, salon):
    req = request(salon)
    results = run_concurrently(4, lambda: create_retrying(app_engine, salon, req, idempotency_key=KEY))
    assert all(isinstance(r, service.Created) for r in results), results
    assert len({r.booking.id for r in results}) == 1
    assert sorted(r.replayed for r in results) == [False, True, True, True]
    assert count(app_engine, salon, "bookings") == 1


def test_failed_request_does_not_keep_its_key(app_engine, salon):
    create(app_engine, salon, request(salon, staff="asha"))
    with pytest.raises(SlotUnavailable):
        create(app_engine, salon, request(salon, staff="asha"), idempotency_key=KEY)
    # The failure rolled back with its key, so the corrected retry is a new request.
    assert create(app_engine, salon, request(salon, start=TEN, staff="asha"), idempotency_key=KEY).replayed is False


def test_keys_are_separate_per_scope(app_engine, salon):
    create(app_engine, salon, request(salon), idempotency_key=KEY)
    other = create(app_engine, salon, request(salon, start=TEN), idempotency_key=KEY, scope=service.SCOPE_PUBLIC)
    assert other.replayed is False


@pytest.mark.parametrize("key", ["short-key-15chr", "x" * 129, "has spaces in the key!!"])
def test_malformed_key_is_refused(app_engine, salon, key):
    with pytest.raises(InvalidIdempotencyKey):
        create(app_engine, salon, idempotency_key=key)


def test_outbox_and_booking_roll_back_with_the_transaction(app_engine, salon):
    with pytest.raises(RuntimeError), tenant_session(salon["tid"], bind=app_engine) as s:
        service.create_booking(s, request(salon), now=NOW)
        raise RuntimeError("the request failed after the booking was written")
    assert count(app_engine, salon, "bookings") == count(app_engine, salon, "outbox_events") == 0


# --- cancelling, the cutoff and manage links ------------------------------------------------

def cancel(engine, salon, booking_id, now=NOW, **kw):
    kw.setdefault("by_customer", False)
    with tenant_session(salon["tid"], bind=engine) as s:
        return service.cancel_booking(s, booking_id, now=now, **kw)


def with_link(engine, salon, **kw):
    return create(engine, salon, with_manage_link=True, **kw)


def link_call(engine, salon, fn, token, **kw):
    with tenant_session(salon["tid"], bind=engine) as s:
        return fn(s, token, **kw)


def test_user_cancel_records_who_and_why_and_frees_the_slot(app_engine, salon, make_user):
    user = make_user()
    b = create(app_engine, salon, request(salon, staff="asha")).booking
    cancelled = cancel(app_engine, salon, b.id, user_id=user, reason="staff sick")
    assert (cancelled.status, cancelled.cancelled_by, cancelled.cancelled_by_user_id, cancelled.cancel_reason) == (
        "cancelled", "user", user, "staff sick",
    )
    events = query(app_engine, salon, "SELECT event_type FROM outbox_events ORDER BY created_at")
    assert [e.event_type for e in events] == ["booking.created", "booking.cancelled"]
    assert create(app_engine, salon, request(salon, staff="asha")).booking.id != b.id


def test_cancelling_twice_is_refused(app_engine, salon):
    b = create(app_engine, salon).booking
    cancel(app_engine, salon, b.id)
    with pytest.raises(InvalidTransition):
        cancel(app_engine, salon, b.id)


def test_cutoff_binds_customers_but_not_users(app_engine, salon):
    b = create(app_engine, salon).booking
    late = NINE - timedelta(hours=23)  # default cutoff: 24 hours
    with pytest.raises(TooLate):
        cancel(app_engine, salon, b.id, now=late, by_customer=True)
    assert cancel(app_engine, salon, b.id, now=late, by_customer=False).status == "cancelled"


def test_manage_link_cancels_once(app_engine, salon):
    created = with_link(app_engine, salon)
    token = created.manage_token
    assert link_call(app_engine, salon, service.booking_for_link, token).id == created.booking.id
    cancelled = link_call(app_engine, salon, service.cancel_with_link, token, now=NOW, reason="cannot make it")
    assert (cancelled.status, cancelled.cancelled_by, cancelled.cancel_reason) == (
        "cancelled", "customer", "cannot make it",
    )
    with pytest.raises(InvalidLink):
        link_call(app_engine, salon, service.cancel_with_link, token, now=NOW)
    with pytest.raises(InvalidLink):
        link_call(app_engine, salon, service.booking_for_link, token)


def test_link_refused_by_the_cutoff_stays_usable(app_engine, salon):
    created = with_link(app_engine, salon)
    with pytest.raises(TooLate):
        link_call(app_engine, salon, service.cancel_with_link, created.manage_token, now=NINE - timedelta(hours=1))
    assert link_call(app_engine, salon, service.booking_for_link, created.manage_token).status == "confirmed"


def test_only_the_hash_of_the_link_token_is_stored(app_engine, salon):
    token = with_link(app_engine, salon).manage_token
    stored = query(app_engine, salon, "SELECT token_hash FROM booking_links")[0][0]
    assert stored != token and len(stored) == 64


def test_concurrent_cancels_with_one_link_cancel_once(app_engine, salon):
    token = with_link(app_engine, salon).manage_token
    results = run_concurrently(
        4, lambda: link_call(app_engine, salon, service.cancel_with_link, token, now=NOW)
    )
    assert sum(not isinstance(r, Exception) for r in results) == 1
    assert all(isinstance(r, InvalidLink) for r in results if isinstance(r, Exception))
    assert count(app_engine, salon, "outbox_events") == 2  # created + one cancelled


def test_idempotent_replay_issues_a_fresh_link_and_both_work(app_engine, salon):
    req = request(salon)
    first = with_link(app_engine, salon, req=req, idempotency_key=KEY)
    retry = with_link(app_engine, salon, req=req, idempotency_key=KEY)
    assert retry.manage_token != first.manage_token
    for token in (first.manage_token, retry.manage_token):
        assert link_call(app_engine, salon, service.booking_for_link, token).id == first.booking.id


def test_link_from_another_tenant_is_invalid(app_engine, make_tenant, salon):
    token = with_link(app_engine, salon).manage_token
    with pytest.raises(InvalidLink), tenant_session(make_tenant(), bind=app_engine) as s:
        service.booking_for_link(s, token)


# --- status and staff restriction ---------------------------------------------------------------

def set_status(engine, salon, booking_id, status, now, **kw):
    with tenant_session(salon["tid"], bind=engine) as s:
        return service.set_status(s, booking_id, status, now=now, **kw)


def test_status_changes_only_after_the_start(app_engine, salon):
    b = create(app_engine, salon).booking
    with pytest.raises(InvalidTransition):
        set_status(app_engine, salon, b.id, "completed", now=NINE - timedelta(minutes=1))
    assert set_status(app_engine, salon, b.id, "no_show", now=NINE + timedelta(minutes=5)).status == "no_show"
    with pytest.raises(InvalidTransition):  # terminal
        set_status(app_engine, salon, b.id, "completed", now=NINE + timedelta(minutes=5))
    with pytest.raises(InvalidTransition):
        cancel(app_engine, salon, b.id)


@pytest.mark.parametrize("status", ["completed", "no_show"])
def test_status_change_writes_one_outbox_event_without_personal_data(app_engine, salon, status):
    b = create(app_engine, salon, request(salon, phone="98765 43210", name="Priya")).booking
    set_status(app_engine, salon, b.id, status, now=NINE + timedelta(minutes=5))
    events = query(app_engine, salon, "SELECT event_type, aggregate_id, payload FROM outbox_events ORDER BY created_at")
    assert [e.event_type for e in events] == ["booking.created", f"booking.{status}"]
    assert events[1].aggregate_id == b.id
    assert events[1].payload["status"] == status and events[1].payload["booking_id"] == str(b.id)
    raw = json.dumps(events[1].payload)
    assert "Priya" not in raw and "98765" not in raw


def test_refused_status_change_writes_no_event(app_engine, salon):
    b = create(app_engine, salon).booking
    with pytest.raises(InvalidTransition):
        set_status(app_engine, salon, b.id, "completed", now=NINE - timedelta(minutes=1))
    set_status(app_engine, salon, b.id, "completed", now=NINE + timedelta(minutes=5))
    with pytest.raises(InvalidTransition):  # already terminal
        set_status(app_engine, salon, b.id, "no_show", now=NINE + timedelta(minutes=6))
    types = [r[0] for r in query(app_engine, salon, "SELECT event_type FROM outbox_events")]
    assert sorted(types) == ["booking.completed", "booking.created"]


def test_restricted_to_one_staff_member_others_bookings_are_not_found(app_engine, salon):
    b = create(app_engine, salon, request(salon, staff="asha")).booking
    with pytest.raises(NotFound), tenant_session(salon["tid"], bind=app_engine) as s:
        service.get_booking(s, b.id, restrict_staff_id=salon["ben"])
    with pytest.raises(NotFound):
        cancel(app_engine, salon, b.id, restrict_staff_id=salon["ben"])
    with pytest.raises(NotFound):
        set_status(app_engine, salon, b.id, "completed", now=NINE, restrict_staff_id=salon["ben"])
    assert cancel(app_engine, salon, b.id, restrict_staff_id=salon["asha"]).status == "cancelled"


# --- retrying aborted transactions (deadlock 40P01, serialization failure 40001) ----------------
# Concurrent inserts into bookings can deadlock on the exclusion check (seen in
# a 200-run stress test of the raw insert race); PostgreSQL then aborts one
# transaction with 40P01. These tests make the server raise the real error.

def abort_with(s, sqlstate):
    s.execute(text(f"DO $$ BEGIN RAISE EXCEPTION 'simulated abort' USING ERRCODE = '{sqlstate}'; END $$"))


def flaky_create(monkeypatch, failures, sqlstate="40P01", before_failing=None):
    """Make service.create_booking abort with `sqlstate` on its first `failures` calls."""
    real, calls, competing = service.create_booking, [], []

    def create_booking(s, req, **kw):
        if competing:  # the competitor's own booking, made from before_failing: not ours to count
            return real(s, req, **kw)
        calls.append(req)
        if len(calls) <= failures:
            if before_failing:
                competing.append(True)
                try:
                    before_failing()
                finally:
                    competing.clear()
            abort_with(s, sqlstate)
        return real(s, req, **kw)

    monkeypatch.setattr(service, "create_booking", create_booking)
    return calls


def test_deadlock_on_the_first_attempt_retries_and_reports_slot_taken(app_engine, salon, monkeypatch):
    winner = {}
    # The competing transaction commits the slot, then ours is chosen as the deadlock victim.
    calls = flaky_create(
        monkeypatch, failures=1,
        before_failing=lambda: winner.setdefault("b", create(app_engine, salon, request(salon, staff="asha"))),
    )
    key = secrets.token_hex(16)
    with pytest.raises(SlotTaken):
        create_retrying(app_engine, salon, request(salon, staff="asha"), idempotency_key=key)
    assert len(calls) == 2  # one abort, one retry
    assert count(app_engine, salon, "bookings") == count(app_engine, salon, "outbox_events") == 1
    assert query(app_engine, salon, "SELECT count(*) FROM idempotency_keys WHERE key = :k", k=key)[0][0] == 0


def test_deadlock_then_a_clean_retry_books_once(app_engine, salon, monkeypatch):
    calls = flaky_create(monkeypatch, failures=1)
    key = secrets.token_hex(16)
    created = create_retrying(app_engine, salon, request(salon, staff="asha"), idempotency_key=key)
    assert len(calls) == 2 and not created.replayed and created.booking.staff_id == salon["asha"]
    assert count(app_engine, salon, "bookings") == count(app_engine, salon, "outbox_events") == 1
    assert count(app_engine, salon, "customers") == 1  # the aborted attempt's customer rolled back too


def test_retry_without_a_chosen_staff_member_books_the_other_one(app_engine, salon, monkeypatch):
    flaky_create(
        monkeypatch, failures=1,
        before_failing=lambda: create(app_engine, salon, request(salon, staff="asha")),
    )
    created = create_retrying(app_engine, salon, request(salon))
    assert created.booking.staff_id == salon["ben"]


def test_serialization_failure_is_retried_too(app_engine, salon, monkeypatch):
    calls = flaky_create(monkeypatch, failures=1, sqlstate="40001")
    create_retrying(app_engine, salon, request(salon))
    assert len(calls) == 2


def test_retries_wait_a_random_growing_delay_and_never_after_the_last_attempt(app_engine, salon, monkeypatch):
    waits = []
    monkeypatch.setattr(service, "_sleep", waits.append)
    flaky_create(monkeypatch, failures=3)
    with pytest.raises(TryAgain):
        create_retrying(app_engine, salon, request(salon))
    assert len(waits) == 2  # before retries 2 and 3; giving up does not wait
    assert 0.01 <= waits[0] <= 0.05 and 0.02 <= waits[1] <= 0.10


def test_gives_up_after_three_attempts(app_engine, salon, monkeypatch):
    calls = flaky_create(monkeypatch, failures=3)
    with pytest.raises(TryAgain) as exc:
        create_retrying(app_engine, salon, request(salon))
    assert (exc.value.status, exc.value.code) == (503, "try_again")
    assert len(calls) == service.MAX_ATTEMPTS == 3
    assert count(app_engine, salon, "bookings") == 0


def test_other_database_errors_are_not_retried(app_engine, salon, monkeypatch):
    calls = flaky_create(monkeypatch, failures=1, sqlstate="23505")  # unique_violation
    with pytest.raises(IntegrityError):
        create_retrying(app_engine, salon, request(salon))
    assert len(calls) == 1


def test_slot_unavailable_on_the_first_attempt_is_not_renamed(app_engine, salon):
    with pytest.raises(SlotUnavailable):
        create_retrying(app_engine, salon, request(salon, start=NINE + timedelta(minutes=10)))  # off the grid

