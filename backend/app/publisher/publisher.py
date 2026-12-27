"""Outbox publisher: delivers booking events to their targets.

Run it with:  python -m app.publisher      (any number of them)

One round:
1. outbox_claim: take up to BATCH due deliveries, across all businesses, and
   push their next_attempt_at LEASE seconds ahead. Committed at once. SKIP
   LOCKED gives a second publisher other rows.
2. Hand each to its target (targets.py). For emails that means a job in the
   email worker's Redis queue.
3. outbox_mark_delivered, or outbox_mark_failed with the time of the next try.

If the process dies anywhere, the lease runs out and the delivery is due again.
If it died between 2 and 3 the target gets the event twice, which targets must
tolerate. Attempts are counted at claim time, so a delivery that kills the
publisher every time still ends as dead.

After MAX_ATTEMPTS a delivery is dead: an ERROR in the log, and the row stays
with status 'dead' and its last error. Nothing retries it by itself.

The same loop runs the daily cleanup (cleanup.py) and, once a minute, the dead
man's switch of the automation (automation/alarms.py).
"""
import logging
import random
import signal
import sys
import time
from collections.abc import Callable

import redis
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ..automation.alarms import Watch
from ..db import scoped_session
from . import cleanup
from .targets import TARGETS, Delivery

log = logging.getLogger(__name__)

BATCH = 20
LEASE = 60  # seconds
IDLE = 1.0  # seconds between looks when nothing is due
MAX_ATTEMPTS = 10
BACKOFF_BASE = 10
BACKOFF_FACTOR = 3  # 10 s, 30 s, 90 s, 270 s, ... then every hour: about 4 hours in all
BACKOFF_CAP = 3600


def backoff_seconds(attempts: int, jitter: Callable[[float, float], float] = random.uniform) -> float:
    """Delay after failed attempt number `attempts`, with +-20% jitter."""
    return min(BACKOFF_CAP, BACKOFF_BASE * BACKOFF_FACTOR ** (attempts - 1)) * jitter(0.8, 1.2)


class Publisher:
    def __init__(self, targets: dict[str, Callable[[Delivery], None]] | None = None, lease: int = LEASE):
        self.targets = TARGETS if targets is None else targets
        self.lease = lease
        self._stopping = False

    def claim(self, limit: int = BATCH) -> list[Delivery]:
        with scoped_session() as s:
            rows = s.execute(text("SELECT * FROM outbox_claim(:n, :lease)"), {"n": limit, "lease": self.lease}).all()
        return [Delivery(**r._mapping) for r in rows]

    def run_once(self) -> int:
        """Claim and deliver one batch. Returns how many deliveries were claimed."""
        started = time.monotonic()
        batch = self.claim()
        for i, delivery in enumerate(batch):
            # Something was slow (a hanging Redis): leave the rest to whoever claims them next.
            if time.monotonic() - started > self.lease / 2:
                log.warning("publisher is slow: leaving %d claimed deliveries for later", len(batch) - i)
                break
            self.deliver(delivery)
        return len(batch)

    def deliver(self, d: Delivery) -> str:
        """Returns delivered, retry, dead, or stale if the lease ran out and someone else took over."""
        if d.attempts > MAX_ATTEMPTS:  # the last attempt never reported back
            return self._failed(d, "the publisher stopped during the last attempt")
        try:
            target = self.targets.get(d.target)
            if target is None:
                raise LookupError(f"no target {d.target!r} in this version")
            target(d)
        except Exception as exc:
            # The type and message only: ids are safe to log, and nothing here holds an address.
            return self._failed(d, repr(exc))
        with scoped_session() as s:
            ours = s.execute(
                text("SELECT outbox_mark_delivered(:id, :token)"), {"id": d.id, "token": d.claim_token}
            ).scalar_one()
        if not ours:
            return self._stale(d)
        log.info("delivered %s (event %s) to %s", d.event_type, d.event_id, d.target)
        return "delivered"

    def _failed(self, d: Delivery, error: str) -> str:
        dead = d.attempts >= MAX_ATTEMPTS
        retry_in = None if dead else backoff_seconds(d.attempts)
        with scoped_session() as s:
            ours = s.execute(
                text("SELECT outbox_mark_failed(:id, :token, :error, :retry)"),
                {"id": d.id, "token": d.claim_token, "error": error, "retry": retry_in},
            ).scalar_one()
        if not ours:
            return self._stale(d)
        if dead:
            log.error(
                "outbox delivery %s is dead after %d attempts: %s for %s, event %s, tenant %s: %s",
                d.id, min(d.attempts, MAX_ATTEMPTS), d.event_type, d.target, d.event_id, d.tenant_id, error,
            )
            return "dead"
        log.warning(
            "outbox delivery %s to %s failed (attempt %d), next in %.0f s: %s", d.id, d.target, d.attempts, retry_in, error
        )
        return "retry"

    @staticmethod
    def _stale(d: Delivery) -> str:
        log.warning("outbox delivery %s was taken over by another publisher; result ignored", d.id)
        return "stale"

    def run_forever(self, install_signals: bool = True) -> None:
        if install_signals:
            signal.signal(signal.SIGINT, self.stop)
            signal.signal(signal.SIGTERM, self.stop)
        log.info("outbox publisher started")
        watch = Watch()
        while not self._stopping:
            watch.check_if_due()  # first: a long queue must not keep it from looking
            try:
                claimed = self.run_once()
                if claimed < BATCH:
                    cleanup.run_if_due()
                    time.sleep(IDLE)
            except (SQLAlchemyError, redis.RedisError):
                log.error("database or Redis unavailable, trying again in 5 s", exc_info=True)
                time.sleep(5)
        log.info("outbox publisher stopped")

    def stop(self, *_) -> None:
        self._stopping = True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    Publisher().run_forever()
    sys.exit(0)
