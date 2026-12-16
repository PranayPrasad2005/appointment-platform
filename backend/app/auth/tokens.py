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


def create_access_token(user_id: uuid.UUID, tenant_id: uuid.UUID, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "tid": str(tenant_id),
        "typ": _ACCESS_TYPE,
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_minutes),
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm=_ALGORITHM)


def decode_access_token(token: str) -> AccessClaims:
    try:
        # algorithms is fixed, so a token claiming "none" or another algorithm is rejected.
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[_ALGORITHM],
            options={"require": ["sub", "tid", "typ", "iat", "exp"]},
        )
        if claims["typ"] != _ACCESS_TYPE:
            raise InvalidAccessToken("not an access token")
        return AccessClaims(user_id=uuid.UUID(claims["sub"]), tenant_id=uuid.UUID(claims["tid"]))
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise InvalidAccessToken(str(exc)) from exc
