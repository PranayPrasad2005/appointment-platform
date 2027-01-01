"""WhatsAppProvider: one interface, one implementation per way of sending.

send() returns Meta's id of the message, or raises what is known about the failure:

    NotSent   certainly not sent, and worth another try
    Refused   certainly not sent, and another try cannot help
    Unknown   it may have been sent: never send it again

The third one is why this is not the email provider's interface. Meta documents no
idempotency key, so a second request can be a second message. Unknown is settled by the
status webhook instead, which carries our own id (biz_opaque_callback_data).

Error codes: .../whatsapp/support/error-codes. Meta asks to go by these codes; which HTTP
status comes with which code is not documented.
"""
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Protocol

import httpx2

from ..config import settings
from ..queue import redis_client

log = logging.getLogger(__name__)

TOKEN_REJECTED = 190
TOO_FAST_FOR_THIS_PERSON = 131056
TRY_AGAIN = {
    4,  # the app's rate limit
    80007,  # the account's rate limit
    130429,  # the number's throughput
    TOO_FAST_FOR_THIS_PERSON,
    131016,  # service unavailable
    131000,  # "Message failed to send due to an unknown error. Try again."
    TOKEN_REJECTED,  # works again once the operator has replaced the token
}


@dataclass(frozen=True)
class OutgoingText:
    """Exactly one of phone and user_id is needed; with both, Meta uses the phone."""

    id: uuid.UUID  # ours
    phone_number_id: str
    phone: str | None = field(repr=False)
    user_id: str | None = field(repr=False)
    body: str = field(repr=False)


class SendError(Exception):
    """reason is a code or a few words of ours, safe to log: never Meta's text, which may quote a number."""

    def __init__(self, reason: str, code: int | None = None):
        super().__init__(reason)
        self.reason = reason
        self.code = code


class NotSent(SendError):
    pass


class Refused(SendError):
    pass


class Unknown(SendError):
    pass


class WhatsAppProvider(Protocol):
    name: str

    def send(self, message: OutgoingText, token: str) -> str: ...


class ConsoleProvider:
    """Development: prints the message to the sender's output."""

    name = "console"

    def send(self, message: OutgoingText, token: str) -> str:
        print(
            f"\n----- WhatsApp to {message.phone or message.user_id} -----\n{message.body}\n"
            f"(message {message.id})\n----- end of message -----\n",
            flush=True,
        )
        return f"console-{uuid.uuid4()}"


class TestProvider:
    """Keeps every message in Redis for an hour: `python -m app.whatsapp.simulate outbox`.

    Refused outside development and tests, here and by Settings: nobody would get a message."""

    __test__ = False  # not a pytest class, despite the name
    name = "test"
    KEY = "test:whatsapp"
    TTL = 3600

    def __init__(self) -> None:
        if settings.environment not in ("development", "test"):
            raise RuntimeError("the test WhatsApp provider is for development and tests")

    def send(self, message: OutgoingText, token: str) -> str:
        provider_id = f"test-{uuid.uuid4()}"
        entry = {"id": str(message.id), "provider_id": provider_id, "phone": message.phone, "user_id": message.user_id,
                 "body": message.body}
        pipe = redis_client().pipeline()
        pipe.rpush(self.KEY, json.dumps(entry))
        pipe.expire(self.KEY, self.TTL)
        pipe.execute()
        return provider_id


class MetaProvider:
    """POST /<version>/<phone number id>/messages
    https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/text-messages"""

    name = "meta"

    def __init__(self, base_url: str, version: str, client: httpx2.Client | None = None):
        self._base = f"{base_url}/{version}"
        self._client = client or httpx2.Client(timeout=httpx2.Timeout(10.0, connect=5.0))

    def send(self, message: OutgoingText, token: str) -> str:
        to = {"to": message.phone} if message.phone else {"recipient": message.user_id}
        try:
            response = self._client.post(
                f"{self._base}/{message.phone_number_id}/messages",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "messaging_product": "whatsapp",
                    "recipient_type": "individual",
                    **to,
                    "type": "text",
                    "text": {"preview_url": False, "body": message.body},
                    "biz_opaque_callback_data": str(message.id),
                },
            )
        except (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout) as exc:
            raise NotSent(type(exc).__name__) from None  # no connection, so no request
        except httpx2.TransportError as exc:  # the request, or a part of it, was on its way
            raise Unknown(type(exc).__name__) from None
        return self._read(response)

    @staticmethod
    def _read(response: httpx2.Response) -> str:
        status = response.status_code
        try:
            answer = response.json()
        except ValueError:
            answer = None
        if status == 200:
            try:
                provider_id = answer["messages"][0]["id"]
            except (KeyError, IndexError, TypeError):
                provider_id = None
            if isinstance(provider_id, str) and provider_id:
                return provider_id
            raise Unknown("unreadable answer")
        error = answer.get("error") if isinstance(answer, dict) else None
        code = error.get("code") if isinstance(error, dict) else None
        if type(code) is not int:
            code = None
        if status == 429 or code in TRY_AGAIN:
            raise NotSent(f"error {code}" if code is not None else f"http {status}", code)
        if status >= 500:  # broke down somewhere, perhaps after sending
            raise Unknown(f"error {code}" if code is not None else f"http {status}", code)
        raise Refused(f"error {code}" if code is not None else f"http {status}", code)


def provider_from_settings() -> WhatsAppProvider:
    if settings.whatsapp_provider == "meta":
        return MetaProvider(settings.whatsapp_api_url, settings.whatsapp_api_version)
    if settings.whatsapp_provider == "test":
        return TestProvider()
    return ConsoleProvider()
