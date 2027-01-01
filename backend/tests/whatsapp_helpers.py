"""A business with a WhatsApp number, and the whole path: webhook, intake, publisher, sender."""
import json
import time
import uuid
from contextlib import contextmanager

import httpx2
from fastapi.testclient import TestClient
from sqlalchemy import text

import fake_meta
from app.config import settings
from app.db import tenant_session
from app.publisher.publisher import Publisher
from app.queue import EMAIL_QUEUE, WHATSAPP_QUEUE, redis_client
from app.whatsapp.intake import Intake
from app.whatsapp.providers import MetaProvider
from app.whatsapp.sender import PAIR_PREFIX, Sender
from app.whatsapp_main import app


def fresh_number() -> str:
    return str(uuid.uuid4().int)[:15]


class Line:
    """One business and its number, as a test sees them."""

    def __init__(self, world, tenant_id, number):
        self.world, self.tid, self.number = world, tenant_id, number

    def rows(self, sql, **params):
        with tenant_session(self.tid) as s:
            return s.execute(text(sql), params).all()

    def one(self, sql, **params):
        (row,) = self.rows(sql, **params)
        return row

    def receive(self, maker=fake_meta.text_message, *args, **kw):
        """A text, or an event of another kind, for this number: posted, and handled by the intake worker."""
        if isinstance(maker, str):
            maker, args = fake_meta.text_message, (maker,)
        return self.world.deliver(maker(*args, number=self.number, **kw))

    def customer(self, phone="+" + fake_meta.PHONE, name="Sheena"):
        return self.one("INSERT INTO customers (tenant_id, name, phone) VALUES (:t, :n, :p) RETURNING id",
                        t=self.tid, n=name, p=phone).id

    def contacts(self):
        return {c.user_id or c.phone: c for c in self.rows("SELECT * FROM whatsapp_contacts")}

    def received(self):
        return self.rows("SELECT * FROM messages WHERE direction = 'in' ORDER BY event_at, created_at")

    def replies(self):
        return self.rows("SELECT * FROM messages WHERE direction = 'out' ORDER BY created_at")

    def status(self, reply, provider_id, what, **kw):
        return self.world.deliver(fake_meta.status(reply.id, provider_id, what, number=self.number, **kw))


class World:
    def __init__(self, owner_engine, make_tenant, meta):
        self.owner_engine, self._make_tenant, self.meta = owner_engine, make_tenant, meta
        self.web = TestClient(app)  # without "with": the startup check has a test of its own
        self.intake = Intake()
        self.now = time.time
        self.sender = self.new_sender()

    def new_sender(self, timeout=5.0):
        provider = MetaProvider(self.meta.url, "v27.0", httpx2.Client(timeout=timeout))
        return Sender(provider, clock=lambda: self.now(), jitter=lambda a, b: 1.0)

    def business(self, name="Asha Hair", number=None) -> Line:
        line = Line(self, self._make_tenant("wa"), number or fresh_number())
        with self.owner_engine.begin() as c:
            c.execute(text("UPDATE tenants SET name = :n WHERE id = :t"), {"n": name, "t": line.tid})
            # Some time ago, so that a test can send messages from the past.
            c.execute(text("INSERT INTO whatsapp_numbers (tenant_id, phone_number_id, assigned_at) "
                           "VALUES (:t, :p, now() - interval '30 days')"), {"t": line.tid, "p": line.number})
        return line

    def post(self, event) -> int:
        body = event if isinstance(event, bytes) else json.dumps(event).encode()
        return self.web.post("/webhooks/whatsapp", content=body, headers=fake_meta.sign(body)).status_code

    def deliver(self, event) -> str:
        """Posted and handled: what the intake worker made of the event."""
        assert self.post(event) == 200
        with self.owner_engine.connect() as c:
            before = set(c.execute(text("SELECT id FROM whatsapp_events WHERE status = 'pending'")).scalars())
        self.intake.run_once()
        with self.owner_engine.connect() as c:
            states = c.execute(text("SELECT status FROM whatsapp_events WHERE id = ANY(:i)"), {"i": list(before)}).scalars().all()
        return states[0] if len(states) == 1 else str(states)

    def publish(self):
        while Publisher().run_once():
            pass

    def send(self) -> list[str]:
        """Publisher, then the sender until nothing is due."""
        self.publish()
        outcomes = []
        while (outcome := self.sender.run_once(timeout=0.01)) is not None:
            outcomes.append(outcome)
        return outcomes

    def later(self, seconds):
        """Only the sender's clock moves, and the pair limit with it."""
        then = self.now() + seconds
        self.now = lambda: then
        for key in redis_client().scan_iter(PAIR_PREFIX + "*"):
            redis_client().delete(key)


@contextmanager
def open_world(owner_engine, make_tenant, monkeypatch):
    for name, value in {"enabled": True, "app_secret": fake_meta.SECRET, "verify_token": fake_meta.VERIFY_TOKEN,
                        "access_token": fake_meta.TOKEN}.items():
        monkeypatch.setattr(settings, f"whatsapp_{name}", value)
    with owner_engine.begin() as c:
        c.execute(text("DELETE FROM whatsapp_events"))
        c.execute(text("DELETE FROM outbox_events"))
        c.execute(text("DELETE FROM messages"))
        c.execute(text("DELETE FROM conversations"))
        c.execute(text("DELETE FROM whatsapp_contacts"))
        c.execute(text("DELETE FROM whatsapp_numbers"))
    r = redis_client()
    keys = [*r.scan_iter("*whatsapp*"), EMAIL_QUEUE, WHATSAPP_QUEUE]
    r.delete(*keys)
    with fake_meta.FakeMeta().running() as meta:
        yield World(owner_engine, make_tenant, meta)
