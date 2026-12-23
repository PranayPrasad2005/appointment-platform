"""The one place that turns a request into an authenticated user.

Routes depend on current_user (any member), require_role(...) (some roles) or
require_verified_email (for actions that send to customers, from Phase 4).
"""
import uuid
from dataclasses import dataclass

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import service
from .tokens import InvalidAccessToken, decode_access_token, decode_selection_token

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class CurrentUser:
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    role: str
    email_verified: bool


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> CurrentUser:
    if credentials is None:
        raise _unauthorized("not authenticated")
    try:
        claims = decode_access_token(credentials.credentials)
    except InvalidAccessToken:
        raise _unauthorized("invalid or expired token") from None

    membership = service.load_membership(claims.user_id, claims.tenant_id)
    if membership is None:
        raise _unauthorized("no longer a member of this tenant")
    # A password change ends every session issued before it.
    if claims.issued_at < membership.password_changed_at:
        raise _unauthorized("token issued before the last password change")
    return CurrentUser(
        user_id=claims.user_id,
        tenant_id=claims.tenant_id,
        role=membership.role,
        email_verified=membership.email_verified,
    )


def selection_user(token: str) -> uuid.UUID:
    """The user of a selection token (a correct password, minutes ago). Raises InvalidAccessToken.

    Like an access token, it is refused if the password has changed since.
    """
    user_id, issued_at = decode_selection_token(token)
    changed_at = service.password_changed_at(user_id)
    if changed_at is None or issued_at < changed_at:
        raise InvalidAccessToken("issued before the last password change")
    return user_id


def business_creator(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> uuid.UUID:
    """Who may create a business: a signed-in user, or someone who belongs to no business
    and has only the selection token from login. Both send it as the bearer token."""
    if credentials is not None:
        try:
            return selection_user(credentials.credentials)
        except InvalidAccessToken:
            pass  # not a selection token, or a stale one: current_user accepts access tokens only
    return current_user(credentials).user_id


def require_role(*roles: str):
    def check(user: CurrentUser = Depends(current_user)) -> CurrentUser:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not allowed for your role")
        return user

    return check


def require_verified_email(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    """A tenant may send customer notifications only after its user verified their email."""
    if not user.email_verified:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="verify your email address first")
    return user

