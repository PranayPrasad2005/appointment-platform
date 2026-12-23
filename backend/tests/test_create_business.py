"""Login with no business, and POST /auth/businesses."""
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from booking_factories import add_booking, add_customer, add_service, add_staff, link
from sqlalchemy import text
from team_helpers import PASSWORD_HASH, new_email
from test_auth_api import refresh_cookie, refresh_with

from app.auth.service import change_password
from app.auth.tokens import (
    SELECTION_TOKEN_MINUTES,
    create_access_token,
    create_selection_token,
    decode_access_token,
    hash_token,
)
from app.db import user_session


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def create(team, token, name="Ben's Barbers"):
    return team.api.post("/auth/businesses", json={"name": name}, headers=bearer(token) if token else {})


def tenants_of(team, user_id):
    return {
        (r.name, r.role)
        for r in team.rows(
            "SELECT t.name, m.role FROM memberships m JOIN tenants t ON t.id = m.tenant_id WHERE m.user_id = :u",
            u=user_id,
        )
    }


def refusal(r):
    return r.status_code, r.json().get("code")


# --- login with no business ------------------------------------------------------------

def test_login_with_no_business_gives_a_token_but_no_session(team):
    person = team.user()
    r = team.login(person.email)
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"status", "selection_token"} and body["status"] == "no_business"
    assert "set-cookie" not in r.headers
    assert team.rows("SELECT 1 FROM refresh_tokens WHERE user_id = :u", u=person.user_id) == []
    # The token opens nothing else.
    assert team.api.get("/auth/me", headers=bearer(body["selection_token"])).status_code == 401
    assert team.api.get("/bookings", headers=bearer(body["selection_token"])).status_code == 401


def test_a_wrong_password_and_an_unknown_email_do_not_mention_it(team):
    person = team.user()
    wrong = team.login(person.email, "not the password")
    unknown = team.login(new_email())
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"detail": "invalid email or password"}


# --- creating ----------------------------------------------------------------------------

def test_a_removed_member_creates_their_own_business(team):
    owner = team.person("owner")
    person = team.person("staff", owner.tenant_id)
    assert team.api.delete(f"/members/{person.user_id}", headers=owner.headers).status_code == 204

    r = create(team, team.login(person.email).json()["selection_token"], "  Ben's   Barbers ")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "authenticated"
    assert (body["tenant"]["name"], body["tenant"]["role"]) == ("Ben's Barbers", "owner")
    assert body["tenant"]["id"] != str(owner.tenant_id)

    me = team.api.get("/auth/me", headers=bearer(body["access_token"])).json()
    assert me["tenant"]["role"] == "owner" and me["tenant"]["slug"].startswith("ben-s-barbers-")
    assert refresh_with(team.api, refresh_cookie(team.api)).json()["tenant"]["id"] == body["tenant"]["id"]
    assert team.role_of(owner.tenant_id, person.user_id) is None
    # One business now, so login goes straight in.
    assert team.login(person.email).json()["tenant"]["id"] == body["tenant"]["id"]


def test_a_signed_in_user_creates_another_and_the_old_cookie_stops_working(team):
    person = team.person("staff")
    session = team.login(person.email).json()
    old_cookie = refresh_cookie(team.api)

    r = create(team, session["access_token"])
    assert r.status_code == 201, r.text
    new_id = r.json()["tenant"]["id"]
    assert decode_access_token(r.json()["access_token"]).tenant_id == uuid.UUID(new_id)
    assert tenants_of(team, person.user_id) == {("Test business", "staff"), ("Ben's Barbers", "owner")}

    new_cookie = refresh_cookie(team.api)
    assert new_cookie != old_cookie
    revoked = {
        r.token_hash: r.revoked
        for r in team.rows(
            "SELECT token_hash, revoked_at IS NOT NULL AS revoked FROM refresh_tokens WHERE user_id = :u",
            u=person.user_id,
        )
    }
    assert revoked == {hash_token(old_cookie): True, hash_token(new_cookie): False}
    assert refresh_with(team.api, new_cookie).json()["tenant"]["id"] == new_id
    assert refresh_with(team.api, old_cookie).status_code == 401


# --- who may not -----------------------------------------------------------------------------

def test_an_expired_selection_token_is_refused(team):
    person = team.user()
    issued = datetime.now(UTC) - timedelta(minutes=SELECTION_TOKEN_MINUTES, seconds=1)
    assert create(team, create_selection_token(person.user_id, now=issued)).status_code == 401
    assert tenants_of(team, person.user_id) == set()


def test_tokens_from_before_a_password_change_are_refused(team, app_engine):
    person = team.person("owner")
    before = datetime.now(UTC) - timedelta(seconds=1)
    tokens = [
        create_selection_token(person.user_id, now=before),
        create_access_token(person.user_id, person.tenant_id, now=before),
    ]
    with user_session(person.user_id, bind=app_engine) as s:
        change_password(s, person.user_id, PASSWORD_HASH)
    assert [create(team, t).status_code for t in tokens] == [401, 401]
    assert create(team, create_selection_token(person.user_id)).status_code == 201  # one from after it works


def test_a_removed_members_access_token_is_refused(team):
    owner = team.person("owner")
    person = team.person("staff", owner.tenant_id)
    team.api.delete(f"/members/{person.user_id}", headers=owner.headers)
    r = team.api.post("/auth/businesses", json={"name": "Ben's Barbers"}, headers=person.headers)
    assert r.status_code == 401


def test_the_refresh_cookie_alone_is_not_enough(team):
    person = team.person("owner")
    team.login(person.email)
    assert refresh_cookie(team.api)
    assert create(team, None).status_code == 401
    assert create(team, "nonsense").status_code == 401


def test_an_unverified_email_is_refused(team):
    nobody = team.user(verified=False)
    owner = team.person("owner", verified=False)
    assert refusal(create(team, create_selection_token(nobody.user_id))) == (403, "email_not_verified")
    r = team.api.post("/auth/businesses", json={"name": "Another"}, headers=owner.headers)
    assert refusal(r) == (403, "email_not_verified")
    assert tenants_of(team, nobody.user_id) == set()
    assert len(tenants_of(team, owner.user_id)) == 1


@pytest.mark.parametrize("name", ["evil.com", "Acme\nlocked", "  ", "x" * 81])
def test_the_name_follows_signups_rule(team, name):
    person = team.user()
    r = create(team, create_selection_token(person.user_id), name)
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", "name"]
    assert tenants_of(team, person.user_id) == set()


# --- names and the limit -----------------------------------------------------------------------

def test_a_name_i_already_own_is_refused_in_any_case_but_only_mine(team):
    person, other = team.person("staff"), team.user()  # staff in "Test business"
    token = create_selection_token(person.user_id)
    assert create(team, token, "Test Business").status_code == 201  # not theirs: they only work there
    assert refusal(create(team, token, "TEST  business")) == (409, "business_name_taken")
    assert create(team, token, "Émilie").status_code == 201
    assert refusal(create(team, token, "émilie")) == (409, "business_name_taken")
    assert create(team, create_selection_token(other.user_id), "Émilie").status_code == 201


def test_three_a_day_per_user_and_refusals_do_not_count(team):
    person, other = team.user(), team.user()
    token = create_selection_token(person.user_id)
    assert create(team, token, "One").status_code == 201
    for _ in range(4):
        assert create(team, token, "one").status_code == 409
        assert create(team, token, "evil.com").status_code == 422
    assert create(team, token, "Two").status_code == 201
    assert create(team, token, "Three").status_code == 201
    r = create(team, token, "Four")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 3600
    assert {name for name, _ in tenants_of(team, person.user_id)} == {"One", "Two", "Three"}
    assert create(team, create_selection_token(other.user_id), "Four").status_code == 201


def test_two_requests_at_once_create_one_business(team, owner_engine):
    person = team.user()
    token = create_selection_token(person.user_id)
    answers = []
    workers = [
        threading.Thread(target=lambda n=name: answers.append(refusal(create(team, token, n))))
        for name in ("Ben's Barbers", "BEN'S BARBERS")
    ]
    with owner_engine.connect() as holder, owner_engine.connect() as watch:
        # Hold the row both need, so both are certainly under way before either can finish.
        holder.execute(text("SELECT 1 FROM users WHERE id = :u FOR UPDATE"), {"u": person.user_id})
        for w in workers:
            w.start()
        deadline = time.monotonic() + 10
        while True:
            waiting = watch.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE wait_event_type = 'Lock' AND query LIKE '%FOR NO KEY UPDATE%'"
                )
            ).scalar_one()
            watch.rollback()  # pg_stat_activity is snapshotted per transaction
            if waiting == 2:
                break
            assert time.monotonic() < deadline, "the two requests never waited for the row"
            time.sleep(0.05)
        holder.rollback()
    for w in workers:
        w.join(timeout=10)
    assert sorted(answers, key=lambda a: a[0]) == [(201, None), (409, "business_name_taken")]
    assert len(tenants_of(team, person.user_id)) == 1


# --- isolation ------------------------------------------------------------------------------------

def test_the_new_business_sees_nothing_of_the_old_one(team, app_engine):
    old = team.person("owner")
    staff, service = add_staff(app_engine, old.tenant_id), add_service(app_engine, old.tenant_id)
    link(app_engine, old.tenant_id, staff, service)
    customer = add_customer(app_engine, old.tenant_id)
    start = (datetime.now(UTC) + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
    booking = add_booking(app_engine, old.tenant_id, staff, service, customer, start)
    team.person("staff", old.tenant_id)
    team.invite(old)

    new = bearer(create(team, old.headers["Authorization"].split()[1]).json()["access_token"])
    days = f"from={(start - timedelta(days=1)).date()}&to={(start + timedelta(days=1)).date()}"

    def count(path, headers):
        r = team.api.get(path, headers=headers)
        assert r.status_code == 200, (path, r.text)
        body = r.json()
        return len(body if isinstance(body, list) else body["items"])

    lists = ["/staff", "/services", "/customers", f"/bookings?{days}", "/invitations"]
    assert [count(p, old.headers) for p in lists] == [1, 1, 1, 1, 1]  # the old one does have them
    assert [count(p, new) for p in lists] == [0, 0, 0, 0, 0]
    members = team.api.get("/members", headers=new).json()
    assert [(m["user_id"], m["role"]) for m in members] == [(str(old.user_id), "owner")]
    for path in (f"/staff/{staff}", f"/services/{service}", f"/customers/{customer}", f"/bookings/{booking}"):
        assert team.api.get(path, headers=old.headers).status_code == 200
        assert team.api.get(path, headers=new).status_code == 404


def test_every_new_business_still_needs_its_timezone_and_country(team, email_jobs):
    """The dashboard's first setup step shows until these are set, so they must start unset:
    a guessed default would hide the step and show every time in the wrong zone."""
    email = new_email()
    team.api.post(
        "/auth/signup", json={"email": email, "password": "correct horse battery", "business_name": "From signup"}
    )
    team.run("UPDATE users SET email_verified_at = now() WHERE email = :e", e=email)
    first = team.login(email).json()["access_token"]
    second = create(team, first, "From the menu").json()["access_token"]
    for token in (first, second):
        settings = team.api.get("/booking-settings", headers=bearer(token)).json()
        assert (settings["timezone"], settings["country_code"]) == ("UTC", None)
