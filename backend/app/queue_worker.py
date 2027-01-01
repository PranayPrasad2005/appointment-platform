"""One worker on one Redis queue: the loop, the lock and the retries behind the email worker
and the WhatsApp sender.

Moved here from email/worker.py in Phase 5a, unchanged, when a second worker needed it. How a
job moves (waiting, processing, delayed) is described there. A subclass names its keys and its
provider, and says in process() what one job means.

Single worker per queue until Phase 8: recovery on start re-queues everything in "processing",
which is only safe if no other worker is mid-send. The lock enforces that.
"""
import json
import logging
import random
import signal
import time
import uuid
from collections.abc import Callable

import redis

from .queue import redis_client

log = logging.getLogger(__name__)

BACKOFF_BASE = 10  # seconds before the first retry
BACKOFF_FACTOR = 3  # 10 s, 30 s, 90 s, 270 s
BACKOFF_CAP = 3600

# Move every due delayed job back to the queue, atomically.
_PROMOTE_DUE = """
local due = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', ARGV[1], 'LIMIT', 0, 100)
for _, job in ipairs(due) do
  redis.call('ZREM', KEYS[1], job)
  redis.call('LPUSH', KEYS[2], job)
end
return #due
"""

# Only the holder (same token) may extend or release the lock.
_RENEW_IF_OWNER = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('PEXPIRE', KEYS[1], ARGV[2])
end
return 0
"""
_RELEASE_IF_OWNER = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""


def backoff_seconds(attempts: int, jitter: Callable[[float, float], float] = random.uniform) -> float:
    """Delay before retry number `attempts`, with +-20% jitter so retries spread out."""
    base = min(BACKOFF_CAP, BACKOFF_BASE * BACKOFF_FACTOR ** (attempts - 1))
    return base * jitter(0.8, 1.2)


class WorkerLock:
    """At most one worker of a kind at a time.

    The lock expires after `ttl` seconds unless the holder renews it (the
    heartbeat), so a worker that dies without releasing it blocks a new one for
    at most `ttl` seconds.
    """

    def __init__(self, client: redis.Redis, key: str, ttl: float = 30.0):
        self.r = client
        self.key = key
        self.ttl_ms = int(ttl * 1000)
        self.token = str(uuid.uuid4())
        self._renew = client.register_script(_RENEW_IF_OWNER)
        self._release = client.register_script(_RELEASE_IF_OWNER)

    def acquire(self) -> bool:
        return bool(self.r.set(self.key, self.token, nx=True, px=self.ttl_ms))

    def renew(self) -> bool:
        return bool(self._renew(keys=[self.key], args=[self.token, self.ttl_ms]))

    def release(self) -> None:
        self._release(keys=[self.key], args=[self.token])

    def holder(self) -> str | None:
        return self.r.get(self.key)


class QueueWorker:
    title: str  # for the log
    queue: str
    processing: str
    delayed: str
    lock_key: str
    provider = None  # anything with a name

    def __init__(
        self,
        client: redis.Redis | None = None,
        clock: Callable[[], float] = time.time,
        jitter: Callable[[float, float], float] = random.uniform,
        lock_ttl: float = 30.0,
    ):
        self.r = client or redis_client()
        self.clock = clock
        self.jitter = jitter
        self.lock = WorkerLock(self.r, self.lock_key, ttl=lock_ttl)
        self.heartbeat_every = lock_ttl / 3
        self._stopping = False
        self._promote = self.r.register_script(_PROMOTE_DUE)

    # --- loop -----------------------------------------------------------------

    def recover(self) -> int:
        """Put back jobs a previous run was handling when it stopped. Only with the lock held."""
        moved = 0
        while self.r.lmove(self.processing, self.queue, "RIGHT", "RIGHT") is not None:
            moved += 1
        if moved:
            log.warning("%s: re-queued %d job(s) left in processing by a previous run", self.title, moved)
        return moved

    def promote_due(self) -> int:
        return int(self._promote(keys=[self.delayed, self.queue], args=[self.clock()]))

    def run_once(self, timeout: float = 1.0) -> str | None:
        """Handle at most one job. Returns what process() says; None if the queue was empty."""
        self.promote_due()
        raw = self.r.blmove(self.queue, self.processing, timeout, "RIGHT", "LEFT")
        if raw is None:
            return None
        try:
            return self.process(raw)
        finally:
            self.r.lrem(self.processing, 1, raw)

    def run_forever(self, install_signals: bool = True) -> int:
        """Returns the process exit code: 0 after a normal stop, 1 if it could not run."""
        if not self.lock.acquire():
            log.error(
                "another %s is already running (lock %s held by %s); exiting. Run a single one until Phase 8.",
                self.title,
                self.lock_key,
                self.lock.holder(),
            )
            return 1
        if install_signals:
            signal.signal(signal.SIGINT, self._stop)
            signal.signal(signal.SIGTERM, self._stop)
        log.info("%s started with provider %s", self.title, self.provider.name)
        try:
            self.recover()
            last_beat = time.monotonic()
            while not self._stopping:
                if time.monotonic() - last_beat >= self.heartbeat_every:
                    if not self.lock.renew():
                        log.error("lost the %s lock (expired or taken over); stopping", self.title)
                        return 1
                    last_beat = time.monotonic()
                try:
                    # Wait for a job for less than the heartbeat interval, so the
                    # loop always gets back in time to renew the lock. A send must
                    # also finish well within the lock TTL (the providers time out at 10 s).
                    self.run_once(timeout=min(1.0, self.heartbeat_every / 2))
                except redis.RedisError:
                    log.error("Redis unavailable, retrying in 5 s", exc_info=True)
                    time.sleep(5)
        finally:
            self.lock.release()
        log.info("%s stopped", self.title)
        return 0

    def stop(self) -> None:
        self._stopping = True

    def _stop(self, *_):
        self.stop()

    def process(self, raw: str) -> str:
        """Handle one raw job and say what came of it. Every failure is handled here: a job whose
        process() raises is gone."""
        raise NotImplementedError

    def later(self, job: dict, due: float) -> None:
        """Put a job back at a given time."""
        self.r.zadd(self.delayed, {json.dumps(job): due})
