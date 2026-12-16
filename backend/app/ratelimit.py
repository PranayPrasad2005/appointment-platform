"""Fixed-window rate limits on Redis counters.

Each limit counts events per identity (an IP address or an email) in a window:
the first event creates a counter that expires after `window` seconds, and
later events in that window increment it. Identities are hashed in the key, so
Redis never holds email addresses or IPs in plain text.

If Redis is unreachable the limits fail open (the request goes ahead and an
error is logged), so a Redis outage does not lock every user out of login.
/health/ready reports rate limiting as degraded while that lasts.
"""
import hashlib
import logging
from dataclasses import dataclass

import redis

from .queue import redis_client

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Limit:
    name: str
    max: int  # events allowed per window
    window: int  # seconds


class RateLimited(Exception):
    def __init__(self, retry_after: int):
        super().__init__(f"rate limited, retry after {retry_after}s")
        self.retry_after = retry_after


# An identity is one value (an IP, an email) or a tuple such as (email, ip).
# Each part is hashed separately, so every counter for one email can be found
# by key prefix (reset_all) without storing the email itself.
Identity = str | tuple[str, ...]


def _digest(part: str) -> str:
    return hashlib.sha256(part.strip().lower().encode()).hexdigest()[:32]


def _key(limit: Limit, identity: Identity) -> str:
    parts = identity if isinstance(identity, tuple) else (identity,)
    return f"rl:{limit.name}:" + ":".join(_digest(p) for p in parts)


def _retry_after(key: str, limit: Limit) -> int:
    ttl = redis_client().ttl(key)
    return ttl if ttl > 0 else limit.window


def hit(limit: Limit, identity: Identity) -> None:
    """Count this event; raise RateLimited if it goes over the limit."""
    key = _key(limit, identity)
    try:
        pipe = redis_client().pipeline()  # MULTI/EXEC: both commands run together
        pipe.set(key, 0, ex=limit.window, nx=True)  # start a window if none is open
        pipe.incr(key)
        _, count = pipe.execute()
        if count > limit.max:
            raise RateLimited(_retry_after(key, limit))
    except redis.RedisError:
        log.error("rate limit %s skipped: Redis unavailable", limit.name, exc_info=True)


def check(limit: Limit, identity: Identity) -> None:
    """Raise RateLimited if the limit is already used up, without counting."""
    key = _key(limit, identity)
    try:
        count = int(redis_client().get(key) or 0)
        if count >= limit.max:
            raise RateLimited(_retry_after(key, limit))
    except redis.RedisError:
        log.error("rate limit %s skipped: Redis unavailable", limit.name, exc_info=True)


def record(limit: Limit, identity: Identity) -> None:
    """Count an event (for example a failed login) without checking."""
    try:
        hit(limit, identity)
    except RateLimited:
        pass


def reset(limit: Limit, identity: Identity) -> None:
    try:
        redis_client().delete(_key(limit, identity))
    except redis.RedisError:
        log.error("rate limit %s reset skipped: Redis unavailable", limit.name, exc_info=True)


def reset_all(limit: Limit, first_part: str) -> None:
    """Clear every counter of a tuple identity that starts with first_part (e.g. one email, all IPs)."""
    try:
        keys = list(redis_client().scan_iter(f"rl:{limit.name}:{_digest(first_part)}:*"))
        if keys:
            redis_client().delete(*keys)
    except redis.RedisError:
        log.error("rate limit %s reset skipped: Redis unavailable", limit.name, exc_info=True)


def available() -> bool:
    """For /health/ready: can the limits be enforced right now?"""
    try:
        return bool(redis_client().ping())
    except redis.RedisError:
        return False
