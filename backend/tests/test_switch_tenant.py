"""GET /auth/tenants and POST /auth/switch-tenant: the dashboard's business switcher."""
import uuid

import pytest
from sqlalchemy import text

from app.auth import routes
from app.auth.tokens import decode_access_token, hash_token
from app.db import tenant_session

from test_auth_api import bearer, login, new_email, refresh_cookie, refresh_with, register, user_id_of


@pytest.fixture()
def client(api):
    return api


@pytest.fixture()
def signed_in_two_tenants(client, owner_engine, make_tenant, add_member):
    """A user signed in to tenant A (owner, from signup) who is also staff in tenant B."""
    email = new_email()
    session = register(client, email=email, business="Tenant A")
    uid = user_id_of(email, owner_engine)
    b = make_tenant()
    add_member(b, uid, "staff")
    return uid, uuid.UUID(session["tenant"]["id"]), b, session["access_token"]


def test_tenants_lists_only_my_memberships(client, signed_in_two_tenants, make_tenant):
    _, a, b, token = signed_in_two_tenants
    make_tenant()  # someone else's business
    r = client.get("/auth/tenants", headers=bearer(token))
    assert r.status_code == 200
    assert {(t["id"], t["role"]) for t in r.json()} == {(str(a), "owner"), (str(b), "staff")}


def test_tenants_needs_login(client):
    assert client.get("/auth/tenants").status_code == 401


def test_switch_issues_a_session_for_the_other_tenant_and_ends_the_old_one(client, owner_engine, signed_in_two_tenants):
    uid, a, b, token = signed_in_two_tenants
    old_refresh = refresh_cookie(client)

    r = client.post("/auth/switch-tenant", json={"tenant_id": str(b)}, headers=bearer(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["tenant"] == {"id": str(b), "name": body["tenant"]["name"], "role": "staff"}
    assert decode_access_token(body["access_token"]).tenant_id == b
    me = client.get("/auth/me", headers=bearer(body["access_token"])).json()
    assert me["tenant"]["id"] == str(b) and me["tenant"]["role"] == "staff"

    new_refresh = refresh_cookie(client)
    assert new_refresh and new_refresh != old_refresh
    with owner_engine.connect() as c:
        rows = {
            r.token_hash: (r.revoked, r.tenant_id)
            for r in c.execute(
                text("SELECT token_hash, revoked_at IS NOT NULL AS revoked, tenant_id FROM refresh_tokens WHERE user_id = :u"),
                {"u": uid},
            )
        }
    assert rows[hash_token(old_refresh)] == (True, a)
    assert rows[hash_token(new_refresh)] == (False, b)

    # The new cookie refreshes into B; the old one no longer works at all.
    assert refresh_with(client, new_refresh).json()["tenant"]["id"] == str(b)
    assert refresh_with(client, old_refresh).status_code == 401


def test_switch_to_a_tenant_i_am_not_in_is_refused(client, signed_in_two_tenants, make_tenant):
    _, _, _, token = signed_in_two_tenants
    old_refresh = refresh_cookie(client)
    stranger = make_tenant()
    r = client.post("/auth/switch-tenant", json={"tenant_id": str(stranger)}, headers=bearer(token))
    assert r.status_code == 403
    # Nothing changed: the current session still refreshes.
    assert refresh_cookie(client) == old_refresh
    assert refresh_with(client, old_refresh).status_code == 200


def test_switch_rechecks_a_removed_membership(client, signed_in_two_tenants, app_engine):
    uid, _, b, token = signed_in_two_tenants
    with tenant_session(b, bind=app_engine) as s:
        s.execute(text("DELETE FROM memberships WHERE user_id = :u"), {"u": uid})
    r = client.post("/auth/switch-tenant", json={"tenant_id": str(b)}, headers=bearer(token))
    assert r.status_code == 403


def test_switch_needs_an_access_token(client, signed_in_two_tenants):
    _, _, b, _ = signed_in_two_tenants
    # The refresh cookie alone is not enough, so another site cannot switch a user's business.
    assert routes.REFRESH_COOKIE in client.cookies
    assert client.post("/auth/switch-tenant", json={"tenant_id": str(b)}).status_code == 401


def test_switch_without_a_cookie_still_issues_a_session(client, signed_in_two_tenants):
    _, _, b, token = signed_in_two_tenants
    client.cookies.clear()
    r = client.post("/auth/switch-tenant", json={"tenant_id": str(b)}, headers=bearer(token))
    assert r.status_code == 200
    assert refresh_cookie(client)


def test_switch_is_rate_limited_per_user(client, signed_in_two_tenants, monkeypatch):
    from app.auth import limits
    from app.ratelimit import Limit

    monkeypatch.setattr(limits, "SWITCH_TENANT_PER_USER", Limit("switch-tenant:user", max=2, window=3600))
    _, a, _, token = signed_in_two_tenants
    codes = [
        client.post("/auth/switch-tenant", json={"tenant_id": str(a)}, headers=bearer(token)).status_code
        for _ in range(3)
    ]
    assert codes == [200, 200, 429]


def test_login_helper_is_unaffected(client, signed_in_two_tenants, owner_engine):
    # With two memberships, login asks to choose again; switching did not change that.
    uid, _, _, _ = signed_in_two_tenants
    with owner_engine.connect() as c:
        email = c.execute(text("SELECT email FROM users WHERE id = :u"), {"u": uid}).scalar_one()
    assert login(client, email).json()["status"] == "select_tenant"
