"""Redis-backed job queue. Producers push JSON jobs; workers (step 7) pop them.

Jobs are enqueued only after the database transaction that caused them has
committed, so a worker never sees a job for data that was rolled back.
"""
import json
import uuid
from datetime import UTC, datetime

import redis

from .config import settings

EMAIL_QUEUE = "queue:email"
WHATSAPP_QUEUE = "queue:whatsapp"

_client: redis.Redis | None = None


def redis_client() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    return _client


def _job(kind: str, payload: dict, job_id: str) -> str:
    job = {
        "id": job_id,  # workers use it to skip a job they already completed
        "kind": kind,
        "payload": payload,
        "attempts": 0,
        "enqueued_at": datetime.now(UTC).isoformat(),
    }
    return json.dumps(job)


def enqueue(queue: str, kind: str, payload: dict) -> str:
    job_id = str(uuid.uuid4())
    redis_client().lpush(queue, _job(kind, payload, job_id))
    return job_id


# The marker and the job together: a crash cannot leave a marker without a job.
_ENQUEUE_ONCE = """
if redis.call('SET', KEYS[1], '1', 'NX', 'EX', ARGV[1]) then
  redis.call('LPUSH', KEYS[2], ARGV[2])
  return 1
end
return 0
"""


def enqueue_once(marker: str, seconds: int, queue: str, kind: str, payload: dict) -> bool:
    """Push a job unless one was pushed under the same marker in the last `seconds`."""
    job = _job(kind, payload, str(uuid.uuid4()))
    return bool(redis_client().eval(_ENQUEUE_ONCE, 2, marker, queue, seconds, job))


def enqueue_all(queue: str, kind: str, jobs: list[tuple[uuid.UUID, dict]]) -> None:
    """Push several (job id, payload) pairs in one command: all of them or none.

    The caller chooses the ids, so pushing the same work again after a crash
    gives the same ids, and the worker skips what it already did.
    """
    if jobs:
        redis_client().lpush(queue, *(_job(kind, payload, str(job_id)) for job_id, payload in jobs))
