"""Emails to the operator (OPERATOR_EMAIL) when the automation or WhatsApp is in trouble.

Two alarms for the automation, because each is blind where the other sees:

- workflow_failed: n8n's error workflow reports a failed run (POST /alerts). At once,
  but only while n8n runs and its credential works.
- Watch, the dead man's switch: the publisher looks once a minute for a due list that
  nobody has read for too long. Works when n8n is down, or its credential is wrong.

A third one, whatsapp_token_rejected, comes from the WhatsApp sender.

All need the database, Redis, the email worker and the email provider. If one of
those is down, nobody is told: that takes monitoring from outside (Phase 8).

One email per event, however often a job is queued: the job id is the alarm's id, the
job holds the finished content, the email worker keeps a "sent" marker per job id in
Redis for 7 days (email:done:<id>), and the id is the provider's idempotency key.
"""
import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import text

from ..config import settings
from ..db import scoped_session
from ..email.jobs import OPERATOR_EMAIL
from ..queue import EMAIL_QUEUE, enqueue_all, enqueue_once

log = logging.getLogger(__name__)

ALERT_EVERY = 3600  # seconds, per workflow
CHECK_EVERY = 60
EDITOR = "http://localhost:5678"  # always: published on the server's loopback only, reached through a tunnel
TEMPLATES = {"silent": "automation_silent", "recovered": "automation_recovered"}


def workflow_failed(kind: str, workflow_id: str, execution_id: str | None) -> bool:
    """Queue an alert, unless this workflow had one in the last hour. Returns whether it was queued."""
    address = f"{EDITOR}/workflow/{workflow_id}"
    context = {
        "kind": kind,
        "workflow_id": workflow_id,
        "execution_id": execution_id or "none (it failed before it started)",
        "execution_url": f"{address}/executions/{execution_id}" if execution_id else address,
    }
    # The limit is set and the job pushed in one step: never the one without the other.
    return enqueue_once(
        f"operator-alert:{workflow_id}", ALERT_EVERY, EMAIL_QUEUE, OPERATOR_EMAIL,
        {"template": "workflow_failed", "context": context},
    )


def whatsapp_token_rejected(number_id: uuid.UUID, code: int) -> bool:
    """Meta refuses the access token of a WhatsApp number (our record's id): nothing can be sent
    until it is replaced. At most one email an hour per number."""
    return enqueue_once(
        f"operator-alert:whatsapp-token:{number_id}", ALERT_EVERY, EMAIL_QUEUE, OPERATOR_EMAIL,
        {"template": "whatsapp_token_rejected", "context": {
            "number_id": str(number_id), "code": str(code), "at": f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC"}},
    )


class Watch:
    """Runs inside every publisher; any number of them raise each alarm once (see migration 0016)."""

    def __init__(self, grace_minutes: float | None = None, clock: Callable[[], float] = time.monotonic):
        minutes = settings.silence_alarm_grace_minutes if grace_minutes is None else grace_minutes
        self.clock = clock
        # After a full restart n8n needs a moment to poll again: until then silence proves nothing.
        self.report_silence_from = clock() + minutes * 60
        self.next_check = clock()

    def check_if_due(self) -> None:
        if self.clock() < self.next_check:
            return
        self.next_check = self.clock() + CHECK_EVERY
        try:
            self.check()
        except Exception:  # never stops the publisher from delivering
            log.exception("automation watch failed, trying again in %d s", CHECK_EVERY)

    def check(self) -> int:
        """Raise what is new, then queue every alarm not queued yet. Returns how many were queued."""
        with scoped_session() as s:
            s.execute(text("SELECT automation_raise_alarms(:silence)"), {"silence": self.clock() >= self.report_silence_from})
        with scoped_session() as s:
            alarms = s.execute(text("SELECT * FROM automation_pending_alarms()")).all()
        for alarm in alarms:
            self._queue(alarm)
        return len(alarms)

    @staticmethod
    def _queue(alarm) -> None:
        job = {"template": TEMPLATES[alarm.event], "context": {"kinds": "\n".join(_line(k) for k in alarm.kinds)}}
        enqueue_all(EMAIL_QUEUE, OPERATOR_EMAIL, [(alarm.id, job)])
        # A crash here queues the same job again a minute later; the worker skips the second one.
        with scoped_session() as s:
            s.execute(text("SELECT automation_alarm_queued(:id)"), {"id": alarm.id})
        log.log(
            logging.ERROR if alarm.event == "silent" else logging.INFO,
            "automation %s: %s (alarm %s)", alarm.event, ", ".join(k["kind"] for k in alarm.kinds), alarm.id,
        )


def _line(entry: dict) -> str:
    line = f"{entry['kind']}: last polled {_utc(entry['since'])}"
    return f"{line}, polled again {_utc(entry['back'])}" if "back" in entry else line


def _utc(value: str) -> str:
    return datetime.fromisoformat(value).astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def record_poll(s, kind: str) -> None:
    s.execute(text("SELECT automation_record_poll(:kind)"), {"kind": kind})
