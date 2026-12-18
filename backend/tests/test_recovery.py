"""Password recovery: forgot-password, reset-password, and what a reset ends or clears."""
import json
import threading
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.auth import limits
from app.auth.limits import LOGIN_FAILURES_PER_PAIR, RECOVERY_PER_EMAIL, RECOVERY_PER_IP
from app.auth.tokens import hash_token, new_opaque_token
from app.db import user_session
from app.email.worker import EmailWorker
from app.main import app
from app.queue import EMAIL_QUEUE, redis_client
from app.ratelimit import Limit

PASSWORD = "correct horse battery"
NEW_PASSWORD = "a brand new password"


def client_from(ip):
    return TestClient(app, base_url="https://testserver", client=(ip, 50000))


@pytest.fixture()
def client(owner_engine):
    with client_from("203.0.113.10") as c:
        yield c


def new_email():
    return f"user-{uuid.uuid4().hex[:10]}@example.com"


def signup(client, email):
    r = client.post("/auth/signup", json={"email": email, "password": PASSWORD, "business_name": "Acme"})
    assert r.status_code == 202


def login(client, email, password=PASSWORD):
    return client.post("/auth/login", json={"email": email, "password": password})


def forgot(client, email):
    return client.post("/auth/forgot-password", json={"email": email})


def reset(client, token, password=NEW_PASSWORD):
    return client.post("/auth/reset-password", json={"token": token, "password": password})


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


class NoSend:
    name = "test"

    def send(self, message):
        raise AssertionError("reset requests must not send anything themselves")


def run_reset_requests():
    """Do the worker's part: handle every queued password_reset_requested job. Returns the outcomes."""
    worker, r, outcomes = EmailWorker(NoSend()), redis_client(), []
    for raw in r.lrange(EMAIL_QUEUE, 0, -1):
        if json.loads(raw)["kind"] == "password_reset_requested":
            r.lrem(EMAIL_QUEUE, 1, raw)
            outcomes.append(worker.process(raw))
    return outcomes


def reset_token(client, email, email_jobs):
    """Request recovery, let the worker handle it, and return the token from the queued reset email."""
    assert forgot(client, email).status_code == 202
    assert run_reset_requests() == ["queued_reset"]
    (job,) = [j for j in email_jobs() if j["payload"].get("template") == "reset_password"][-1:]
    url = job["payload"]["context"]["reset_url"]
    assert "/reset-password#token=" in url  # in the fragment, never the query string
    return url.split("#token=", 1)[1]


def reset_tokens_of(owner_engine, email):
    with owner_engine.connect() as c:
        return c.execute(
            text(
                "SELECT count(*) FROM auth_tokens t JOIN users u ON u.id = t.user_id "
                "WHERE lower(u.email) = lower(:e) AND t.purpose = 'reset'"
            ),
            {"e": email},
        ).scalar_one()


def user_row(owner_engine, email):
    with owner_engine.connect() as c:
        return c.execute(
            text("SELECT id, password_changed_at, email_verified_at FROM users WHERE lower(email) = lower(:e)"),
            {"e": email},
        ).one()


# --- forgot-password --------------------------------------------------------

def test_forgot_password_same_answer_and_same_job_for_known_and_unknown_email(client, email_jobs):
    known_email, unknown_email = new_email(), new_email()
    signup(client, known_email)
    before = len(email_jobs())
    known, unknown = forgot(client, known_email), forgot(client, unknown_email)
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json() == {"detail": "If an account exists for that email, a reset link is on its way."}

    jobs = email_jobs()[before:]
    assert [(j["kind"], j["payload"]) for j in jobs] == [
        ("password_reset_requested", {"email": known_email}),
        ("password_reset_requested", {"email": unknown_email}),
    ]
    assert {frozenset(j) for j in jobs} == {frozenset(jobs[0])}  # same fields, nothing account-specific


def test_endpoint_creates_no_token_the_worker_does(client, email_jobs, owner_engine):
    email = new_email()
    signup(client, email)
    forgot(client, email)
    assert reset_tokens_of(owner_engine, email) == 0  # the endpoint looked nothing up
    assert run_reset_requests() == ["queued_reset"]
    assert reset_tokens_of(owner_engine, email) == 1
    (job,) = [j for j in email_jobs() if j["payload"].get("template") == "reset_password"]
    assert job["payload"]["to"] == email
    assert job["payload"]["user_id"]


def test_worker_does_nothing_for_an_unknown_address(client, email_jobs, owner_engine):
    forgot(client, new_email())
    before = len(email_jobs())
    with owner_engine.connect() as c:
        tokens_before = c.execute(text("SELECT count(*) FROM auth_tokens WHERE purpose = 'reset'")).scalar_one()
    assert run_reset_requests() == ["no_account"]
    with owner_engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM auth_tokens WHERE purpose = 'reset'")).scalar_one() == tokens_before
    assert len(email_jobs()) == before - 1  # the request was consumed and nothing was queued


def test_a_reset_request_handled_twice_creates_one_token(client, email_jobs, owner_engine):
    email = new_email()
    signup(client, email)
    forgot(client, email)
    raw = next(r for r in redis_client().lrange(EMAIL_QUEUE, 0, -1) if "password_reset_requested" in r)
    worker = EmailWorker(NoSend())
    redis_client().lrem(EMAIL_QUEUE, 1, raw)
    assert worker.process(raw) == "queued_reset"
    assert worker.process(raw) == "skipped"  # delivered again, e.g. after a crash
    assert reset_tokens_of(owner_engine, email) == 1


def test_reset_token_is_hashed_single_address_and_lasts_30_minutes(client, email_jobs, owner_engine):
    email = new_email()
    signup(client, email)
    token = reset_token(client, email, email_jobs)
    with owner_engine.connect() as c:
        row = c.execute(
            text(
                "SELECT purpose, email, expires_at - created_at AS lifetime, used_at "
                "FROM auth_tokens WHERE token_hash = :h"
            ),
            {"h": hash_token(token)},
        ).one()
    assert row.purpose == "reset" and row.email == email and row.used_at is None
    assert abs(row.lifetime.total_seconds() - 30 * 60) < 5


def test_forgot_password_is_rate_limited_per_email_for_any_address():
    email = new_email()  # no account: the limit must not reveal that
    for i in range(RECOVERY_PER_EMAIL.max):
        with client_from(f"192.0.2.{i + 10}") as c:
            assert forgot(c, email).status_code == 202
    with client_from("192.0.2.99") as c:
        r = forgot(c, email)
    assert r.status_code == 429 and "retry-after" in r.headers


def test_forgot_password_is_rate_limited_per_ip(client):
    for _ in range(RECOVERY_PER_IP.max):
        assert forgot(client, new_email()).status_code == 202
    assert forgot(client, new_email()).status_code == 429


# --- reset-password ---------------------------------------------------------

def test_reset_changes_the_password(client, email_jobs):
    email = new_email()
    signup(client, email)
    token = reset_token(client, email, email_jobs)
    r = reset(client, token)
    assert r.status_code == 200
    assert r.json() == {"detail": "Password changed. Log in with your new password."}
    assert "set-cookie" not in r.headers  # a reset does not log in
    assert login(client, email).status_code == 401
    assert login(client, email, NEW_PASSWORD).status_code == 200


def test_reset_token_works_once(client, email_jobs):
    email = new_email()
    signup(client, email)
    token = reset_token(client, email, email_jobs)
    assert reset(client, token).status_code == 200
    again = reset(client, token, "yet another password")
    assert again.status_code == 400
    assert again.json() == {"detail": "invalid or expired link"}
    assert login(client, email, NEW_PASSWORD).status_code == 200  # the second attempt changed nothing


def test_expired_reset_token_is_rejected(client, email_jobs, owner_engine):
    email = new_email()
    signup(client, email)
    token = reset_token(client, email, email_jobs)
    with owner_engine.begin() as c:
        c.execute(
            text("UPDATE auth_tokens SET expires_at = now() - interval '1 second' WHERE token_hash = :h"),
            {"h": hash_token(token)},
        )
    assert reset(client, token).status_code == 400
    assert login(client, email).status_code == 200  # old password still works


def test_two_concurrent_resets_with_one_token_one_wins(client, email_jobs):
    email = new_email()
    signup(client, email)
    token = reset_token(client, email, email_jobs)
    barrier = threading.Barrier(2)
    results = {}

    def attempt(name, password):
        with client_from(f"198.51.100.{len(name)}") as c:
            barrier.wait()
            results[name] = (reset(c, token, password).status_code, password)

    threads = [
        threading.Thread(target=attempt, args=("first", "first new password")),
        threading.Thread(target=attempt, args=("second!", "second new password")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    codes = sorted(code for code, _ in results.values())
    assert codes == [200, 400]
    (winner,) = [password for code, password in results.values() if code == 200]
    assert login(client, email, winner).status_code == 200


def test_reset_ends_every_session(client, email_jobs, owner_engine):
    email = new_email()
    signup(client, email)
    session = login(client, email).json()
    old_access = session["access_token"]
    old_refresh = client.cookies.get("refresh_token", path="/auth")
    token = reset_token(client, email, email_jobs)
    assert reset(client, token).status_code == 200

    me = client.get("/auth/me", headers=bearer(old_access))
    assert me.status_code == 401
    assert me.json()["detail"] == "token issued before the last password change"
    client.cookies.clear()
    assert client.post("/auth/refresh", headers={"Cookie": f"refresh_token={old_refresh}"}).status_code == 401
    with owner_engine.connect() as c:
        active = c.execute(
            text("SELECT count(*) FROM refresh_tokens WHERE user_id = :u AND revoked_at IS NULL"),
            {"u": user_row(owner_engine, email).id},
        ).scalar_one()
    assert active == 0


def test_reset_moves_password_changed_at(client, email_jobs, owner_engine):
    email = new_email()
    signup(client, email)
    before = user_row(owner_engine, email).password_changed_at
    reset(client, reset_token(client, email, email_jobs))
    assert user_row(owner_engine, email).password_changed_at > before


def test_reset_queues_a_password_changed_email(client, email_jobs, owner_engine):
    email = new_email()
    signup(client, email)
    token = reset_token(client, email, email_jobs)
    before = len(email_jobs())
    reset(client, token)
    (job,) = email_jobs()[before:]
    assert job["payload"] == {
        "template": "password_changed",
        "user_id": str(user_row(owner_engine, email).id),
        "to": email,
        "context": {"report_url": "http://localhost:3000/account-security"},
    }


def test_weak_new_password_is_refused_without_using_up_the_token(client, email_jobs):
    email = new_email()
    signup(client, email)
    token = reset_token(client, email, email_jobs)
    assert reset(client, token, "short").status_code == 422
    assert reset(client, token).status_code == 200


def test_verification_token_cannot_reset_a_password(client, email_jobs):
    email = new_email()
    before = len(email_jobs())
    signup(client, email)
    (job,) = email_jobs()[before:]
    verify_token = job["payload"]["context"]["verify_url"].split("token=", 1)[1]
    assert reset(client, verify_token).status_code == 400
    assert reset(client, new_opaque_token()).status_code == 400


def test_link_sent_to_an_old_address_cannot_reset(client, email_jobs, app_engine):
    email = new_email()
    signup(client, email)
    token = reset_token(client, email, email_jobs)
    uid = None
    with client_from("203.0.113.11") as c:
        uid = uuid.UUID(c.get("/auth/me", headers=bearer(login(c, email).json()["access_token"])).json()["user_id"])
    with user_session(uid, bind=app_engine) as s:
        s.execute(text("UPDATE users SET email = :e WHERE id = :u"), {"e": new_email(), "u": uid})
    assert reset(client, token).status_code == 400


# --- what a successful reset also does ---------------------------------------

def test_reset_marks_an_unverified_email_verified(client, email_jobs, owner_engine):
    email = new_email()
    signup(client, email)
    assert user_row(owner_engine, email).email_verified_at is None
    reset(client, reset_token(client, email, email_jobs))
    assert user_row(owner_engine, email).email_verified_at is not None


def test_reset_keeps_an_existing_verification_time(client, email_jobs, owner_engine):
    email = new_email()
    before = len(email_jobs())
    signup(client, email)
    (job,) = email_jobs()[before:]
    client.post("/auth/verify-email", json={"token": job["payload"]["context"]["verify_url"].split("token=", 1)[1]})
    verified_at = user_row(owner_engine, email).email_verified_at
    assert verified_at is not None
    reset(client, reset_token(client, email, email_jobs))
    assert user_row(owner_engine, email).email_verified_at == verified_at


def test_reset_clears_that_emails_login_failures_on_every_ip(client, email_jobs):
    email, other = new_email(), new_email()
    signup(client, email)
    signup(client, other)
    ips = ["198.51.100.40", "198.51.100.41"]
    other_ip = "198.51.100.42"  # separate, so no IP goes over the 20-attempts-a-minute IP limit
    for ip in ips:
        with client_from(ip) as c:
            for _ in range(LOGIN_FAILURES_PER_PAIR.max):
                login(c, email, "wrong password!!")
            assert login(c, email, PASSWORD).status_code == 429  # locked on both IPs
    with client_from(other_ip) as c:
        for _ in range(LOGIN_FAILURES_PER_PAIR.max):
            login(c, other, "wrong password!!")
        assert login(c, other, PASSWORD).status_code == 429

    assert reset(client, reset_token(client, email, email_jobs)).status_code == 200

    for ip in ips:
        with client_from(ip) as c:
            assert login(c, email, NEW_PASSWORD).status_code == 200  # this email: unlocked everywhere
    with client_from(other_ip) as c:
        assert login(c, other, PASSWORD).status_code == 429  # another email: still locked


def test_reset_clears_the_global_failure_counter(client, email_jobs, monkeypatch):
    monkeypatch.setattr(limits, "LOGIN_FAILURES_PER_EMAIL", Limit("login:email:fail", max=4, window=3600))
    email = new_email()
    signup(client, email)
    for i in range(4):
        with client_from(f"198.51.100.{50 + i}") as c:
            login(c, email, "wrong password!!")
    assert login(client, email).status_code == 429  # globally locked
    assert reset(client, reset_token(client, email, email_jobs)).status_code == 200
    assert login(client, email, NEW_PASSWORD).status_code == 200
