"""A salon whose bookings produce events, and a provider that behaves like a real one."""
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import text

from app.booking import service
from app.booking.customers import CustomerInput
from app.booking.service import NewBooking
from app.db import tenant_session
from app.email.providers import EmailMessage
from app.email.worker import EmailWorker
from booking_factories import add_hours, add_service, add_staff, link, random_phone

# A Monday 09:00 in Kolkata, at least two weeks ahead of the real clock: the
# database clock decides link expiry and leases, so it cannot be frozen.
_day = datetime.now(UTC).replace(hour=3, minute=30, second=0, microsecond=0) + timedelta(days=14)
NINE = _day + timedelta(days=(7 - _day.weekday()) % 7)


class FakeProvider:
    """Like Resend: one key sends one email, however often it is presented."""

    name = "fake"

    def __init__(self):
        self.calls: list[EmailMessage] = []
        self.inbox: list[EmailMessage] = []  # what people really received
        self.fail_after_accepting: Exception | None = None
        self.fail: Exception | None = None

    def send(self, message):
        self.calls.append(message)
        if self.fail:
            raise self.fail
        if message.idempotency_key not in {m.idempotency_key for m in self.inbox}:
            self.inbox.append(message)
        if self.fail_after_accepting:
            error, self.fail_after_accepting = self.fail_after_accepting, None
            raise error
        return f"fake-{len(self.inbox)}"

    def to(self, address):
        return [m for m in self.inbox if m.to == address]


def make_salon(owner_engine, app_engine, make_tenant, make_user, add_member, verified=True):
    tid = make_tenant("salon")
    owner = make_user()
    add_member(tid, owner, "owner")
    with owner_engine.begin() as c:
        c.execute(
            text("UPDATE tenants SET name = 'Asha Hair', timezone = 'Asia/Kolkata', country_code = 'IN' WHERE id = :t"),
            {"t": tid},
        )
        if verified:
            c.execute(text("UPDATE users SET email_verified_at = now() WHERE id = :u"), {"u": owner})
        email = c.execute(text("SELECT email FROM users WHERE id = :u"), {"u": owner}).scalar_one()
    svc, staff = add_service(app_engine, tid, duration=45), add_staff(app_engine, tid, "Asha")
    link(app_engine, tid, staff, svc)
    add_hours(app_engine, tid, staff, 1, "09:00", "17:00")
    return SimpleNamespace(tid=tid, owner=owner, owner_email=email, service=svc, staff=staff, engine=app_engine)


def book(salon, email="priya@example.com", source="web", hour=0, phone=None, name="Priya", **kw):
    request = NewBooking(
        service_id=salon.service,
        start_at=NINE + timedelta(hours=hour),
        source=source,
        customer=None if "customer_id" in kw else CustomerInput(name=name, phone=phone or random_phone(), email=email),
        **kw,
    )
    with tenant_session(salon.tid, bind=salon.engine) as s:
        return service.create_booking(s, request, now=datetime.now(UTC)).booking


def cancel(salon, booking, by_customer=False, user_id=None, reason=None):
    with tenant_session(salon.tid, bind=salon.engine) as s:
        return service.cancel_booking(
            s, booking.id, now=datetime.now(UTC), by_customer=by_customer, user_id=user_id, reason=reason
        )


def rows(salon, sql, **params):
    with tenant_session(salon.tid, bind=salon.engine) as s:
        return s.execute(text(sql), params).all()


def deliveries(salon):
    return {
        (r.event_type, r.target): r
        for r in rows(
            salon,
            "SELECT e.event_type, d.* FROM outbox_deliveries d JOIN outbox_events e ON e.id = d.event_id",
        )
    }


def log_of(salon):
    return rows(salon, "SELECT * FROM notification_log ORDER BY created_at, job_id")


def worker(provider, **kw):
    return EmailWorker(provider, jitter=lambda a, b: 1.0, **kw)


def drain(w):
    """Run the worker until its queue is empty; what happened to each job, in order."""
    outcomes = []
    while (outcome := w.run_once(timeout=0.01)) is not None:
        outcomes.append(outcome)
    return outcomes


def queued(client, queue="queue:email"):
    return [json.loads(j) for j in reversed(client.lrange(queue, 0, -1))]
