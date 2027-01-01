"""Raw webhook events: stored by the webhook app, claimed by the intake worker.

They belong to no business yet, so the table is reached only through the
functions of migration 0017.
"""
import uuid
from dataclasses import dataclass, field

from sqlalchemy import text

from ..db import scoped_session


@dataclass(frozen=True)
class Event:
    id: uuid.UUID
    body: bytes = field(repr=False)
    attempts: int
    claim_token: uuid.UUID


def store(body: bytes) -> bool:
    """False if this very body is stored already: Meta sent it twice."""
    with scoped_session() as s:
        return s.execute(text("SELECT whatsapp_store_event(:b)"), {"b": body}).scalar_one()


def claim(limit: int, lease: int) -> list[Event]:
    with scoped_session() as s:
        rows = s.execute(text("SELECT * FROM whatsapp_claim_events(:n, :l)"), {"n": limit, "l": lease}).all()
    return [Event(r.id, bytes(r.body), r.attempts, r.claim_token) for r in rows]


def finish(event: Event, status: str, error: str | None = None, retry_in: float | None = None) -> bool:
    """done, ignored or dead; or pending with the time of the next try. False if another worker took over."""
    with scoped_session() as s:
        return s.execute(
            text("SELECT whatsapp_finish_event(:id, :token, :status, :error, :retry)"),
            {"id": event.id, "token": event.claim_token, "status": status, "error": error, "retry": retry_in},
        ).scalar_one()


def describe(exc: Exception) -> str:
    """An exception for a log: its type, and the database's error code. Never its message, because a
    database error quotes the row, and with it someone's phone number or words."""
    code = getattr(getattr(exc, "orig", None), "sqlstate", None)
    return f"{type(exc).__name__} {code}" if code else type(exc).__name__
