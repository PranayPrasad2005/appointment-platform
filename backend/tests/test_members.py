"""The members list, role changes, removal and leaving."""
import threading
import time
import uuid

import pytest
from sqlalchemy import text

from app.auth import routes as auth_routes
from app.db import tenant_session
from app.team import service

from booking_factories import add_customer, add_service, add_staff, booking_params, BOOKING_INSERT
from team_helpers import PASSWORD, new_email
from test_auth_api import refresh_with
from test_invitations import code


@pytest.fixture()
def trio(team):
    owner = team.person("owner")
    return owner, team.person("manager", owner.tenant_id), team.person("staff", owner.tenant_id)


def set_role(team, by, target, role, password=None):
    body = {"role": role, **({"current_password": password} if password else {})}
    return team.api.patch(f"/members/{target.user_id}", json=body, headers=by.headers)


def remove(team, by, target):
    return team.api.delete(f"/members/{target.user_id}", headers=by.headers)


def leave(team, who):
    return team.api.post("/members/leave", headers=who.headers)


# --- list ----------------------------------------------------------------------------------

def test_list_is_for_owners_and_managers_and_shows_this_business_only(team, trio, app_engine):
    owner, manager, staff = trio
    team.person("owner")
    staff_id = add_staff(app_engine, owner.tenant_id, name="Asha", user_id=staff.user_id)
    for who in (owner, manager):
        rows = team.api.get("/members", headers=who.headers).json()
        assert [(m["email"], m["role"]) for m in rows] == [(p.email, p.role) for p in trio]
        assert rows[2]["staff_id"] == str(staff_id) and rows[2]["staff_name"] == "Asha"
    assert team.api.get("/members", headers=staff.headers).status_code == 403


# --- roles ------------------------------------------------------------------------------------

def test_owner_changes_roles_and_they_apply_at_once(team, trio):
    owner, _, staff = trio
    assert team.api.get("/members", headers=staff.headers).status_code == 403
    assert set_role(team, owner, staff, "manager").json()["role"] == "manager"
    assert team.api.get("/members", headers=staff.headers).status_code == 200  # the same access token
    assert set_role(team, owner, staff, "staff").status_code == 200
    assert team.api.get("/members", headers=staff.headers).status_code == 403


def test_nobody_else_can_change_a_role(team, trio):
    owner, manager, staff = trio
    for by in (manager, staff):
        for target in trio:
            for role in ("owner", "manager", "staff"):
                assert set_role(team, by, target, role, PASSWORD).status_code == 403
    assert [team.role_of(owner.tenant_id, p.user_id) for p in trio] == ["owner", "manager", "staff"]


def test_owners_cannot_change_their_own_role(team, trio):
    owner = trio[0]
    team.person("owner", owner.tenant_id)  # not even with another owner around
    assert code(set_role(team, owner, owner, "staff")) == (409, "own_role")
    assert team.role_of(owner.tenant_id, owner.user_id) == "owner"


def test_making_an_owner_needs_the_acting_owners_password(team, trio):
    owner, manager, _ = trio
    assert code(set_role(team, owner, manager, "owner")) == (422, "password_required")
    assert code(set_role(team, owner, manager, "owner", "not the password")) == (403, "wrong_password")
    assert team.role_of(owner.tenant_id, manager.user_id) == "manager"
    assert set_role(team, owner, manager, "owner", PASSWORD).json()["role"] == "owner"


def test_wrong_passwords_lock_promotion_and_login_together(team, trio):
    owner, manager, _ = trio
    for _ in range(10):
        assert code(set_role(team, owner, manager, "owner", "not the password")) == (403, "wrong_password")
    locked = set_role(team, owner, manager, "owner", PASSWORD)
    assert locked.status_code == 429 and int(locked.headers["Retry-After"]) > 0
    assert team.login(owner.email).status_code == 429
    assert team.role_of(owner.tenant_id, manager.user_id) == "manager"
    assert set_role(team, owner, manager, "staff").status_code == 200  # needs no password, so not locked


# --- removing ------------------------------------------------------------------------------------

def test_who_may_remove_whom(team, trio):
    owner, manager, staff = trio
    second_manager = team.person("manager", owner.tenant_id)
    assert remove(team, staff, manager).status_code == 403
    assert remove(team, manager, owner).status_code == 403
    assert remove(team, manager, second_manager).status_code == 403
    assert code(remove(team, manager, manager)) == code(remove(team, owner, owner)) == (409, "remove_self")
    assert remove(team, manager, staff).status_code == 204
    assert remove(team, owner, manager).status_code == 204
    assert remove(team, owner, manager).status_code == 404


def test_removal_ends_access_here_at_once_and_nowhere_else(team, trio, app_engine):
    owner, _, staff = trio
    elsewhere = team.join(staff, team.make_tenant(), "owner")
    here_refresh = auth_routes.service.issue_refresh_token(staff.user_id, staff.tenant_id)
    other_refresh = auth_routes.service.issue_refresh_token(staff.user_id, elsewhere.tenant_id)
    staff_id = add_staff(app_engine, owner.tenant_id, user_id=staff.user_id)
    assert team.api.get("/staff", headers=staff.headers).status_code == 200

    assert remove(team, owner, staff).status_code == 204

    assert team.api.get("/staff", headers=staff.headers).status_code == 401  # an unexpired access token
    assert refresh_with(team.api, here_refresh).status_code == 401
    # Not taken for a replayed token, which would have ended this session too:
    assert refresh_with(team.api, other_refresh).status_code == 200
    assert team.api.get("/staff", headers=elsewhere.headers).status_code == 200
    unlinked = team.api.get(f"/staff/{staff_id}", headers=owner.headers).json()
    assert unlinked["user_id"] is None and unlinked["active"] is True
    event = team.events(owner.tenant_id)[-1]
    assert event.event_type == "member.removed" and event.payload["reason"] == "removed"
    assert staff.email not in str(event.payload)


def test_removal_keeps_bookings(team, trio, app_engine):
    from datetime import UTC, datetime, timedelta

    owner, _, staff = trio
    tid = owner.tenant_id
    staff_id = add_staff(app_engine, tid, user_id=staff.user_id)
    service_id, customer = add_service(app_engine, tid), add_customer(app_engine, tid)
    with tenant_session(tid, bind=app_engine) as s:
        s.execute(BOOKING_INSERT, booking_params(tid, staff_id, service_id, customer, datetime.now(UTC) + timedelta(days=1)))
    assert remove(team, owner, staff).status_code == 204
    assert team.rows("SELECT staff_id, status FROM bookings WHERE tenant_id = :t", t=tid) == [(staff_id, "confirmed")]


def test_other_businesses_members_do_not_exist_here(team, trio):
    owner, *_ = trio
    stranger = team.person("staff")
    assert remove(team, owner, stranger).status_code == 404
    assert set_role(team, owner, stranger, "manager").status_code == 404
    assert team.api.delete(f"/members/{uuid.uuid4()}", headers=owner.headers).status_code == 404
    assert team.role_of(stranger.tenant_id, stranger.user_id) == "staff"


# --- leaving and the last owner --------------------------------------------------------------------

def test_anyone_may_leave_except_the_last_owner(team, trio):
    owner, manager, staff = trio
    for who in (manager, staff):
        assert leave(team, who).status_code == 204
        assert team.api.get("/staff", headers=who.headers).status_code == 401
    assert team.events(owner.tenant_id)[-1].payload["reason"] == "left"
    assert code(leave(team, owner)) == (409, "last_owner")
    team.person("owner", owner.tenant_id)
    assert leave(team, owner).status_code == 204


# --- invitations of people who leave ------------------------------------------------------------------

@pytest.mark.parametrize("how", ["remove", "leave", "demote to staff"])
def test_a_managers_open_invitations_go_with_their_power_to_invite(team, trio, how):
    owner, manager, _ = trio
    _, theirs = team.invite(manager, new_email("second-address"))
    _, owners = team.invite(owner)
    if how == "remove":
        assert remove(team, owner, manager).status_code == 204
    elif how == "leave":
        assert leave(team, manager).status_code == 204
    else:
        assert set_role(team, owner, manager, "staff").status_code == 200
    assert team.lookup(theirs).status_code == 400
    assert team.lookup(owners).status_code == 200


def test_an_owner_made_manager_keeps_only_staff_invitations(team, trio):
    owner = trio[0]
    second = team.person("owner", owner.tenant_id)
    _, for_manager = team.invite(second, role="manager")
    _, for_staff = team.invite(second, role="staff")
    assert set_role(team, owner, second, "manager").status_code == 200
    assert team.lookup(for_manager).status_code == 400 and team.lookup(for_staff).status_code == 200


# --- races ------------------------------------------------------------------------------------------
# `first` changes a role and holds its locks; the request starts, waits for them, and must then
# decide on the roles as they are after the commit, not as they were when it began.

def while_changing(team, app_engine, tenant_id, target, role, request):
    result = {}
    with app_engine.connect() as first:
        tx = first.begin()
        first.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})
        first.execute(text("UPDATE memberships SET role = :r WHERE user_id = :u"), {"r": role, "u": target.user_id})
        worker = threading.Thread(target=lambda: result.update(response=request()))
        worker.start()
        deadline = time.monotonic() + 10
        while not team.rows(
            "SELECT 1 FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND query LIKE '%FROM memberships%'"
            " AND datname = current_database()"
        ):
            assert time.monotonic() < deadline, "the request never waited for the lock"
            time.sleep(0.02)
        tx.commit()
    worker.join(timeout=10)
    return result["response"]


def test_manager_cannot_remove_someone_just_promoted_from_staff(team, trio, app_engine):
    owner, manager, staff = trio
    r = while_changing(team, app_engine, owner.tenant_id, staff, "manager", lambda: remove(team, manager, staff))
    assert code(r) == (403, "not_allowed")
    assert team.role_of(owner.tenant_id, staff.user_id) == "manager"


def test_an_owner_just_demoted_cannot_finish_what_they_started(team, trio, app_engine):
    owner, manager, _ = trio
    second = team.person("owner", owner.tenant_id)
    r = while_changing(team, app_engine, owner.tenant_id, second, "staff", lambda: remove(team, second, manager))
    assert code(r) == (403, "not_allowed")
    team.run("UPDATE memberships SET role = 'manager' WHERE user_id = :u", u=second.user_id)
    r = while_changing(
        team, app_engine, owner.tenant_id, second, "staff", lambda: team.post_invite(second, new_email())
    )
    assert code(r) == (403, "not_allowed")


@pytest.mark.parametrize("action", ["demote each other", "leave together"])
def test_two_owners_at_once_never_leave_the_business_without_one(team, action):
    from test_invitations import at_once

    for _ in range(5):
        a = team.person("owner")
        b = team.person("owner", a.tenant_id)
        if action == "leave together":
            calls = [lambda: leave(team, a), lambda: leave(team, b)]
        else:
            calls = [lambda: set_role(team, a, b, "staff"), lambda: set_role(team, b, a, "staff")]
        results = at_once(*calls)
        assert sum(r.status_code < 300 for r in results) == 1, [r.text for r in results]
        owners = team.rows("SELECT 1 FROM memberships WHERE tenant_id = :t AND role = 'owner'", t=a.tenant_id)
        assert len(owners) == 1


def test_no_role_can_invite_an_owner():
    assert all("owner" not in roles for roles in service.MAY_INVITE.values())
