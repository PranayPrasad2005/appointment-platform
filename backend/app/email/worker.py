"""Email worker: takes jobs from the Redis queue and sends them.

Run it with:  python -m app.email.worker

How a job moves (all Redis keys):
  queue:email             waiting jobs. The API pushes on the left; the worker takes from the right (oldest first).
  queue:email:processing  the job being sent. It is moved here atomically (BLMOVE) and removed when
                          handled, so a crash mid-send leaves it here, and the next start puts it back.
  queue:email:delayed     failed jobs waiting for their retry time (a sorted set scored by due time).
  queue:email:dead        jobs that will not be retried: permanent errors, bad jobs, or 5 failed attempts.
  email:done:<job id>     marks a job as handled (kept 7 days), so a job delivered twice runs once.

Job kinds: "email" (render a template and send it), "booking_email" (check the
booking again, then render and send; see booking/emails.py), "automation_email" (the
same for reminders, follow-ups and summaries; automation/emails.py; it may also wait
in the delayed set for the end of quiet hours), "operator_email" (an alarm for
OPERATOR_EMAIL; automation/alarms.py) and "password_reset_requested"
(look up the address; for an account, create a reset token and queue a
reset_password email; for no account, do nothing).
  lock:email-worker       held by the one running worker (WorkerLock in queue_worker.py).

The job id is also sent to the provider as an idempotency key, which covers the
gap between "provider accepted it" and "worker marked it done". Providers forget
keys after 24 hours, so a booking email also records its first attempt before
the provider is called, and is not tried again 23 hours after that.

Every outcome (sent, retrying, dead) is recorded, under RLS like everything
else: in auth_email_log as the user the email concerns (payload "user_id"), or
in notification_log as the business that sent it (payload "tenant_id").

Single worker until Phase 8: recovery on start re-queues everything in
queue:email:processing, which is only safe if no other worker is mid-send.
The lock enforces that. To scale, move to Redis Streams consumer groups.
"""
import json
import logging
import sys
import uuid
from datetime import UTC, datetime

import redis
from sqlalchemy import text

from ..auth import service as auth_service
from ..automation import emails as automation_emails
from ..booking import emails as booking_emails
from ..config import settings
from ..db import tenant_session, user_session
from ..queue import EMAIL_QUEUE
from ..queue_worker import QueueWorker, backoff_seconds
from .jobs import AUTOMATION_EMAIL, BOOKING_EMAIL, OPERATOR_EMAIL, PASSWORD_RESET_REQUESTED, queue_reset_email
from .providers import (
    AlreadyAcceptedError,
    EmailMessage,
    EmailProvider,
    PermanentEmailError,
    TransientEmailError,
    provider_from_settings,
)
from .render import TemplateError, render

log = logging.getLogger(__name__)

PROCESSING = "queue:email:processing"
DELAYED = "queue:email:delayed"
DEAD = "queue:email:dead"
DONE_PREFIX = "email:done:"
DONE_TTL = 7 * 24 * 3600
LOCK_KEY = "lock:email-worker"

MAX_ATTEMPTS = 5


class EmailWorker(QueueWorker):
    title = "email worker"
    queue, processing, delayed, lock_key = EMAIL_QUEUE, PROCESSING, DELAYED, LOCK_KEY

    def __init__(self, provider: EmailProvider, client: redis.Redis | None = None, **options):
        super().__init__(client, **options)
        self.provider = provider

    # --- one job --------------------------------------------------------------

    def process(self, raw: str) -> str:
        """Handle one raw job: sent, skipped, waiting, retry, dead, queued_reset or no_account."""
        try:
            kind = json.loads(raw).get("kind")
        except (ValueError, AttributeError) as exc:
            return self._dead({}, f"malformed job: {exc!r}")
        if kind == PASSWORD_RESET_REQUESTED:
            return self._reset_requested(raw)
        if kind == BOOKING_EMAIL:
            return self._checked_email(raw, booking_emails.EmailRequest, booking_emails.prepare)
        if kind == AUTOMATION_EMAIL:
            return self._checked_email(raw, automation_emails.MessageRequest, automation_emails.prepare)
        if kind == OPERATOR_EMAIL:
            return self._operator_email(raw)
        return self._send_email(raw)

    def _reset_requested(self, raw: str) -> str:
        """Look the address up; for an account, create a reset token and queue the reset email.

        The reset email is an ordinary email job, so it gets the same retries,
        dead-lettering and auth_email_log row as every other email.
        """
        try:
            job = json.loads(raw)
            job_id, email = job["id"], job["payload"]["email"]
        except (ValueError, KeyError, TypeError) as exc:
            return self._dead({}, f"malformed job: {exc!r}")
        if self.r.exists(DONE_PREFIX + job_id):
            return "skipped"
        try:
            started = auth_service.start_recovery(email)
            if started is not None:
                user_id, token = started
                queue_reset_email(user_id, email, token)
        except Exception as exc:  # database or Redis trouble: retry like a failed send
            log.exception("password reset request %s failed", job_id)
            return self._retry_or_dead(job, repr(exc))
        outcome = "queued_reset" if started is not None else "no_account"
        self.r.set(DONE_PREFIX + job_id, outcome, ex=DONE_TTL)
        # The outcome is not logged with the address: logs must not say which emails have accounts.
        log.info("password reset request %s handled", job_id)
        return outcome

    def _checked_email(self, raw: str, request_type, prepare) -> str:
        """Decide now whether the email is still right, then send it like any other."""
        try:
            job = json.loads(raw)
            request = request_type.from_job(job)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            return self._dead({}, f"malformed job: {exc!r}")
        done = DONE_PREFIX + job["id"]
        if self.r.exists(done):
            log.info("%s %s already handled, skipping", job["kind"], job["id"])
            return "skipped"
        try:
            with tenant_session(request.tenant_id) as s:
                decision = prepare(s, request, datetime.fromtimestamp(self.clock(), UTC))
        except Exception as exc:  # database trouble: nothing was sent, try again
            log.exception("could not prepare %s %s", job["kind"], job["id"])
            return self._retry_or_dead(job, repr(exc))

        if isinstance(decision, automation_emails.Wait):
            # Not a failure: the attempt is not counted, and the job is checked again then.
            self.r.zadd(DELAYED, {json.dumps(job): decision.until.timestamp()})
            log.info("%s %s waits until %s", job["kind"], job["id"], decision.until.isoformat())
            return "waiting"
        if isinstance(decision, booking_emails.Skip):
            log.info("%s %s not sent: %s", job["kind"], job["id"], decision.reason)
            if decision.to:
                named = _with_recipient(job, decision.template, decision.to)
                self._record(_job_owner(job), named, "skipped", job.get("attempts", 0), error=decision.reason)
            self.r.set(done, "skipped", ex=DONE_TTL)
            return "skipped"
        named = _with_recipient(job, decision.template, decision.to)
        if isinstance(decision, booking_emails.TooLate):
            return self._dead(named, decision.reason)
        # The transaction above has committed: the link works and the attempt is on record.
        outcome = self._deliver(job, named, decision.context, decision.headers)
        if outcome == "sent":
            booking_emails.count_sent(decision)
        return outcome

    def _operator_email(self, raw: str) -> str:
        """An alarm for the operator. It concerns no user and no business, so no log table has a
        row for it: the "done" marker in Redis is what recognises a job that was queued twice."""
        try:
            job = json.loads(raw)
            done, template, context = DONE_PREFIX + job["id"], job["payload"]["template"], job["payload"]["context"]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            return self._dead({}, f"malformed job: {exc!r}")
        if self.r.exists(done):
            log.info("operator email %s already sent, skipping", job["id"])
            return "skipped"
        return self._deliver(job, _with_recipient(job, template, settings.operator_email), context)

    def _send_email(self, raw: str) -> str:
        try:
            job = json.loads(raw)
            job_id = job["id"]
            payload = job["payload"]
            _, _, context = payload["template"], payload["to"], payload["context"]  # all three must be there
            owner = _job_owner(job)
            if owner is None:
                raise ValueError("no user_id or tenant_id")
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            return self._dead({}, f"malformed job: {exc!r}")

        if self.r.exists(DONE_PREFIX + job_id):
            log.info("email job %s already sent, skipping", job_id)
            return "skipped"
        return self._deliver(job, job, context)

    def _deliver(self, job: dict, named: dict, context: dict, headers: dict[str, str] | None = None) -> str:
        """Render, send and record. `job` is what a retry puts back in the queue; `named` is the
        same job with its template and address, for the logs (one and the same for "email" jobs)."""
        job_id, template, to = job["id"], named["payload"]["template"], named["payload"]["to"]
        try:
            rendered = render(template, context)
        except TemplateError as exc:
            return self._dead(named, str(exc))

        message = EmailMessage(
            to=to, subject=rendered.subject, text=rendered.text, html=rendered.html, idempotency_key=job_id,
            headers=headers or {},
        )
        try:
            provider_id = self.provider.send(message)
        except AlreadyAcceptedError as exc:
            log.warning("email job %s was accepted on an earlier attempt: %s", job_id, exc)
            provider_id = None
        except PermanentEmailError as exc:
            return self._dead(named, str(exc))
        except TransientEmailError as exc:
            return self._retry_or_dead(job, str(exc), named)
        except Exception as exc:  # a bug or an unexpected failure: retry, then dead-letter
            log.exception("unexpected error sending email job %s", job_id)
            return self._retry_or_dead(job, repr(exc), named)

        self.r.set(DONE_PREFIX + job_id, provider_id or "accepted earlier", ex=DONE_TTL)
        log.info("sent email job %s (%s) via %s as %s", job_id, template, self.provider.name, provider_id)
        self._record(_job_owner(job), named, "sent", job.get("attempts", 0) + 1, provider_message_id=provider_id)
        return "sent"

    def _retry_or_dead(self, job: dict, error: str, named: dict | None = None) -> str:
        named = named or job
        attempts = job.get("attempts", 0) + 1
        if attempts >= MAX_ATTEMPTS:
            return self._dead({**named, "attempts": attempts}, error)
        job = {**job, "attempts": attempts, "last_error": error}
        due = self.clock() + backoff_seconds(attempts, self.jitter)
        self.r.zadd(DELAYED, {json.dumps(job): due})
        log.warning("email job %s failed (attempt %d), retrying at %.0f: %s", job["id"], attempts, due, error)
        owner = _job_owner(job)
        if owner is not None:  # reset requests name an address, not a user
            self._record(owner, named, "retrying", attempts, error=error)
        return "retry"

    def _dead(self, job: dict, error: str) -> str:
        # Keep who and what for the admin screen, but not the context: it holds
        # raw verification and reset links, which must not sit in Redis.
        payload = job.get("payload") or {}
        entry = {
            "id": job.get("id"),
            "kind": job.get("kind"),
            "template": payload.get("template"),
            "to": payload.get("to"),
            "attempts": job.get("attempts", 0),
            "error": error,
            "failed_at": datetime.now(UTC).isoformat(),
        }
        self.r.lpush(DEAD, json.dumps(entry))
        log.error("email job %s dead-lettered: %s", entry["id"], error)
        owner = _job_owner(job)
        if owner is not None:  # malformed jobs and reset requests name nobody
            self._record(owner, job, "dead", entry["attempts"], error=error)
        return "dead"

    def _record(
        self,
        owner: tuple[str, uuid.UUID] | None,
        job: dict,
        status: str,
        attempts: int,
        provider_message_id: str | None = None,
        error: str | None = None,
    ) -> None:
        """Upsert this job's row in its owner's log. A failure here never blocks sending."""
        if owner is None:
            return  # an operator email
        if "to" not in job["payload"]:
            return  # a booking email that failed before anyone knew its address
        column, owner_id = owner
        by_tenant = column == "tenant_id"
        table = "notification_log" if by_tenant else "auth_email_log"
        channel = {"channel": "email"} if by_tenant else {}
        conflict = "tenant_id, job_id" if by_tenant else "job_id"
        extra_column, extra_value = ("channel, ", ":channel, ") if by_tenant else ("", "")
        try:
            with (tenant_session if by_tenant else user_session)(owner_id) as s:
                s.execute(
                    text(
                        f"""
                        INSERT INTO {table}
                            ({column}, {extra_column}job_id, template, recipient, status, attempts, provider,
                             provider_message_id, last_error)
                        VALUES (:owner_id, {extra_value}:job_id, :template, :recipient, :status, :attempts, :provider,
                                :provider_message_id, :error)
                        ON CONFLICT ({conflict}) DO UPDATE SET
                            status = EXCLUDED.status,
                            attempts = EXCLUDED.attempts,
                            provider_message_id = EXCLUDED.provider_message_id,
                            last_error = EXCLUDED.last_error,
                            updated_at = now()
                        """
                    ),
                    {
                        "owner_id": owner_id,
                        **channel,
                        "job_id": job["id"],
                        "template": job["payload"]["template"],
                        "recipient": job["payload"]["to"],
                        "status": status,
                        "attempts": attempts,
                        "provider": self.provider.name,
                        "provider_message_id": provider_message_id,
                        "error": error,
                    },
                )
        except Exception:
            log.exception("could not record email job %s in %s", job.get("id"), table)


def _with_recipient(job: dict, template: str, to: str) -> dict:
    return {**job, "payload": {**job["payload"], "template": template, "to": to}}


def _job_owner(job: dict) -> tuple[str, uuid.UUID] | None:
    """Whose log the job belongs in: ("tenant_id" or "user_id", its value)."""
    payload = job.get("payload")
    if not isinstance(payload, dict):
        return None
    column = "tenant_id" if "tenant_id" in payload else "user_id"
    try:
        return column, uuid.UUID(payload[column])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.exit(EmailWorker(provider_from_settings()).run_forever())


if __name__ == "__main__":
    main()
