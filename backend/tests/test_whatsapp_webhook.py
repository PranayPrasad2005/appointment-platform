"""The webhook app and its store: only Meta gets in, and every event is kept once."""
import json
import subprocess
import sys
import threading
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import fake_meta
from app import whatsapp_main
from app.config import META_API_URL, Settings, settings
from app.publisher import cleanup
from app.whatsapp import events
from app.whatsapp.intake import MAX_ATTEMPTS
from conftest import ROOT
from fake_meta import sign, text_message

URL = "/webhooks/whatsapp"


def stored(world):
    with world.owner_engine.connect() as c:
        return c.execute(text("SELECT * FROM whatsapp_events ORDER BY received_at")).all()


# --- GET: Meta checks the address ---------------------------------------------------------

def test_verification_answers_the_challenge_only_to_the_right_token(world):
    good = {"hub.mode": "subscribe", "hub.challenge": "1158201444", "hub.verify_token": fake_meta.VERIFY_TOKEN}
    answer = world.web.get(URL, params=good)
    assert (answer.status_code, answer.text) == (200, "1158201444")
    assert answer.headers["content-type"].startswith("text/plain")  # never a page with a script in it
    for bad in ({"hub.verify_token": "wrong"}, {"hub.verify_token": ""}, {"hub.mode": "unsubscribe"}, {"hub.verify_token": "é"}):
        answer = world.web.get(URL, params={**good, **bad})
        assert answer.status_code == 403 and "1158201444" not in answer.text
    assert world.web.get(URL).status_code == 403


def test_without_a_verify_token_or_secret_nobody_gets_in(world, monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_verify_token", "")
    monkeypatch.setattr(settings, "whatsapp_app_secret", "")
    assert world.web.get(URL, params={"hub.mode": "subscribe", "hub.verify_token": ""}).status_code == 403
    assert world.web.post(URL, content=b"{}", headers=sign(b"{}", "")).status_code == 401


# --- POST ----------------------------------------------------------------------------------

def test_only_a_signature_over_the_exact_bytes_is_accepted(world):
    body = json.dumps(text_message()).encode()
    good = sign(body)["X-Hub-Signature-256"]
    bad = [None, "", "sha256=", good[:-1], good.replace("sha256=", "sha1="), good.removeprefix("sha256="),
           sign(body, "another secret")["X-Hub-Signature-256"], "sha256=é"]
    for header in bad:
        headers = {} if header is None else {"X-Hub-Signature-256": header.encode()}
        assert world.web.post(URL, content=body, headers=headers).status_code == 401, header
    # The same JSON, written differently.
    again = json.dumps(json.loads(body), indent=1).encode()
    assert world.web.post(URL, content=again, headers={"X-Hub-Signature-256": good}).status_code == 401
    assert stored(world) == []
    assert world.web.post(URL, content=body, headers={"X-Hub-Signature-256": good}).status_code == 200
    assert bytes(stored(world)[0].body) == body


def test_a_body_over_3_mb_is_refused_even_without_its_length(world):
    limit = whatsapp_main.MAX_BODY
    fits, too_long = b"x" * limit, b"x" * (limit + 1)
    assert world.web.post(URL, content=too_long, headers=sign(too_long)).status_code == 413
    read = []

    def chunks():
        for _ in range(100):
            read.append(1)
            yield b"x" * (limit // 10)

    assert world.web.post(URL, content=chunks(), headers=sign(b"")).status_code == 413
    assert stored(world) == []
    assert world.web.post(URL, content=fits, headers=sign(fits)).status_code == 200


def test_a_body_that_does_not_arrive_is_given_up(world, monkeypatch):
    async def never(_):
        raise TimeoutError

    monkeypatch.setattr(whatsapp_main, "_read", never)
    assert world.post(text_message()) == 408


def test_database_down_means_meta_sends_it_again(world, monkeypatch, caplog):
    def down(_):
        raise RuntimeError(f"could not store {fake_meta.PHONE}")

    monkeypatch.setattr(events, "store", down)
    assert world.post(text_message()) == 503
    assert "RuntimeError" in caplog.text and fake_meta.PHONE not in caplog.text


def test_the_app_shows_nothing_else(world):
    assert world.web.get("/health").json() == {"status": "ok"}
    for path in ("/", "/docs", "/redoc", "/openapi.json", "/auth/login", "/internal/automation/due/reminder", "/public/x"):
        assert world.web.get(path).status_code == 404, path


def test_the_other_apps_do_not_serve_the_webhook(api):
    from app.internal_main import app as internal

    assert api.get(URL).status_code == 404
    assert TestClient(internal).get(URL).status_code == 404


def test_it_does_not_start_when_whatsapp_is_off():
    assert settings.whatsapp_enabled is False  # the default
    with pytest.raises(RuntimeError, match="WHATSAPP_ENABLED"), TestClient(whatsapp_main.app):
        pass
    for module in ("intake", "sender"):
        run = subprocess.run([sys.executable, "-m", f"app.whatsapp.{module}"], cwd=ROOT / "backend",
                             capture_output=True, text=True, timeout=60)
        assert run.returncode == 1 and "WHATSAPP_ENABLED" in run.stderr


# --- the store -----------------------------------------------------------------------------

def test_the_same_body_is_stored_once_even_at_the_same_moment(world):
    body = json.dumps(text_message()).encode()
    results = []
    threads = [threading.Thread(target=lambda: results.append(events.store(body))) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == [False] * 7 + [True]
    assert len(stored(world)) == 1


@pytest.mark.parametrize("body", [
    b"", b"not json", b"[]", b"null", b"[" * 5000, b'{"object": "page"}', b'{"object": "whatsapp_business_account"}',
    b'{"object": "whatsapp_business_account", "entry": [1, {"changes": [null, {"field": "messages", "value": []}]}]}',
], ids=range(8))
def test_a_signed_body_we_cannot_read_is_ignored(world, body):
    assert world.deliver(body) == "ignored"


@pytest.mark.parametrize("event", [
    # The sample that App Dashboard sends has made-up ids.
    text_message(number="123456123"),
    fake_meta.status(None, fake_meta.new_id(), "sent", number="123456123"),
], ids=["sample message", "sample status"])
def test_an_unknown_number_is_ignored(world, event):
    line = world.business()
    assert world.deliver(event) == "ignored"
    assert line.received() == [] and line.contacts() == {} and line.replies() == []


def test_unknown_fields_and_types_are_ignored(world):
    line = world.business()
    value = {"message_template_id": 1, "event": "APPROVED"}
    assert world.deliver(fake_meta.envelope(value, line.number, "message_template_status_update")) == "ignored"
    echo = text_message(number=line.number)
    echo["entry"][0]["changes"][0]["field"] = "smb_message_echoes"
    assert world.deliver(echo) == "ignored"
    assert line.receive(fake_meta.typed_message, "hologram", {"id": "1"}) == "ignored"
    assert line.receive(fake_meta.status_like, "teleported") == "ignored"
    assert line.received() == []


def test_raw_events_are_deleted_after_7_days_and_ignored_ones_after_1(world):
    line = world.business()
    line.receive()
    world.deliver(text_message(number="123456123"))
    ages = {"done": ["6 days 23 hours", "7 days 1 hour"], "ignored": ["23 hours", "25 hours"],
            "pending": ["6 days", "8 days"], "dead": ["6 days", "8 days"]}
    with world.owner_engine.begin() as c:
        c.execute(text("DELETE FROM whatsapp_events"))
        for status, (young, old) in ages.items():
            for name, age in (("young", young), ("old", old)):
                c.execute(text("INSERT INTO whatsapp_events (body_hash, body, status, received_at) "
                               "VALUES (:h, 'x', :s, now() - CAST(:a AS interval))"), {"h": f"{name} {status}", "s": status, "a": age})
    assert cleanup.run()["whatsapp_events"] == 4
    assert {r.body_hash for r in stored(world)} == {f"young {s}" for s in ages}
    assert len(line.received()) == 1  # the message itself stays


def test_a_failing_event_is_tried_again_and_dies_in_the_end(world, monkeypatch, caplog):
    line = world.business()
    monkeypatch.setattr("app.whatsapp.intake.backoff_seconds", lambda n: 0)
    monkeypatch.setattr("app.whatsapp.intake.receive", lambda *a: (_ for _ in ()).throw(ValueError(f"row ({fake_meta.PHONE})")))
    world.post(fake_meta.joined(text_message(number=line.number), fake_meta.changed_user_id(number=line.number)))
    for _ in range(MAX_ATTEMPTS):
        assert world.intake.run_once() == 1
    assert world.intake.run_once() == 0
    (event,) = stored(world)
    assert (event.status, event.attempts, event.last_error) == ("dead", MAX_ATTEMPTS, "ValueError")
    assert any(r.levelname == "ERROR" and str(event.id) in r.getMessage() for r in caplog.records)
    assert fake_meta.PHONE not in caplog.text


def test_one_bad_message_does_not_hold_up_the_others(world, monkeypatch):
    from app.whatsapp import intake

    line, real = world.business(), intake.receive

    def receive(s, tenant, number, message, now):
        if message.text == "bad":
            raise ValueError
        real(s, tenant, number, message, now)

    monkeypatch.setattr(intake, "receive", receive)
    bad, good = text_message("bad", number=line.number), text_message("good", number=line.number)
    assert world.deliver(fake_meta.joined(bad, good)) == "pending"
    assert [m.body for m in line.received()] == ["good"]
    monkeypatch.setattr(intake, "receive", real)
    with world.owner_engine.begin() as c:
        c.execute(text("UPDATE whatsapp_events SET next_attempt_at = now()"))
    world.intake.run_once()
    assert sorted(m.body for m in line.received()) == ["bad", "good"]


def test_a_worker_that_died_loses_its_event_to_the_next(world):
    line = world.business()
    world.post(text_message(number=line.number))
    (first,) = events.claim(10, 1)
    assert events.claim(10, 1) == []  # taken
    time.sleep(1.1)
    (second,) = events.claim(10, 60)
    assert second.id == first.id
    assert events.finish(first, "done") is False  # too late: not its event any more
    assert world.intake.process(second) == "done"
    assert len(line.received()) == 1


# --- settings --------------------------------------------------------------------------------

ON = {"whatsapp_enabled": True, "whatsapp_app_secret": "s3cret-app", "whatsapp_verify_token": "s3cret-verify"}


def test_nothing_is_needed_while_it_is_off():
    Settings(whatsapp_provider="meta", whatsapp_api_url="https://elsewhere.example")


@pytest.mark.parametrize("change,message", [
    ({"whatsapp_app_secret": ""}, "WHATSAPP_APP_SECRET"),
    ({"whatsapp_verify_token": ""}, "WHATSAPP_VERIFY_TOKEN"),
    ({"whatsapp_provider": "meta"}, "WHATSAPP_ACCESS_TOKEN"),
    ({"whatsapp_provider": "carrier pigeon"}, "WHATSAPP_PROVIDER"),
    ({"whatsapp_api_version": "27"}, "WHATSAPP_API_VERSION"),
    ({"whatsapp_api_url": "https://elsewhere.example"}, "WHATSAPP_API_URL"),
    ({"whatsapp_api_url": "http://localhost.elsewhere.example"}, "WHATSAPP_API_URL"),
])
def test_what_it_needs_once_it_is_on(change, message):
    with pytest.raises(ValueError, match=message) as raised:
        Settings(**{**ON, **change})
    assert "s3cret" not in str(raised.value)


def test_production_needs_the_real_provider_and_the_real_address():
    from settings_helpers import SECRETS

    production = {**SECRETS, "environment": "production", "email_provider": "resend", "resend_api_key": "re_x", **ON}
    for provider in ("console", "test"):
        with pytest.raises(ValueError, match=f"WHATSAPP_PROVIDER={provider}"):
            Settings(**production, whatsapp_provider=provider)
    real = {**production, "whatsapp_provider": "meta", "whatsapp_access_token": "t"}
    assert Settings(**real).whatsapp_api_url == META_API_URL
    with pytest.raises(ValueError, match="WHATSAPP_API_URL"):
        Settings(**real, whatsapp_api_url="http://127.0.0.1:9")
