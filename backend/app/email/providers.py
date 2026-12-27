"""EmailProvider: one interface, one implementation per way of sending.

The worker only knows the interface. A provider either returns the provider's
message id, or raises TransientEmailError (try again later) or
PermanentEmailError (retrying cannot help: dead-letter it).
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


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    text: str
    html: str
    # The same key on every attempt of one job, so a provider that supports it
    # sends the email at most once even if the worker retries after a timeout.
    idempotency_key: str
    # Extra mail headers, such as List-Unsubscribe. Part of the body the provider compares
    # for a repeated key, so they too must be the same on every attempt.
    headers: dict[str, str] = field(default_factory=dict)


class TransientEmailError(Exception):
    """Network trouble, rate limit, provider outage: retry with backoff."""


class PermanentEmailError(Exception):
    """Bad request, bad credentials, unverified domain: retrying cannot help."""


class AlreadyAcceptedError(Exception):
    """The provider took an email with this idempotency key before, with a different body.

    Happens when a name changed between two attempts at one email. Sending under
    another key could deliver it twice, so the first one stands."""


class EmailProvider(Protocol):
    name: str

    def send(self, message: EmailMessage) -> str: ...


class ConsoleProvider:
    """Development: prints the email (with its links) to the worker's output."""

    name = "console"

    def send(self, message: EmailMessage) -> str:
        print(
            f"\n----- email to {message.to} -----\nSubject: {message.subject}\n"
            + "".join(f"{name}: {value}\n" for name, value in message.headers.items())
            + f"\n{message.text}\n"
            "----- end of email -----\n",
            flush=True,
        )
        return f"console-{uuid.uuid4()}"


class ResendProvider:
    """https://resend.com/docs/api-reference/emails/send-email"""

    name = "resend"
    URL = "https://api.resend.com/emails"
    # Resend answers 409 for two reasons: the first is worth a retry, the second
    # means the key was used within the last 24 hours with another body.
    # https://resend.com/docs/dashboard/emails/idempotency-keys
    _RETRYABLE_409 = "concurrent_idempotent_requests"
    _USED_KEY_409 = "invalid_idempotent_request"

    def __init__(self, api_key: str, sender: str, client: httpx2.Client | None = None):
        self._api_key = api_key
        self._sender = sender
        self._client = client or httpx2.Client(timeout=10.0)

    def send(self, message: EmailMessage) -> str:
        try:
            response = self._client.post(
                self.URL,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "User-Agent": "appointment-platform/0.1",  # Resend rejects requests without one
                    "Idempotency-Key": message.idempotency_key,
                },
                json={
                    "from": self._sender,
                    "to": [message.to],
                    "subject": message.subject,
                    "html": message.html,
                    "text": message.text,
                    **({"headers": message.headers} if message.headers else {}),
                },
            )
        except httpx2.TransportError as exc:  # connection failures and timeouts
            raise TransientEmailError(f"resend unreachable: {exc!r}") from exc

        if response.status_code == 200:
            return response.json()["id"]
        detail = self._error_detail(response)
        if response.status_code == 429 or response.status_code >= 500:
            raise TransientEmailError(f"resend {response.status_code}: {detail}")
        if response.status_code == 409 and self._RETRYABLE_409 in detail:
            raise TransientEmailError(f"resend 409: {detail}")
        if response.status_code == 409 and self._USED_KEY_409 in detail:
            raise AlreadyAcceptedError(f"resend 409: {detail}")
        raise PermanentEmailError(f"resend {response.status_code}: {detail}")

    @staticmethod
    def _error_detail(response: httpx2.Response) -> str:
        # The docs do not show the error body's shape, so read it defensively.
        try:
            body = response.json()
        except ValueError:
            return response.text[:500]
        if isinstance(body, dict):
            return " ".join(str(body.get(k)) for k in ("name", "message") if body.get(k)) or str(body)[:500]
        return str(body)[:500]


class TestOutboxProvider:
    """End-to-end tests: keeps each email in Redis, where the tests read it.

    One list per recipient, oldest first, for an hour. The messages hold working
    verify and reset links, so this provider must never run anywhere real:
    Settings refuses EMAIL_PROVIDER=test unless ENVIRONMENT=test (the process
    does not start), and the constructor checks again.
    """

    __test__ = False  # not a pytest class, despite the name
    name = "test"
    KEY_PREFIX = "test:outbox:"
    TTL = 3600

    def __init__(self) -> None:
        if settings.environment != "test":
            raise RuntimeError("the test email provider needs ENVIRONMENT=test")

    def send(self, message: EmailMessage) -> str:
        key = self.KEY_PREFIX + message.to.lower()
        pipe = redis_client().pipeline()
        pipe.rpush(key, json.dumps({"to": message.to, "subject": message.subject, "text": message.text}))
        pipe.expire(key, self.TTL)
        pipe.execute()
        return f"test-{uuid.uuid4()}"


def provider_from_settings() -> EmailProvider:
    if settings.email_provider == "test":
        return TestOutboxProvider()
    if settings.email_provider == "resend":
        return ResendProvider(settings.resend_api_key, settings.email_from)
    return ConsoleProvider()
