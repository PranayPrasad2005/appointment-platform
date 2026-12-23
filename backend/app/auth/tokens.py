"""Opaque tokens (refresh, reset, verification) and signed access tokens.

Opaque tokens: 32 random bytes go to the user; the database keeps only the
SHA-256 hex, so a database leak does not hand out working tokens. SHA-256 (not
Argon2) is enough because the tokens are random, not guessable like passwords.

Access tokens: a short-lived JWT carrying user id and tenant id. It is never
stored; each request still re-checks the membership in the database.
"""
import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt

from ..config import settings

_ALGORITHM = "HS256"
_ACCESS_TYPE = "access"
_SELECT_TYPE = "select"
SELECTION_TOKEN_MINUTES = 5


def new_opaque_token() -> str:
    """32 random bytes, URL-safe (43 characters): safe in cookies and links."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class InvalidAccessToken(Exception):
    """Expired, tampered, wrong type or malformed: the caller answers 401."""


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    issued_at: datetime


def _encode(claims: dict, typ: str, minutes: int, now: datetime | None) -> str:
    now = now or datetime.now(UTC)
    claims = {
        **claims,
        "typ": typ,
        # A float, not a datetime: PyJWT would truncate a datetime to whole
        # seconds, and the password_changed_at check needs sub-second precision.
        "iat": now.timestamp(),
        "exp": now + timedelta(minutes=minutes),
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm=_ALGORITHM)


def _decode(token: str, typ: str, required: list[str]) -> dict:
    try:
        # algorithms is fixed, so a token claiming "none" or another algorithm is rejected.
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[_ALGORITHM],
            options={"require": [*required, "typ", "iat", "exp"]},
        )
        if claims["typ"] != typ:
            raise InvalidAccessToken(f"not a {typ} token")
        claims["sub"] = uuid.UUID(claims["sub"])
        claims["iat"] = datetime.fromtimestamp(claims["iat"], UTC)
        return claims
    except (jwt.PyJWTError, ValueError, TypeError, OverflowError) as exc:
        raise InvalidAccessToken(str(exc)) from exc


def create_access_token(user_id: uuid.UUID, tenant_id: uuid.UUID, now: datetime | None = None) -> str:
    return _encode({"sub": str(user_id), "tid": str(tenant_id)}, _ACCESS_TYPE, settings.access_token_minutes, now)


def decode_access_token(token: str) -> AccessClaims:
    claims = _decode(token, _ACCESS_TYPE, ["sub", "tid"])
    try:
        tenant_id = uuid.UUID(claims["tid"])
    except (ValueError, TypeError, AttributeError) as exc:
        raise InvalidAccessToken("bad tenant id") from exc
    return AccessClaims(user_id=claims["sub"], tenant_id=tenant_id, issued_at=claims["iat"])


def create_selection_token(user_id: uuid.UUID, now: datetime | None = None) -> str:
    """Proves a correct password for a few minutes, so the user can pick a tenant or create one.

    It names no tenant and cannot be used as an access token.
    """
    return _encode({"sub": str(user_id)}, _SELECT_TYPE, SELECTION_TOKEN_MINUTES, now)


def decode_selection_token(token: str) -> tuple[uuid.UUID, datetime]:
    claims = _decode(token, _SELECT_TYPE, ["sub"])
    return claims["sub"], claims["iat"]
