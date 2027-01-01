"""The outbox publisher and the daily cleanup, against a real database and Redis."""
import subprocess
import sys
import threading
import uuid
from datetime import timedelta

import pytest
import redis
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

import app.publisher.targets as targets_module
from app.booking import outbox
from app.db import tenant_session
from app.publisher import cleanup
from app.publisher.publisher import MAX_ATTEMPTS, Publisher, backoff_seconds
from app.publisher.targets import TARGETS
from app.queue import EMAIL_QUEUE, redis_client
from conftest import DB_NAME, OWNER_URL, ROOT
from outbox_helpers import FakeProvider, book, cancel, deliveries, drain, log_of, make_salon, queued, rows, worker

CREATED, CANCELLED = outbox.BOOKING_CREATED, outbox.BOOKING_CANCELLED
CUSTOMER, OWNERS = outbox.EMAIL_CUSTOMER, outbox.EMAIL_OWNERS


@pytest.fixture(autouse=True)
def clean_outbox(owner_engine):
    """The publisher sees every business, so earlier tests' events must be out of the way."""
    with owner_engine.begin() as c:
        c.execute(text("UPDATE outbox_deliveries SET status = 'delivered' WHERE status = 'pending'"))
    r = redis_client()
    for key in ["queue:email", "queue:email:processing", "queue:email:delayed", "queue:email:dead", cleanup.KEY]:
        r.delete(key)


@pytest.fixture()
def salon(owner_engine, app_engine, make_tenant, make_user, add_member):
    return make_salon(owner_engine, app_engine, make_tenant, make_user, add_member)


def make_due(owner_engine):
    """The lease or the backoff has run out."""
    with owner_engine.begin() as c:
        c.execute(text("UPDATE outbox_deliveries SET next_attempt_at = now() WHERE status = 'pending'"))


# --- which deliveries exist -----------------------------------------------------------

def test_an_online_booking_has_a_customer_and_an_owner_delivery(salon):
    cancel(salon, book(salon), by_customer=True)
    assert set(deliveries(salon)) == {(e, t) for e in (CREATED, CANCELLED) for t in (CUSTOMER, OWNERS)}


def test_owners_hear_of_staff_bookings_only_when_the_customer_cancels(salon):
    cancel(salon, book(salon, source="staff"))
    assert set(deliveries(salon)) == {(CREATED, CUSTOMER), (CANCELLED, CUSTOMER)}
    cancel(salon, book(salon, source="staff"), by_customer=True)
    assert set(deliveries(salon)) == {(CREATED, CUSTOMER), (CANCELLED, CUSTOMER), (CANCELLED, OWNERS)}


def test_other_events_have_no_targets(salon):
    with tenant_session(salon.tid, bind=salon.engine) as s:
        outbox.add_event(s, salon.tid, outbox.MEMBER_REMOVED, uuid.uuid4(), {"reason": "left"})
    assert deliveries(salon) == {}


# --- delivering -------------------------------------------------------------------------

def test_a_booking_reaches_the_customer_and_the_owner(salon):
    book(salon)
    assert Publisher().run_once() == 2
    provider = FakeProvider()
    assert drain(worker(provider)) == ["sent", "sent"]
    assert [m.subject for m in provider.to("priya@example.com")] == ["Your booking is confirmed"]
    assert [m.subject for m in provider.to(salon.owner_email)] == ["New online booking"]
    assert {d.status for d in deliveries(salon).values()} == {"delivered"}
    assert Publisher().run_once() == 0


def test_jobs_in_redis_hold_only_ids(salon):
    book(salon, name="Priya Sharma", note="allergic to dye")
    Publisher().run_once()
    raw = str(redis_client().lrange(EMAIL_QUEUE, 0, -1))
    assert not any(secret in raw for secret in ("priya@", "Priya", "allergic", "+91", salon.owner_email))


def test_crash_between_enqueue_and_mark_sends_one_email(salon, owner_engine, monkeypatch):
    book(salon, source="staff")
    publisher = Publisher()
    [claimed] = publisher.claim()
    TARGETS[CUSTOMER](claimed)  # queued, and then the process dies: nothing is marked
    assert publisher.run_once() == 0  # still leased
    make_due(owner_engine)
    assert Publisher().run_once() == 1
    assert len(queued(redis_client())) == 2
    provider = FakeProvider()
    assert drain(worker(provider)) == ["sent", "skipped"]
    assert len(provider.calls) == 1
    assert deliveries(salon)[CREATED, CUSTOMER].attempts == 2


def test_a_duplicate_job_is_skipped_even_if_redis_forgot_the_first(salon):
    book(salon, source="staff")
    [claimed] = Publisher().claim()
    provider = FakeProvider()
    TARGETS[CUSTOMER](claimed)
    drain(worker(provider))
    redis_client().delete(f"email:done:{claimed.id}")
    TARGETS[CUSTOMER](claimed)
    assert drain(worker(provider)) == ["skipped"]
    assert len(provider.calls) == 1
    assert [r.status for r in log_of(salon)] == ["sent"]


def test_two_publishers_never_take_the_same_delivery(salon, make_tenant, app_engine):
    for hour in range(8):
        book(salon, hour=hour)
    seen, lock, start = [], threading.Lock(), threading.Barrier(2)

    def record(delivery):
        with lock:
            seen.append(delivery.id)

    def run():
        publisher = Publisher({CUSTOMER: record, OWNERS: record})
        start.wait()
        while batch := publisher.claim(limit=3):
            for d in batch:
                assert publisher.deliver(d) == "delivered"

    threads = [threading.Thread(target=run) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert len(seen) == len(set(seen)) == 16
    assert {d.attempts for d in deliveries(salon).values()} == {1}


def test_a_second_publisher_skips_rows_being_claimed_instead_of_waiting(salon, app_engine):
    book(salon)
    with app_engine.connect() as c, c.begin():
        held = c.execute(text("SELECT id FROM outbox_claim(1, 60)")).scalar_one()  # not committed yet
        with app_engine.connect() as other, other.begin():
            other.execute(text("SET LOCAL lock_timeout = '2s'"))
            rest = other.execute(text("SELECT id FROM outbox_claim(10, 60)")).scalars().all()
    assert len(rest) == 1 and held not in rest


def test_a_publisher_that_lost_its_lease_cannot_change_the_result(salon, owner_engine):
    book(salon, source="staff")
    slow, fast = Publisher({CUSTOMER: lambda d: None}), Publisher({CUSTOMER: lambda d: None})
    [old] = slow.claim()
    make_due(owner_engine)
    [new] = fast.claim()
    assert (old.id, old.attempts, new.attempts) == (new.id, 1, 2)
    assert slow.deliver(old) == "stale"
    assert deliveries(salon)[CREATED, CUSTOMER].status == "pending"
    assert fast.deliver(new) == "delivered"
    assert slow._failed(old, "late") == "stale"
    assert deliveries(salon)[CREATED, CUSTOMER].status == "delivered"


def test_one_failing_target_does_not_repeat_the_other(salon, owner_engine, monkeypatch):
    book(salon)
    broken = True

    def owners(delivery):
        if broken:
            raise RuntimeError("owners target down")
        TARGETS[OWNERS](delivery)

    publisher = Publisher({**TARGETS, OWNERS: owners})
    provider = FakeProvider()
    for _ in range(3):
        publisher.run_once()
        drain(worker(provider))
        make_due(owner_engine)
    state = deliveries(salon)
    assert (state[CREATED, CUSTOMER].status, state[CREATED, CUSTOMER].attempts) == ("delivered", 1)
    assert (state[CREATED, OWNERS].status, state[CREATED, OWNERS].attempts) == ("pending", 3)
    assert "owners target down" in state[CREATED, OWNERS].last_error
    broken = False
    publisher.run_once()
    drain(worker(provider))
    assert len(provider.to("priya@example.com")) == len(provider.to(salon.owner_email)) == 1


def test_redis_down_is_retried_with_backoff(salon, monkeypatch):
    book(salon, source="staff")

    def down(*args):
        raise redis.ConnectionError("refused")

    monkeypatch.setattr(targets_module, "enqueue_all", down)
    Publisher().run_once()
    [row] = rows(
        salon, "SELECT status, extract(epoch FROM next_attempt_at - now()) AS wait, last_error FROM outbox_deliveries"
    )
    assert row.status == "pending" and 7 < row.wait <= 12
    assert "ConnectionError" in row.last_error


def test_backoff_grows_and_is_capped():
    waits = [backoff_seconds(n, jitter=lambda a, b: 1.0) for n in range(1, MAX_ATTEMPTS)]
    assert waits == [10, 30, 90, 270, 810, 2430, 3600, 3600, 3600]


def test_after_the_last_attempt_a_delivery_is_dead_logged_and_queryable(salon, owner_engine, caplog):
    book(salon, source="staff")

    def broken(delivery):
        raise RuntimeError("still down")

    publisher = Publisher({CUSTOMER: broken})
    for _ in range(MAX_ATTEMPTS):
        assert publisher.run_once() == 1
        make_due(owner_engine)
    assert publisher.run_once() == 0
    row = deliveries(salon)[CREATED, CUSTOMER]
    assert (row.status, row.attempts) == ("dead", MAX_ATTEMPTS)
    [error] = [r.message for r in caplog.records if r.levelname == "ERROR"]
    assert all(part in error for part in ("is dead", str(row.event_id), str(salon.tid), CUSTOMER, "still down"))


def test_a_delivery_that_kills_the_publisher_every_time_ends_as_dead(salon, owner_engine):
    book(salon, source="staff")
    publisher = Publisher()
    for _ in range(MAX_ATTEMPTS):
        assert len(publisher.claim()) == 1  # and the process dies
        make_due(owner_engine)
    publisher.run_once()
    row = deliveries(salon)[CREATED, CUSTOMER]
    assert row.status == "dead" and "stopped during" in row.last_error
    assert queued(redis_client()) == []


def test_events_from_before_the_migration_are_never_delivered(owner_engine):
    """The real migration, on its own database: an event written at 0013, then upgraded."""
    name = f"{DB_NAME}_old"
    url = OWNER_URL.rsplit("/", 1)[0] + f"/{name}"
    admin = create_engine(OWNER_URL, isolation_level="AUTOCOMMIT")
    script = (
        "import sys; from alembic import command; from alembic.config import Config; "
        "command.upgrade(Config('alembic.ini'), sys.argv[1])"
    )

    def upgrade(revision):
        import os

        env = {**os.environ, "MIGRATE_DATABASE_URL": url}
        subprocess.run([sys.executable, "-c", script, revision], cwd=ROOT / "backend", env=env, check=True)

    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        c.execute(text(f"CREATE DATABASE {name}"))
    old = create_engine(url)
    try:
        upgrade("0013")
        with old.begin() as c:
            tid = c.execute(text("INSERT INTO tenants (slug, name) VALUES ('old', 'Old') RETURNING id")).scalar_one()
            c.execute(
                text(
                    "INSERT INTO outbox_events (tenant_id, event_type, aggregate_id, payload) "
                    "VALUES (:t, 'booking.created', gen_random_uuid(), '{}')"
                ),
                {"t": tid},
            )
        upgrade("0014")
        with old.begin() as c:
            assert c.execute(text("SELECT count(*) FROM outbox_events")).scalar_one() == 1
            assert c.execute(text("SELECT * FROM outbox_claim(100, 60)")).all() == []
    finally:
        old.dispose()
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        admin.dispose()


# --- isolation --------------------------------------------------------------------------

def test_deliveries_are_invisible_and_untouchable_across_tenants(salon, app_engine, make_tenant):
    booking = book(salon)
    [event] = rows(salon, "SELECT id FROM outbox_events WHERE aggregate_id = :b", b=booking.id)
    intruder = make_tenant()
    with tenant_session(intruder, bind=app_engine) as s:
        assert s.execute(text("SELECT count(*) FROM outbox_deliveries")).scalar_one() == 0
    insert = text("INSERT INTO outbox_deliveries (tenant_id, event_id, target) VALUES (:t, :e, 'email.customer')")
    with pytest.raises(DBAPIError, match="row-level security"), tenant_session(intruder, bind=app_engine) as s:
        s.execute(insert, {"t": salon.tid, "e": event.id})
    with pytest.raises(IntegrityError), tenant_session(intruder, bind=app_engine) as s:
        s.execute(insert, {"t": intruder, "e": event.id})  # own tenant, someone else's event


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE outbox_deliveries SET status = 'pending'",
        "DELETE FROM outbox_deliveries",
        "INSERT INTO outbox_deliveries (tenant_id, event_id, target, status) "
        "SELECT tenant_id, id, 'email.owners', 'delivered' FROM outbox_events",
    ],
)
def test_app_user_cannot_change_delivery_state(salon, sql):
    book(salon, source="staff")
    with pytest.raises(DBAPIError, match="permission denied"):
        rows(salon, sql)


# --- cleanup ----------------------------------------------------------------------------

def test_cleanup_keeps_what_is_inside_its_period_and_deletes_what_is_past_it(salon, owner_engine):
    booking = book(salon, email=None, source="staff")
    ago = {}

    def add(sql, **ages):
        """Insert one row per age; remember which must survive."""
        with owner_engine.begin() as c:
            for name, params in ages.items():
                params = dict(params)
                rid = c.execute(
                    text(sql), {"t": salon.tid, "b": booking.id, "h": uuid.uuid4().hex * 2, **params}
                ).scalar_one()
                ago[name] = rid

    day = lambda n: timedelta(days=n)  # noqa: E731
    add(
        "INSERT INTO idempotency_keys (tenant_id, scope, key, request_hash, expires_at) "
        "VALUES (:t, 'booking.create', :h, :h, now() - CAST(:age AS interval)) RETURNING id",
        gone_key={"age": timedelta(minutes=1)}, kept_key={"age": -timedelta(minutes=5)},
    )
    link_sql = (
        "INSERT INTO booking_links (tenant_id, booking_id, token_hash, expires_at, used_at) "
        "VALUES (:t, :b, :h, now() - CAST(:age AS interval), now() - CAST(:used AS interval)) RETURNING id"
    )
    add(
        link_sql,
        gone_expired={"age": day(7.1), "used": None}, kept_expired={"age": day(6.9), "used": None},
        gone_used={"age": -day(5), "used": day(7.1)}, kept_used={"age": -day(5), "used": day(6.9)},
        kept_open={"age": -day(5), "used": None},
    )
    add(
        "INSERT INTO invitations (tenant_id, email, role, token_hash, status, expires_at, updated_at) "
        "VALUES (:t, :h || '@example.com', 'staff', :h, :status, now() - CAST(:age AS interval), "
        "now() - CAST(:changed AS interval)) RETURNING id",
        gone_accepted={"status": "accepted", "age": day(25), "changed": day(30.1)},
        kept_accepted={"status": "accepted", "age": day(25), "changed": day(29.9)},
        gone_pending={"status": "pending", "age": day(30.1), "changed": day(37)},
        kept_pending={"status": "pending", "age": day(29.9), "changed": day(37)},
    )
    add(
        "INSERT INTO notification_log (tenant_id, job_id, channel, template, recipient, status, created_at) "
        "VALUES (:t, gen_random_uuid(), 'email', 'x', 'a@example.com', 'sent', now() - CAST(:age AS interval)) "
        "RETURNING id",
        gone_log={"age": day(90.1)}, kept_log={"age": day(89.9)},
    )
    add(
        "INSERT INTO whatsapp_events (body_hash, body, status, received_at) "
        "VALUES (:h, 'x', :status, now() - CAST(:age AS interval)) RETURNING id",
        gone_webhook={"status": "done", "age": day(7.1)}, kept_webhook={"status": "done", "age": day(6.9)},
        gone_ignored={"status": "ignored", "age": day(1.1)}, kept_ignored={"status": "ignored", "age": day(0.9)},
    )
    add(
        "WITH e AS (INSERT INTO outbox_events (tenant_id, event_type, aggregate_id, payload, created_at) "
        "VALUES (:t, 'booking.created', :b, '{}', now() - CAST(:age AS interval)) RETURNING id, tenant_id) "
        "SELECT id FROM e",
        gone_event={"age": day(30.1)}, kept_event={"age": day(29.9)}, kept_waiting={"age": day(200)},
        gone_dead={"age": day(90.1)}, kept_dead={"age": day(89.9)},
    )
    with owner_engine.begin() as c:
        for name, status in [
            ("gone_event", "delivered"), ("kept_event", "delivered"), ("kept_waiting", "pending"),
            ("gone_dead", "dead"), ("kept_dead", "dead"),
        ]:
            c.execute(
                text(
                    "INSERT INTO outbox_deliveries (tenant_id, event_id, target, status) "
                    "VALUES (:t, :e, 'email.customer', :s)"
                ),
                {"t": salon.tid, "e": ago[name], "s": status},
            )

    deleted = cleanup.run()
    assert all(deleted[table] >= 1 for table in cleanup.TABLES)
    left = {
        r[0]
        for table in cleanup.TABLES
        if table != "whatsapp_events"  # the app cannot read this one
        for r in rows(salon, f"SELECT id FROM {table}")
    }
    with owner_engine.connect() as c:
        left |= set(c.execute(text("SELECT id FROM whatsapp_events")).scalars())
    assert {n for n, rid in ago.items() if rid in left} == {n for n in ago if n.startswith("kept")}
    assert rows(salon, "SELECT 1 FROM outbox_deliveries WHERE event_id = :e", e=ago["gone_dead"]) == []
    assert rows(salon, "SELECT status FROM bookings")[0].status == "confirmed"


def test_cleanup_works_in_batches(salon, owner_engine, monkeypatch):
    with owner_engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO notification_log (tenant_id, job_id, channel, template, recipient, status, created_at) "
                "SELECT :t, gen_random_uuid(), 'email', 'x', 'a@example.com', 'sent', now() - interval '91 days' "
                "FROM generate_series(1, 7)"
            ),
            {"t": salon.tid},
        )
    monkeypatch.setattr(cleanup, "BATCH", 3)
    assert cleanup.run()["notification_log"] == 7


def test_cleanup_runs_once_a_day_and_again_soon_after_a_failure(monkeypatch):
    runs = []
    monkeypatch.setattr(cleanup, "run", lambda: runs.append(1))
    assert (cleanup.run_if_due(), cleanup.run_if_due(), len(runs)) == (True, False, 1)
    assert redis_client().ttl(cleanup.KEY) > 23 * 3600
    redis_client().delete(cleanup.KEY)

    def broken():
        raise RuntimeError("database restarting")

    monkeypatch.setattr(cleanup, "run", broken)
    assert cleanup.run_if_due() is False
    assert 0 < redis_client().ttl(cleanup.KEY) <= 3600
