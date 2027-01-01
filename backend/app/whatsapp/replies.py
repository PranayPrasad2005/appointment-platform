"""The fixed reply: the business's booking link. Phase 6 puts an agent here.

At most once per conversation in 12 hours, counted when it is queued. That also ends a
conversation between two machines, and keeps the bill small: a reply costs money once
the number's 1,000 free messages of the month are used.
"""
import uuid
from datetime import datetime, timedelta
from urllib.parse import quote

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..booking import outbox
from ..config import settings
from ..names import safe_business_name

REPLY_EVERY = timedelta(hours=12)
WINDOW = timedelta(hours=24)  # Meta's customer service window, from the customer's last message
WINDOW_MARGIN = timedelta(seconds=60)  # a message must also arrive at Meta in time


def reply_with_link(s: Session, tenant_id: uuid.UUID, conversation_id: uuid.UUID, now: datetime) -> uuid.UUID | None:
    """Queue the reply if it is due, in the caller's transaction. Returns the new message's id."""
    conversation = s.execute(
        text("SELECT window_expires_at, last_auto_reply_at FROM conversations WHERE id = :id FOR UPDATE"),
        {"id": conversation_id},
    ).one()
    last, expires = conversation.last_auto_reply_at, conversation.window_expires_at
    if (last and now - last < REPLY_EVERY) or expires is None or expires - WINDOW_MARGIN <= now:
        return None
    business = s.execute(text("SELECT name, slug, public_booking_enabled FROM tenants")).one()
    if not business.public_booking_enabled:  # the link would lead nowhere
        return None
    body = (
        f"Hello, this is {safe_business_name(business.name)}. You can book an appointment here: "
        f"{settings.app_base_url}/book/{quote(business.slug, safe='')}"
    )
    message_id = s.execute(
        text(
            "INSERT INTO messages (tenant_id, conversation_id, direction, type, body, status, event_at) "
            "VALUES (:t, :c, 'out', 'text', :body, 'queued', :now) RETURNING id"
        ),
        {"t": tenant_id, "c": conversation_id, "body": body, "now": now},
    ).scalar_one()
    s.execute(
        text("UPDATE conversations SET last_auto_reply_at = :now, updated_at = now() WHERE id = :id"),
        {"now": now, "id": conversation_id},
    )
    outbox.add_event(
        s, tenant_id, outbox.WHATSAPP_QUEUED, message_id,
        {"message_id": str(message_id), "conversation_id": str(conversation_id)},
    )
    return message_id
