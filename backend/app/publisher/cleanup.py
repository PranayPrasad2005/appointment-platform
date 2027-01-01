"""Daily cleanup of rows past their retention period.

    python -m app.publisher.cleanup      run it now, by hand

| Data                                  | Deleted                                          |
| idempotency_keys                      | when they expire, 24 hours after they were made  |
| booking_links                         | 7 days after use or expiry                       |
| invitations                           | 30 days after accepted, revoked or expired       |
| notification_log                      | 90 days after the email was queued               |
| outbox_events (with their deliveries) | after 30 days; 90 if one is dead; never while    |
|                                       | one is still pending                             |
| whatsapp_events (raw webhooks)        | after 7 days; ignored ones after 1 day           |

The periods live in the cleanup_* functions (migrations 0014 and 0017), not here: this
code can decide when to clean, but cannot delete anything newer. Changing a
period is a migration.

The publisher calls run_if_due() all day; a Redis key lets it through once a
day. Two runs at once, or a lost key, only mean that the second finds less to do.
"""
import logging

from sqlalchemy import text

from ..db import scoped_session
from ..queue import redis_client

log = logging.getLogger(__name__)

TABLES = ("idempotency_keys", "booking_links", "invitations", "notification_log", "outbox_events", "whatsapp_events")
BATCH = 1000  # rows per transaction, so no lock is held for long
KEY = "publisher:cleanup"
EVERY = 24 * 3600
RETRY_AFTER = 3600


def run() -> dict[str, int]:
    """Delete everything past its period. Returns the number of rows per table."""
    deleted = {}
    for table in TABLES:
        total = 0
        while True:
            with scoped_session() as s:
                count = s.execute(text(f"SELECT cleanup_{table}(:n)"), {"n": BATCH}).scalar_one()
            total += count
            if count < BATCH:
                break
        deleted[table] = total
    log.info("cleanup: %s", ", ".join(f"{table} {n}" for table, n in deleted.items()))
    return deleted


def run_if_due() -> bool:
    if not redis_client().set(KEY, "1", nx=True, ex=EVERY):
        return False
    try:
        run()
    except Exception:  # never stops the publisher from delivering
        log.exception("cleanup failed, trying again in an hour")
        redis_client().expire(KEY, RETRY_AFTER)
        return False
    return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    run()
