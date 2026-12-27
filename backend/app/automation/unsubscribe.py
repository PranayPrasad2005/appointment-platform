"""Unsubscribing from a business's review and no-show emails.

The token in an unsubscribe link names a business and the SHA-256 of a mailbox,
signed with UNSUBSCRIBE_SECRET. It is not stored, does not expire (someone may
open an old email) and holds no address. All it can do is stop these emails
from this one business to this one mailbox.

It travels in two ways. In the email's text it sits in the URL fragment, which
browsers never send. In the List-Unsubscribe header it must be in the query
string: the mail provider posts to exactly that URL (RFC 8058). app/access_log.py
keeps it out of our logs.
"""
import base64
import binascii
import hashlib
import hmac
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..booking.errors import InvalidLink
from ..booking.limits import mailbox
from ..config import settings

_VERSION = b"\x01"
_LABEL = b"unsubscribe:v1:"


@dataclass(frozen=True)
class Subscription:
    tenant_id: uuid.UUID
    mailbox_hash: str


def mailbox_hash(address: str) -> str:
    return hashlib.sha256(mailbox(address).encode()).hexdigest()


def _mac(body: bytes) -> bytes:
    return hmac.new(settings.unsubscribe_secret.encode(), _LABEL + body, hashlib.sha256).digest()


def make_token(tenant_id: uuid.UUID, address: str) -> str:
    """The same for one business and mailbox every time, so a retried email has the same body."""
    body = _VERSION + tenant_id.bytes + bytes.fromhex(mailbox_hash(address))
    return base64.urlsafe_b64encode(body + _mac(body)).decode().rstrip("=")


def read_token(token: str) -> Subscription:
    """Raises InvalidLink for anything we did not sign."""
    try:
        raw = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        raise InvalidLink from None
    body, mac = raw[:-32], raw[-32:]
    if len(body) != 1 + 16 + 32 or body[:1] != _VERSION or not hmac.compare_digest(mac, _mac(body)):
        raise InvalidLink
    return Subscription(uuid.UUID(bytes=body[1:17]), body[17:].hex())


def page_url(token: str) -> str:
    return f"{settings.app_base_url}/unsubscribe#t={token}"


def headers(token: str) -> dict[str, str]:
    """RFC 8058: the mail app shows its own unsubscribe button and posts to this URL."""
    return {
        "List-Unsubscribe": f"<{settings.api_public_url}/unsubscribe/one-click?t={token}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }


def is_unsubscribed(s: Session, address: str) -> bool:
    return (
        s.execute(text("SELECT 1 FROM email_unsubscribes WHERE mailbox_hash = :h"), {"h": mailbox_hash(address)}).first()
        is not None
    )


def business_name(s: Session) -> str:
    """The current tenant's name. A signed token for a business that is gone is a dead link."""
    name = s.execute(text("SELECT name FROM tenants WHERE id = app_current_tenant()")).scalar_one_or_none()
    if name is None:
        raise InvalidLink
    return name


def record(s: Session, subscription: Subscription) -> None:
    """Safe to repeat."""
    business_name(s)
    s.execute(
        text(
            "INSERT INTO email_unsubscribes (tenant_id, mailbox_hash) VALUES (:t, :h) "
            "ON CONFLICT (tenant_id, mailbox_hash) DO NOTHING"
        ),
        {"t": subscription.tenant_id, "h": subscription.mailbox_hash},
    )
