"""Write booking events to outbox_events, inside the caller's transaction.

The event row commits or rolls back with the booking change it describes, so
Phase 4's publisher can never announce a booking that does not exist, nor miss
one that does. Payloads hold ids, times and statuses only: no names, phones or
emails, so the outbox never becomes a second copy of personal data. The row id
is the event id consumers use to ignore duplicates.
"""
import json
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

BOOKING_CREATED = "booking.created"
BOOKING_CANCELLED = "booking.cancelled"
BOOKING_COMPLETED = "booking.completed"  # Phase 4: review request
BOOKING_NO_SHOW = "booking.no_show"  # Phase 4: no-show follow-up
# Team changes (app/team). Same rule: ids and roles, never the email address.
MEMBER_INVITED = "member.invited"
MEMBER_JOINED = "member.joined"
MEMBER_REMOVED = "member.removed"  # payload "reason": removed or left
STATUS_EVENTS = {"completed": BOOKING_COMPLETED, "no_show": BOOKING_NO_SHOW}


def booking_payload(view) -> dict:
    return {
        "booking_id": str(view.id),
        "service_id": str(view.service_id),
        "staff_id": str(view.staff_id),
        "customer_id": str(view.customer_id),
        "start_at": view.start_at.isoformat(),
        "end_at": view.end_at.isoformat(),
        "status": view.status,
        "source": view.source,
        "cancelled_by": view.cancelled_by,
    }


def add_event(s: Session, tenant_id: uuid.UUID, event_type: str, aggregate_id: uuid.UUID, payload: dict) -> uuid.UUID:
    return s.execute(
        text(
            "INSERT INTO outbox_events (tenant_id, event_type, aggregate_id, payload) "
            "VALUES (:t, :type, :agg, CAST(:payload AS jsonb)) RETURNING id"
        ),
        {"t": tenant_id, "type": event_type, "agg": aggregate_id, "payload": json.dumps(payload)},
    ).scalar_one()
