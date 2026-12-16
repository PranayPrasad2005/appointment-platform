"""Database work for authentication. Every query runs as app_user under RLS.

Before login there is no user or tenant context: the only way to read users,
memberships or tokens then is through the auth_* SECURITY DEFINER functions.
"""
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from psycopg import errors as pg_errors
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..db import scoped_session, set_tenant, tenant_session, user_session
from .schemas import TenantOut
from .tokens import hash_token, new_opaque_token


class EmailTaken(Exception):
    pass


@dataclass(frozen=True)
class Membership:
    role: str
    password_changed_at: datetime


def _slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "business"
    return f"{base}-{secrets.token_hex(3)}"


def create_account(email: str, password_hash: str, business_name: str) -> tuple[uuid.UUID, str]:
    """Signup: user, tenant, owner membership and a verification token, in one transaction.

    Returns the new user's id and the raw verification token for the email.
    Raises EmailTaken, with nothing created, if the address is already registered.
    """
    user_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    verify_token = new_opaque_token()
    now = datetime.now(UTC)
    try:
        with user_session(user_id) as s:
            # As this new user (users_insert_self, then own_user on auth_tokens).
            s.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, password_changed_at) "
                    "VALUES (:id, :email, :h, :now)"
                ),
                {"id": user_id, "email": email.strip(), "h": password_hash, "now": now},
            )
            s.execute(
                text(
                    "INSERT INTO auth_tokens (user_id, purpose, token_hash, expires_at) "
                    "VALUES (:u, 'verify', :h, :exp)"
                ),
                {"u": user_id, "h": hash_token(verify_token), "exp": now + timedelta(hours=settings.verify_token_hours)},
            )
            # Then inside the new tenant (tenant_isolation policy on tenants and memberships).
            set_tenant(s, tenant_id)
            s.execute(
                text("INSERT INTO tenants (id, slug, name) VALUES (:id, :slug, :name)"),
                {"id": tenant_id, "slug": _slug(business_name), "name": business_name},
            )
            s.execute(
                text("INSERT INTO memberships (tenant_id, user_id, role) VALUES (:t, :u, 'owner')"),
                {"t": tenant_id, "u": user_id},
            )
    except IntegrityError as exc:
        if isinstance(exc.orig, pg_errors.UniqueViolation) and exc.orig.diag.constraint_name == "users_email_lower":
            raise EmailTaken from exc
        raise
    return user_id, verify_token


def find_login(email: str) -> tuple[uuid.UUID | None, str | None]:
    with scoped_session() as s:
        row = s.execute(text("SELECT id, password_hash FROM auth_find_user(:e)"), {"e": email}).first()
    return (row.id, row.password_hash) if row else (None, None)


def update_hash_after_rehash(user_id: uuid.UUID, new_hash: str) -> None:
    """Same password, stronger parameters: password_changed_at stays as it is."""
    with user_session(user_id) as s:
        s.execute(text("UPDATE users SET password_hash = :h WHERE id = :id"), {"h": new_hash, "id": user_id})


def user_tenants(user_id: uuid.UUID) -> list[TenantOut]:
    with user_session(user_id) as s:
        rows = s.execute(text("SELECT tenant_id, tenant_name, role FROM auth_user_tenants()")).all()
    return [TenantOut(id=r.tenant_id, name=r.tenant_name, role=r.role) for r in rows]


def password_changed_at(user_id: uuid.UUID) -> datetime | None:
    with user_session(user_id) as s:
        return s.execute(
            text("SELECT password_changed_at FROM users WHERE id = :id"), {"id": user_id}
        ).scalar_one_or_none()


def issue_refresh_token(user_id: uuid.UUID, tenant_id: uuid.UUID) -> str:
    """Store the hash of a new refresh token; the raw token goes only into the cookie."""
    token = new_opaque_token()
    with tenant_session(tenant_id, user_id=user_id) as s:
        s.execute(
            text(
                "INSERT INTO refresh_tokens (user_id, tenant_id, token_hash, expires_at) "
                "VALUES (:u, :t, :h, :exp)"
            ),
            {
                "u": user_id,
                "t": tenant_id,
                "h": hash_token(token),
                "exp": datetime.now(UTC) + timedelta(days=settings.refresh_token_days),
            },
        )
    return token


def load_membership(user_id: uuid.UUID, tenant_id: uuid.UUID) -> Membership | None:
    """Re-check on every request: the membership still exists, and its role now."""
    with tenant_session(tenant_id, user_id=user_id) as s:
        row = s.execute(
            text(
                "SELECT m.role, u.password_changed_at FROM memberships m "
                "JOIN users u ON u.id = m.user_id WHERE m.user_id = :u"
            ),
            {"u": user_id},
        ).first()
    return Membership(role=row.role, password_changed_at=row.password_changed_at) if row else None


def change_password(session: Session, user_id: uuid.UUID, new_hash: str) -> None:
    """New password: stamp password_changed_at and revoke every refresh token.

    Access tokens issued before the stamp are refused by current_user, so all
    existing sessions end. The session must have app.user_id = user_id.
    """
    now = datetime.now(UTC)
    session.execute(
        text("UPDATE users SET password_hash = :h, password_changed_at = :now WHERE id = :id"),
        {"h": new_hash, "now": now, "id": user_id},
    )
    session.execute(
        text("UPDATE refresh_tokens SET revoked_at = :now WHERE user_id = :id AND revoked_at IS NULL"),
        {"now": now, "id": user_id},
    )


IN_PROGRESS = "in_progress"


@dataclass(frozen=True)
class Rotated:
    token: str
    user_id: uuid.UUID
    tenant_id: uuid.UUID


def rotate_refresh_token(old_token: str) -> Rotated | str | None:
    """Swap a refresh token for a new one.

    Rotated: success. IN_PROGRESS: this token was rotated in the last 10
    seconds, most likely by a parallel request from the same client; nothing
    was revoked. None: unknown, expired, or replayed. On a replay
    auth_rotate_refresh has revoked all of that user's refresh tokens, and that
    must be committed, so the transaction always commits here and the caller
    rejects the request only afterwards.
    """
    new_token = new_opaque_token()
    with scoped_session() as s:
        row = s.execute(
            text("SELECT user_id, tenant_id, outcome FROM auth_rotate_refresh(:old, :new, :exp)"),
            {
                "old": hash_token(old_token),
                "new": hash_token(new_token),
                "exp": datetime.now(UTC) + timedelta(days=settings.refresh_token_days),
            },
        ).first()
    if row is None:
        return None
    if row.outcome == IN_PROGRESS:
        return IN_PROGRESS
    return Rotated(token=new_token, user_id=row.user_id, tenant_id=row.tenant_id)


def revoke_refresh_token(token: str) -> None:
    """Logout from the cookie alone. Revokes that one token; idempotent."""
    with scoped_session() as s:
        s.execute(text("SELECT auth_revoke_refresh(:h)"), {"h": hash_token(token)})
