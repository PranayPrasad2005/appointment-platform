"""Visits at any moment, and what the internal API and the email worker do with them."""
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.automation import service
from app.db import tenant_session
from app.publisher.publisher import Publisher
from booking_factories import add_booking, add_customer
from outbox_helpers import drain, worker

PRIYA = "priya@example.com"
H, D = timedelta(hours=1), timedelta(days=1)


def zone_where_it_is(hour: int) -> str:
    """A fixed-offset zone whose clock now shows this hour: the due lists use the database's clock."""
    offset = (hour - datetime.now(UTC).hour + 12) % 24 - 12
    return "Etc/GMT" if offset == 0 else f"Etc/GMT{-offset:+d}"


def at(zone: str, *ymdhm) -> datetime:
    return datetime(*ymdhm, tzinfo=ZoneInfo(zone)).astimezone(UTC)


def set_up(owner_engine, salon, **columns):
    with owner_engine.begin() as c:
        assignments = ", ".join(f"{k} = :{k}" for k in columns)
        c.execute(text(f"UPDATE tenants SET {assignments} WHERE id = :t"), {**columns, "t": salon.tid})


def visit(owner_engine, salon, start, *, status="confirmed", marked=None, created=None, email=PRIYA, customer=None, **columns):
    """A booking of its own customer (unless given), as if made and marked at these times."""
    customer = customer or add_customer(salon.engine, salon.tid)
    booking = add_booking(salon.engine, salon.tid, salon.staff, salon.service, customer, start, 45)
    values = {
        "status": status, "status_changed_at": marked, "created_at": created or start - 10 * D,
        "contact_email": email, **columns,
    }
    with owner_engine.begin() as c:
        c.execute(
            text(f"UPDATE bookings SET {', '.join(f'{k} = :{k}' for k in values)} WHERE id = :id"), {**values, "id": booking}
        )
    return booking


def ask(salon, kind, subject, now=None):
    """What POST /internal/automation/messages does. subject: a booking id, or a date for a summary."""
    key = {"local_date": subject} if kind == "daily_summary" else {"booking_id": subject}
    with tenant_session(salon.tid, bind=salon.engine) as s:
        return service.request(s, salon.tid, kind, now=now or datetime.now(UTC), **key)


def deliver(provider, now=None):
    while Publisher().run_once():
        pass
    clock = {"clock": lambda: now.timestamp()} if now else {}
    return drain(worker(provider, **clock))
