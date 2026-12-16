"""Email verification: the link from signup, resending it, and require_verified_email."""
import uuid

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.auth.deps import CurrentUser, require_verified_email
from app.auth.limits import VERIFY_RESEND_PER_USER
from app.auth.tokens import hash_token, new_opaque_token
from app.db import user_session
from app.main import app

PASSWORD = "correct horse battery"


@pytest.fixture()
def client(owner_engine):
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def new_email():
    return f"user-{uuid.uuid4().hex[:10]}@example.com"


def token_from(job):
    return job["payload"]["context"]["verify_url"].split("token=", 1)[1]


def signup(client, email_jobs, email=None, business="Acme Hair"):
    """Sign up; return (email, verification token from the queued email)."""
    email = email or new_email()
    before = len(email_jobs())
    r = client.post("/auth/signup", json={"email": email, "password": PASSWORD, "business_name": business})
    assert r.status_code == 202
    (job,) = email_jobs()[before:]
    return email, token_from(job)


def access_token(client, email):
    r = client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def verify(client, token):
    return client.post("/auth/verify-email", json={"token": token})


def me(client, email):
    return client.get("/auth/me", headers=bearer(access_token(client, email))).json()


# --- the link ---------------------------------------------------------------

def test_link_from_signup_verifies_the_email(client, email_jobs, owner_engine):
    email, token = signup(client, email_jobs)
    assert me(client, email)["email_verified"] is False
    client.cookies.clear()

    r = verify(client, token)
    assert r.status_code == 200
    assert r.json() == {"detail": "Email verified."}
    assert "set-cookie" not in r.headers  # verifying does not log in
    assert me(client, email)["email_verified"] is True


def test_link_works_once(client, email_jobs):
    _, token = signup(client, email_jobs)
    assert verify(client, token).status_code == 200
    again = verify(client, token)
    assert again.status_code == 400
    assert again.json() == {"detail": "invalid or expired link"}


def test_expired_link_is_rejected(client, email_jobs, owner_engine):
    email, token = signup(client, email_jobs)
    with owner_engine.begin() as c:
        c.execute(
            text("UPDATE auth_tokens SET expires_at = now() - interval '1 second' WHERE token_hash = :h"),
            {"h": hash_token(token)},
        )
    assert verify(client, token).status_code == 400
    assert me(client, email)["email_verified"] is False


def test_unknown_used_and_expired_links_get_the_same_answer(client, email_jobs):
    _, token = signup(client, email_jobs)
    verify(client, token)
    assert verify(client, token).json() == verify(client, new_opaque_token()).json() == verify(client, "x").json()


def test_a_reset_token_cannot_verify_an_email(client, email_jobs, app_engine, owner_engine):
    email, _ = signup(client, email_jobs)
    uid = me(client, email)["user_id"]
    reset_token = new_opaque_token()
    with user_session(uuid.UUID(uid), bind=app_engine) as s:
        s.execute(
            text(
                "INSERT INTO auth_tokens (user_id, purpose, token_hash, expires_at) "
                "VALUES (:u, 'reset', :h, now() + interval '30 minutes')"
            ),
            {"u": uid, "h": hash_token(reset_token)},
        )
    assert verify(client, reset_token).status_code == 400
    assert me(client, email)["email_verified"] is False


def test_verifying_does_not_end_sessions(client, email_jobs):
    email, token = signup(client, email_jobs)
    access = access_token(client, email)
    verify(client, token)
    assert client.get("/auth/me", headers=bearer(access)).status_code == 200


# --- resending --------------------------------------------------------------

def test_resend_queues_a_new_working_link(client, email_jobs):
    email, first = signup(client, email_jobs, business="Acme Hair")
    access = access_token(client, email)
    before = len(email_jobs())
    r = client.post("/auth/resend-verification", headers=bearer(access))
    assert r.status_code == 202
    (job,) = email_jobs()[before:]
    assert job["payload"]["template"] == "verify_email"
    assert job["payload"]["to"] == email
    assert job["payload"]["context"]["business_name"] == "Acme Hair"
    second = token_from(job)
    assert second != first
    assert verify(client, second).status_code == 200
    assert me(client, email)["email_verified"] is True


def test_resend_when_already_verified_queues_nothing(client, email_jobs):
    email, token = signup(client, email_jobs)
    verify(client, token)
    access = access_token(client, email)
    before = len(email_jobs())
    r = client.post("/auth/resend-verification", headers=bearer(access))
    assert r.status_code == 202
    assert email_jobs()[before:] == []


def test_resend_requires_login(client):
    assert client.post("/auth/resend-verification").status_code == 401


def test_resend_is_rate_limited_per_user(client, email_jobs):
    email, _ = signup(client, email_jobs)
    access = access_token(client, email)
    for _ in range(VERIFY_RESEND_PER_USER.max):
        assert client.post("/auth/resend-verification", headers=bearer(access)).status_code == 202
    r = client.post("/auth/resend-verification", headers=bearer(access))
    assert r.status_code == 429
    assert "retry-after" in r.headers


# --- require_verified_email -------------------------------------------------

def test_require_verified_email(client, email_jobs):
    probe = FastAPI()

    @probe.post("/send-reminders")
    def send(user: CurrentUser = Depends(require_verified_email)):
        return {"ok": True}

    email, token = signup(client, email_jobs)
    with TestClient(probe) as p:
        r = p.post("/send-reminders", headers=bearer(access_token(client, email)))
        assert r.status_code == 403
        assert r.json() == {"detail": "verify your email address first"}
        verify(client, token)
        assert p.post("/send-reminders", headers=bearer(access_token(client, email))).status_code == 200


# --- the link belongs to one address ----------------------------------------

def test_link_does_not_verify_an_address_changed_since_it_was_sent(client, email_jobs, app_engine, owner_engine):
    email, token = signup(client, email_jobs)
    uid = uuid.UUID(me(client, email)["user_id"])
    new_address = new_email()
    with user_session(uid, bind=app_engine) as s:  # the user changes their email (allowed: own row)
        s.execute(text("UPDATE users SET email = :e WHERE id = :u"), {"e": new_address, "u": uid})

    assert verify(client, token).status_code == 400
    with owner_engine.connect() as c:
        verified_at = c.execute(text("SELECT email_verified_at FROM users WHERE id = :u"), {"u": uid}).scalar_one()
    assert verified_at is None


def test_link_still_works_if_only_the_case_of_the_address_changed(client, email_jobs, app_engine):
    email, token = signup(client, email_jobs)
    uid = uuid.UUID(me(client, email)["user_id"])
    with user_session(uid, bind=app_engine) as s:
        s.execute(text("UPDATE users SET email = :e WHERE id = :u"), {"e": email.upper(), "u": uid})
    assert verify(client, token).status_code == 200


def test_token_stores_the_address_it_was_sent_to(client, email_jobs, owner_engine):
    email, token = signup(client, email_jobs)
    with owner_engine.connect() as c:
        stored = c.execute(text("SELECT email FROM auth_tokens WHERE token_hash = :h"), {"h": hash_token(token)}).scalar_one()
    assert stored == email


def test_token_without_a_stored_address_does_not_verify(client, email_jobs, app_engine):
    """Tokens created before migration 0006 have no address and stop working."""
    email, _ = signup(client, email_jobs)
    uid = uuid.UUID(me(client, email)["user_id"])
    legacy = new_opaque_token()
    with user_session(uid, bind=app_engine) as s:
        s.execute(
            text(
                "INSERT INTO auth_tokens (user_id, purpose, token_hash, expires_at) "
                "VALUES (:u, 'verify', :h, now() + interval '1 hour')"
            ),
            {"u": uid, "h": hash_token(legacy)},
        )
    assert verify(client, legacy).status_code == 400
