"""Meta's webhook JSON, read into the few things we act on.

Nothing here fails: what is missing, malformed or unknown is left out, because Meta
adds fields and types at any time. Field names from the pages under
https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages

Phone numbers, user ids, texts and Meta's message ids (they contain the phone number)
are left out of every repr, so that none gets into a log by accident.
"""
import json
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime

# What a person can write to a business. Only these open the 24-hour window and get an answer.
WRITTEN = {"text", "image", "audio", "video", "document", "sticker", "location", "contacts", "interactive", "button", "order"}
# Kept in the conversation, but not answered: a reaction, or something the API cannot show (an edit).
QUIET = {"reaction", "unsupported"}
MAX_TEXT = 65536


@dataclass(frozen=True)
class Message:
    number: str  # Meta's id of the number that received it
    at: datetime
    provider_id: str = field(repr=False)
    type: str
    text: str | None = field(repr=False)
    user_id: str | None = field(repr=False)
    phone: str | None = field(repr=False)  # E.164, from Meta's "from" and nowhere else


@dataclass(frozen=True)
class IdentityChange:
    """A system message: the person has a new user id (and perhaps a new phone number)."""

    number: str
    at: datetime
    user_id: str = field(repr=False)
    previous_user_id: str | None = field(repr=False)
    previous_phone: str | None = field(repr=False)


@dataclass(frozen=True)
class Status:
    number: str
    at: datetime
    status: str
    provider_id: str = field(repr=False)
    message_id: uuid.UUID | None  # our own id, which Meta returns as biz_opaque_callback_data
    error_code: int | None
    pricing_category: str | None
    pricing_type: str | None


Item = Message | IdentityChange | Status


def parse(body: bytes) -> Iterator[Item]:
    try:
        event = json.loads(body)
    except (ValueError, RecursionError):
        return
    if _dict(event).get("object") != "whatsapp_business_account":
        return
    for entry in _list(event.get("entry")):
        for change in _list(_dict(entry).get("changes")):
            change = _dict(change)
            value = _dict(change.get("value"))
            metadata = _dict(value.get("metadata"))
            number = _word(metadata.get("phone_number_id"), 30)
            if change.get("field") != "messages" or number is None:
                continue
            own = _phone(metadata.get("display_phone_number"))
            for message in _list(value.get("messages")):
                if item := _message(_dict(message), number, own):
                    yield item
            for status in _list(value.get("statuses")):
                if item := _status(_dict(status), number):
                    yield item


def _message(m: dict, number: str, own: str | None) -> Message | IdentityChange | None:
    at, kind, provider_id, phone = _time(m.get("timestamp")), m.get("type"), _word(m.get("id"), 512), _phone(m.get("from"))
    if at is None or provider_id is None:
        return None
    if kind == "system":
        # Without "contacts". Its wa_id is not read: Meta says it "may not match" the phone number,
        # so the new number is known only when the person writes again.
        system = _dict(m.get("system"))
        new = _word(system.get("user_id"), 200)
        if system.get("type") not in ("user_changed_number", "user_changed_user_id") or new is None:
            return None
        return IdentityChange(number, at, new, _word(system.get("previous_user_id"), 200), phone)
    user_id = _word(m.get("from_user_id"), 200)
    if not isinstance(kind, str) or kind not in WRITTEN | QUIET or (user_id is None and phone is None):
        return None
    if phone is not None and phone == own:  # never our own messages
        return None
    return Message(number, at, provider_id, kind, _text(m, kind), user_id, phone)


def _text(m: dict, kind: str) -> str | None:
    """The words in a message, also those of a button or under a picture."""
    part = _dict(m.get(kind))
    if kind == "interactive":
        part = _dict(part.get(part.get("type"))) if isinstance(part.get("type"), str) else {}
    value = part.get({"text": "body", "button": "text", "interactive": "title"}.get(kind, "caption"))
    if not isinstance(value, str):
        return None
    # PostgreSQL stores neither a zero byte nor half of a surrogate pair.
    return value.replace("\x00", "")[:MAX_TEXT].encode("utf-8", "replace").decode()


def _status(s: dict, number: str) -> Status | None:
    at, status, provider_id = _time(s.get("timestamp")), s.get("status"), _word(s.get("id"), 512)
    if at is None or provider_id is None or not isinstance(status, str):
        return None
    try:
        ours = uuid.UUID(s.get("biz_opaque_callback_data"))
    except (TypeError, ValueError, AttributeError):
        ours = None
    errors, pricing = _list(s.get("errors")), _dict(s.get("pricing"))
    code = _dict(errors[0]).get("code") if errors else None
    return Status(
        number, at, status, provider_id, ours, code if type(code) is int else None,
        _word(pricing.get("category"), 50), _word(pricing.get("type"), 50),
    )


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _word(value, longest: int) -> str | None:
    """An id or a keyword: visible ASCII, without spaces."""
    return value if isinstance(value, str) and len(value) <= longest and re.fullmatch(r"[!-~]+", value) else None


def _phone(value) -> str | None:
    return f"+{value.lstrip('+')}" if isinstance(value, str) and re.fullmatch(r"\+?[0-9]{6,15}", value) else None


def _time(value) -> datetime | None:
    """Unix seconds, as a string. Never later than now, or a wrong clock would keep the window open."""
    try:
        return min(datetime.fromtimestamp(int(value), UTC), datetime.now(UTC))
    except (TypeError, ValueError, OverflowError, OSError):
        return None
