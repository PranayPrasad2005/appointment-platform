"""Write booking events to outbox_events, inside the caller's transaction.

The event row commits or rolls back with the booking change it describes, so
the publisher (app/publisher) can never announce a booking that does not exist, nor miss
one that does. One outbox_deliveries row per target is written with it: that row, not the event,
is what the publisher works on, so an event without rows is never delivered. Payloads hold ids, times and statuses only: no names, phones or
emails, so the outbox never becomes a second copy of personal data. The row id
is the event id consumers use to ignore duplicates.
"""
import json
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

BOOKING_CREATED = "booking.created"
BOOKING_CANCELLED = "booking.cancelled"
BOOKING_COMPLETED = "booking.completed"
BOOKING_NO_SHOW = "booking.no_show"
# Team changes (app/team). Same rule: ids and roles, never the email address.
MEMBER_INVITED = "member.invited"
MEMBER_JOINED = "member.joined"
MEMBER_REMOVED = "member.removed"  # payload "reason": removed or left
# n8n asked for an automated message and it was accepted (app/automation). aggregate_id is the message.
MESSAGE_REQUESTED = "message.requested"
# A WhatsApp message waits to be sent (app/whatsapp). aggregate_id is the message.
WHATSAPP_QUEUED = "whatsapp.message_queued"
STATUS_EVENTS = {"completed": BOOKING_COMPLETED, "no_show": BOOKING_NO_SHOW}


# Who hears about an event. A new target also needs its name in the CHECK on
# outbox_deliveries and a function in app/publisher/targets.py.
EMAIL_CUSTOMER = "email.customer"
EMAIL_OWNERS = "email.owners"
EMAIL_AUTOMATION = "email.automation"
WHATSAPP_SEND = "whatsapp.send"


def targets_for(event_type: str, payload: dict) -> list[str]:
    """Customers hear about every booking made or cancelled; owners about online activity."""
    if event_type == MESSAGE_REQUESTED:
        return [EMAIL_AUTOMATION]
    if event_type == WHATSAPP_QUEUED:
        return [WHATSAPP_SEND]
    if event_type not in (BOOKING_CREATED, BOOKING_CANCELLED):
        return []
    online = payload["source"] == "web" or payload["cancelled_by"] == "customer"
    return [EMAIL_CUSTOMER, EMAIL_OWNERS] if online else [EMAIL_CUSTOMER]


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
    event_id = s.execute(
        text(
            "INSERT INTO outbox_events (tenant_id, event_type, aggregate_id, payload) "
            "VALUES (:t, :type, :agg, CAST(:payload AS jsonb)) RETURNING id"
        ),
        {"t": tenant_id, "type": event_type, "agg": aggregate_id, "payload": json.dumps(payload)},
    ).scalar_one()
    for target in targets_for(event_type, payload):
        s.execute(
            text("INSERT INTO outbox_deliveries (tenant_id, event_id, target) VALUES (:t, :e, :target)"),
            {"t": tenant_id, "e": event_id, "target": target},
        )
    return event_id
