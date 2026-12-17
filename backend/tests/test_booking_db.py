"""Migration 0009 at the database level: customers, bookings, links, idempotency keys, outbox.

The service layer (step 5) adds the business rules; these tests prove the
database alone already refuses double bookings and cross-tenant references.
"""
import hashlib
import secrets
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from psycopg import errors as pg_errors
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

from app.db import tenant_session
from booking_factories import (
    BOOKING_INSERT,
    add_booking,
    add_customer,
    add_service,
    add_staff,
    booking_params,
    cancel,
    random_phone,
)

T10 = datetime(2027, 1, 11, 10, 0, tzinfo=UTC)


@pytest.fixture()
def shop(app_engine, make_tenant):
    """One tenant with a staff member, a service and a customer."""
    tid = make_tenant()
    return {
        "tid": tid,
        "staff": add_staff(app_engine, tid),
        "service": add_service(app_engine, tid),
        "customer": add_customer(app_engine, tid),
    }


def book(engine, shop, start, minutes=30, buffer=0, staff=None):
    return add_booking(engine, shop["tid"], staff or shop["staff"], shop["service"], shop["customer"], start, minutes, buffer)


def constraint_of(exc_info):
    return exc_info.value.orig.diag.constraint_name


# --- customers ----------------------------------------------------------------

@pytest.mark.parametrize("phone", [None, "9876543210", "+0123456789", "+91 98765 43210", "+1234"])
def test_customer_phone_is_required_and_e164(app_engine, make_tenant, phone):
    tid = make_tenant()
    with pytest.raises(IntegrityError), tenant_session(tid, bind=app_engine) as s:
        s.execute(
            text("INSERT INTO customers (tenant_id, name, phone) VALUES (:t, 'X', :p)"), {"t": tid, "p": phone}
        )


def test_customer_phone_is_unique_per_tenant_only(app_engine, make_tenant):
    a, b = make_tenant(), make_tenant()
    phone = random_phone()
    add_customer(app_engine, a, phone=phone)
    add_customer(app_engine, b, phone=phone)  # another business may know the same person
    with pytest.raises(IntegrityError) as exc:
        add_customer(app_engine, a, name="Duplicate", phone=phone)
    assert constraint_of(exc) == "customers_tenant_phone"


def test_customer_upsert_by_phone_finds_the_existing_row(app_engine, make_tenant):
    tid = make_tenant()
    phone = random_phone()
    existing = add_customer(app_engine, tid, name="Original", phone=phone)
    with tenant_session(tid, bind=app_engine) as s:
        inserted = s.execute(
            text(
                "INSERT INTO customers (tenant_id, name, phone) VALUES (:t, 'Someone else', :p) "
                "ON CONFLICT (tenant_id, phone) DO NOTHING RETURNING id"
            ),
            {"t": tid, "p": phone},
        ).first()
        name = s.execute(text("SELECT name FROM customers WHERE id = :id"), {"id": existing}).scalar_one()
    assert inserted is None
    assert name == "Original"


def test_customer_name_search_index_is_gist_trigram_led_by_tenant(owner_engine):
    with owner_engine.connect() as c:
        indexdef = c.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'customers_name_trgm'")
        ).scalar_one()
    assert "USING gist (tenant_id, lower(name) gist_trgm_ops)" in indexdef


# --- no double booking ------------------------------------------------------------

def test_overlapping_booking_for_same_staff_is_rejected(app_engine, shop):
    book(app_engine, shop, T10)
    with pytest.raises(IntegrityError) as exc:
        book(app_engine, shop, T10 + timedelta(minutes=15))
    assert isinstance(exc.value.orig, pg_errors.ExclusionViolation)
    assert constraint_of(exc) == "bookings_no_overlap"


def test_back_to_back_and_other_staff_are_allowed(app_engine, shop):
    book(app_engine, shop, T10)
    book(app_engine, shop, T10 + timedelta(minutes=30))  # [10:00, 10:30) then [10:30, 11:00)
    other = add_staff(app_engine, shop["tid"], name="Ben")
    book(app_engine, shop, T10, staff=other)


def test_buffer_blocks_the_next_start_until_it_ends(app_engine, shop):
    book(app_engine, shop, T10, minutes=30, buffer=15)  # blocks [10:00, 10:45)
    with pytest.raises(IntegrityError):
        book(app_engine, shop, T10 + timedelta(minutes=30))
    with pytest.raises(IntegrityError):
        book(app_engine, shop, T10 + timedelta(minutes=44))
    book(app_engine, shop, T10 + timedelta(minutes=45))


def test_new_booking_whose_buffer_runs_into_the_next_is_rejected(app_engine, shop):
    book(app_engine, shop, T10 + timedelta(minutes=45))
    with pytest.raises(IntegrityError):
        book(app_engine, shop, T10, minutes=30, buffer=20)  # blocks until 10:50


def test_cancelled_booking_frees_the_slot_but_completed_does_not(app_engine, shop):
    first = book(app_engine, shop, T10)
    cancel(app_engine, shop["tid"], first)
    second = book(app_engine, shop, T10)
    with tenant_session(shop["tid"], bind=app_engine) as s:
        s.execute(text("UPDATE bookings SET status = 'completed' WHERE id = :id"), {"id": second})
    with pytest.raises(IntegrityError):
        book(app_engine, shop, T10)


def test_second_insert_waits_for_the_first_then_fails(app_engine, owner_engine, shop):
    """Deterministic interleaving: the second request blocks on the first's uncommitted row."""
    params = booking_params(shop["tid"], shop["staff"], shop["service"], shop["customer"], T10)
    outcome = {}

    def second_request():
        try:
            with tenant_session(shop["tid"], bind=app_engine) as s:
                s.execute(BOOKING_INSERT, params)
            outcome["result"] = "booked"
        except IntegrityError as exc:
            outcome["result"] = exc.orig.diag.constraint_name

    with tenant_session(shop["tid"], bind=app_engine) as first:
        first.execute(BOOKING_INSERT, params)  # inserted, not yet committed
        worker = threading.Thread(target=second_request)
        worker.start()
        deadline = time.monotonic() + 5
        with owner_engine.connect() as watch:
            while True:
                waiting = watch.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE wait_event_type = 'Lock' AND query LIKE 'INSERT INTO bookings%'"
                    )
                ).scalar_one()
                watch.rollback()  # pg_stat_activity is snapshotted per transaction
                if waiting:
                    break
                assert time.monotonic() < deadline, "second insert never blocked"
                time.sleep(0.05)
    # Leaving the with-block committed the first booking.
    worker.join(timeout=5)
    assert not worker.is_alive()
    assert outcome["result"] == "bookings_no_overlap"


def test_concurrent_bookings_of_one_slot_exactly_one_succeeds(app_engine, shop):
    """Eight overlapping inserts at once: exactly one commits; every other one fails.

    A loser normally fails with the exclusion violation (23P01). Sometimes two
    losers deadlock instead: each has written its row and waits for the other
    in the constraint check, and PostgreSQL aborts one with 40P01. A 200-run
    stress test of this race saw 0-21 deadlocks per 1,600 inserts, and exactly
    one success in every run. That made this test flaky when it expected only
    23P01. The app retries 40P01 (service.run_booking_transaction); here, at the
    raw SQL level, it is simply another way to lose.
    """
    threads_n = 8
    barrier = threading.Barrier(threads_n)
    results = []
    lock = threading.Lock()

    def attempt(i):
        # Different lengths, same start: every pair overlaps.
        params = booking_params(shop["tid"], shop["staff"], shop["service"], shop["customer"], T10, minutes=30 + i)
        barrier.wait()
        try:
            with tenant_session(shop["tid"], bind=app_engine) as s:
                s.execute(BOOKING_INSERT, params)
            outcome = "ok"
        except IntegrityError as exc:
            outcome = exc.orig.diag.constraint_name
        except DBAPIError as exc:
            outcome = exc.orig.sqlstate
        except Exception as exc:  # anything else lands in the assertion message, not a lost thread warning
            outcome = f"{type(exc).__name__}: {exc}"[:300]
        with lock:
            results.append(outcome)

    workers = [threading.Thread(target=attempt, args=(i,)) for i in range(threads_n)]
    for w in workers:
        w.start()
    for w in workers:
        w.join(timeout=10)
    assert not any(w.is_alive() for w in workers), f"threads still waiting after 10 s; finished: {results}"
    assert len(results) == threads_n and results.count("ok") == 1, results
    assert set(results) - {"ok"} <= {"bookings_no_overlap", "40P01"}, results
    with tenant_session(shop["tid"], bind=app_engine) as s:
        assert s.execute(text("SELECT count(*) FROM bookings")).scalar_one() == 1


# --- booking columns and privileges ---------------------------------------------------

@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE bookings SET status = 'cancelled'",  # no cancelled_at / cancelled_by
        "UPDATE bookings SET cancel_reason = 'why'",  # a reason on a confirmed booking
        "UPDATE bookings SET status = 'cancelled', cancelled_at = now(), cancelled_by = 'customer', "
        "cancelled_by_user_id = gen_random_uuid()",  # a user id with cancelled_by = customer
    ],
)
def test_cancellation_fields_must_match_status(app_engine, shop, sql):
    book(app_engine, shop, T10)
    with pytest.raises(IntegrityError) as exc, tenant_session(shop["tid"], bind=app_engine) as s:
        s.execute(text(sql))
    assert constraint_of(exc) == "bookings_cancel_fields"


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE bookings SET start_at = start_at + interval '1 hour'",
        "UPDATE bookings SET staff_id = staff_id",
        "DELETE FROM bookings",
    ],
)
def test_app_user_cannot_move_or_delete_bookings(app_engine, shop, sql):
    book(app_engine, shop, T10)
    with pytest.raises(ProgrammingError) as exc, tenant_session(shop["tid"], bind=app_engine) as s:
        s.execute(text(sql))
    assert isinstance(exc.value.orig, pg_errors.InsufficientPrivilege)


def test_end_must_follow_start(app_engine, shop):
    with pytest.raises(IntegrityError):
        book(app_engine, shop, T10, minutes=0)


def test_booking_cannot_reference_another_tenants_rows(app_engine, make_tenant, shop):
    other = make_tenant()
    their_customer = add_customer(app_engine, other)
    their_service = add_service(app_engine, other)
    with pytest.raises(IntegrityError):
        add_booking(app_engine, shop["tid"], shop["staff"], shop["service"], their_customer, T10)
    with pytest.raises(IntegrityError):
        add_booking(app_engine, shop["tid"], shop["staff"], their_service, shop["customer"], T10)


# --- booking_links, idempotency_keys, outbox_events -----------------------------------

def sha():
    return hashlib.sha256(secrets.token_bytes(16)).hexdigest()


def add_link(engine, tid, booking_id, token_hash=None):
    with tenant_session(tid, bind=engine) as s:
        s.execute(
            text(
                "INSERT INTO booking_links (tenant_id, booking_id, token_hash, expires_at) "
                "VALUES (:t, :b, :h, now() + interval '1 day')"
            ),
            {"t": tid, "b": booking_id, "h": token_hash or sha()},
        )


def add_key(engine, tid, key, booking_id=None):
    with tenant_session(tid, bind=engine) as s:
        s.execute(
            text(
                "INSERT INTO idempotency_keys (tenant_id, scope, key, request_hash, booking_id, expires_at) "
                "VALUES (:t, 'booking.create', :k, :h, :b, now() + interval '1 day')"
            ),
            {"t": tid, "k": key, "h": sha(), "b": booking_id},
        )


def add_event(engine, tid, booking_id, event_type="booking.created"):
    with tenant_session(tid, bind=engine) as s:
        s.execute(
            text(
                "INSERT INTO outbox_events (tenant_id, event_type, aggregate_id, payload) "
                "VALUES (:t, :type, :b, '{}'::jsonb)"
            ),
            {"t": tid, "b": booking_id, "type": event_type},
        )


def test_link_stores_only_a_sha256_hex(app_engine, shop):
    booking = book(app_engine, shop, T10)
    add_link(app_engine, shop["tid"], booking)
    with pytest.raises(IntegrityError):
        add_link(app_engine, shop["tid"], booking, token_hash="raw-token-not-a-hash")


@pytest.mark.parametrize("length,ok", [(15, False), (16, True), (128, True), (129, False)])
def test_idempotency_key_length_is_16_to_128(app_engine, shop, length, ok):
    key = "k" * length
    if ok:
        add_key(app_engine, shop["tid"], key)
    else:
        with pytest.raises(IntegrityError):
            add_key(app_engine, shop["tid"], key)


def test_idempotency_key_is_unique_per_tenant_and_scope(app_engine, make_tenant, shop):
    key = secrets.token_hex(16)
    add_key(app_engine, shop["tid"], key)
    add_key(app_engine, make_tenant(), key)  # another tenant may use the same key
    with pytest.raises(IntegrityError) as exc:
        add_key(app_engine, shop["tid"], key)
    assert constraint_of(exc) == "idempotency_keys_key"


@pytest.mark.parametrize(
    "event_type", ["booking.created", "booking.cancelled", "booking.completed", "booking.no_show"]
)
def test_outbox_accepts_the_four_booking_events(app_engine, shop, event_type):
    add_event(app_engine, shop["tid"], book(app_engine, shop, T10), event_type)  # 0010 added the last two


def test_outbox_refuses_unknown_event_types(app_engine, shop):
    with pytest.raises(IntegrityError) as exc:
        add_event(app_engine, shop["tid"], book(app_engine, shop, T10), "booking.rescheduled")
    assert constraint_of(exc) == "outbox_events_event_type"


@pytest.mark.parametrize("sql", ["UPDATE outbox_events SET published_at = now()", "DELETE FROM outbox_events"])
def test_app_user_may_only_append_to_the_outbox(app_engine, shop, sql):
    add_event(app_engine, shop["tid"], book(app_engine, shop, T10))
    with pytest.raises(ProgrammingError), tenant_session(shop["tid"], bind=app_engine) as s:
        s.execute(text(sql))


TABLES = ["customers", "bookings", "booking_links", "idempotency_keys", "outbox_events"]


def test_booking_tables_are_invisible_and_untouchable_across_tenants(app_engine, make_tenant, shop):
    booking = book(app_engine, shop, T10)
    add_link(app_engine, shop["tid"], booking)
    add_key(app_engine, shop["tid"], secrets.token_hex(16), booking)
    add_event(app_engine, shop["tid"], booking)
    intruder = make_tenant()
    with tenant_session(intruder, bind=app_engine) as s:
        for table in TABLES:
            assert s.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table
        assert s.execute(text("UPDATE bookings SET status = 'completed'")).rowcount == 0
        assert s.execute(text("UPDATE booking_links SET used_at = now()")).rowcount == 0
        assert s.execute(text("DELETE FROM idempotency_keys")).rowcount == 0
        assert s.execute(text("DELETE FROM customers")).rowcount == 0
    with tenant_session(shop["tid"], bind=app_engine) as s:
        for table in TABLES:
            assert s.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 1, table
        assert s.execute(text("SELECT status FROM bookings")).scalar_one() == "confirmed"
        assert s.execute(text("SELECT used_at FROM booking_links")).scalar_one() is None


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO bookings (tenant_id, service_id, staff_id, customer_id, start_at, end_at, blocks_until, "
        "source, price_minor, currency) VALUES (:victim, :sv, :st, :c, now(), now() + interval '1 hour', "
        "now() + interval '1 hour', 'web', 0, 'INR')",
        "INSERT INTO booking_links (tenant_id, booking_id, token_hash, expires_at) "
        "VALUES (:victim, :b, repeat('a', 64), now())",
        "INSERT INTO idempotency_keys (tenant_id, scope, key, request_hash, expires_at) "
        "VALUES (:victim, 'booking.create', repeat('k', 20), repeat('a', 64), now())",
        "INSERT INTO outbox_events (tenant_id, event_type, aggregate_id, payload) "
        "VALUES (:victim, 'booking.created', :b, '{}')",
    ],
)
def test_cannot_insert_booking_rows_for_another_tenant(app_engine, make_tenant, shop, sql):
    booking = book(app_engine, shop, T10)
    intruder = make_tenant()
    params = {
        "victim": shop["tid"], "sv": shop["service"], "st": shop["staff"], "c": shop["customer"], "b": booking,
    }
    with pytest.raises(DBAPIError) as exc, tenant_session(intruder, bind=app_engine) as s:
        s.execute(text(sql), params)
    assert "row-level security" in str(exc.value.orig)
