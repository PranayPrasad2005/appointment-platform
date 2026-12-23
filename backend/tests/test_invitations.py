"""Inviting people and accepting invitations, through the API."""
import threading
import uuid

import pytest

from app.ratelimit import Limit
from app.team import limits

from booking_factories import add_staff
from team_helpers import PASSWORD, new_email


def code(response):
    return response.status_code, response.json().get("code")


# --- who may invite whom ------------------------------------------------------------------

@pytest.mark.parametrize(
    ("inviter", "role", "status"),
    [
        ("owner", "manager", 201), ("owner", "staff", 201), ("owner", "owner", 422),
        ("manager", "staff", 201), ("manager", "manager", 403), ("manager", "owner", 422),
        ("staff", "staff", 403), ("staff", "manager", 403),
    ],
)
def test_who_may_invite_whom(team, inviter, role, status):
    by = team.person(inviter)
    assert team.post_invite(by, new_email(), role).status_code == status
    assert len(team.rows("SELECT 1 FROM invitations WHERE tenant_id = :t", t=by.tenant_id)) == (status == 201)


def test_inviter_needs_a_verified_email(team):
    by = team.person("owner", verified=False)
    assert code(team.post_invite(by, new_email())) == (403, "email_not_verified")


def test_invitation_is_stored_hashed_with_seven_days_and_an_event_without_the_address(team):
    by = team.person("owner")
    invitation, token = team.invite(by, role="manager")
    assert invitation["status"] == "pending" and invitation["invited_by_email"] == by.email
    assert "token" not in str(invitation)
    (row,) = team.rows(
        "SELECT token_hash, expires_at - created_at AS life, invited_by FROM invitations WHERE id = :i",
        i=invitation["id"],
    )
    assert row.token_hash != token and row.life.days == 7 and row.invited_by == by.user_id
    (event,) = team.events(by.tenant_id)
    assert event.event_type == "member.invited" and str(event.aggregate_id) == invitation["id"]
    assert invitation["email"] not in str(event.payload)


def test_the_email_and_answer_are_the_same_with_and_without_an_account(team, email_jobs):
    by = team.person("owner")
    known = team.user().email
    a, b = team.post_invite(by, known).json(), team.post_invite(by, new_email()).json()
    assert set(a) == set(b) and a["status"] == b["status"]
    first, second = (j["payload"] for j in email_jobs()[-2:])
    for payload in (first, second):
        del payload["to"], payload["context"]["accept_url"]
    assert first == second


def test_inviting_a_member_is_refused(team):
    by = team.person("owner")
    member = team.person("staff", by.tenant_id)
    assert code(team.post_invite(by, member.email.upper(), "manager")) == (409, "already_member")
    assert code(team.post_invite(by, by.email)) == (409, "already_member")


def test_one_open_invitation_per_address(team):
    by, email = team.person("owner"), new_email()
    team.invite(by, email)
    assert code(team.post_invite(by, email.upper())) == (409, "invitation_pending")
    team.invite(team.person("owner"), email)  # another business is unaffected


def test_an_expired_invitation_does_not_block_a_new_one(team):
    by, email = team.person("owner"), new_email()
    old, _ = team.invite(by, email)
    team.run("UPDATE invitations SET expires_at = now() - interval '1 minute' WHERE id = :i", i=old["id"])
    listed = team.api.get("/invitations", headers=by.headers).json()
    assert [i["status"] for i in listed] == ["expired"]
    team.invite(by, email)
    assert code(team.api.post(f"/invitations/{old['id']}/resend", headers=by.headers)) == (409, "invitation_pending")


def test_staff_member_must_exist_here_and_be_unlinked(team, app_engine):
    by, other = team.person("owner"), team.person("owner")
    linked = add_staff(app_engine, by.tenant_id, user_id=by.user_id)
    foreign = add_staff(app_engine, other.tenant_id)
    assert code(team.post_invite(by, new_email(), staff_id=str(linked))) == (409, "staff_user_taken")
    assert team.post_invite(by, new_email(), staff_id=str(foreign)).status_code == 404


# --- resend and revoke -----------------------------------------------------------------------

def test_resend_replaces_the_link_and_restarts_the_clock(team):
    by, colleague = team.person("owner"), None
    colleague = team.person("manager", by.tenant_id)
    invitation, old = team.invite(by)
    team.run("UPDATE invitations SET expires_at = now() - interval '1 day' WHERE id = :i", i=invitation["id"])
    r = team.api.post(f"/invitations/{invitation['id']}/resend", headers=colleague.headers)
    assert r.status_code == 200 and r.json()["status"] == "pending"
    assert r.json()["invited_by_email"] == colleague.email  # whoever resends answers for it
    new = team.last_token(invitation["email"])
    assert new != old
    assert code(team.accept_new(old)) == (400, "invalid_invitation")
    assert team.accept_new(new).status_code == 201


def test_revoked_invitation_cannot_be_accepted_or_resent(team):
    by = team.person("owner")
    invitation, token = team.invite(by)
    assert team.api.post(f"/invitations/{invitation['id']}/revoke", headers=by.headers).status_code == 204
    assert code(team.lookup(token)) == code(team.accept_new(token)) == (400, "invalid_invitation")
    for action in ("resend", "revoke"):
        r = team.api.post(f"/invitations/{invitation['id']}/{action}", headers=by.headers)
        assert code(r) == (409, "invitation_closed")
    assert team.api.get("/invitations", headers=by.headers).json() == []


def test_managers_touch_staff_invitations_only(team):
    owner = team.person("owner")
    manager, staff = team.person("manager", owner.tenant_id), team.person("staff", owner.tenant_id)
    for_manager, _ = team.invite(owner, role="manager")
    for_staff, _ = team.invite(owner, role="staff")
    for action in ("resend", "revoke"):
        assert team.api.post(f"/invitations/{for_manager['id']}/{action}", headers=manager.headers).status_code == 403
        assert team.api.post(f"/invitations/{for_staff['id']}/{action}", headers=staff.headers).status_code == 403
        assert team.api.post(f"/invitations/{for_staff['id']}/{action}", headers=manager.headers).status_code in (200, 204)
    assert team.api.get("/invitations", headers=staff.headers).status_code == 403


def test_other_businesses_cannot_see_or_touch_an_invitation(team):
    a, b = team.person("owner"), team.person("owner")
    invitation, token = team.invite(a)
    assert team.api.get("/invitations", headers=b.headers).json() == []
    for action in ("resend", "revoke"):
        assert team.api.post(f"/invitations/{invitation['id']}/{action}", headers=b.headers).status_code == 404
    assert team.lookup(token).status_code == 200


# --- limits ------------------------------------------------------------------------------------

def test_daily_limit_per_business_counts_resends(team, monkeypatch):
    monkeypatch.setattr(limits, "INVITE_PER_TENANT", Limit("invite:tenant", max=3, window=86400))
    by = team.person("owner")
    invitation, _ = team.invite(by)
    team.post_invite(by, invitation["email"])  # refused as pending: uses nothing up
    assert team.api.post(f"/invitations/{invitation['id']}/resend", headers=by.headers).status_code == 200
    team.invite(by)
    r = team.post_invite(by, new_email())
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert len(team.rows("SELECT 1 FROM invitations WHERE tenant_id = :t", t=by.tenant_id)) == 2
    team.invite(team.person("owner"))  # another business has its own count


def test_resend_limit(team):
    by = team.person("owner")
    invitation, _ = team.invite(by)
    statuses = [team.api.post(f"/invitations/{invitation['id']}/resend", headers=by.headers).status_code for _ in range(4)]
    assert statuses == [200, 200, 200, 429]
    assert team.lookup(team.last_token(invitation["email"])).status_code == 200  # the refusal kept the last link


def test_limit_per_address_across_businesses(team):
    email = new_email()
    statuses = [team.post_invite(team.person("owner"), email).status_code for _ in range(6)]
    assert statuses == [201] * 5 + [429]


def test_opening_invitations_is_limited_per_ip(team, monkeypatch):
    monkeypatch.setattr(limits, "OPEN_PER_IP", Limit("invite:open:ip", max=2, window=60))
    assert [team.lookup("x").status_code for _ in range(3)] == [400, 400, 429]


# --- lookup and accepting: a new account -----------------------------------------------------------

def test_lookup_shows_what_the_page_needs_and_uses_nothing_up(team):
    by = team.person("owner")
    invitation, token = team.invite(by, role="manager")
    for _ in range(2):
        assert team.lookup(token).json() == {
            "business_name": "Test business", "email": invitation["email"], "role": "manager", "has_account": False,
        }


def test_new_person_sets_a_password_and_joins_linked_and_verified(team, app_engine):
    by = team.person("owner")
    staff_id = add_staff(app_engine, by.tenant_id)
    invitation, token = team.invite(by, staff_id=str(staff_id))
    r = team.accept_new(token)
    assert r.status_code == 201 and "set-cookie" not in r.headers  # not logged in by this
    session = team.login(invitation["email"]).json()
    assert session["tenant"]["id"] == str(by.tenant_id) and session["tenant"]["role"] == "staff"
    me = team.api.get("/auth/me", headers={"Authorization": f"Bearer {session['access_token']}"}).json()
    assert me["email_verified"] is True
    members = {m["email"]: m for m in team.api.get("/members", headers=by.headers).json()}
    assert members[invitation["email"]]["staff_id"] == str(staff_id)
    assert team.api.get("/invitations", headers=by.headers).json() == []
    joined = team.events(by.tenant_id)[-1]
    assert joined.event_type == "member.joined" and invitation["email"] not in str(joined.payload)


def test_joining_still_works_if_the_team_member_was_linked_meanwhile(team, app_engine):
    by = team.person("owner")
    staff_id = add_staff(app_engine, by.tenant_id)
    invitation, token = team.invite(by, staff_id=str(staff_id))
    r = team.api.patch(f"/staff/{staff_id}", json={"user_id": str(by.user_id)}, headers=by.headers)
    assert r.status_code == 200
    assert team.accept_new(token).status_code == 201
    members = {m["email"]: m["staff_id"] for m in team.api.get("/members", headers=by.headers).json()}
    assert members == {by.email: str(staff_id), invitation["email"]: None}


def test_expired_invitation_is_refused_everywhere(team):
    by, person = team.person("owner"), team.person("owner")
    fresh, fresh_token = team.invite(by)
    known, known_token = team.invite(by, person.email)
    team.run("UPDATE invitations SET expires_at = now() - interval '1 second' WHERE tenant_id = :t", t=by.tenant_id)
    for r in (team.lookup(fresh_token), team.accept_new(fresh_token), team.accept_login(known_token), team.accept(known_token, person)):
        assert code(r) == (400, "invalid_invitation")
    assert team.role_of(by.tenant_id, person.user_id) is None


def test_an_invitation_works_once(team):
    _, token = team.invite(team.person("owner"))
    assert team.accept_new(token).status_code == 201
    assert code(team.accept_new(token)) == (400, "invalid_invitation")
    assert code(team.accept_login(token)) == (400, "invalid_invitation")


def test_a_made_up_token_costs_no_password_hash(team, monkeypatch):
    from app.team import routes

    monkeypatch.setattr(routes, "hash_password", lambda _: pytest.fail("hashed"))
    assert code(team.accept_new("made-up")) == (400, "invalid_invitation")


def at_once(*calls):
    """Run calls together; their results in order."""
    results, barrier = [None] * len(calls), threading.Barrier(len(calls))

    def run(i, call):
        barrier.wait()
        results[i] = call()

    threads = [threading.Thread(target=run, args=(i, c)) for i, c in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return results


@pytest.mark.parametrize("existing", [False, True])
def test_concurrent_accepts_join_once(team, existing):
    by = team.person("owner")
    person = team.person("owner") if existing else None
    invitation, token = team.invite(by, person.email if person else None)
    call = (lambda: team.accept(token, person)) if person else (lambda: team.accept_new(token))
    results = at_once(*[call] * 5)
    assert sorted(r.status_code for r in results)[0] in (200, 201)
    assert sum(r.status_code < 300 for r in results) == 1
    assert all(r.status_code in (400, 409) for r in results if r.status_code >= 300)
    assert len(team.rows("SELECT 1 FROM memberships WHERE tenant_id = :t", t=by.tenant_id)) == 2
    assert [e.event_type for e in team.events(by.tenant_id)].count("member.joined") == 1


# --- accepting: an existing account ---------------------------------------------------------------------

def test_logged_in_person_accepts_ignoring_case_and_can_switch(team):
    by, person = team.person("owner"), team.person("owner")
    _, token = team.invite(by, person.email.upper(), "manager")
    r = team.accept(token, person)
    assert r.status_code == 200 and r.json()["role"] == "manager" and r.json()["id"] == str(by.tenant_id)
    switched = team.api.post("/auth/switch-tenant", json={"tenant_id": str(by.tenant_id)}, headers=person.headers)
    assert switched.status_code == 200


def test_the_wrong_account_is_refused_and_the_invitation_stays_open(team):
    by, person, stranger = team.person("owner"), team.person("owner"), team.person("owner")
    _, token = team.invite(by, person.email)
    assert code(team.accept(token, stranger)) == (403, "wrong_account")
    assert code(team.accept(token, by)) == (403, "wrong_account")
    assert team.role_of(by.tenant_id, stranger.user_id) is None
    assert team.accept(token, person).status_code == 200


def test_accepting_with_the_password_logs_in_to_the_new_business(team):
    by, person = team.person("owner"), team.person("owner")
    _, token = team.invite(by, person.email)
    r = team.accept_login(token)
    assert r.status_code == 200 and r.json()["tenant"]["id"] == str(by.tenant_id)
    assert "refresh_token=" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]


def test_accept_login_shares_the_login_lockout(team):
    by, person = team.person("owner"), team.person("owner")
    _, token = team.invite(by, person.email)
    for _ in range(5):
        assert code(team.accept_login(token, "not the password")) == (403, "wrong_password")
        assert team.login(person.email, "not the password").status_code == 401
    assert team.accept_login(token).status_code == 429
    assert team.login(person.email).status_code == 429
    assert team.role_of(by.tenant_id, person.user_id) is None


def test_new_and_existing_accounts_cannot_use_each_others_way_in(team):
    by, person = team.person("owner"), team.person("owner")
    _, known = team.invite(by, person.email)
    _, unknown = team.invite(by)
    assert code(team.accept_new(known, "a new password for you")) == (409, "account_exists")
    assert code(team.accept_login(unknown)) == (409, "no_account")
    assert team.login(person.email).status_code == 200  # the password did not change
    assert team.accept(known, person).status_code == 200


def test_someone_who_signed_up_after_the_page_opened_is_not_overwritten(team, monkeypatch):
    from app.team import routes

    by = team.person("owner")
    invitation, token = team.invite(by)
    real = routes.hash_password

    def sign_up_meanwhile(password):
        team.user(invitation["email"])
        return real(password)

    monkeypatch.setattr(routes, "hash_password", sign_up_meanwhile)
    assert code(team.accept_new(token, "another password entirely")) == (409, "account_exists")
    assert team.accept_login(token, PASSWORD).status_code == 200


@pytest.mark.parametrize("current", ["owner", "manager"])
def test_accepting_never_changes_an_existing_role(team, current):
    """Someone can become a member while their invitation is open, e.g. an older invitation in flight."""
    by, person = team.person("owner"), team.person("owner")
    _, token = team.invite(by, person.email, "staff")
    team.join(person, by.tenant_id, current)
    assert code(team.accept(token, person)) == (409, "already_member")
    assert code(team.accept_login(token)) == (409, "already_member")
    assert team.role_of(by.tenant_id, person.user_id) == current


def test_someone_with_no_business_left_can_be_invited_back(team):
    by = team.person("owner")
    person = team.person("staff", by.tenant_id)
    assert team.api.delete(f"/members/{person.user_id}", headers=by.headers).status_code == 204
    assert team.login(person.email).status_code == 403  # no workspace
    _, token = team.invite(by, person.email)
    assert team.lookup(token).json()["has_account"] is True
    assert team.accept_login(token).status_code == 200


def test_accept_needs_a_session(team):
    assert team.api.post("/auth/invitations/accept", json={"token": str(uuid.uuid4())}).status_code == 401
