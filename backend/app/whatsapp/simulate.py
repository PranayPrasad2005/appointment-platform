"""Play Meta on this machine: signed webhooks for the local webhook app.

    python -m app.whatsapp.simulate message "Hello"                    a message from a customer
    python -m app.whatsapp.simulate message "Hi" --no-phone            from someone with a username
    python -m app.whatsapp.simulate status <message id> delivered      what became of our reply
    python -m app.whatsapp.simulate outbox                             replies kept by WHATSAPP_PROVIDER=test

Development and tests only. It signs with WHATSAPP_APP_SECRET and posts to this machine
and nowhere else. The message goes to the active number (app/whatsapp/numbers.py).
"""
import argparse
import hashlib
import hmac
import json
import time
import uuid
from urllib.parse import urlsplit

import httpx2
from sqlalchemy import create_engine, text

from ..config import LOOPBACK_HOSTS, settings
from ..queue import redis_client
from .providers import TestProvider


def event(number: str, **value) -> bytes:
    metadata = {"display_phone_number": "15550783881", "phone_number_id": number}
    change = {"field": "messages", "value": {"messaging_product": "whatsapp", "metadata": metadata, **value}}
    return json.dumps(
        {"object": "whatsapp_business_account", "entry": [{"id": "102290129340398", "changes": [change]}]}
    ).encode()


def post(url: str, body: bytes) -> int:
    signature = hmac.new(settings.whatsapp_app_secret.encode(), body, hashlib.sha256).hexdigest()
    headers = {"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={signature}"}
    return httpx2.post(url, content=body, headers=headers, timeout=10).status_code


def active_number() -> str:
    engine = create_engine(settings.migrate_database_url)
    with engine.begin() as c:
        c.execute(text("SET LOCAL row_security = off"))
        number = c.execute(text("SELECT phone_number_id FROM whatsapp_numbers WHERE released_at IS NULL")).scalar()
    engine.dispose()
    if number is None:
        raise SystemExit("no active number: python -m app.whatsapp.numbers assign <slug> <any digits>")
    return number


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.whatsapp.simulate")
    parser.add_argument("--url", default="http://127.0.0.1:8002/webhooks/whatsapp")
    commands = parser.add_subparsers(dest="command", required=True)
    message = commands.add_parser("message")
    message.add_argument("text")
    message.add_argument("--phone", default="919876543210", help="digits only, with the country code")
    message.add_argument("--user-id", default="IN.13491208655302741918")
    message.add_argument("--no-phone", action="store_true", help="as if the person had a username")
    status = commands.add_parser("status")
    status.add_argument("message_id", type=uuid.UUID)
    status.add_argument("status", choices=["sent", "delivered", "read", "failed"])
    commands.add_parser("outbox")
    args = parser.parse_args(argv)
    if settings.environment not in ("development", "test"):
        raise SystemExit("only in development and tests")
    if not settings.whatsapp_enabled:
        raise SystemExit("WhatsApp is off: set WHATSAPP_ENABLED=true")
    if urlsplit(args.url).hostname not in LOOPBACK_HOSTS:
        raise SystemExit("only to this machine")

    if args.command == "outbox":
        for entry in redis_client().lrange(TestProvider.KEY, 0, -1):
            sent = json.loads(entry)
            print(f"{sent['id']}  to {sent['phone'] or sent['user_id']}\n    {sent['body']}")
        return
    now = str(int(time.time()))
    if args.command == "message":
        provider_id, phone = f"wamid.simulated-{uuid.uuid4()}", None if args.no_phone else args.phone
        body = event(
            active_number(),
            contacts=[{"profile": {"name": "Test customer"}, "user_id": args.user_id, **({"wa_id": phone} if phone else {})}],
            messages=[{**({"from": phone} if phone else {}), "from_user_id": args.user_id, "id": provider_id,
                       "timestamp": now, "type": "text", "text": {"body": args.text}}],
        )
    else:
        # The console and test providers' own ids are not known here. Ours is enough, as after a timeout.
        sent = [json.loads(e) for e in redis_client().lrange(TestProvider.KEY, 0, -1)]
        known = {e["id"]: e["provider_id"] for e in sent}
        item = {"id": known.get(str(args.message_id), "wamid.simulated"), "status": args.status, "timestamp": now,
                "biz_opaque_callback_data": str(args.message_id)}
        if args.status == "failed":
            item["errors"] = [{"code": 131026, "title": "Message undeliverable"}]
        body = event(active_number(), statuses=[item])
    try:
        print(f"webhook answered {post(args.url, body)}")
    except httpx2.ConnectError:
        raise SystemExit(f"nothing listens at {args.url}: start the webhook app first") from None


if __name__ == "__main__":
    main()
