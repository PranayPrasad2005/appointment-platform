"""The operator's two alarms: a failed workflow, and an n8n that has gone quiet."""
import logging
import threading
import uuid
from datetime import UTC, datetime

import pytest
import redis
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.automation import alarms, credential, routes, rules
from app.automation.alarms import CHECK_EVERY, Watch
from app.config import Settings, settings
from app.email.providers import TransientEmailError
from app.email.worker import DEAD, DELAYED, DONE_PREFIX, DONE_TTL, PROCESSING
from app.publisher.publisher import Publisher
from app.queue import EMAIL_QUEUE, redis_client
from outbox_helpers import FakeProvider, drain, queued, worker
from settings_helpers import SECRETS

ALERTS = "/internal/automation/alerts"
DUE = "/internal/automation/due"
FAILED = {"kind": "reminder", "workflow_id": "reminder00000001", "execution_id": "231"}


@pytest.fixture(autouse=True)
def clean(owner_engine):
    def _clean():
        with owner_engine.begin() as c:
            for table in ("automation_polls", "automation_alarms", "service_credentials"):
                c.execute(text(f"DELETE FROM {table}"))
        r = redis_client()
        r.delete(EMAIL_QUEUE, PROCESSING, DELAYED, DEAD, *r.scan_iter("operator-alert:*"), "x")

    _clean()
    yield
    _clean()


@pytest.fixture()
def headers(owner_engine):
    with owner_engine.begin() as c:
        return {"Authorization": f"Bearer {credential.create(c)}"}


@pytest.fixture()
def internal(owner_engine):
    from app.internal_main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def polled(owner_engine):
    """polled(reminder=31, no_show=5): when these kinds were last polled, in minutes ago."""

    def _polled(**minutes):
        with owner_engine.begin() as c:
            for kind, ago in minutes.items():
                c.execute(
                    text(
                        "INSERT INTO automation_polls (kind, last_ok_at) VALUES (:k, now() - make_interval(mins => :m)) "
                        "ON CONFLICT (kind) DO UPDATE SET last_ok_at = excluded.last_ok_at"
                    ),
                    {"k": kind, "m": ago},
                )

    return _polled


def polls(owner_engine):
    with owner_engine.connect() as c:
        return {r.kind: r for r in c.execute(text("SELECT * FROM automation_polls"))}


def look(provider, watch=None):
    """One check by a publisher past its grace, and everything it queued sent."""
    (watch or Watch(grace_minutes=0)).check()
    return drain(worker(provider))


# --- a failed workflow ---------------------------------------------------------------------

def test_a_failed_workflow_reaches_the_operator_without_free_text(internal, headers, caplog):
    provider = FakeProvider()
    with caplog.at_level(logging.INFO):
        assert internal.post(ALERTS, headers=headers, json=FAILED).json() == {"status": "queued"}
        job = queued(redis_client())[0]
        assert drain(worker(provider)) == ["sent"]
    [mail] = provider.inbox
    assert mail.to == settings.operator_email
    assert "reminder00000001/executions/231" in mail.text and "reminder" in mail.text
    assert settings.operator_email not in str(job) and settings.operator_email not in caplog.text


def test_a_trigger_that_failed_has_no_execution(internal, headers):
    provider = FakeProvider()
    body = {**FAILED, "execution_id": None}
    assert internal.post(ALERTS, headers=headers, json=body).json() == {"status": "queued"}
    drain(worker(provider))
    assert "None" not in provider.inbox[0].text and "/executions/" not in provider.inbox[0].text


def test_one_alert_per_workflow_per_hour(internal, headers):
    def send(**change):
        return internal.post(ALERTS, headers=headers, json={**FAILED, **change}).json()["status"]

    assert [send(), send(execution_id="232"), send(workflow_id="noshow0000000001")] == ["queued", "limited", "queued"]
    assert 3590 < redis_client().ttl("operator-alert:reminder00000001") <= 3600
    redis_client().delete("operator-alert:reminder00000001")  # an hour later
    assert send() == "queued"


def test_alerts_at_the_same_moment_send_one(internal, headers):
    barrier, answers = threading.Barrier(8), []

    def send():
        barrier.wait()
        answers.append(alarms.workflow_failed("reminder", "reminder00000001", "1"))

    threads = [threading.Thread(target=send) for _ in range(8)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert sorted(answers) == [False] * 7 + [True] and len(queued(redis_client())) == 1


def test_redis_down_is_a_503_and_uses_up_no_alert(internal, headers, monkeypatch):
    def broken(*_):
        raise redis.ConnectionError("down")

    with monkeypatch.context() as m:
        m.setattr(routes.alarms, "workflow_failed", broken)
        assert internal.post(ALERTS, headers=headers, json=FAILED).status_code == 503
    # The queue refuses the job (wrong type): then the limit must not be set either way round.
    redis_client().set("x", "not a list")
    with pytest.raises(redis.ResponseError):
        alarms.enqueue_once("operator-alert:w", 60, "x", "operator_email", {})
    assert internal.post(ALERTS, headers=headers, json=FAILED).json() == {"status": "queued"}


@pytest.mark.parametrize(
    "change",
    [
        {"message": "could not mail priya@example.com"},
        {"workflow_id": "Priya Sharma"},
        {"workflow_id": "priya@example.com"},
        {"workflow_id": "x" * 37},
        {"workflow_id": "abc\n"},
        {"workflow_id": None},
        {"execution_id": "call +919812345601"},
        {"execution_id": "1" * 21},
        {"kind": "Priya"},
    ],
)
def test_free_text_is_refused(internal, headers, change):
    assert internal.post(ALERTS, headers=headers, json={**FAILED, **change}).status_code == 422
    assert queued(redis_client()) == []


def test_alerts_need_the_service_credential(internal, api, headers, member):
    for wrong in ({}, {"Authorization": "Bearer nonsense"}, member("owner").headers):
        assert internal.post(ALERTS, headers=wrong, json=FAILED).status_code == 401
    assert api.post(ALERTS, headers=headers, json=FAILED).status_code == 404  # not in the public API
    assert queued(redis_client()) == []


# --- recording polls -----------------------------------------------------------------------

def test_only_the_last_page_counts_as_a_poll(internal, headers, owner_engine, monkeypatch):
    from types import SimpleNamespace

    row = SimpleNamespace(booking_id=uuid.uuid4(), _mapping={"tenant_id": uuid.uuid4(), "booking_id": uuid.uuid4()})
    monkeypatch.setattr(routes.service, "due", lambda s, kind, limit, after: [] if after else [row])
    first = internal.get(f"{DUE}/reminder", params={"limit": 1}, headers=headers).json()
    assert first["next"] and polls(owner_engine) == {}
    assert internal.get(f"{DUE}/reminder", params={"limit": 1, "after": first["next"]}, headers=headers).json()["next"] is None
    assert set(polls(owner_engine)) == {"reminder"}


def test_a_refused_call_is_not_a_poll(internal, headers, owner_engine):
    assert internal.get(f"{DUE}/reminder").status_code == 401
    assert polls(owner_engine) == {}


def test_the_first_page_can_be_asked_for_with_the_zero_id(internal, headers):
    """How n8n asks for it: its pagination needs a value for `after` on every request."""
    zero = internal.get(f"{DUE}/reminder", params={"after": str(uuid.UUID(int=0))}, headers=headers)
    assert zero.json() == internal.get(f"{DUE}/reminder", headers=headers).json()


# --- the dead man's switch -------------------------------------------------------------------

def test_off_until_the_first_poll(owner_engine):
    assert look(FakeProvider()) == []


@pytest.mark.parametrize(
    "kind, allowed", [("reminder", 30), ("review_request", 60), ("no_show", 60), ("daily_summary", 60)]
)
def test_how_long_each_kind_may_be_silent(polled, kind, allowed):
    provider = FakeProvider()
    polled(**{kind: allowed - 1})
    assert look(provider) == []
    polled(**{kind: allowed + 1})
    assert look(provider) == ["sent"]
    assert kind in provider.inbox[0].text


def test_one_email_per_outage_and_one_on_recovery(polled):
    provider = FakeProvider()
    polled(reminder=31)
    assert look(provider) == ["sent"]
    assert look(provider) == []
    polled(reminder=1)
    assert look(provider) == ["sent"]
    assert look(provider) == []
    polled(reminder=31)  # a second outage is news again
    assert look(provider) == ["sent"]
    assert [m.subject for m in provider.inbox] == [
        "Automatic emails have stopped", "Automatic emails are running again", "Automatic emails have stopped",
    ]
    assert len({m.idempotency_key for m in provider.inbox}) == 3


def test_one_poll_and_silence_again_is_the_same_outage(polled):
    provider = FakeProvider()
    polled(reminder=200)
    look(provider)
    polled(reminder=100)  # it did poll, but is quiet again
    assert look(provider) == []


def test_kinds_found_together_share_one_email(polled):
    provider = FakeProvider()
    polled(**{kind: 90 for kind in rules.KINDS})
    assert look(provider) == ["sent"]
    polled(**{kind: 0 for kind in rules.KINDS})
    assert look(provider) == ["sent"]
    for mail in provider.inbox:
        assert mail.to == settings.operator_email
        assert all(f"{kind}: last polled 20" in part for kind in rules.KINDS for part in (mail.text, mail.html))
    assert "polled again" in provider.inbox[1].text and "polled again" not in provider.inbox[0].text


def test_grace_after_a_start_holds_silence_but_not_recovery(polled):
    provider, now = FakeProvider(), [1000.0]
    young = Watch(clock=lambda: now[0])
    assert settings.silence_alarm_grace_minutes == 20
    polled(reminder=31)
    now[0] += 20 * 60 - 1
    assert look(provider, young) == []
    now[0] += 1
    assert look(provider, young) == ["sent"]
    polled(reminder=0)
    assert look(provider, Watch(clock=lambda: now[0])) == ["sent"]  # a publisher that has just started
    assert provider.inbox[1].subject == "Automatic emails are running again"


def test_two_publishers_at_once_raise_one_alarm(polled):
    provider = FakeProvider()
    for round_ in range(5):
        polled(reminder=90, no_show=90)
        barrier = threading.Barrier(4)

        def check(barrier=barrier):
            watch = Watch(grace_minutes=0)
            barrier.wait()
            watch.check()

        threads = [threading.Thread(target=check) for _ in range(4)]
        [t.start() for t in threads], [t.join() for t in threads]
        drain(worker(provider))
        assert len(provider.inbox) == 2 * round_ + 1
        assert "reminder" in provider.inbox[-1].text and "no_show" in provider.inbox[-1].text
        polled(reminder=0, no_show=0)
        look(provider)


def crash(*_args, **_kwargs):
    raise RuntimeError("killed")


def test_crash_between_queueing_and_commit_sends_one_email(polled, monkeypatch):
    """The job is in Redis, the database does not know: the next check queues it again."""
    provider = FakeProvider()
    polled(reminder=31, no_show=50)

    def push_then_die(*args):
        alarms_enqueue(*args)
        crash()

    alarms_enqueue = alarms.enqueue_all
    with monkeypatch.context() as m:
        m.setattr(alarms, "enqueue_all", push_then_die)
        with pytest.raises(RuntimeError):
            Watch(grace_minutes=0).check()
    polled(no_show=61)  # meanwhile another kind is overdue too: it must not change the first email
    Watch(grace_minutes=0).check()
    ids = [job["id"] for job in queued(redis_client())]
    assert len(ids) == 3 and ids[0] in ids[1:]
    assert sorted(drain(worker(provider))) == ["sent", "sent", "skipped"]
    assert len(provider.calls) == 2  # the marker stopped the repeat before the provider saw it
    assert sum("reminder:" in m.text for m in provider.inbox) == 1
    assert sum("no_show:" in m.text for m in provider.inbox) == 1


def test_crash_before_queueing_loses_nothing(polled, monkeypatch):
    provider = FakeProvider()
    polled(reminder=31)
    with monkeypatch.context() as m:
        m.setattr(alarms, "enqueue_all", crash)
        with pytest.raises(RuntimeError):
            Watch(grace_minutes=0).check()
    assert look(provider) == ["sent"]


def test_the_sent_marker_and_behind_it_the_providers_key(polled):
    provider = FakeProvider()
    polled(reminder=31)
    Watch(grace_minutes=0).check()
    raw = redis_client().lindex(EMAIL_QUEUE, 0)
    job_id = queued(redis_client())[0]["id"]
    assert drain(worker(provider)) == ["sent"]
    assert DONE_TTL >= 24 * 3600 and redis_client().ttl(DONE_PREFIX + job_id) > 24 * 3600
    redis_client().lpush(EMAIL_QUEUE, raw)
    assert drain(worker(provider)) == ["skipped"]
    redis_client().delete(DONE_PREFIX + job_id)  # Redis forgot: the same key and body reach the provider
    redis_client().lpush(EMAIL_QUEUE, raw)
    assert drain(worker(provider)) == ["sent"]
    assert provider.calls[0] == provider.calls[1] and len(provider.inbox) == 1


def test_a_failed_send_is_retried_and_a_hopeless_one_ends_as_dead(polled):
    provider = FakeProvider()
    provider.fail = TransientEmailError("provider down")
    polled(reminder=31)
    Watch(grace_minutes=0).check()
    clock = [datetime.now(UTC).timestamp()]
    w = worker(provider, clock=lambda: clock[0])
    outcomes = []
    for _ in range(5):
        outcomes += drain(w)
        clock[0] += 3600
    assert outcomes == ["retry"] * 4 + ["dead"]


def test_the_publisher_looks_every_minute_and_survives_a_failure(monkeypatch, caplog):
    now, looks = [0.0], []
    watch = Watch(grace_minutes=0, clock=lambda: now[0])
    monkeypatch.setattr(watch, "check", lambda: looks.append(now[0]) or crash())
    for now[0] in (0.0, 1.0, CHECK_EVERY - 1.0, CHECK_EVERY + 0.0, CHECK_EVERY + 1.0):
        watch.check_if_due()
    assert looks == [0.0, float(CHECK_EVERY)] and "automation watch failed" in caplog.text


def test_the_publisher_looks_even_when_it_is_busy(monkeypatch):
    p, looks = Publisher(), []
    monkeypatch.setattr("app.publisher.publisher.Watch.check_if_due", lambda self: looks.append(1))
    monkeypatch.setattr(p, "run_once", lambda: (len(looks) == 3 and p.stop()) or 20)
    p.run_forever(install_signals=False)
    assert len(looks) == 3


# --- what is stored, and settings --------------------------------------------------------------

@pytest.mark.parametrize("table", ["automation_polls", "automation_alarms"])
@pytest.mark.parametrize("sql", ["SELECT * FROM {}", "DELETE FROM {}"])
def test_the_app_has_no_access_to_the_tables(app_engine, table, sql):
    with pytest.raises(DBAPIError, match="permission denied"), app_engine.begin() as c:
        c.execute(text(sql.format(table)))


def test_old_alarms_are_deleted_only_once_queued(owner_engine):
    with owner_engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO automation_alarms (event, kinds, created_at, queued_at) VALUES "
                "('silent', '[]', now() - interval '40 days', now() - interval '31 days'), "
                "('silent', '[]', now() - interval '40 days', now() - interval '29 days')"
            )
        )
    Watch().check()
    with owner_engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM automation_alarms")).scalar_one() == 1


def test_times_are_shown_in_utc():
    assert alarms._utc("2026-12-27T15:30:00+05:30") == "2026-12-27 10:00 UTC"


PROD = {**SECRETS, "environment": "production", "email_provider": "resend", "resend_api_key": "k"}


def test_the_operators_address_is_required_outside_development():
    assert Settings(**PROD).operator_email == "ops@example.com"
    for bad in ("operator@localhost", "", "ops", "Ops <ops@example.com>", "a@x.com,b@x.com"):
        with pytest.raises(ValueError, match="OPERATOR_EMAIL"):
            Settings(**{**PROD, "operator_email": bad})
    with pytest.raises(ValueError, match="silence_alarm_grace_minutes"):
        Settings(silence_alarm_grace_minutes=-1)
