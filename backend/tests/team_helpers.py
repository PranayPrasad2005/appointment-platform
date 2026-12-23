"""Shared by test_invitations.py and test_members.py."""
import uuid
from types import SimpleNamespace

from sqlalchemy import text

from app.auth.passwords import hash_password
from app.auth.tokens import create_access_token

PASSWORD = "correct horse battery"
PASSWORD_HASH = hash_password(PASSWORD)  # once: Argon2 is slow on purpose


def new_email(label="person"):
    return f"{label}-{uuid.uuid4().hex[:10]}@example.com"


class Team:
    """People with real passwords and verified emails, and the invitation calls they make."""

    def __init__(self, api, owner_engine, make_tenant, make_user, add_member, email_jobs):
        self.api, self.db = api, owner_engine
        self.make_tenant, self._make_user, self._add_member = make_tenant, make_user, add_member
        self._jobs = email_jobs

    def user(self, email=None, verified=True):
        email = email or new_email()
        uid = self._make_user(email=email, password_hash=PASSWORD_HASH)
        if verified:
            self.run("UPDATE users SET email_verified_at = now() WHERE id = :u", u=uid)
        return SimpleNamespace(user_id=uid, email=email)

    def join(self, user, tenant_id, role):
        self._add_member(tenant_id, user.user_id, role)
        token = create_access_token(user.user_id, tenant_id)
        return SimpleNamespace(
            user_id=user.user_id, email=user.email, tenant_id=tenant_id, role=role,
            headers={"Authorization": f"Bearer {token}"},
        )

    def person(self, role, tenant_id=None, verified=True):
        return self.join(self.user(verified=verified), tenant_id or self.make_tenant(), role)

    def run(self, sql, **params):
        with self.db.begin() as c:
            return c.execute(text(sql), params)

    def rows(self, sql, **params):
        with self.db.connect() as c:
            return c.execute(text(sql), params).all()

    def role_of(self, tenant_id, user_id):
        rows = self.rows("SELECT role FROM memberships WHERE tenant_id = :t AND user_id = :u", t=tenant_id, u=user_id)
        return rows[0].role if rows else None

    def events(self, tenant_id):
        return self.rows(
            "SELECT event_type, aggregate_id, payload FROM outbox_events WHERE tenant_id = :t ORDER BY created_at, id",
            t=tenant_id,
        )

    def last_token(self, email):
        jobs = [j for j in self._jobs() if j["payload"].get("template") == "invitation" and j["payload"]["to"].lower() == email.lower()]
        return jobs[-1]["payload"]["context"]["accept_url"].split("#token=")[1]

    def post_invite(self, by, email, role="staff", **extra):
        return self.api.post("/invitations", json={"email": email, "role": role, **extra}, headers=by.headers)

    def invite(self, by, email=None, role="staff", **extra):
        """(invitation, raw token from the queued email)"""
        email = email or new_email("invited")
        r = self.post_invite(by, email, role, **extra)
        assert r.status_code == 201, r.text
        return r.json(), self.last_token(email)

    def accept_new(self, token, password=PASSWORD):
        return self.api.post("/auth/invitations/accept-new", json={"token": token, "password": password})

    def accept_login(self, token, password=PASSWORD):
        return self.api.post("/auth/invitations/accept-login", json={"token": token, "password": password})

    def accept(self, token, who):
        return self.api.post("/auth/invitations/accept", json={"token": token}, headers=who.headers)

    def lookup(self, token):
        return self.api.post("/auth/invitations/lookup", json={"token": token})

    def login(self, email, password=PASSWORD):
        return self.api.post("/auth/login", json={"email": email, "password": password})
