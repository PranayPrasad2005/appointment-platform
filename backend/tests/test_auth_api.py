"""Signup, login, tenant selection and current_user, through the HTTP API."""
import statistics
import threading
import time
import uuid

import pytest
from argon2 import PasswordHasher
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.auth import login as login_module
from app.auth import routes
from app.auth.deps import CurrentUser, require_role
from app.auth.passwords import hash_password
from app.auth.service import change_password
from app.auth.tokens import create_access_token, create_selection_token, hash_token
from app.db import tenant_session, user_session
from app.main import app

PASSWORD = "correct horse battery"


@pytest.fixture()
def client(owner_engine):
    # https so the client would also send a Secure cookie.
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def new_email():
    return f"user-{uuid.uuid4().hex[:10]}@example.com"


def signup(client, email=None, password=PASSWORD, business="Acme Hair"):
    r = client.post("/auth/signup", json={"email": email or new_email(), "password": password, "business_name": business})
    assert r.status_code == 202, r.text
    return r


def login(client, email, password=PASSWORD):
    return client.post("/auth/login", json={"email": email, "password": password})


def register(client, email=None, business="Acme Hair"):
    """Sign up, then log in (allowed before verification). Returns the login body."""
    email = email or new_email()
    signup(client, email=email, business=business)
    r = login(client, email)
    assert r.status_code == 200, r.text
    return r.json()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def user_id_of(email, owner_engine):
    with owner_engine.connect() as c:
        return c.execute(text("SELECT id FROM users WHERE lower(email) = lower(:e)"), {"e": email}).scalar_one()


def counts(owner_engine):
    with owner_engine.connect() as c:
        return c.execute(
            text(
                "SELECT (SELECT count(*) FROM users), (SELECT count(*) FROM tenants), "
                "(SELECT count(*) FROM memberships), (SELECT count(*) FROM auth_tokens)"
            )
        ).one()


# --- signup -----------------------------------------------------------------

def test_signup_new_and_existing_email_get_identical_response(client):
    email = new_email()
    new = signup(client, email=email)
    existing = signup(client, email=email.upper(), password="a different password", business="Other")
    assert new.status_code == existing.status_code == 202
    assert new.json() == existing.json() == {"detail": "Check your email to continue."}
    assert "set-cookie" not in new.headers and "set-cookie" not in existing.headers


def test_signup_new_email_creates_account_and_queues_verification(client, owner_engine, email_jobs):
    email = new_email()
    signup(client, email=email, business="Acme Hair")

    (job,) = email_jobs()
    assert job["kind"] == "email"
    assert job["payload"]["template"] == "verify_email"
    assert job["payload"]["to"] == email
    assert job["payload"]["context"]["business_name"] == "Acme Hair"
    url = job["payload"]["context"]["verify_url"]
    assert url.startswith("http://localhost:3000/verify-email#token=")
    token = url.split("token=", 1)[1]

    uid = user_id_of(email, owner_engine)
    assert job["payload"]["user_id"] == str(uid)
    with owner_engine.connect() as c:
        stored = c.execute(
            text(
                "SELECT token_hash, expires_at - created_at FROM auth_tokens "
                "WHERE user_id = :u AND purpose = 'verify' AND used_at IS NULL"
            ),
            {"u": uid},
        ).one()
        membership = c.execute(
            text(
                "SELECT m.role, t.name, t.slug FROM memberships m JOIN tenants t ON t.id = m.tenant_id "
                "WHERE m.user_id = :u"
            ),
            {"u": uid},
        ).one()
    assert stored[0] == hash_token(token) != token  # only the hash is stored
    assert abs(stored[1].total_seconds() - 48 * 3600) < 5
    assert membership.role == "owner" and membership.name == "Acme Hair"
    assert membership.slug.startswith("acme-hair-")


def test_signup_existing_email_creates_nothing_and_queues_account_exists(client, owner_engine, email_jobs):
    email = new_email()
    signup(client, email=email)
    uid = user_id_of(email, owner_engine)
    with owner_engine.connect() as c:
        original_hash = c.execute(text("SELECT password_hash FROM users WHERE id = :u"), {"u": uid}).scalar_one()
    before = counts(owner_engine)
    jobs_before = len(email_jobs())

    signup(client, email=email.upper(), password="a different password", business="Other")

    assert counts(owner_engine) == before  # no user, tenant, membership or token
    with owner_engine.connect() as c:
        assert c.execute(text("SELECT password_hash FROM users WHERE id = :u"), {"u": uid}).scalar_one() == original_hash
    job = email_jobs()[jobs_before]
    local, domain = email.upper().split("@")
    assert job["payload"] == {
        "template": "account_exists",
        "user_id": str(uid),  # the existing account, so the worker can log it for that user
        "to": f"{local}@{domain.lower()}",  # as typed; EmailStr lowercases only the domain
        "context": {"reset_url": "http://localhost:3000/forgot-password"},
    }
    assert len(email_jobs()) == jobs_before + 1


def test_signup_hashes_the_password_in_both_cases(client, monkeypatch):
    """Argon2 dominates the response time, so both paths must run it."""
    calls = []
    real = routes.hash_password

    def spy(password):
        calls.append(password)
        return real(password)

    monkeypatch.setattr(routes, "hash_password", spy)
    email = new_email()
    signup(client, email=email)
    signup(client, email=email, password="a different password")
    assert calls == [PASSWORD, "a different password"]


def test_signup_sets_password_changed_at(client, owner_engine):
    email = new_email()
    before = time.time()
    signup(client, email=email)
    with owner_engine.connect() as c:
        changed = c.execute(
            text("SELECT password_changed_at FROM users WHERE email = :e"), {"e": email}
        ).scalar_one()
    assert before - 1 < changed.timestamp() < time.time() + 1


@pytest.mark.parametrize(
    "body",
    [
        {"email": "not-an-email", "password": PASSWORD, "business_name": "A"},
        {"email": "a@example.com", "password": "short", "business_name": "A"},
        {"email": "a@example.com", "password": "x" * 129, "business_name": "A"},
        {"email": "a@example.com", "password": PASSWORD, "business_name": ""},
    ],
)
def test_signup_validates_input(client, body):
    assert client.post("/auth/signup", json=body).status_code == 422


# --- login: one tenant ------------------------------------------------------

def test_login_with_one_membership_issues_tokens(client):
    email = new_email()
    signup(client, email=email, business="Acme Hair")
    r = login(client, email.upper())  # email matching ignores case
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "authenticated"
    assert body["tenant"]["name"] == "Acme Hair"
    assert body["tenant"]["role"] == "owner"
    assert body["expires_in"] == 15 * 60
    assert routes.REFRESH_COOKIE in client.cookies

    me = client.get("/auth/me", headers=bearer(body["access_token"])).json()
    assert me["email"] == email
    assert me["email_verified"] is False
    slug = me["tenant"].pop("slug")
    assert me["tenant"] == body["tenant"]
    # The slug is the tenant's own, and its public booking page answers to it.
    with tenant_session(uuid.UUID(body["tenant"]["id"])) as s:
        assert slug == s.execute(text("SELECT slug FROM tenants")).scalar_one()
    assert slug.startswith("acme-hair-")
    assert client.get(f"/public/{slug}").status_code == 200


def test_login_sets_refresh_cookie_httponly_strict_on_auth_path(client, owner_engine):
    email = new_email()
    signup(client, email=email)
    r = login(client, email)
    (refresh,) = [c for c in client.cookies.jar if c.name == routes.REFRESH_COOKIE]
    assert refresh.path == "/auth"
    assert len(refresh.value) == 43
    header = r.headers["set-cookie"].lower()
    assert "httponly" in header
    assert "samesite=strict" in header
    assert "path=/auth" in header
    assert f"max-age={30 * 24 * 3600}" in header
    with owner_engine.connect() as c:  # only the hash is stored
        stored = c.execute(
            text("SELECT token_hash FROM refresh_tokens WHERE user_id = :u"), {"u": user_id_of(email, owner_engine)}
        ).scalars().all()
    assert stored == [hash_token(refresh.value)]


def test_wrong_password_and_unknown_email_get_the_same_answer(client):
    email = new_email()
    signup(client, email=email)
    wrong = login(client, email, "wrong password!!")
    unknown = login(client, new_email())
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"detail": "invalid email or password"}
    assert "set-cookie" not in wrong.headers and "set-cookie" not in unknown.headers


def test_unknown_email_runs_the_dummy_argon2_verify(client, monkeypatch):
    calls = []
    real = login_module.verify_password

    def spy(stored_hash, password):
        calls.append(stored_hash)
        return real(stored_hash, password)

    monkeypatch.setattr(login_module, "verify_password", spy)
    assert login(client, new_email()).status_code == 401
    assert calls == [None]  # one verify, against the dummy hash inside verify_password


def test_unknown_email_takes_as_long_as_a_wrong_password(client):
    """Loose bound so it never flakes: without the dummy verify, unknown emails
    would answer ~50x faster (no Argon2 at all)."""
    email = new_email()
    signup(client, email=email)

    def median_time(e):
        times = []
        for _ in range(5):
            start = time.perf_counter()
            login(client, e, "wrong password!!")
            times.append(time.perf_counter() - start)
        return statistics.median(times)

    known, unknown = median_time(email), median_time(new_email())
    assert unknown > 0.5 * known, (known, unknown)


def test_login_upgrades_an_old_hash(client, owner_engine, make_tenant, make_user, add_member):
    email = new_email()
    weak = PasswordHasher(time_cost=1, memory_cost=8 * 1024, parallelism=1).hash(PASSWORD)
    uid = make_user(email=email, password_hash=weak)
    add_member(make_tenant(), uid)
    assert login(client, email).status_code == 200
    with owner_engine.connect() as c:
        stored = c.execute(text("SELECT password_hash FROM users WHERE id = :u"), {"u": uid}).scalar_one()
    assert stored.startswith("$argon2id$v=19$m=65536,t=3,p=4$")


def test_login_without_any_membership_is_refused(client, make_user):
    email = new_email()
    make_user(email=email, password_hash=hash_password(PASSWORD))
    assert login(client, email).status_code == 403


# --- login: several tenants -------------------------------------------------

@pytest.fixture()
def two_tenant_user(client, owner_engine, make_tenant, add_member):
    """One user: owner of tenant A (from signup), staff in tenant B."""
    email = new_email()
    a = register(client, email=email, business="Tenant A")["tenant"]["id"]
    uid = user_id_of(email, owner_engine)
    b = make_tenant()
    add_member(b, uid, "staff")
    client.cookies.clear()
    return email, uid, uuid.UUID(a), b


def test_two_tenants_login_returns_the_list_and_no_session(client, two_tenant_user):
    email, _, a, b = two_tenant_user
    body = login(client, email).json()
    assert body["status"] == "select_tenant"
    assert "access_token" not in body
    assert {(t["id"], t["role"]) for t in body["tenants"]} == {(str(a), "owner"), (str(b), "staff")}
    assert routes.REFRESH_COOKIE not in client.cookies


def test_select_tenant_issues_tokens_for_the_chosen_tenant(client, two_tenant_user):
    email, uid, a, b = two_tenant_user
    selection = login(client, email).json()["selection_token"]
    r = client.post("/auth/select-tenant", json={"selection_token": selection, "tenant_id": str(b)})
    assert r.status_code == 200
    body = r.json()
    assert body["tenant"]["id"] == str(b)
    assert body["tenant"]["role"] == "staff"
    assert routes.REFRESH_COOKIE in client.cookies
    me = client.get("/auth/me", headers=bearer(body["access_token"])).json()
    assert me["tenant"]["id"] == str(b)
    assert me["tenant"]["role"] == "staff"
    # The slug follows the tenant in the token, not the user's other tenant.
    with tenant_session(b) as s:
        assert me["tenant"]["slug"] == s.execute(text("SELECT slug FROM tenants")).scalar_one()
    with tenant_session(a) as s:
        assert me["tenant"]["slug"] != s.execute(text("SELECT slug FROM tenants")).scalar_one()


def test_select_tenant_rejects_a_tenant_the_user_is_not_in(client, two_tenant_user, make_tenant):
    email, *_ = two_tenant_user
    selection = login(client, email).json()["selection_token"]
    stranger = make_tenant()
    r = client.post("/auth/select-tenant", json={"selection_token": selection, "tenant_id": str(stranger)})
    assert r.status_code == 403
    assert routes.REFRESH_COOKIE not in client.cookies


def test_select_tenant_rejects_bad_tokens(client, two_tenant_user):
    _, uid, a, _ = two_tenant_user
    access = create_access_token(uid, a)  # an access token is not a selection token
    for token in ["garbage", access]:
        r = client.post("/auth/select-tenant", json={"selection_token": token, "tenant_id": str(a)})
        assert r.status_code == 401


def test_selection_token_is_not_an_access_token(client, two_tenant_user):
    _, uid, *_ = two_tenant_user
    assert client.get("/auth/me", headers=bearer(create_selection_token(uid))).status_code == 401


# --- current_user -----------------------------------------------------------

def test_me_requires_a_valid_bearer_token(client):
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers=bearer("garbage")).status_code == 401


def test_token_for_a_tenant_the_user_is_not_in_is_rejected(client, owner_engine, make_tenant):
    email = new_email()
    signup(client, email=email)
    forged = create_access_token(user_id_of(email, owner_engine), make_tenant())  # validly signed
    assert client.get("/auth/me", headers=bearer(forged)).status_code == 401


def test_removed_membership_ends_access_immediately(client, app_engine, owner_engine):
    email = new_email()
    body = register(client, email=email)
    tid, uid = uuid.UUID(body["tenant"]["id"]), user_id_of(email, owner_engine)
    with tenant_session(tid, bind=app_engine) as s:
        s.execute(text("DELETE FROM memberships WHERE user_id = :u"), {"u": uid})
    assert client.get("/auth/me", headers=bearer(body["access_token"])).status_code == 401


def test_access_token_issued_before_password_reset_returns_401(client, app_engine, owner_engine):
    email = new_email()
    old_token = register(client, email=email)["access_token"]
    assert client.get("/auth/me", headers=bearer(old_token)).status_code == 200

    uid = user_id_of(email, owner_engine)
    with user_session(uid, bind=app_engine) as s:  # what the reset endpoint (step 9) calls
        change_password(s, uid, hash_password("a brand new password"))

    r = client.get("/auth/me", headers=bearer(old_token))
    assert r.status_code == 401
    assert r.json()["detail"] == "token issued before the last password change"
    with owner_engine.connect() as c:  # and every refresh token is revoked
        assert c.execute(
            text("SELECT count(*) FROM refresh_tokens WHERE user_id = :u AND revoked_at IS NULL"), {"u": uid}
        ).scalar_one() == 0

    assert login(client, email).status_code == 401  # old password is gone
    new_token = login(client, email, "a brand new password").json()["access_token"]
    assert client.get("/auth/me", headers=bearer(new_token)).status_code == 200


def test_selection_token_issued_before_password_change_is_rejected(client, two_tenant_user, app_engine):
    email, uid, a, _ = two_tenant_user
    selection = login(client, email).json()["selection_token"]
    with user_session(uid, bind=app_engine) as s:
        change_password(s, uid, hash_password("a brand new password"))
    r = client.post("/auth/select-tenant", json={"selection_token": selection, "tenant_id": str(a)})
    assert r.status_code == 401


def test_require_role_allows_listed_roles_only(owner_engine, two_tenant_user):
    _, uid, a, b = two_tenant_user
    probe = FastAPI()

    @probe.get("/owners-only")
    def owners_only(user: CurrentUser = Depends(require_role("owner"))):
        return {"role": user.role}

    with TestClient(probe) as c:
        assert c.get("/owners-only", headers=bearer(create_access_token(uid, a))).json() == {"role": "owner"}
        assert c.get("/owners-only", headers=bearer(create_access_token(uid, b))).status_code == 403


# --- refresh and logout -----------------------------------------------------

def refresh_cookie(client):
    return client.cookies.get(routes.REFRESH_COOKIE, path="/auth")


def refresh_with(client, token):
    """Present exactly this refresh token, whatever the client's jar holds."""
    client.cookies.clear()
    return client.post("/auth/refresh", headers={"Cookie": f"{routes.REFRESH_COOKIE}={token}"})


def active_refresh_tokens(owner_engine, uid):
    with owner_engine.connect() as c:
        return c.execute(
            text("SELECT count(*) FROM refresh_tokens WHERE user_id = :u AND revoked_at IS NULL"), {"u": uid}
        ).scalar_one()


def age_rotation(owner_engine, token, seconds=11):
    """Pretend the token was rotated `seconds` ago."""
    with owner_engine.begin() as c:
        c.execute(
            text("UPDATE refresh_tokens SET rotated_at = rotated_at - make_interval(secs => :s) WHERE token_hash = :h"),
            {"s": seconds, "h": hash_token(token)},
        )


def cookie_deleted(response):
    header = response.headers.get("set-cookie", "").lower()
    return f"{routes.REFRESH_COOKIE}=" in header and "max-age=0" in header and "path=/auth" in header


def test_refresh_rotates_both_tokens(client, owner_engine):
    email = new_email()
    first = register(client, email=email)
    old = refresh_cookie(client)

    r = client.post("/auth/refresh")
    assert r.status_code == 200
    body = r.json()
    new = refresh_cookie(client)
    assert new and new != old
    assert body["tenant"] == first["tenant"]
    assert client.get("/auth/me", headers=bearer(body["access_token"])).status_code == 200

    with owner_engine.connect() as c:
        rows = dict(c.execute(
            text("SELECT token_hash, revoked_at IS NOT NULL FROM refresh_tokens WHERE user_id = :u"),
            {"u": user_id_of(email, owner_engine)},
        ).all())
    assert rows == {hash_token(old): True, hash_token(new): False}


def test_refresh_without_cookie_or_with_unknown_token_is_rejected(client):
    assert client.post("/auth/refresh").status_code == 401
    r = refresh_with(client, "not-a-real-token")
    assert r.status_code == 401
    assert cookie_deleted(r)


def test_replayed_refresh_token_revokes_every_session_of_the_user(client, owner_engine):
    email = new_email()
    register(client, email=email)
    uid = user_id_of(email, owner_engine)
    stolen = refresh_cookie(client)
    login(client, email)  # a second session, e.g. another device
    assert client.post("/auth/refresh").status_code == 200  # rotates that session
    assert refresh_with(client, stolen).status_code == 200  # legitimate first use of the first session
    current = refresh_cookie(client)

    age_rotation(owner_engine, stolen)  # more than 10 seconds later: outside the grace window
    replay = refresh_with(client, stolen)  # the old token again: replay
    assert replay.status_code == 401
    assert cookie_deleted(replay)
    # The revocation was committed although the function returned no row.
    assert active_refresh_tokens(owner_engine, uid) == 0
    assert refresh_with(client, current).status_code == 401


def test_expired_refresh_token_is_rejected(client, owner_engine):
    register(client)
    token = refresh_cookie(client)
    with owner_engine.begin() as c:
        c.execute(
            text("UPDATE refresh_tokens SET expires_at = now() - interval '1 second' WHERE token_hash = :h"),
            {"h": hash_token(token)},
        )
    assert refresh_with(client, token).status_code == 401


def test_refresh_keeps_the_selected_tenant(client, two_tenant_user):
    email, _, _, b = two_tenant_user
    selection = login(client, email).json()["selection_token"]
    client.post("/auth/select-tenant", json={"selection_token": selection, "tenant_id": str(b)})
    body = client.post("/auth/refresh").json()
    assert body["tenant"]["id"] == str(b)
    assert body["tenant"]["role"] == "staff"


def test_refresh_fails_after_password_change(client, owner_engine, app_engine):
    email = new_email()
    register(client, email=email)
    uid = user_id_of(email, owner_engine)
    with user_session(uid, bind=app_engine) as s:
        change_password(s, uid, hash_password("a brand new password"))
    assert client.post("/auth/refresh").status_code == 401


def test_refresh_fails_after_membership_removed(client, owner_engine, app_engine):
    email = new_email()
    body = register(client, email=email)
    with tenant_session(uuid.UUID(body["tenant"]["id"]), bind=app_engine) as s:
        s.execute(text("DELETE FROM memberships WHERE user_id = :u"), {"u": user_id_of(email, owner_engine)})
    assert client.post("/auth/refresh").status_code == 401


def test_concurrent_refresh_inside_window_gives_one_200_and_one_409_without_revocation(client, owner_engine):
    email = new_email()
    register(client, email=email)
    uid = user_id_of(email, owner_engine)
    token = refresh_cookie(client)
    login(client, email)  # another device, which must stay logged in
    other_device = refresh_cookie(client)

    barrier = threading.Barrier(2)
    responses = []

    def tab():
        with TestClient(app, base_url="https://testserver") as c:  # one client per browser tab
            barrier.wait()
            responses.append(c.post("/auth/refresh", headers={"Cookie": f"{routes.REFRESH_COOKIE}={token}"}))

    tabs = [threading.Thread(target=tab) for _ in range(2)]
    for t in tabs:
        t.start()
    for t in tabs:
        t.join(timeout=10)

    ok = [r for r in responses if r.status_code == 200]
    in_progress = [r for r in responses if r.status_code == 409]
    assert len(ok) == 1 and len(in_progress) == 1, [r.status_code for r in responses]
    assert in_progress[0].json() == {"code": "refresh_in_progress"}
    assert "set-cookie" not in in_progress[0].headers  # the winner's new cookie is not clobbered
    # Nothing revoked: the winner's new token and the other device both still work.
    assert active_refresh_tokens(owner_engine, uid) == 2
    winner = next(c.value for c in ok[0].cookies.jar if c.name == routes.REFRESH_COOKIE)
    assert refresh_with(client, winner).status_code == 200
    assert refresh_with(client, other_device).status_code == 200


def test_logout_needs_only_the_cookie(client, owner_engine):
    register(client)
    token = refresh_cookie(client)
    r = client.post("/auth/logout")  # no Authorization header
    assert r.status_code == 204
    assert cookie_deleted(r)
    with owner_engine.connect() as c:
        assert c.execute(
            text("SELECT revoked_at IS NOT NULL FROM refresh_tokens WHERE token_hash = :h"), {"h": hash_token(token)}
        ).scalar_one()


def test_logged_out_token_cannot_refresh(client):
    register(client)
    token = refresh_cookie(client)
    client.post("/auth/logout")
    assert refresh_with(client, token).status_code == 401


def test_logout_is_idempotent(client):
    register(client)
    token = refresh_cookie(client)
    for _ in range(2):
        client.cookies.clear()
        r = client.post("/auth/logout", headers={"Cookie": f"{routes.REFRESH_COOKIE}={token}"})
        assert r.status_code == 204
    assert client.post("/auth/logout").status_code == 204  # no cookie at all
    r = client.post("/auth/logout", headers={"Cookie": f"{routes.REFRESH_COOKIE}=unknown"})
    assert r.status_code == 204


def test_logout_ends_only_this_session(client):
    email = new_email()
    register(client, email=email)
    other_device = refresh_cookie(client)
    login(client, email)
    client.post("/auth/logout")
    assert refresh_with(client, other_device).status_code == 200
