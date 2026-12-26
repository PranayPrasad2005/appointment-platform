"""What n8n may ask: which messages are due, and "please send this one".

request() is safe to repeat and to run twice at once. The answer for a booking
and kind (or a business and date) is one row in automated_messages, protected by
a unique constraint; every later request reads that row. An accepted message
commits together with its outbox event, so the publisher brings it to the email
worker even if this process, or Redis, dies right after.
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..booking import emails as booking_emails
from ..booking import outbox
from ..booking import service as booking_service
from ..booking.errors import NotFound
from . import rules
from .emails import MessageRequest

DUE_FUNCTIONS = {
    rules.REMINDER: "automation_due_reminders",
    rules.REVIEW_REQUEST: "automation_due_review_requests",
    rules.NO_SHOW: "automation_due_no_shows",
    rules.DAILY_SUMMARY: "automation_due_summaries",
}

ACCEPTED, REFUSED = "accepted", "refused"


@dataclass(frozen=True)
class Answer:
    status: str
    reason: str | None = None
    message_id: uuid.UUID | None = None  # none for a refusal that may change


def due(s: Session, kind: str, limit: int, after: uuid.UUID | None) -> list:
    """Rows of (tenant_id, booking_id or local_date), from every business. s needs no tenant."""
    return s.execute(text(f"SELECT * FROM {DUE_FUNCTIONS[kind]}(:n, :after)"), {"n": limit, "after": after}).all()


def request(
    s: Session,
    tenant_id: uuid.UUID,
    kind: str,
    *,
    now: datetime,
    booking_id: uuid.UUID | None = None,
    local_date: date | None = None,
) -> Answer:
    """Accept or refuse one message, inside tenant_session(tenant_id). NotFound for an unknown
    business or booking, and for a booking of another business: RLS makes them the same."""
    if s.execute(text("SELECT 1 FROM tenants WHERE id = app_current_tenant()")).first() is None:
        raise NotFound
    key = {"kind": kind, "booking_id": booking_id, "local_date": local_date}
    counts = (None, None)
    if kind == rules.DAILY_SUMMARY:
        if stored := _stored(s, key):
            return stored
        business = booking_emails.load_business(s)
        refusal = rules.check_summary(s, local_date, business, now)
        if refusal is None:
            # Counted once and stored: a retry of the email must say exactly the same.
            counts = rules.summary_counts(s, local_date, business, now)
            if counts == (0, 0):
                refusal = rules.Refusal(rules.NOTHING_TO_REPORT)
    else:
        # The booking's row lock makes duplicates, and a change of its status, take turns.
        lock_booking(s, booking_id)
        if stored := _stored(s, key):
            return stored
        booking = booking_service.get_booking(s, booking_id)
        if kind == rules.REVIEW_REQUEST:
            rules.lock_customer(s, booking.customer_id)  # and two bookings of one customer too
        refusal = rules.check_booking(s, kind, booking, booking_emails.load_business(s), now)

    if refusal and not refusal.final:
        return Answer(REFUSED, refusal.reason)
    message_id = s.execute(
        text(
            "INSERT INTO automated_messages (tenant_id, kind, booking_id, local_date, status, reason, bookings_today, not_marked) "
            "VALUES (:t, :kind, :booking_id, :local_date, :status, :reason, :today, :unmarked) "
            "ON CONFLICT DO NOTHING RETURNING id"
        ),
        {
            "t": tenant_id, **key,
            "status": REFUSED if refusal else ACCEPTED, "reason": refusal.reason if refusal else None,
            "today": counts[0], "unmarked": counts[1],
        },
    ).scalar_one_or_none()
    if message_id is None:  # another request for the same summary was a moment earlier
        return _stored(s, key)
    if refusal:
        return Answer(REFUSED, refusal.reason, message_id)
    outbox.add_event(s, tenant_id, outbox.MESSAGE_REQUESTED, message_id, {"message_id": str(message_id), "kind": kind})
    return Answer(ACCEPTED, message_id=message_id)


def _stored(s: Session, key: dict) -> Answer | None:
    row = s.execute(
        text(
            "SELECT status, reason, id AS message_id FROM automated_messages "
            "WHERE kind = :kind AND (booking_id = :booking_id OR local_date = :local_date)"
        ),
        key,
    ).first()
    return Answer(**row._mapping) if row else None


def lock_booking(s: Session, booking_id: uuid.UUID) -> None:
    if s.execute(text("SELECT 1 FROM bookings WHERE id = :b FOR NO KEY UPDATE"), {"b": booking_id}).first() is None:
        raise NotFound("booking not found")


def jobs_for(s: Session, tenant_id: uuid.UUID, message_id: uuid.UUID) -> list[MessageRequest]:
    """One email job per person. A summary goes to every owner, each as a job of their own."""
    kind = s.execute(
        text("SELECT kind FROM automated_messages WHERE id = :id AND status = 'accepted'"), {"id": message_id}
    ).scalar_one_or_none()
    if kind is None:
        return []
    if kind != rules.DAILY_SUMMARY:
        return [MessageRequest(message_id, tenant_id, message_id)]
    return [
        MessageRequest(uuid.uuid5(message_id, str(owner)), tenant_id, message_id, owner)
        for owner in booking_emails.confirmed_owners(s)
    ]
