"""Rate limits: the limiter itself, then login and signup through the API."""
import logging
import time
import uuid

import pytest
import redis
from fastapi.testclient import TestClient

from app import ratelimit
from app.auth import limits, login as login_module
from app.auth.limits import (
    LOGIN_FAILURES_PER_EMAIL,
    LOGIN_FAILURES_PER_PAIR,
    LOGIN_PER_IP,
    SIGNUP_PER_EMAIL,
    SIGNUP_PER_IP,
)
from app.main import app
from app.queue import redis_client
from app.ratelimit import Limit, RateLimited

PASSWORD = "correct horse battery"


def client_from(ip):
    return TestClient(app, base_url="https://testserver", client=(ip, 50000))


@pytest.fixture()
def client(owner_engine):
    with client_from("203.0.113.1") as c:
        yield c


def new_email():
    return f"user-{uuid.uuid4().hex[:10]}@example.com"


def signup(client, email):
    return client.post("/auth/signup", json={"email": email, "password": PASSWORD, "business_name": "Acme"})


def login(client, email, password=PASSWORD):
    return client.post("/auth/login", json={"email": email, "password": password})


def assert_429(response, window):
    assert response.status_code == 429
    assert response.json() == {"detail": "too many attempts, try again later"}
    assert 0 < int(response.headers["retry-after"]) <= window


class BrokenRedis:
    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise redis.ConnectionError("redis is down")

        return fail


# --- the limiter ------------------------------------------------------------

def test_hit_allows_max_events_then_raises_with_retry_after():
    limit = Limit("test:hit", max=3, window=60)
    for _ in range(3):
        ratelimit.hit(limit, "someone")
    with pytest.raises(RateLimited) as exc:
        ratelimit.hit(limit, "someone")
    assert 0 < exc.value.retry_after <= 60
    ratelimit.hit(limit, "someone else")  # identities are counted separately


def test_window_expires():
    limit = Limit("test:window", max=1, window=1)
    ratelimit.hit(limit, "x")
    with pytest.raises(RateLimited):
        ratelimit.hit(limit, "x")
    time.sleep(1.2)
    ratelimit.hit(limit, "x")


def test_check_does_not_count_record_does_and_reset_clears():
    limit = Limit("test:check", max=2, window=60)
    for _ in range(5):
        ratelimit.check(limit, "x")
    ratelimit.record(limit, "x")
    ratelimit.record(limit, "x")
    ratelimit.record(limit, "x")  # record never raises
    with pytest.raises(RateLimited):
        ratelimit.check(limit, "x")
    ratelimit.reset(limit, "x")
    ratelimit.check(limit, "x")


def test_identity_is_case_insensitive_and_hashed_in_the_key():
    limit = Limit("test:key", max=1, window=60)
    ratelimit.hit(limit, "Person@Example.com")
    with pytest.raises(RateLimited):
        ratelimit.hit(limit, "person@example.com")
    keys = list(redis_client().scan_iter("rl:test:key:*"))
    assert len(keys) == 1
    assert "example" not in keys[0].lower()


def test_limiter_fails_open_when_redis_is_down(monkeypatch):
    monkeypatch.setattr(ratelimit, "redis_client", lambda: BrokenRedis())
    limit = Limit("test:down", max=1, window=60)
    for _ in range(3):
        ratelimit.hit(limit, "x")
        ratelimit.check(limit, "x")
        ratelimit.record(limit, "x")
        ratelimit.reset(limit, "x")


# --- login ------------------------------------------------------------------

def test_login_limits_are_as_designed():
    assert (LOGIN_PER_IP.max, LOGIN_PER_IP.window) == (20, 60)
    assert (LOGIN_FAILURES_PER_PAIR.max, LOGIN_FAILURES_PER_PAIR.window) == (10, 15 * 60)
    assert (LOGIN_FAILURES_PER_EMAIL.max, LOGIN_FAILURES_PER_EMAIL.window) == (100, 3600)


def test_failures_from_ip_a_do_not_lock_the_email_on_ip_b(client):
    email = new_email()
    signup(client, email)
    for _ in range(LOGIN_FAILURES_PER_PAIR.max):
        assert login(client, email, "wrong password!!").status_code == 401
    # Locked from A, even with the right password...
    assert_429(login(client, email), LOGIN_FAILURES_PER_PAIR.window)
    # ...but the real user on B logs in normally.
    with client_from("198.51.100.7") as b:
        assert login(b, email).status_code == 200


def test_global_email_limit_triggers_across_many_ips(client, monkeypatch):
    """A guessing attack spread over IPs, each staying under the pair limit.
    The global maximum is lowered so the test needs 12 Argon2 checks, not 100."""
    monkeypatch.setattr(limits, "LOGIN_FAILURES_PER_EMAIL", Limit("login:email:fail", max=12, window=3600))
    email = new_email()
    signup(client, email)
    for i in range(4):
        with client_from(f"198.51.100.{20 + i}") as attacker:
            for _ in range(3):  # 3 per IP: far below the pair limit of 10
                assert login(attacker, email, "wrong password!!").status_code == 401
    with client_from("198.51.100.99") as fresh_ip:
        assert_429(login(fresh_ip, email), 3600)
    assert_429(login(client, email), 3600)  # everywhere, including the owner's IP


def test_unknown_email_is_locked_the_same_way(client):
    email = new_email()
    for _ in range(LOGIN_FAILURES_PER_PAIR.max):
        assert login(client, email, "wrong password!!").status_code == 401
    assert_429(login(client, email, "wrong password!!"), LOGIN_FAILURES_PER_PAIR.window)


def test_success_clears_only_that_pairs_counter(client, monkeypatch):
    monkeypatch.setattr(limits, "LOGIN_FAILURES_PER_EMAIL", Limit("login:email:fail", max=12, window=3600))
    email = new_email()
    signup(client, email)
    for _ in range(LOGIN_FAILURES_PER_PAIR.max - 1):
        login(client, email, "wrong password!!")
    assert login(client, email).status_code == 200  # clears the pair (9 -> 0), not the global count (9)
    for _ in range(LOGIN_FAILURES_PER_PAIR.max - 1):  # possible again only because the pair was cleared
        login(client, email, "wrong password!!")
    with client_from("198.51.100.30") as b:  # global count is now 18 > 12
        assert_429(login(b, email), 3600)


def test_locked_login_does_no_argon2_work(client, monkeypatch):
    email = new_email()
    for _ in range(LOGIN_FAILURES_PER_PAIR.max):
        login(client, email, "wrong password!!")
    calls = []
    monkeypatch.setattr(login_module, "verify_password", lambda *a: calls.append(a) or False)
    assert login(client, email).status_code == 429
    assert calls == []


def test_one_locked_email_does_not_block_others_from_the_same_ip(client):
    locked, other = new_email(), new_email()
    signup(client, other)
    for _ in range(LOGIN_FAILURES_PER_PAIR.max):
        login(client, locked, "wrong password!!")
    assert login(client, other).status_code == 200


def test_ip_limit_counts_every_attempt(client):
    for _ in range(LOGIN_PER_IP.max):
        assert login(client, new_email(), "wrong password!!").status_code == 401
    assert_429(login(client, new_email()), LOGIN_PER_IP.window)
    with client_from("198.51.100.8") as other_ip:
        assert login(other_ip, new_email(), "wrong password!!").status_code == 401


def test_login_works_when_redis_is_down_and_logs_an_error(client, monkeypatch, caplog):
    email = new_email()
    signup(client, email)
    monkeypatch.setattr(ratelimit, "redis_client", lambda: BrokenRedis())
    with caplog.at_level(logging.ERROR, logger="app.ratelimit"):
        assert login(client, email).status_code == 200
    errors = [r for r in caplog.records if r.name == "app.ratelimit"]
    assert errors and all(r.levelno == logging.ERROR for r in errors)
    assert "Redis unavailable" in errors[0].getMessage()


def test_ready_reports_rate_limiting_degraded_when_redis_is_down(client, monkeypatch):
    assert client.get("/health/ready").json() == {"status": "ready", "database": "ok", "rate_limiting": "ok"}
    monkeypatch.setattr(ratelimit, "redis_client", lambda: BrokenRedis())
    r = client.get("/health/ready")
    assert r.status_code == 200  # still serving: the limits fail open
    assert r.json() == {"status": "degraded", "database": "ok", "rate_limiting": "degraded"}


# --- signup -----------------------------------------------------------------

def test_signup_limited_per_email_across_ips():
    email = new_email()
    for i in range(SIGNUP_PER_EMAIL.max):
        with client_from(f"192.0.2.{i + 1}") as c:
            assert signup(c, email).status_code == 202
    with client_from("192.0.2.99") as c:
        assert_429(signup(c, email), SIGNUP_PER_EMAIL.window)


def test_signup_limited_per_ip(client):
    for _ in range(SIGNUP_PER_IP.max):
        assert signup(client, new_email()).status_code == 202
    assert_429(signup(client, new_email()), SIGNUP_PER_IP.window)
