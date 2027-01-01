"""Intake worker: turns stored webhook events into contacts, messages and statuses.

Run it with:  python -m app.whatsapp.intake      (any number of them)

An event is claimed like an outbox delivery: a lease, a claim token, a growing pause after
a failure, dead after MAX_ATTEMPTS. Each message or status in it is a transaction of its
own, so one that fails does not hold up the rest. After a failure the whole event runs
again, which is harmless: a message is stored once per id of Meta's, and a status only
moves forward. The same makes repeated and late events harmless.

The number that received a message decides the business. From there on everything runs
under that business's row-level security. An event for a number nobody has (Meta's sample
events too), or of a kind we do not know, is "ignored" and deleted after a day.

Logs hold our own ids, times and codes only: no phone number, user id or text, and none of
Meta's message ids, which contain the phone number.
"""
import logging
import signal
import sys
import time
import uuid
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import settings
from ..db import scoped_session, set_tenant
from ..publisher.publisher import backoff_seconds
from . import contacts, events
from .payloads import WRITTEN, IdentityChange, Item, Message, Status, parse
from .replies import WINDOW, reply_with_link

log = logging.getLogger(__name__)

BATCH = 10
LEASE = 300  # seconds: one event can hold 1000 messages
IDLE = 1.0
MAX_ATTEMPTS = 10  # about 4 hours

# How far a message of ours has come. A status never moves it back. A late "sent" does not replace
# "failed" (Meta's rule), but news that it was delivered does. "delivered" may be left out before "read".
RANK = {"queued": 0, "cancelled": 0, "sending": 1, "unknown": 1, "accepted": 2, "sent": 3, "failed": 4, "delivered": 5, "read": 6}
REPORTED = ("sent", "failed", "delivered", "read")


def handle(item: Item) -> bool:
    """One message, status or change of identity, in one transaction. False: nothing of ours."""
    now = datetime.now(UTC)
    with scoped_session() as s:
        number = s.execute(text("SELECT * FROM whatsapp_tenant_for_number(:n)"), {"n": item.number}).first()
        if number is None:
            return False
        set_tenant(s, number.tenant_id)
        if isinstance(item, Status):
            return apply_status(s, item)
        # Written before this business had the number: not meant for it.
        if item.at < number.assigned_at:
            return False
        contacts.lock(s, number.tenant_id)
        if isinstance(item, IdentityChange):
            return contacts.change_identity(s, number.tenant_id, item)
        receive(s, number.tenant_id, number.number_id, item, now)
        return True


def receive(s: Session, tenant_id: uuid.UUID, number_id: uuid.UUID, m: Message, now: datetime) -> None:
    contact = contacts.resolve(s, tenant_id, m.user_id, m.phone)
    key = {"t": tenant_id, "n": number_id, "c": contact}
    s.execute(
        text(
            "INSERT INTO conversations (tenant_id, number_id, contact_id) VALUES (:t, :n, :c) "
            "ON CONFLICT ON CONSTRAINT conversations_one DO NOTHING"
        ),
        key,
    )
    conversation = s.execute(text("SELECT id FROM conversations WHERE contact_id = :c AND number_id = :n"), key).scalar_one()
    message = s.execute(
        text(
            "INSERT INTO messages (tenant_id, conversation_id, direction, provider_message_id, type, body, status, event_at) "
            "VALUES (:t, :conversation, 'in', :pid, :type, :body, 'received', :at) "
            "ON CONFLICT ON CONSTRAINT messages_provider_id DO NOTHING RETURNING id"
        ),
        {"t": tenant_id, "conversation": conversation, "pid": m.provider_id, "type": m.type, "body": m.text, "at": m.at},
    ).scalar_one_or_none()
    if message is None:
        return  # received before
    log.info("message %s received (%s), conversation %s", message, m.type, conversation)
    if m.type not in WRITTEN:
        return
    s.execute(
        text(
            "UPDATE conversations SET window_expires_at = greatest(window_expires_at, :expires), "
            "last_inbound_at = greatest(last_inbound_at, :at), updated_at = now() WHERE id = :id"
        ),
        {"expires": m.at + WINDOW, "at": m.at, "id": conversation},
    )
    if reply := reply_with_link(s, tenant_id, conversation, now):
        log.info("reply %s queued, conversation %s", reply, conversation)


def apply_status(s: Session, status: Status) -> bool:
    """What Meta reports about a message of ours. Found by our own id, which went along with it,
    even if we never learned Meta's; else by Meta's id. Never guessed from the person or the time."""
    if status.status not in REPORTED:
        return False
    row = None
    for column, value in (("id", status.message_id), ("provider_message_id", status.provider_id)):
        if row is None and value is not None:
            row = s.execute(
                text(f"SELECT * FROM messages WHERE {column} = :v AND direction = 'out' FOR UPDATE"), {"v": value}
            ).first()
    if row is None:
        return False
    if row.provider_message_id not in (None, status.provider_id):
        log.warning("message %s: a status for another message of Meta's, ignored", row.id)
        return False
    forward = RANK[status.status] > RANK[row.status]
    s.execute(
        text(
            "UPDATE messages SET provider_message_id = :pid, pricing_category = coalesce(:category, pricing_category), "
            "pricing_type = coalesce(:price_type, pricing_type), status = :status, error = :error, status_at = :at, "
            "updated_at = now() WHERE id = :id"
        ),
        {
            "id": row.id, "pid": status.provider_id, "category": status.pricing_category, "price_type": status.pricing_type,
            "status": status.status if forward else row.status,
            "at": status.at if forward else row.status_at,
            "error": (str(status.error_code) if status.status == "failed" else None) if forward else row.error,
        },
    )
    if forward:
        log.info("message %s: %s -> %s%s", row.id, row.status, status.status,
                 f" (error {status.error_code})" if status.error_code else "")
    return True


class Intake:
    def __init__(self, lease: int = LEASE):
        self.lease = lease
        self._stopping = False

    def run_once(self) -> int:
        """Claim and handle one batch. Returns how many events were claimed."""
        batch = events.claim(BATCH, self.lease)
        for event in batch:
            self.process(event)
        return len(batch)

    def process(self, event: events.Event) -> str:
        """Returns done, ignored, retry or dead."""
        if event.attempts > MAX_ATTEMPTS:  # the last attempt never reported back
            return self._failed(event, "the worker stopped during the last attempt")
        handled, error = 0, None
        for item in parse(event.body):
            try:
                handled += handle(item)
            except Exception as exc:
                error = events.describe(exc)
        if error:
            return self._failed(event, error)
        status = "done" if handled else "ignored"
        events.finish(event, status)
        log.info("webhook event %s %s", event.id, status)
        return status

    @staticmethod
    def _failed(event: events.Event, error: str) -> str:
        if event.attempts >= MAX_ATTEMPTS:
            events.finish(event, "dead", error)
            log.error("webhook event %s is dead after %d attempts: %s", event.id, MAX_ATTEMPTS, error)
            return "dead"
        delay = backoff_seconds(event.attempts)
        events.finish(event, "pending", error, delay)
        log.warning("webhook event %s failed (attempt %d), next in %.0f s: %s", event.id, event.attempts, delay, error)
        return "retry"

    def run_forever(self) -> None:
        signal.signal(signal.SIGINT, self.stop)
        signal.signal(signal.SIGTERM, self.stop)
        log.info("WhatsApp intake started")
        while not self._stopping:
            try:
                if self.run_once() < BATCH:
                    time.sleep(IDLE)
            except Exception as exc:
                log.error("database unavailable, trying again in 5 s: %s", events.describe(exc))
                time.sleep(5)
        log.info("WhatsApp intake stopped")

    def stop(self, *_) -> None:
        self._stopping = True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not settings.whatsapp_enabled:
        sys.exit("WhatsApp is off: set WHATSAPP_ENABLED=true (SETUP.md 9m)")
    Intake().run_forever()


if __name__ == "__main__":
    main()
