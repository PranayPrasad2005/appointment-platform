"""The WhatsApp webhook. Its own app, on its own port:

    uvicorn app.whatsapp_main:app --host 127.0.0.1 --port 8002

Meta must reach it from the internet, so this is the one port a tunnel or proxy
forwards, and nothing else of ours is behind it. It checks that a request is from
Meta, stores it as it came and answers; the intake worker does the rest. Any other
answer than 200 makes Meta send the event again, for up to 7 days.

https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint
"""
import asyncio
import hashlib
import hmac
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse
from starlette.requests import ClientDisconnect

from . import access_log
from .config import settings
from .whatsapp import events

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)
access_log.hide_tokens()

MAX_BODY = 3 * 1024 * 1024  # "Webhook payloads can be up to 3 MB"
READ_TIMEOUT = 15  # seconds for the whole body


@asynccontextmanager
async def _only_if_enabled(_: FastAPI) -> AsyncIterator[None]:
    if not settings.whatsapp_enabled:
        raise RuntimeError("WhatsApp is off: set WHATSAPP_ENABLED=true (SETUP.md 9m)")
    yield


app = FastAPI(title="WhatsApp webhook", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_only_if_enabled)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/webhooks/whatsapp")
def verify(request: Request) -> PlainTextResponse:
    """Meta's check when the webhook is set up: whoever knows our word gets its challenge back."""
    q = request.query_params
    given, expected = q.get("hub.verify_token", ""), settings.whatsapp_verify_token
    known = bool(expected) and hmac.compare_digest(given.encode(), expected.encode())
    if q.get("hub.mode") != "subscribe" or not known:
        log.warning("webhook verification refused")
        raise HTTPException(403, "verification failed")
    return PlainTextResponse(q.get("hub.challenge", "")[:200], headers={"X-Content-Type-Options": "nosniff"})


def signature_ok(body: bytes, header: str) -> bool:
    """Over the bytes as they came: parsed and written again, the same JSON has another signature."""
    secret = settings.whatsapp_app_secret
    if not secret:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), header.encode())


async def _read(request: Request) -> bytes:
    """The body, but never more than MAX_BODY of it: Content-Length may be missing or a lie."""
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared) > MAX_BODY:
        raise HTTPException(413, "too large")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise HTTPException(413, "too large")
    return bytes(body)


@app.post("/webhooks/whatsapp")
async def receive(request: Request) -> dict:
    header = request.headers.get("x-hub-signature-256", "")
    if not header.startswith("sha256="):  # not from Meta: do not even read it
        raise HTTPException(401, "invalid signature")
    try:
        async with asyncio.timeout(READ_TIMEOUT):
            body = await _read(request)
    except (TimeoutError, ClientDisconnect):
        raise HTTPException(408, "the body did not arrive") from None
    if not signature_ok(body, header):
        log.warning("webhook refused: wrong signature")
        raise HTTPException(401, "invalid signature")
    try:
        new = await run_in_threadpool(events.store, body)
    except Exception as exc:
        log.error("webhook not stored, Meta will send it again: %s", events.describe(exc))
        raise HTTPException(503, "try again later") from None
    log.info("webhook stored" if new else "webhook received again")
    return {"status": "ok"}
