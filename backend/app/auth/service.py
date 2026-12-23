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

from .. import ratelimit
from ..config import settings
from ..db import scoped_session, set_tenant, set_user, tenant_session, user_session
from . import limits
from .errors import BusinessNameTaken, EmailNotVerified
from .schemas import TenantOut
from .tokens import hash_token, new_opaque_token


class EmailTaken(Exception):
    pass


@dataclass(frozen=True)
class Membership:
    role: str
    password_changed_at: datetime
    email_verified: bool


def _slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "business"
    return f"{base}-{secrets.token_hex(3)}"


def create_account(email: str, password_hash: str, business_name: str) -> tuple[uuid.UUID, str]:
    """Signup: user, tenant, owner membership and a verification token, in one transaction.

    Returns the new user's id and the raw verification token for the email.
    Raises EmailTaken, with nothing created, if the address is already registered.
    """
    user_id = uuid.uuid4()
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
            verify_token = _insert_verify_token(s, user_id, email.strip(), now)
            _insert_business(s, user_id, business_name)
    except IntegrityError as exc:
        if isinstance(exc.orig, pg_errors.UniqueViolation) and exc.orig.diag.constraint_name == "users_email_lower":
            raise EmailTaken from exc
        raise
    return user_id, verify_token


def _insert_business(s: Session, user_id: uuid.UUID, name: str) -> uuid.UUID:
    """A tenant with this user as its owner. The rest of the transaction runs inside the new tenant
    (tenant_isolation policy on tenants and memberships)."""
    tenant_id = uuid.uuid4()
    set_tenant(s, tenant_id)
    s.execute(
        text("INSERT INTO tenants (id, slug, name) VALUES (:id, :slug, :name)"),
        {"id": tenant_id, "slug": _slug(name), "name": name},
    )
    s.execute(
        text("INSERT INTO memberships (tenant_id, user_id, role) VALUES (:t, :u, 'owner')"),
        {"t": tenant_id, "u": user_id},
    )
    return tenant_id


def create_business(user_id: uuid.UUID, name: str) -> TenantOut:
    """Another business for someone who already has an account, in one transaction.

    The user's own row is the lock: a second request waits there until this one
    has committed, and then sees its business in the name check. NO KEY UPDATE,
    so that rows referring to the user (a login writing its token) need not wait.
    """
    with user_session(user_id) as s:
        verified = s.execute(
            text("SELECT email_verified_at IS NOT NULL FROM users WHERE id = :u FOR NO KEY UPDATE"), {"u": user_id}
        ).scalar_one()
        if not verified:
            raise EmailNotVerified
        # Compared here, not with SQL lower(), whose result depends on the database's locale.
        if any(t.role == "owner" and t.name.casefold() == name.casefold() for t in _tenants_of_user(s)):
            raise BusinessNameTaken
        # Last before the write, so a refused request uses nothing up.
        ratelimit.hit(limits.CREATE_BUSINESS_PER_USER, str(user_id))
        return TenantOut(id=_insert_business(s, user_id, name), name=name, role="owner")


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
        return _tenants_of_user(s)


def _tenants_of_user(s: Session) -> list[TenantOut]:
    """The businesses of the session's app.user_id."""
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
                "SELECT m.role, u.password_changed_at, u.email_verified_at IS NOT NULL AS email_verified "
                "FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.user_id = :u"
            ),
            {"u": user_id},
        ).first()
    if row is None:
        return None
    return Membership(role=row.role, password_changed_at=row.password_changed_at, email_verified=row.email_verified)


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
    _revoke_all_refresh_tokens(session, user_id, now)


def _revoke_all_refresh_tokens(session: Session, user_id: uuid.UUID, now: datetime) -> None:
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


def _insert_auth_token(s: Session, user_id: uuid.UUID, purpose: str, email: str, expires_at: datetime) -> str:
    """A reset or verification token for the link sent to `email`; only its hash is stored."""
    token = new_opaque_token()
    s.execute(
        text(
            "INSERT INTO auth_tokens (user_id, purpose, token_hash, email, expires_at) "
            "VALUES (:u, :p, :h, :e, :exp)"
        ),
        {"u": user_id, "p": purpose, "h": hash_token(token), "e": email, "exp": expires_at},
    )
    return token


def _insert_verify_token(s: Session, user_id: uuid.UUID, email: str, now: datetime) -> str:
    return _insert_auth_token(s, user_id, "verify", email, now + timedelta(hours=settings.verify_token_hours))


def _consume(s: Session, token: str, purpose: str):
    """(user_id, email the link was sent to), or None. Single use, unexpired."""
    return s.execute(
        text("SELECT user_id, email FROM auth_consume_token(:h, :p)"), {"h": hash_token(token), "p": purpose}
    ).first()


def verify_email(token: str) -> bool:
    """Consume a verification token and mark the email verified, if it is still the user's email.

    One transaction: consuming the token, then (as that user) the update, whose
    WHERE clause checks the address. A link sent to an address the user has
    since changed verifies nothing.
    """
    with scoped_session() as s:
        row = _consume(s, token, "verify")
        if row is None or row.email is None:
            return False
        set_user(s, row.user_id)
        result = s.execute(
            text(
                "UPDATE users SET email_verified_at = coalesce(email_verified_at, now()) "
                "WHERE id = :u AND lower(email) = lower(:e)"
            ),
            {"u": row.user_id, "e": row.email},
        )
        return result.rowcount == 1


def new_verification(user_id: uuid.UUID) -> tuple[str, str] | None:
    """A fresh verification token for an unverified user: (email, raw token), or None if verified."""
    with user_session(user_id) as s:
        row = s.execute(
            text("SELECT email, email_verified_at FROM users WHERE id = :u"), {"u": user_id}
        ).one()
        if row.email_verified_at is not None:
            return None
        return row.email, _insert_verify_token(s, user_id, row.email, datetime.now(UTC))


def start_recovery(email: str) -> tuple[uuid.UUID, str] | None:
    """A 30-minute reset token for the account with this email: (user id, raw token), or None."""
    user_id, _ = find_login(email)
    if user_id is None:
        return None
    with user_session(user_id) as s:
        token = _insert_auth_token(
            s, user_id, "reset", email.strip(), datetime.now(UTC) + timedelta(minutes=settings.reset_token_minutes)
        )
    return user_id, token


def reset_password(token: str, new_hash: str) -> tuple[uuid.UUID, str] | None:
    """Use a reset token: (user id, current email), or None if the link is not valid.

    One transaction, as the token's user once it is consumed:
    - the password changes only if the link went to the user's current email;
    - email_verified_at is set if empty: opening the link proved control of that address;
    - password_changed_at moves, so every access token issued before is refused;
    - every refresh token is revoked.
    """
    now = datetime.now(UTC)
    with scoped_session() as s:
        row = _consume(s, token, "reset")
        if row is None or row.email is None:
            return None
        set_user(s, row.user_id)
        email = s.execute(
            text(
                "UPDATE users SET password_hash = :h, password_changed_at = :now, "
                "email_verified_at = coalesce(email_verified_at, :now) "
                "WHERE id = :u AND lower(email) = lower(:e) RETURNING email"
            ),
            {"h": new_hash, "now": now, "u": row.user_id, "e": row.email},
        ).scalar_one_or_none()
        if email is None:  # the address changed since the link was sent
            return None
        _revoke_all_refresh_tokens(s, row.user_id, now)
    return row.user_id, email

