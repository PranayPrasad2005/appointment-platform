"""What delivering an event to each target means. One function per target.

A function returns when the target has the event, and raises if it could not
take it; the publisher then tries that target again later. It may run twice for
one delivery (a crash after it, before the publisher noted the result), so it
must be safe to repeat: here the job ids come from the delivery's id, and the
email worker never handles one id twice.
"""
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from ..automation import service as automation
from ..booking import emails, outbox
from ..db import tenant_session
from ..email.jobs import AUTOMATION_EMAIL, BOOKING_EMAIL
from ..queue import EMAIL_QUEUE, WHATSAPP_QUEUE, enqueue_all


@dataclass(frozen=True)
class Delivery:
    """One claimed outbox_deliveries row, as outbox_claim returns it."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    event_id: uuid.UUID
    target: str
    event_type: str
    aggregate_id: uuid.UUID
    attempts: int
    claim_token: uuid.UUID


def _request(delivery: Delivery, job_id: uuid.UUID, audience: str, user_id: uuid.UUID | None = None):
    return emails.EmailRequest(job_id, delivery.tenant_id, delivery.aggregate_id, delivery.event_type, audience, user_id)


def _queue(requests: list[emails.EmailRequest]) -> None:
    enqueue_all(EMAIL_QUEUE, BOOKING_EMAIL, [(r.id, r.payload()) for r in requests])


def email_customer(delivery: Delivery) -> None:
    _queue([_request(delivery, delivery.id, emails.CUSTOMER)])


def email_owners(delivery: Delivery) -> None:
    """One job per owner, so one owner's bad address never delays or repeats another's email."""
    with tenant_session(delivery.tenant_id) as s:
        owners = emails.owners_to_notify(s)
    _queue([_request(delivery, uuid.uuid5(delivery.id, str(owner)), emails.OWNER, owner) for owner in owners])


def email_automation(delivery: Delivery) -> None:
    """An accepted automated message (aggregate_id). Job ids come from the message's id, which is
    as unique as the delivery's: a message has exactly one event."""
    with tenant_session(delivery.tenant_id) as s:
        requests = automation.jobs_for(s, delivery.tenant_id, delivery.aggregate_id)
    enqueue_all(EMAIL_QUEUE, AUTOMATION_EMAIL, [(r.id, r.payload()) for r in requests])


def whatsapp_send(delivery: Delivery) -> None:
    """A queued WhatsApp message (aggregate_id), which is also the job's id. The sender looks at the
    message's own status, so a second job for it does nothing."""
    job = (delivery.aggregate_id, {"tenant_id": str(delivery.tenant_id)})
    enqueue_all(WHATSAPP_QUEUE, "whatsapp_message", [job])


TARGETS: dict[str, Callable[[Delivery], None]] = {
    outbox.EMAIL_CUSTOMER: email_customer,
    outbox.EMAIL_OWNERS: email_owners,
    outbox.EMAIL_AUTOMATION: email_automation,
    outbox.WHATSAPP_SEND: whatsapp_send,
}
