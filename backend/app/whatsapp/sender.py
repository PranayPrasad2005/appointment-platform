"""WhatsApp sender: takes jobs from queue:whatsapp and sends the messages.

Run it with:  python -m app.whatsapp.sender      (one at a time: it holds a Redis lock)

The publisher queues a job with ids only; the message, its text and its state are in the
database. Right before sending, everything that can have changed is checked again: the
number still belongs to this business, the 24-hour window is open, the booking page is on,
and 6 seconds have passed since the last message to this person.

"sending" is committed before Meta is called. So a message found in that state later was
being sent when the sender died, and may have arrived:

    200               accepted   Meta has it; sent, delivered and read come by webhook
    not sent          queued     tried again until the window closes
    refused           failed
    nobody knows      unknown    never sent again; the status webhook settles it (intake.py)
"""
import json
import logging
import sys
import uuid
from datetime import UTC, datetime

import redis
from sqlalchemy import text

from ..automation import alarms
from ..config import settings
from ..db import tenant_session
from ..queue import WHATSAPP_QUEUE
from ..queue_worker import QueueWorker, backoff_seconds
from .credentials import token_for
from .events import describe
from .providers import (
    TOKEN_REJECTED,
    TOO_FAST_FOR_THIS_PERSON,
    NotSent,
    OutgoingText,
    Refused,
    Unknown,
    WhatsAppProvider,
    provider_from_settings,
)
from .replies import WINDOW_MARGIN

log = logging.getLogger(__name__)

PAIR_EVERY = 6  # seconds between two messages to one person: Meta's pair rate limit
PAIR_PREFIX = "whatsapp:pair:"  # + the contact's id
LONGEST_WAIT = 600  # seconds between two tries: the window is only 24 hours
MAX_DATABASE_FAILURES = 50  # then the job goes to the dead list; the message stays "queued"


class Sender(QueueWorker):
    title = "WhatsApp sender"
    queue = WHATSAPP_QUEUE
    processing = "queue:whatsapp:processing"
    delayed = "queue:whatsapp:delayed"
    dead = "queue:whatsapp:dead"
    lock_key = "lock:whatsapp-sender"

    def __init__(self, provider: WhatsAppProvider, client: redis.Redis | None = None, **options):
        super().__init__(client, **options)
        self.provider = provider

    def process(self, raw: str) -> str:
        """Returns accepted, retry, failed, unknown, cancelled, waiting, skipped or dead."""
        try:
            job = json.loads(raw)
            message_id, tenant_id = uuid.UUID(job["id"]), uuid.UUID(job["payload"]["tenant_id"])
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            self.r.lpush(self.dead, json.dumps({"id": None, "error": f"malformed job: {type(exc).__name__}"}))
            log.error("malformed WhatsApp job: %s", type(exc).__name__)
            return "dead"
        try:
            return self._send(job, tenant_id, message_id)
        except Exception as exc:
            # Before sending: nothing happened yet. After it: the message is still "sending", so the
            # next look makes it "unknown" and sends nothing.
            failures = job.get("attempts", 0) + 1
            if failures > MAX_DATABASE_FAILURES:
                self.r.lpush(self.dead, json.dumps({"id": job["id"], "error": describe(exc)}))
                log.error("WhatsApp message %s given up: %s", message_id, describe(exc))
                return "dead"
            delay = min(LONGEST_WAIT, backoff_seconds(failures, self.jitter))
            self.later({**job, "attempts": failures}, self.clock() + delay)
            log.error("WhatsApp message %s: %s, trying again in %.0f s", message_id, describe(exc), delay)
            return "retry"

    def _send(self, job: dict, tenant_id: uuid.UUID, message_id: uuid.UUID) -> str:
        now = datetime.fromtimestamp(self.clock(), UTC)
        with tenant_session(tenant_id) as s:
            m = s.execute(
                text(
                    # A contact whose id changed after the reply was queued: send to the new one.
                    "SELECT m.status, m.body, m.attempts, c.window_expires_at, n.id AS number_id, n.phone_number_id, "
                    "n.released_at, p.id AS contact_id, p.phone, p.user_id, t.public_booking_enabled "
                    "FROM messages m JOIN conversations c ON c.id = m.conversation_id "
                    "JOIN whatsapp_numbers n ON n.id = c.number_id JOIN tenants t ON t.id = m.tenant_id "
                    "JOIN whatsapp_contacts o ON o.id = c.contact_id "
                    "JOIN whatsapp_contacts p ON p.id = coalesce(o.replaced_by, o.id) "
                    "WHERE m.id = :id AND m.direction = 'out' FOR UPDATE OF m"
                ),
                {"id": message_id},
            ).first()
            if m is None or m.status not in ("queued", "sending"):
                return "skipped"
            if m.status == "sending":
                return self._settle(s, message_id, "unknown", "stopped while sending")
            if reason := self._obstacle(m, now):
                return self._settle(s, message_id, "cancelled", reason)
            pause = self.r.pttl(PAIR_PREFIX + str(m.contact_id))
            if pause <= 0:
                s.execute(
                    text(
                        "UPDATE messages SET status = 'sending', attempts = attempts + 1, error = NULL, "
                        "first_attempt_at = coalesce(first_attempt_at, :now), updated_at = now() WHERE id = :id"
                    ),
                    {"id": message_id, "now": now},
                )
        if pause > 0:  # not a failure, and not counted
            self.later(job, self.clock() + pause / 1000)
            return "waiting"

        # Committed: from here on the message counts as sent until we know better.
        self.r.set(PAIR_PREFIX + str(m.contact_id), "1", ex=PAIR_EVERY)
        message = OutgoingText(message_id, m.phone_number_id, m.phone, m.user_id, m.body)
        try:
            provider_id = self.provider.send(message, token_for(tenant_id, m.number_id))
        except NotSent as exc:
            return self._try_again(job, tenant_id, message_id, m, exc)
        except Refused as exc:
            outcome, reason, provider_id = "failed", exc.reason, None
        except Unknown as exc:
            outcome, reason, provider_id = "unknown", exc.reason, None
        except Exception as exc:  # a bug: nobody knows how far it got
            outcome, reason, provider_id = "unknown", type(exc).__name__, None
        else:
            outcome, reason = "accepted", None
        with tenant_session(tenant_id) as s:
            return self._settle(s, message_id, outcome, reason, provider_id)

    @staticmethod
    def _obstacle(m, now: datetime) -> str | None:
        if m.released_at:
            return "number released"
        if m.window_expires_at is None or m.window_expires_at - WINDOW_MARGIN <= now:
            return "window closed"
        if not m.public_booking_enabled:  # the only message there is holds the link to that page
            return "booking page off"
        return "no address" if m.phone is None and m.user_id is None else None

    @staticmethod
    def _settle(s, message_id: uuid.UUID, status: str, reason: str | None, provider_id: str | None = None) -> str:
        """Write down what came of it, unless a status webhook was faster and knows more."""
        ours = s.execute(
            text(
                "UPDATE messages SET status = CASE WHEN status IN ('queued', 'sending') THEN :status ELSE status END, "
                "error = CASE WHEN status IN ('queued', 'sending') THEN :reason ELSE error END, "
                "provider_message_id = coalesce(provider_message_id, :pid), updated_at = now() "
                "WHERE id = :id RETURNING status"
            ),
            {"id": message_id, "status": status, "reason": reason, "pid": provider_id},
        ).scalar_one()
        level = logging.INFO if status in ("accepted", "cancelled") else logging.WARNING
        log.log(level, "WhatsApp message %s: %s%s", message_id, ours, f" ({reason})" if reason else "")
        return status

    def _try_again(self, job: dict, tenant_id: uuid.UUID, message_id: uuid.UUID, m, exc: NotSent) -> str:
        attempt = m.attempts + 1
        if exc.code == TOO_FAST_FOR_THIS_PERSON:
            delay = 4 ** min(attempt - 1, 10)  # Meta's advice: 1 s, 4 s, 16 s, ...
        else:
            delay = backoff_seconds(attempt, self.jitter)
        delay = min(LONGEST_WAIT, delay)
        with tenant_session(tenant_id) as s:
            waiting = s.execute(
                text(
                    "UPDATE messages SET status = 'queued', error = :reason, updated_at = now() "
                    "WHERE id = :id AND status = 'sending' RETURNING id"
                ),
                {"id": message_id, "reason": exc.reason},
            ).first()
        if waiting is None:
            return "skipped"
        self.later(job, self.clock() + delay)
        if exc.code == TOKEN_REJECTED:
            log.error("Meta refuses the access token of WhatsApp number %s", m.number_id)
            alarms.whatsapp_token_rejected(m.number_id, exc.code)
        log.warning("WhatsApp message %s not sent (attempt %d, %s), next in %.0f s", message_id, attempt, exc.reason, delay)
        return "retry"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not settings.whatsapp_enabled:
        sys.exit("WhatsApp is off: set WHATSAPP_ENABLED=true (SETUP.md 9m)")
    sys.exit(Sender(provider_from_settings()).run_forever())


if __name__ == "__main__":
    main()
