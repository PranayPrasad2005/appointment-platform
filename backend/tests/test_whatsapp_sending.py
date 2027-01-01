"""The fixed reply on its way to Meta: once, in time, and never twice when nobody knows."""
import json
import logging

import httpx2
import pytest
from sqlalchemy import text

import fake_meta
from app.config import settings
from app.email.render import render
from app.queue import EMAIL_QUEUE, WHATSAPP_QUEUE, redis_client
from app.whatsapp import simulate
from app.whatsapp.providers import ConsoleProvider, MetaProvider, NotSent, OutgoingText, TestProvider
from app.whatsapp.sender import Sender
from fake_meta import PHONE, TOKEN, USER_ID, error


def reply_of(line):
    (reply,) = line.replies()
    return reply


@pytest.fixture()
def line(world):
    line = world.business()
    line.receive()
    return line


def delayed():
    return [(json.loads(j), due) for j, due in redis_client().zrange(Sender.delayed, 0, -1, withscores=True)]


# --- the reply ---------------------------------------------------------------------------------

def test_the_business_answers_with_its_booking_link(world, line):
    assert world.send() == ["accepted"]
    slug = line.one("SELECT slug FROM tenants").slug
    (request,) = world.meta.requests
    assert request["path"] == f"/v27.0/{line.number}/messages" and request["auth"] == f"Bearer {TOKEN}"
    reply = reply_of(line)
    assert request["body"] == {
        "messaging_product": "whatsapp", "recipient_type": "individual", "to": "+" + PHONE, "type": "text",
        "text": {"preview_url": False,
                 "body": f"Hello, this is Asha Hair. You can book an appointment here: {settings.app_base_url}/book/{slug}"},
        "biz_opaque_callback_data": str(reply.id),
    }
    assert (reply.status, reply.attempts, reply.provider_message_id) == ("accepted", 1, request["provider_id"])
    event = line.one("SELECT payload FROM outbox_events WHERE event_type = 'whatsapp.message_queued'")
    assert set(event.payload) == {"message_id", "conversation_id"}


def test_a_name_cannot_smuggle_in_a_link(world):
    line = world.business("Prize at evil.com")
    line.receive()
    assert "evil.com" not in reply_of(line).body and "evil. com" in reply_of(line).body


def test_someone_without_a_phone_is_answered_by_user_id(world):
    line = world.business()
    line.receive(phone=None)
    assert world.send() == ["accepted"]
    body = world.meta.requests[0]["body"]
    assert body["recipient"] == USER_ID and "to" not in body


def test_one_reply_in_12_hours(world, line):
    line.receive("anyone there?")
    assert len(line.replies()) == 1
    line.rows("UPDATE conversations SET last_auto_reply_at = now() - interval '11 hours 59 minutes' RETURNING id")
    line.receive("hello?")
    assert len(line.replies()) == 1
    line.rows("UPDATE conversations SET last_auto_reply_at = now() - interval '12 hours 1 minute' RETURNING id")
    line.receive("me again")
    assert len(line.replies()) == 2
    line.receive(user_id="IN.1", phone="919876543210")  # another person has their own 12 hours
    assert len(line.replies()) == 3


def test_no_reply_while_the_booking_page_is_off(world):
    line = world.business()
    line.rows("UPDATE tenants SET public_booking_enabled = false RETURNING id")
    line.receive()
    assert len(line.received()) == 1 and line.replies() == []


def test_a_second_job_for_the_same_message_sends_nothing(world, line):
    world.publish()
    r = redis_client()
    job = r.lindex(WHATSAPP_QUEUE, 0)
    assert json.loads(job)["payload"] == {"tenant_id": str(line.tid)}  # ids only
    r.lpush(WHATSAPP_QUEUE, job)
    assert world.send() == ["accepted", "skipped"] and len(world.meta.requests) == 1


# --- checked again right before sending --------------------------------------------------------------

@pytest.mark.parametrize("change,reason", [
    ("UPDATE conversations SET window_expires_at = now() + interval '30 seconds' RETURNING id", "window closed"),
    ("UPDATE tenants SET public_booking_enabled = false RETURNING id", "booking page off"),
])
def test_what_changed_while_it_waited_stops_it(world, line, change, reason):
    line.rows(change)
    assert world.send() == ["cancelled"]
    assert (reply_of(line).status, reply_of(line).error) == ("cancelled", reason) and world.meta.requests == []


def test_a_released_number_sends_nothing(world, line):
    with world.owner_engine.begin() as c:
        c.execute(text("UPDATE whatsapp_numbers SET released_at = now()"))
    assert world.send() == ["cancelled"]
    assert reply_of(line).error == "number released" and world.meta.requests == []


def test_a_changed_user_id_gets_the_reply_under_the_new_one(world, line):
    line.receive("same phone, new id", user_id=fake_meta.NEW_USER_ID)
    line.receive(fake_meta.changed_user_id)
    world.send()
    world.later(7)
    world.send()
    assert {r["body"].get("to") for r in world.meta.requests} == {"+" + PHONE}
    line.receive(fake_meta.changed_user_id, previous=fake_meta.NEW_USER_ID, new="US.3")
    assert line.contacts()["US.3"].phone is None


def test_six_seconds_between_two_messages_to_one_person(world, line):
    line.rows("UPDATE conversations SET last_auto_reply_at = NULL RETURNING id")
    line.receive("two")
    line.receive(user_id="IN.1", phone="919876543210")
    assert world.send() == ["accepted", "waiting", "accepted"]  # the other person does not wait
    ((job, due),) = delayed()
    assert 0 < due - world.now() <= 6.5 and job["attempts"] == 0
    world.later(7)
    assert world.send() == ["accepted"] and len(world.meta.requests) == 3


# --- refused, too fast, down ------------------------------------------------------------------------

@pytest.mark.parametrize("answer,wait", [
    (error(131056), 1), (error(130429, 429), 10), (error(80007), 10), (error(4, 403), 10), (error(131016, 503), 10),
    (error(131000, 500), 10), ((429, {}), 10), ((429, "slow down"), 10),
])
def test_certainly_not_sent_is_tried_again(world, line, answer, wait):
    world.meta.plan = [answer]
    assert world.send() == ["retry"]
    reply = reply_of(line)
    assert (reply.status, reply.attempts) == ("queued", 1)
    assert delayed()[0][1] == pytest.approx(world.now(), abs=wait + 2)
    world.later(wait + 1)
    assert world.send() == ["accepted"]
    assert (reply_of(line).status, reply_of(line).attempts, reply_of(line).error) == ("accepted", 2, None)


def test_too_fast_for_one_person_waits_4_to_the_x(world, line):
    world.meta.plan = [error(131056)] * 4
    waits = []
    for _ in range(4):
        now = world.now()
        assert world.send() == ["retry"]
        waits.append(round(delayed()[0][1] - now))
        world.later(waits[-1] + 1)
    assert waits == [1, 4, 16, 64]
    assert world.send() == ["accepted"]


def test_retries_end_when_the_window_closes(world, line):
    world.meta.plan = [error(130429, 429)] * 1000
    world.send()
    world.later(24 * 3600)
    assert world.send() == ["cancelled"]
    assert reply_of(line).error == "window closed" and len(world.meta.requests) == 1


@pytest.mark.parametrize("answer", [error(131047), error(131026), error(100), error(10, 403), (404, {}), (400, "no")])
def test_refused_is_final(world, line, answer):
    world.meta.plan = [answer]
    assert world.send() == ["failed"]
    code = answer[1]["error"]["code"] if isinstance(answer[1], dict) and answer[1] else None
    assert (reply_of(line).status, reply_of(line).error) == ("failed", f"error {code}" if code else f"http {answer[0]}")
    assert delayed() == []


def test_no_connection_means_not_sent(world, line):
    real = world.sender.provider
    world.sender.provider = MetaProvider("http://127.0.0.1:1", "v27.0", httpx2.Client(timeout=5))
    assert world.send() == ["retry"] and reply_of(line).status == "queued"
    world.sender.provider = real
    world.later(11)
    assert world.send() == ["accepted"]


# --- nobody knows -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("step", ["hang", "cut", "garbage", (200, {"messages": []}), (502, "<html>"), error(2, 500)], ids=str)
def test_it_may_have_been_sent_so_it_is_never_sent_again(world, line, step):
    world.sender = world.new_sender(timeout=0.3)
    world.meta.plan = [step]
    assert world.send() == ["unknown"]
    reply = reply_of(line)
    assert (reply.status, reply.provider_message_id, reply.attempts) == ("unknown", None, 1)
    world.later(3600)
    world.publish()
    redis_client().lpush(WHATSAPP_QUEUE, json.dumps({"id": str(reply.id), "payload": {"tenant_id": str(line.tid)}}))
    assert world.send() == ["skipped"] and len(world.meta.requests) == 1
    # It had been sent. Meta's webhook says so, with our own id and the one that we never saw.
    pid = world.meta.requests[0]["provider_id"]
    assert line.status(reply, pid, "delivered") == "done"
    reply = reply_of(line)
    assert (reply.status, reply.provider_message_id, reply.error) == ("delivered", pid, None)


def test_the_sender_dies_while_sending(world, line, monkeypatch):
    class Killed(BaseException):
        pass

    def die(*_):
        raise Killed

    world.publish()
    monkeypatch.setattr(world.sender.provider, "send", die)
    raw = redis_client().lindex(WHATSAPP_QUEUE, 0)
    with pytest.raises(Killed):
        world.sender.process(raw)
    assert reply_of(line).status == "sending"
    world.sender = world.new_sender()  # the next sender finds the job again
    assert world.send() == ["unknown"] and world.meta.requests == []


def test_the_database_fails_after_sending(world, line, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(Sender, "_settle", staticmethod(lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))))
        assert world.send() == ["retry"]
    world.later(11)
    assert world.send() == ["unknown"] and len(world.meta.requests) == 1


def test_the_database_fails_before_sending(world, line, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(Sender, "_obstacle", staticmethod(lambda *a: (_ for _ in ()).throw(RuntimeError("down"))))
        assert world.send() == ["retry"] and world.meta.requests == []
    world.later(11)
    assert world.send() == ["accepted"]


def test_a_status_that_is_faster_than_metas_answer(world, line, monkeypatch):
    real, reply = world.sender.provider.send, reply_of(line)

    def send(message, token):
        provider_id = real(message, token)
        line.status(reply, provider_id, "delivered")
        return provider_id

    monkeypatch.setattr(world.sender.provider, "send", send)
    assert world.send() == ["accepted"]
    assert reply_of(line).status == "delivered"  # not moved back


def test_malformed_jobs_go_to_the_dead_list(world):
    for raw in ("nonsense", "[]", "{}", '{"id": "x", "payload": {}}'):
        assert world.sender.process(raw) == "dead"
    assert redis_client().llen(Sender.dead) == 4


# --- error 190 -----------------------------------------------------------------------------------------------

def test_a_rejected_token_tells_the_operator_once_an_hour_and_waits(world):
    line = world.business()
    for n in range(3):
        line.receive(user_id=f"IN.{n}", phone=f"91987654321{n}")
    world.meta.plan = [error(190, 401)] * 3
    assert world.send() == ["retry"] * 3
    jobs = [json.loads(j) for j in redis_client().lrange(EMAIL_QUEUE, 0, -1)]
    (job,) = [j for j in jobs if j["kind"] == "operator_email"]
    assert job["payload"]["template"] == "whatsapp_token_rejected"
    mail = render("whatsapp_token_rejected", job["payload"]["context"])
    number = line.one("SELECT id FROM whatsapp_numbers").id
    assert str(number) in mail.text and "190" in mail.html
    for secret in (TOKEN, "91987654321", line.number, "too many messages"):
        assert secret not in mail.text + json.dumps(job)
    (marker,) = redis_client().keys("operator-alert:whatsapp-token:*")
    assert 3500 < redis_client().ttl(marker) <= 3600
    world.later(601)
    assert world.send() == ["accepted"] * 3  # the token was replaced


# --- console and test providers, and the simulator ------------------------------------------------------------

def test_console_and_test_providers(world, line, capsys, monkeypatch):
    message = OutgoingText(reply_of(line).id, line.number, None, USER_ID, "Hello")
    assert ConsoleProvider().send(message, "").startswith("console-")
    out = capsys.readouterr().out
    assert USER_ID in out and "Hello" in out and str(message.id) in out
    assert USER_ID not in repr(message) and "Hello" not in repr(message)
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(RuntimeError):
        TestProvider()


def test_the_simulator_plays_the_whole_path(world, monkeypatch, capsys):
    line = world.business()
    world.sender.provider = TestProvider()
    monkeypatch.setattr(simulate, "post", lambda url, body: world.web.post("/webhooks/whatsapp", content=body,
                                                                           headers=fake_meta.sign(body)).status_code)
    simulate.main(["message", "Hello", "--no-phone"])
    assert "answered 200" in capsys.readouterr().out
    world.intake.run_once()
    assert world.send() == ["accepted"]
    simulate.main(["outbox"])
    out = capsys.readouterr().out
    assert str(reply_of(line).id) in out and "/book/" in out
    simulate.main(["status", str(reply_of(line).id), "read"])
    world.intake.run_once()
    assert reply_of(line).status == "read"
    with pytest.raises(SystemExit, match="only to this machine"):
        simulate.main(["--url", "https://example.com/", "message", "x"])
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(SystemExit, match="only in development"):
        simulate.main(["message", "x"])


# --- nothing personal in the logs ------------------------------------------------------------------------------

def test_no_log_line_holds_anything_personal_or_secret(world, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    line = world.business()
    line.customer()
    line.receive()
    world.sender = world.new_sender(timeout=0.3)
    for step in (error(131056), error(190, 401), "hang"):
        world.meta.plan.append(step)
        world.send()
        world.later(601)
    reply = reply_of(line)
    assert reply.status == "unknown"
    pid = world.meta.requests[-1]["provider_id"]
    line.status(reply, pid, "failed")
    line.status(reply, fake_meta.new_id(), "read")  # the wrong one: a warning
    line.receive(fake_meta.changed_number)
    line.receive(phone=None, user_id="IN.55555")
    world.send()
    world.web.post("/webhooks/whatsapp", content=b"{}", headers=fake_meta.sign(b"{}", "wrong"))
    world.web.get("/webhooks/whatsapp", params={"hub.verify_token": "wrong"})

    # A database error that quotes the row: too long for its column.
    from app.whatsapp import intake
    real = intake.receive
    monkeypatch.setattr(intake, "receive", lambda s, t, n, m, now: real(s, t, n, intake.Message(
        m.number, m.at, "wamid." + "x" * 600, m.type, m.text, m.user_id, m.phone), now))
    assert line.receive() == "pending"
    assert "23514" in caplog.text  # the code of a violated check is all there is

    ours = [r for r in caplog.records if r.name.startswith("app")]
    assert len(ours) > 15
    logged = "\n".join(f"{r.getMessage()} {r.exc_text or ''}" for r in caplog.records)
    for secret in (PHONE, "12195555358", USER_ID, fake_meta.NEW_USER_ID, "IN.55555", "wamid", "HBgL", fake_meta.WORDS,
                   fake_meta.NAME, "Asha Hair", "/book/", TOKEN, fake_meta.SECRET, fake_meta.VERIFY_TOKEN, "too many messages"):
        assert secret not in logged, secret
    with world.owner_engine.connect() as c:  # nor the columns that hold errors
        errors = c.execute(text("SELECT last_error FROM whatsapp_events WHERE last_error IS NOT NULL")).scalars().all()
    assert errors == ["IntegrityError 23514"]


def test_the_access_log_hides_the_verify_token():
    from app.access_log import HideTokens

    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s "%s %s"', (
        "1.2.3.4", "GET", "/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=s3cret&hub.challenge=1"), None)
    HideTokens().filter(record)
    assert "s3cret" not in record.getMessage() and "hub.challenge=1" in record.getMessage()


def test_not_sent_carries_a_code_but_no_words_of_metas():
    response = httpx2.Response(400, json=error(131056)[1])
    with pytest.raises(NotSent) as raised:
        MetaProvider._read(response)
    assert (raised.value.code, str(raised.value)) == (131056, "error 131056")
