"""/internal/automation: what n8n may call, with the service credential. Served by internal_main.py only.

Answers hold ids, dates, kinds and reason codes; never a name, phone number or
address. A refusal is a normal answer (200 with a reason), so a workflow does
not fail over "this customer has no email address". Every call is logged.
"""
import logging
import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, model_validator

from ..booking.deps import utc_now
from ..booking.errors import NotFound
from ..db import scoped_session, tenant_session
from . import rules, service
from .credential import service_credential

log = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/automation", tags=["automation"])

Kind = Literal["reminder", "review_request", "no_show", "daily_summary"]


class DueItem(BaseModel):
    kind: Kind
    tenant_id: uuid.UUID
    booking_id: uuid.UUID | None = None
    local_date: date | None = None


class DuePage(BaseModel):
    items: list[DueItem]
    next: uuid.UUID | None  # pass as ?after= for the rest; null on the last page


class MessageIn(BaseModel):
    """An item of a due list, sent back as it is."""

    model_config = ConfigDict(extra="forbid")
    kind: Kind
    tenant_id: uuid.UUID
    booking_id: uuid.UUID | None = None
    local_date: date | None = None

    @model_validator(mode="after")
    def _one_subject(self):
        summary = self.kind == rules.DAILY_SUMMARY
        if (self.local_date is not None) != summary or (self.booking_id is not None) == summary:
            raise ValueError("daily_summary needs local_date, the other kinds need booking_id")
        return self


class MessageOut(BaseModel):
    status: Literal["accepted", "refused"]
    reason: str | None
    message_id: uuid.UUID | None


@router.get("/due/{kind}")
def due(
    kind: Kind,
    limit: int = Query(default=100, ge=1, le=500),
    after: uuid.UUID | None = None,
    credential: uuid.UUID = Depends(service_credential),
) -> DuePage:
    with scoped_session() as s:
        rows = service.due(s, kind, limit, after)
    items = [DueItem(kind=kind, **r._mapping) for r in rows]
    log.info("credential %s: %d due for %s", credential, len(items), kind)
    more = len(items) == limit
    return DuePage(items=items, next=(items[-1].booking_id or items[-1].tenant_id) if more else None)


@router.post("/messages")
def send(body: MessageIn, credential: uuid.UUID = Depends(service_credential)) -> MessageOut:
    subject = body.booking_id or body.local_date
    try:
        with tenant_session(body.tenant_id) as s:
            answer = service.request(
                s, body.tenant_id, body.kind, now=utc_now(), booking_id=body.booking_id, local_date=body.local_date
            )
    except NotFound:
        log.info("credential %s: %s for tenant %s, %s: not found", credential, body.kind, body.tenant_id, subject)
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such business or booking") from None
    log.info(
        "credential %s: %s for tenant %s, %s: %s %s",
        credential, body.kind, body.tenant_id, subject, answer.status, answer.reason or answer.message_id,
    )
    return MessageOut(status=answer.status, reason=answer.reason, message_id=answer.message_id)
