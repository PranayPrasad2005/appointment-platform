"""A Meta that runs on this machine: a real HTTP server for what we send, and signed webhooks.

Payloads are copied from Meta's pages (read 2027-01-01), with their example values:
.../whatsapp/webhooks/reference/messages/{text,status,system,unsupported} and
.../whatsapp/messages/{text-messages,send-messages}.
"""
import copy
import hashlib
import hmac
import json
import threading
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SECRET, VERIFY_TOKEN, TOKEN = "test-app-secret", "test-verify-token", "EAAJB-test-access-token"
PHONE, USER_ID, NEW_USER_ID = "16505551234", "US.10230984751029384756", "US.13491208655302741918"
NUMBER, OWN_PHONE = "106540352242922", "15550783881"
NAME, WORDS = "Sheena Nelson", "Does it come in another color?"


def sign(body: bytes, secret: str = SECRET) -> dict:
    return {"X-Hub-Signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
            "Content-Type": "application/json"}


def envelope(value: dict, number: str = NUMBER, field: str = "messages") -> dict:
    metadata = {"display_phone_number": OWN_PHONE, "phone_number_id": number}
    return {
        "object": "whatsapp_business_account",
        "entry": [{"id": "102290129340398", "changes": [
            {"value": {"messaging_product": "whatsapp", "metadata": metadata, **value}, "field": field}]}],
    }


def new_id() -> str:
    """Like Meta's, which hold the phone number in base64."""
    return f"wamid.HBgLMTY1MDU1NTEyMzQVAgASGBQ{uuid.uuid4().hex.upper()}A="


def _at(at) -> str:
    return str(int(time.time() if at is None else at))


def text_message(text=WORDS, *, phone=PHONE, user_id=USER_ID, at=None, id=None, number=NUMBER) -> dict:
    contact, message = {"profile": {"name": NAME}}, {}
    if phone:
        contact["wa_id"] = message["from"] = phone
    if user_id:
        contact["user_id"] = message["from_user_id"] = user_id
    message |= {"id": id or new_id(), "timestamp": _at(at), "type": "text", "text": {"body": text}}
    return envelope({"contacts": [contact], "messages": [message]}, number)


def typed_message(kind: str, content, **kw) -> dict:
    event = text_message(**kw)
    message = event["entry"][0]["changes"][0]["value"]["messages"][0]
    del message["text"]
    message |= {"type": kind, kind: content}
    return event


def changed_number(*, previous=USER_ID, new=NEW_USER_ID, phone=PHONE, new_phone="12195555358", at=None, number=NUMBER) -> dict:
    system = {"body": f"User {NAME} changed from {phone} to {new_phone}", "wa_id": new_phone,
              "type": "user_changed_number", "user_id": new}
    if previous:
        system["previous_user_id"] = previous
    return envelope({"messages": [{"from": phone, "id": new_id(), "timestamp": _at(at), "system": system, "type": "system"}]},
                    number)


def changed_user_id(*, previous=USER_ID, new=NEW_USER_ID, at=None, number=NUMBER) -> dict:
    system = {"body": f"User changed from {previous} to {new}", "type": "user_changed_user_id", "user_id": new,
              "previous_user_id": previous}
    return envelope({"messages": [{"id": new_id(), "timestamp": _at(at), "system": system, "type": "system"}]}, number)


def status(message_id, provider_id, what, *, at=None, number=NUMBER, code=131026) -> dict:
    item = {"id": provider_id, "status": what, "timestamp": _at(at), "recipient_id": PHONE, "recipient_user_id": USER_ID,
            "pricing": {"billable": False, "pricing_model": "PMP", "type": "free_customer_service", "category": "service",
                        "subtype": "free_tier"}}
    if message_id:
        item["biz_opaque_callback_data"] = str(message_id)
    value = {"contacts": [{"profile": {"name": NAME}, "wa_id": PHONE, "user_id": USER_ID}], "statuses": [item]}
    if what == "failed":
        del value["contacts"], item["recipient_user_id"], item["pricing"]
        item["errors"] = [{"code": code, "title": "Message undeliverable", "message": "Message undeliverable",
                           "error_data": {"details": "Message Undeliverable."},
                           "href": "/documentation/business-messaging/whatsapp/support/error-codes"}]
    return envelope(value, number)


def status_like(what, **kw) -> dict:
    """A status word that Meta may invent tomorrow."""
    return status(None, new_id(), what, **kw)


def joined(*events: dict) -> dict:
    """Several updates in one POST, as Meta batches them."""
    out = copy.deepcopy(events[0])
    for event in events[1:]:
        out["entry"] += event["entry"]
    return out


def error(code: int, http: int = 400, message: str = f"(#131056) too many messages to {PHONE}"):
    return http, {"error": {"message": message, "type": "OAuthException", "code": code, "fbtrace_id": "Az8or2yhqkZfEZ"}}


class FakeMeta:
    """Answers POST /v27.0/<number>/messages. `plan` holds what to do with the next requests: an
    (http status, body) pair, "hang", "cut" or "garbage"; afterwards it accepts everything."""

    def __init__(self):
        self.plan: list = []
        self.requests: list[dict] = []
        self.release = threading.Event()  # ends a "hang"
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                provider_id = new_id()
                outer.requests.append({"path": self.path, "auth": self.headers["Authorization"], "body": body,
                                       "provider_id": provider_id})
                step = outer.plan.pop(0) if outer.plan else None
                if step == "hang":
                    outer.release.wait(20)
                    return
                if step == "cut":
                    self.close_connection = True
                    return
                to = body.get("to")
                contact = {"input": to, "wa_id": to.lstrip("+")} if to else {"input": body["recipient"], "user_id": body["recipient"]}
                answer = {"messaging_product": "whatsapp", "contacts": [contact], "messages": [{"id": provider_id}]}
                http, answer = step if isinstance(step, tuple) else (200, answer)
                raw = b"<html>oops</html>" if step == "garbage" else json.dumps(answer).encode()
                self.send_response(http)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    @contextmanager
    def running(self):
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self.release.set()
            self.server.shutdown()
            self.server.server_close()
