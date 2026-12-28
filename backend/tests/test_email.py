"""Email: templates, providers (console, Resend) and the queue worker."""
import dataclasses
import json
import logging
import threading
import time
import uuid

import httpx2
import pytest

from app.config import Settings
from app.email.jobs import (
    queue_account_exists_email,
    queue_invitation_email,
    queue_reset_request,
    queue_verify_email,
)
from app.email.providers import (
    AlreadyAcceptedError,
    ConsoleProvider,
    EmailMessage,
    PermanentEmailError,
    ResendProvider,
    TransientEmailError,
)
from app.email.render import TemplateError, render
from app.email.worker import DEAD, DELAYED, DONE_PREFIX, LOCK_KEY, PROCESSING, EmailWorker, backoff_seconds
from sqlalchemy import text

from app.db import tenant_session, user_session
from app.queue import EMAIL_QUEUE, enqueue, redis_client
from settings_helpers import SECRETS

NOW = 1_800_000_000.0


# For jobs whose auth_email_log row a test does not check. No such user exists,
# so recording fails (and is only logged): sending must not depend on it.
NOBODY = uuid.uuid4()


@pytest.fixture(autouse=True)
def empty_email_queues(owner_engine):
    r = redis_client()
    r.delete(EMAIL_QUEUE, PROCESSING, DELAYED, DEAD, LOCK_KEY)
    for key in r.scan_iter(DONE_PREFIX + "*"):
        r.delete(key)


class RecordingProvider:
    """Records messages; fails with the given errors first, then succeeds."""

    name = "recording"

    def __init__(self, *failures):
        self.failures = list(failures)
        self.sent: list[EmailMessage] = []
        self.calls = 0

    def send(self, message):
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        self.sent.append(message)
        return f"provider-{len(self.sent)}"


def make_worker(provider=None, clock=lambda: NOW, lock_ttl=30.0):
    return EmailWorker(provider or RecordingProvider(), clock=clock, jitter=lambda a, b: 1.0, lock_ttl=lock_ttl)


def dead_letters():
    return [json.loads(x) for x in redis_client().lrange(DEAD, 0, -1)]


def delayed():
    return [(json.loads(job), score) for job, score in redis_client().zrange(DELAYED, 0, -1, withscores=True)]


def make_due():
    """Pretend the retry time has come for every delayed job."""
    r = redis_client()
    for job in r.zrange(DELAYED, 0, -1):
        r.zadd(DELAYED, {job: 0})


# --- templates --------------------------------------------------------------

def test_verify_email_renders_subject_text_and_html():
    out = render("verify_email", {"business_name": "Acme Hair", "verify_url": "http://x/verify-email?token=abc"})
    assert out.subject == "Confirm your email address"
    assert "Acme Hair" in out.text and "http://x/verify-email?token=abc" in out.text
    assert '<a href="http://x/verify-email?token=abc">' in out.html
    assert not out.text.startswith("Subject")


def test_html_escapes_values_but_text_keeps_them():
    out = render("verify_email", {"business_name": '<script>alert(1)</script> & "Co"', "verify_url": "http://x/?a=1&b=2"})
    assert "<script>" not in out.html
    assert "&lt;script&gt;" in out.html
    assert 'href="http://x/?a=1&amp;b=2"' in out.html
    assert '<script>alert(1)</script> & "Co"' in out.text


def test_account_exists_template():
    out = render("account_exists", {"reset_url": "http://x/forgot-password"})
    assert out.subject == "Someone tried to sign up with your email"
    assert "http://x/forgot-password" in out.text and 'href="http://x/forgot-password"' in out.html
    for body in (out.text, out.html):
        assert "another business" in body and "log in" in body and "Create a business" in body


@pytest.mark.parametrize("name, context", [("no_such_template", {}), ("verify_email", {}), ("../secrets", {})])
def test_unknown_template_missing_value_or_bad_name_fail(name, context):
    with pytest.raises(TemplateError):
        render(name, context)


# --- console provider -------------------------------------------------------

def test_console_provider_prints_the_email(capsys):
    message_id = ConsoleProvider().send(
        EmailMessage(to="a@example.com", subject="Hi", text="Open http://link", html="<p>x</p>", idempotency_key="k")
    )
    out = capsys.readouterr().out
    assert "email to a@example.com" in out and "Subject: Hi" in out and "http://link" in out
    assert message_id.startswith("console-")


# --- Resend provider --------------------------------------------------------

MESSAGE = EmailMessage(to="a@example.com", subject="Hi", text="text", html="<p>html</p>", idempotency_key="job-123")


def resend_with(handler):
    return ResendProvider("re_test_key", "Acme <no-reply@mail.example.com>", client=httpx2.Client(transport=httpx2.MockTransport(handler)))


def test_resend_request_shape_and_returned_id():
    seen = {}

    def handler(request):
        seen["request"] = request
        return httpx2.Response(200, json={"id": "49a3999c-0ce1-4ea6-ab68-afcd6dc2e794"})

    assert resend_with(handler).send(MESSAGE) == "49a3999c-0ce1-4ea6-ab68-afcd6dc2e794"
    request = seen["request"]
    assert request.method == "POST"
    assert str(request.url) == "https://api.resend.com/emails"
    assert request.headers["authorization"] == "Bearer re_test_key"
    assert request.headers["idempotency-key"] == "job-123"
    assert request.headers["user-agent"]  # Resend rejects requests without one
    assert json.loads(request.content) == {
        "from": "Acme <no-reply@mail.example.com>",
        "to": ["a@example.com"],
        "subject": "Hi",
        "html": "<p>html</p>",
        "text": "text",
    }


def test_resend_gets_extra_mail_headers():
    """One-click unsubscribing depends on these reaching the email."""
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx2.Response(200, json={"id": "x"})

    headers = {"List-Unsubscribe": "<https://api.example.com/u>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
    resend_with(handler).send(dataclasses.replace(MESSAGE, headers=headers))
    assert bodies[0]["headers"] == headers


@pytest.mark.parametrize(
    "status, body",
    [
        (429, {"name": "rate_limit_exceeded", "message": "Too many requests"}),
        (500, {"name": "application_error"}),
        (503, "service unavailable"),
        (409, {"name": "concurrent_idempotent_requests", "message": "in progress"}),
    ],
)
def test_resend_transient_errors(status, body):
    def handler(request):
        return httpx2.Response(status, json=body) if isinstance(body, dict) else httpx2.Response(status, text=body)

    with pytest.raises(TransientEmailError):
        resend_with(handler).send(MESSAGE)


@pytest.mark.parametrize(
    "status, name",
    [
        (400, "validation_error"),
        (401, "missing_api_key"),
        (403, "validation_error"),  # e.g. unverified domain
        (422, "missing_required_field"),
    ],
)
def test_resend_permanent_errors(status, name):
    with pytest.raises(PermanentEmailError, match=name):
        resend_with(lambda request: httpx2.Response(status, json={"name": name, "message": "m"})).send(MESSAGE)


def test_resend_key_used_with_another_body_means_already_accepted():
    body = {"name": "invalid_idempotent_request", "message": "m"}
    with pytest.raises(AlreadyAcceptedError):
        resend_with(lambda request: httpx2.Response(409, json=body)).send(MESSAGE)


def test_resend_network_failure_is_transient():
    def handler(request):
        raise httpx2.ConnectError("connection refused", request=request)

    with pytest.raises(TransientEmailError):
        resend_with(handler).send(MESSAGE)


# --- settings ---------------------------------------------------------------

def test_console_provider_refused_outside_development():
    with pytest.raises(ValueError, match="only in development"):
        Settings(environment="production", email_provider="console", **SECRETS)


def test_resend_needs_an_api_key():
    with pytest.raises(ValueError, match="RESEND_API_KEY"):
        Settings(email_provider="resend")


# --- worker -----------------------------------------------------------------

def test_worker_sends_a_verification_email_end_to_end():
    queue_verify_email(NOBODY, "owner@example.com", "raw-token", "Acme Hair")
    provider = RecordingProvider()
    assert make_worker(provider).run_once(timeout=0.1) == "sent"
    (message,) = provider.sent
    assert message.to == "owner@example.com"
    assert message.subject == "Confirm your email address"
    assert "/verify-email#token=raw-token" in message.text
    assert redis_client().llen(EMAIL_QUEUE) == 0
    assert redis_client().llen(PROCESSING) == 0


def test_jobs_are_sent_oldest_first():
    queue_account_exists_email(NOBODY, "first@example.com")
    queue_account_exists_email(NOBODY, "second@example.com")
    provider = RecordingProvider()
    worker = make_worker(provider)
    worker.run_once(timeout=0.1)
    worker.run_once(timeout=0.1)
    assert [m.to for m in provider.sent] == ["first@example.com", "second@example.com"]


def test_empty_queue_returns_none():
    assert make_worker(RecordingProvider()).run_once(timeout=0.1) is None


def test_job_id_is_the_idempotency_key_and_a_job_is_sent_once():
    job_id = queue_account_exists_email(NOBODY, "a@example.com")
    raw = redis_client().lindex(EMAIL_QUEUE, 0)
    provider = RecordingProvider()
    worker = make_worker(provider)
    assert worker.run_once(timeout=0.1) == "sent"

    redis_client().lpush(EMAIL_QUEUE, raw)  # the same job delivered again, e.g. re-queued after a crash
    assert worker.run_once(timeout=0.1) == "skipped"
    assert len(provider.sent) == 1
    assert provider.sent[0].idempotency_key == job_id
    assert redis_client().get(DONE_PREFIX + job_id) == "provider-1"


def test_transient_failure_is_retried_with_backoff_then_sent():
    queue_account_exists_email(NOBODY, "a@example.com")
    provider = RecordingProvider(TransientEmailError("resend 503"))
    worker = make_worker(provider)

    assert worker.run_once(timeout=0.1) == "retry"
    ((job, due),) = delayed()
    assert job["attempts"] == 1
    assert job["last_error"] == "resend 503"
    assert due == NOW + 10  # first retry after 10 s (jitter fixed at 1.0 here)
    assert worker.run_once(timeout=0.1) is None  # not due yet

    make_due()
    assert worker.run_once(timeout=0.1) == "sent"
    assert provider.calls == 2
    assert delayed() == []


def test_backoff_grows_by_three_with_jitter_and_a_cap():
    assert [backoff_seconds(n, lambda a, b: 1.0) for n in (1, 2, 3, 4)] == [10, 30, 90, 270]
    assert backoff_seconds(20, lambda a, b: 1.0) == 3600
    assert backoff_seconds(1, lambda a, b: a) == 8.0  # -20%
    assert backoff_seconds(1, lambda a, b: b) == 12.0  # +20%


def test_five_failed_attempts_dead_letter_the_job_without_its_links():
    job_id = queue_verify_email(NOBODY, "a@example.com", "secret-token", "Acme")
    provider = RecordingProvider(*[TransientEmailError("resend 500")] * 5)
    worker = make_worker(provider)
    outcomes = []
    for _ in range(5):
        make_due()
        outcomes.append(worker.run_once(timeout=0.1))
    assert outcomes == ["retry", "retry", "retry", "retry", "dead"]
    assert provider.calls == 5
    (dead,) = dead_letters()
    assert dead["id"] == job_id
    assert dead["template"] == "verify_email"
    assert dead["to"] == "a@example.com"
    assert dead["attempts"] == 5
    assert dead["error"] == "resend 500"
    assert "secret-token" not in json.dumps(dead)
    assert delayed() == []


def test_permanent_failure_is_dead_lettered_at_once():
    queue_account_exists_email(NOBODY, "a@example.com")
    provider = RecordingProvider(PermanentEmailError("resend 403: domain not verified"))
    assert make_worker(provider).run_once(timeout=0.1) == "dead"
    assert provider.calls == 1
    assert dead_letters()[0]["error"] == "resend 403: domain not verified"
    assert delayed() == []


def test_unexpected_provider_error_is_retried():
    queue_account_exists_email(NOBODY, "a@example.com")
    provider = RecordingProvider(RuntimeError("bug"))
    assert make_worker(provider).run_once(timeout=0.1) == "retry"


@pytest.mark.parametrize("raw", ["not json", json.dumps({"id": "x"}), json.dumps(["list"])])
def test_malformed_job_is_dead_lettered(raw):
    redis_client().lpush(EMAIL_QUEUE, raw)
    assert make_worker(RecordingProvider()).run_once(timeout=0.1) == "dead"
    assert dead_letters()[0]["error"].startswith("malformed job")


def test_unknown_template_is_dead_lettered():
    enqueue(EMAIL_QUEUE, "email", {"template": "nope", "to": "a@example.com", "context": {}})
    provider = RecordingProvider()
    assert make_worker(provider).run_once(timeout=0.1) == "dead"
    assert provider.calls == 0


def test_jobs_left_in_processing_by_a_crash_are_recovered_on_start():
    queue_account_exists_email(NOBODY, "a@example.com")
    r = redis_client()
    r.lmove(EMAIL_QUEUE, PROCESSING, "RIGHT", "LEFT")  # taken by a worker that then died
    provider = RecordingProvider()
    worker = make_worker(provider)
    assert worker.recover() == 1
    assert worker.run_once(timeout=0.1) == "sent"
    assert r.llen(PROCESSING) == 0


# --- auth_email_log ---------------------------------------------------------

def log_rows(owner_engine, user_id):
    with owner_engine.connect() as c:
        return [
            dict(r._mapping)
            for r in c.execute(
                text(
                    "SELECT template, recipient, status, attempts, provider, provider_message_id, last_error "
                    "FROM auth_email_log WHERE user_id = :u"
                ),
                {"u": user_id},
            )
        ]


def test_sent_email_is_recorded_for_its_user(owner_engine, make_user):
    uid = make_user()
    queue_verify_email(uid, "a@example.com", "tok", "Acme")
    make_worker(RecordingProvider()).run_once(timeout=0.1)
    assert log_rows(owner_engine, uid) == [
        {
            "template": "verify_email",
            "recipient": "a@example.com",
            "status": "sent",
            "attempts": 1,
            "provider": "recording",
            "provider_message_id": "provider-1",
            "last_error": None,
        }
    ]


def test_one_row_per_job_updated_through_retries(owner_engine, make_user):
    uid = make_user()
    queue_account_exists_email(uid, "a@example.com")
    worker = make_worker(RecordingProvider(TransientEmailError("resend 503")))
    worker.run_once(timeout=0.1)
    (row,) = log_rows(owner_engine, uid)
    assert (row["status"], row["attempts"], row["last_error"]) == ("retrying", 1, "resend 503")
    make_due()
    worker.run_once(timeout=0.1)
    (row,) = log_rows(owner_engine, uid)
    assert (row["status"], row["attempts"], row["provider_message_id"]) == ("sent", 2, "provider-1")


def test_dead_lettered_email_is_recorded(owner_engine, make_user):
    uid = make_user()
    queue_account_exists_email(uid, "a@example.com")
    make_worker(RecordingProvider(PermanentEmailError("resend 422: bad"))).run_once(timeout=0.1)
    (row,) = log_rows(owner_engine, uid)
    assert (row["status"], row["last_error"]) == ("dead", "resend 422: bad")


def test_sending_does_not_depend_on_the_log(caplog):
    queue_account_exists_email(NOBODY, "a@example.com")  # no such user: the log insert fails
    provider = RecordingProvider()
    with caplog.at_level(logging.ERROR, logger="app.email.worker"):
        assert make_worker(provider).run_once(timeout=0.1) == "sent"
    assert len(provider.sent) == 1
    assert any("auth_email_log" in r.getMessage() for r in caplog.records)


def test_auth_email_log_visible_only_to_its_user(app_engine, make_user):
    owner, other = make_user(), make_user()
    queue_account_exists_email(owner, "a@example.com")
    make_worker(RecordingProvider()).run_once(timeout=0.1)
    with user_session(other, bind=app_engine) as s:
        assert s.execute(text("SELECT count(*) FROM auth_email_log")).scalar_one() == 0
    with user_session(owner, bind=app_engine) as s:
        assert s.execute(text("SELECT count(*) FROM auth_email_log")).scalar_one() == 1


def test_invitation_email_is_logged_for_the_business(app_engine, make_tenant):
    """The invited person may have no account, so the row belongs to the tenant, and is updated through retries."""
    tid, other = make_tenant(), make_tenant()
    queue_invitation_email(tid, "new@example.com", "tok-123", "Acme Hair", "staff")
    provider = RecordingProvider(TransientEmailError("resend 503"))
    worker = make_worker(provider)

    def rows(tenant):
        with tenant_session(tenant, bind=app_engine) as s:
            return s.execute(text("SELECT channel, template, recipient, status, attempts FROM notification_log")).all()

    assert worker.run_once(timeout=0.1) == "retry"
    assert rows(tid) == [("email", "invitation", "new@example.com", "retrying", 1)]
    make_due()
    assert worker.run_once(timeout=0.1) == "sent"
    assert rows(tid) == [("email", "invitation", "new@example.com", "sent", 2)]
    assert rows(other) == []
    (message,) = provider.sent
    assert "/accept-invite#token=tok-123" in message.text and "/accept-invite#token=tok-123" in message.html
    assert "Acme Hair" in message.text and "a staff member" in message.text


def test_dead_lettered_invitation_keeps_no_link(make_tenant):
    queue_invitation_email(make_tenant(), "new@example.com", "tok-secret", "Acme", "manager")
    make_worker(RecordingProvider(PermanentEmailError("bad"))).run_once(timeout=0.1)
    assert "tok-secret" not in json.dumps(dead_letters())


def test_notification_log_isolated_by_tenant(app_engine, make_tenant):
    a, b = make_tenant(), make_tenant()
    with tenant_session(a, bind=app_engine) as s:
        s.execute(
            text(
                "INSERT INTO notification_log (tenant_id, job_id, channel, template, recipient, status) "
                "VALUES (:t, gen_random_uuid(), 'email', 'booking_confirmed', 'c@example.com', 'queued')"
            ),
            {"t": a},
        )
    with tenant_session(b, bind=app_engine) as s:
        assert s.execute(text("SELECT count(*) FROM notification_log")).scalar_one() == 0
    with pytest.raises(Exception), tenant_session(b, bind=app_engine) as s:
        s.execute(
            text(
                "INSERT INTO notification_log (tenant_id, job_id, channel, template, recipient, status) "
                "VALUES (:t, gen_random_uuid(), 'email', 'x', 'c@example.com', 'queued')"
            ),
            {"t": a},
        )


# --- single-worker lock -----------------------------------------------------

def start_in_thread(worker):
    """Start the worker, and return once it holds the lock and has finished recover().

    The lock alone is too early: recover() comes after it, and would re-queue a job
    that the test puts into the processing list in between."""
    started, recover, result = threading.Event(), worker.recover, {}

    def recover_and_tell():
        moved = recover()
        started.set()
        return moved

    worker.recover = recover_and_tell
    thread = threading.Thread(target=lambda: result.update(code=worker.run_forever(install_signals=False)))
    thread.start()
    assert started.wait(timeout=5), "worker never started"
    assert redis_client().get(LOCK_KEY) == worker.lock.token
    return thread, result


def test_second_worker_exits_without_touching_the_processing_list(caplog):
    first = make_worker()
    thread, result = start_in_thread(first)  # running, holding the lock
    try:
        # A job the first worker is in the middle of sending.
        in_flight = json.dumps({"id": "in-flight", "payload": {}})
        redis_client().lpush(PROCESSING, in_flight)

        second = make_worker()
        with caplog.at_level(logging.ERROR, logger="app.email.worker"):
            assert second.run_forever(install_signals=False) == 1
        assert redis_client().lrange(PROCESSING, 0, -1) == [in_flight]  # not re-queued, not touched
        assert redis_client().get(LOCK_KEY) == first.lock.token  # still the first worker's
        assert thread.is_alive()
        assert any("another email worker is already running" in r.getMessage() for r in caplog.records)
    finally:
        first.stop()
        thread.join(timeout=5)
        redis_client().delete(PROCESSING)
    assert result["code"] == 0


def test_lock_is_released_on_stop_and_a_new_worker_can_start():
    first = make_worker()
    thread, result = start_in_thread(first)
    first.stop()
    thread.join(timeout=5)
    assert result["code"] == 0
    assert redis_client().get(LOCK_KEY) is None
    second = make_worker()
    thread, result = start_in_thread(second)
    second.stop()
    thread.join(timeout=5)
    assert result["code"] == 0


def test_heartbeat_keeps_the_lock_beyond_its_ttl():
    worker = make_worker(lock_ttl=0.6)  # renews every 0.2 s
    thread, _ = start_in_thread(worker)
    try:
        time.sleep(1.5)  # more than twice the TTL
        assert redis_client().get(LOCK_KEY) == worker.lock.token
    finally:
        worker.stop()
        thread.join(timeout=5)


def test_worker_stops_if_it_loses_the_lock():
    worker = make_worker(lock_ttl=0.6)
    thread, result = start_in_thread(worker)
    redis_client().set(LOCK_KEY, "someone-else")  # e.g. it expired during a long pause and was taken
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert result["code"] == 1
    assert redis_client().get(LOCK_KEY) == "someone-else"  # not released: it is not ours


def test_lock_of_a_dead_worker_expires():
    redis_client().set(LOCK_KEY, "crashed-worker", px=200)
    time.sleep(0.3)
    worker = make_worker()
    thread, result = start_in_thread(worker)
    worker.stop()
    thread.join(timeout=5)
    assert result["code"] == 0



# --- password_reset_requested jobs --------------------------------------------

def test_reset_request_becomes_a_reset_email_end_to_end(make_user):
    email = f"user-{uuid.uuid4().hex[:8]}@example.com"
    make_user(email=email)
    queue_reset_request(email)
    provider = RecordingProvider()
    worker = make_worker(provider)
    assert worker.run_once(timeout=0.1) == "queued_reset"  # looked up, token created, email queued
    assert worker.run_once(timeout=0.1) == "sent"
    (message,) = provider.sent
    assert message.to == email
    assert message.subject == "Reset your password"
    assert "/reset-password#token=" in message.text


def test_reset_request_for_unknown_address_sends_nothing():
    queue_reset_request("nobody-here@example.com")
    provider = RecordingProvider()
    worker = make_worker(provider)
    assert worker.run_once(timeout=0.1) == "no_account"
    assert worker.run_once(timeout=0.1) is None
    assert provider.calls == 0


def test_failed_reset_lookup_is_retried(monkeypatch):
    from app.auth import service

    def database_down(email):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(service, "start_recovery", database_down)
    queue_reset_request("someone@example.com")
    assert make_worker().run_once(timeout=0.1) == "retry"
    ((job, _),) = delayed()
    assert job["kind"] == "password_reset_requested" and job["attempts"] == 1


def test_malformed_reset_request_is_dead_lettered():
    enqueue(EMAIL_QUEUE, "password_reset_requested", {"no_email": True})
    assert make_worker().run_once(timeout=0.1) == "dead"
    assert dead_letters()[0]["error"].startswith("malformed job")
