"""/auth routes: signup, login, tenant selection, refresh, logout and who-am-I.

Handlers are plain def functions: FastAPI runs them in a thread pool, so the
~50-100 ms Argon2 work does not block the event loop.
"""
import uuid

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from .. import ratelimit
from ..config import settings
from ..db import tenant_session
from ..email.jobs import (
    queue_account_exists_email,
    queue_password_changed_email,
    queue_reset_request,
    queue_verify_email,
)
from ..net import client_ip as _client_ip
from . import limits, service
from .deps import CurrentUser, current_user
from .passwords import hash_password, needs_rehash, verify_password
from .schemas import (
    DetailOut,
    ForgotPasswordIn,
    LoginIn,
    MeOut,
    MeTenantOut,
    ResetPasswordIn,
    SelectTenantIn,
    SessionOut,
    SignupIn,
    SignupOut,
    SwitchTenantIn,
    TenantChoiceOut,
    TenantOut,
    VerifyEmailIn,
)
from .tokens import InvalidAccessToken, create_access_token, create_selection_token, decode_selection_token

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE = "refresh_token"


def _set_refresh_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        REFRESH_COOKIE,
        token,
        max_age=settings.refresh_token_days * 24 * 3600,
        httponly=True,  # page JavaScript cannot read it, so XSS cannot steal it
        secure=settings.environment != "development",  # HTTPS only outside local development
        samesite="strict",  # never sent on requests started by other sites
        path="/auth",  # sent only to the auth endpoints that need it
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        REFRESH_COOKIE, path="/auth", httponly=True, secure=settings.environment != "development", samesite="strict"
    )


def _session_out(user_id: uuid.UUID, tenant: TenantOut) -> SessionOut:
    return SessionOut(
        access_token=create_access_token(user_id, tenant.id),
        expires_in=settings.access_token_minutes * 60,
        tenant=tenant,
    )


def _start_session(response: Response, user_id: uuid.UUID, tenant: TenantOut) -> SessionOut:
    """Access token in the body; refresh token only in an HttpOnly cookie."""
    _set_refresh_cookie(response, service.issue_refresh_token(user_id, tenant.id))
    return _session_out(user_id, tenant)


def _refresh_rejected() -> JSONResponse:
    # A JSONResponse, not HTTPException, so the cookie deletion is sent along.
    response = JSONResponse({"detail": "invalid or expired refresh token"}, status_code=status.HTTP_401_UNAUTHORIZED)
    _clear_refresh_cookie(response)
    return response


@router.post("/signup", status_code=status.HTTP_202_ACCEPTED)
def signup(body: SignupIn, request: Request) -> SignupOut:
    """Same status, body and (roughly) time whether or not the email is registered.

    The password is hashed first in both cases: Argon2 dominates the response
    time, so an existing email does not answer noticeably faster.
    """
    ratelimit.hit(limits.SIGNUP_PER_IP, _client_ip(request))
    ratelimit.hit(limits.SIGNUP_PER_EMAIL, body.email)
    password_hash = hash_password(body.password)
    try:
        user_id, verify_token = service.create_account(body.email, password_hash, body.business_name)
    except service.EmailTaken:
        existing_id, _ = service.find_login(body.email)
        if existing_id is not None:  # None only if the account was deleted in between
            queue_account_exists_email(existing_id, body.email)
    else:
        queue_verify_email(user_id, body.email, verify_token, body.business_name)
    return SignupOut()


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response) -> SessionOut | TenantChoiceOut:
    # Limits first, so a blocked attempt costs no Argon2 work.
    ip = _client_ip(request)
    ratelimit.hit(limits.LOGIN_PER_IP, ip)
    ratelimit.check(limits.LOGIN_FAILURES_PER_PAIR, limits.pair(body.email, ip))
    ratelimit.check(limits.LOGIN_FAILURES_PER_EMAIL, body.email)

    user_id, stored_hash = service.find_login(body.email)
    # Exactly one Argon2 verify whether or not the email exists (dummy hash if not).
    if not verify_password(stored_hash, body.password):
        ratelimit.record(limits.LOGIN_FAILURES_PER_PAIR, limits.pair(body.email, ip))
        ratelimit.record(limits.LOGIN_FAILURES_PER_EMAIL, body.email)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid email or password")
    ratelimit.reset(limits.LOGIN_FAILURES_PER_PAIR, limits.pair(body.email, ip))
    if needs_rehash(stored_hash):
        service.update_hash_after_rehash(user_id, hash_password(body.password))

    tenants = service.user_tenants(user_id)
    if not tenants:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="no workspace for this account")
    if len(tenants) == 1:
        return _start_session(response, user_id, tenants[0])
    return TenantChoiceOut(selection_token=create_selection_token(user_id), tenants=tenants)


@router.post("/select-tenant")
def select_tenant(body: SelectTenantIn, response: Response) -> SessionOut:
    try:
        user_id, issued_at = decode_selection_token(body.selection_token)
    except InvalidAccessToken:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid or expired selection token") from None
    changed_at = service.password_changed_at(user_id)
    if changed_at is None or issued_at < changed_at:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid or expired selection token")

    # Membership is checked now, not trusted from the login response.
    tenant = next((t for t in service.user_tenants(user_id) if t.id == body.tenant_id), None)
    if tenant is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not a member of that tenant")
    return _start_session(response, user_id, tenant)


@router.get("/me")
def me(user: CurrentUser = Depends(current_user)) -> MeOut:
    with tenant_session(user.tenant_id, user_id=user.user_id) as s:
        row = s.execute(
            text(
                "SELECT u.email, u.email_verified_at IS NOT NULL AS verified, t.name, t.slug "
                "FROM users u CROSS JOIN tenants t WHERE u.id = :u"
            ),
            {"u": user.user_id},
        ).one()
    return MeOut(
        user_id=user.user_id,
        email=row.email,
        email_verified=row.verified,
        tenant=MeTenantOut(id=user.tenant_id, name=row.name, role=user.role, slug=row.slug),
    )


@router.get("/tenants")
def my_tenants(user: CurrentUser = Depends(current_user)) -> list[TenantOut]:
    """The businesses the signed-in user belongs to, for the dashboard's business switcher."""
    return service.user_tenants(user.user_id)


@router.post(
    "/switch-tenant",
    responses={403: {"description": "Not a member of that tenant"}},
)
def switch_tenant(
    body: SwitchTenantIn,
    response: Response,
    user: CurrentUser = Depends(current_user),
    refresh_token: str | None = Cookie(default=None),
) -> SessionOut:
    """Move this signed-in session to another of the user's businesses.

    Needs a valid access token (so another site cannot trigger it with the
    cookie alone). The membership is checked again now; then this session's
    refresh token is revoked and a new one is issued for the chosen tenant, so
    the old business's session ends here.
    """
    ratelimit.hit(limits.SWITCH_TENANT_PER_USER, str(user.user_id))
    tenant = next((t for t in service.user_tenants(user.user_id) if t.id == body.tenant_id), None)
    if tenant is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not a member of that tenant")
    if refresh_token:
        service.revoke_refresh_token(refresh_token)
    return _start_session(response, user.user_id, tenant)


@router.post(
    "/refresh",
    responses={
        401: {"description": "Missing, expired, revoked or replayed refresh token"},
        409: {"description": 'Rotated moments ago by a parallel request: {"code": "refresh_in_progress"}'},
    },
)
def refresh(response: Response, refresh_token: str | None = Cookie(default=None)) -> SessionOut:
    """New access token and new refresh token; the old refresh token stops working.

    An already-used refresh token revokes all of that user's sessions (it was
    replayed, so it may be stolen), except within 10 seconds of its rotation:
    then it is a parallel request from the same client and gets a 409.
    """
    if not refresh_token:
        return _refresh_rejected()
    rotated = service.rotate_refresh_token(refresh_token)  # commits, even when nothing comes back
    if rotated == service.IN_PROGRESS:
        # Leave the cookie alone: the parallel request is setting the new one.
        # The client retries with that cookie or uses that request's tokens.
        return JSONResponse({"code": "refresh_in_progress"}, status_code=status.HTTP_409_CONFLICT)
    if rotated is None:
        return _refresh_rejected()
    tenant = next((t for t in service.user_tenants(rotated.user_id) if t.id == rotated.tenant_id), None)
    if tenant is None:  # the membership was removed after the token was issued
        return _refresh_rejected()
    _set_refresh_cookie(response, rotated.token)
    return _session_out(rotated.user_id, tenant)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response, refresh_token: str | None = Cookie(default=None)) -> None:
    """Revoke this session's refresh token and delete the cookie. Needs only the cookie.

    Always 204, also for a missing, unknown or already revoked token. The
    access token stays valid until it expires (at most 15 minutes); the client
    discards it.
    """
    if refresh_token:
        service.revoke_refresh_token(refresh_token)
    _clear_refresh_cookie(response)


@router.post("/verify-email", responses={400: {"description": "Unknown, expired or already used link"}})
def verify_email(body: VerifyEmailIn) -> DetailOut:
    """Open the link from the verification email. Single use; does not log in.

    Tokens are 32 random bytes, so guessing one is not feasible and this needs
    no rate limit of its own.
    """
    if not service.verify_email(body.token):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="invalid or expired link")
    return DetailOut(detail="Email verified.")


@router.post("/resend-verification", status_code=status.HTTP_202_ACCEPTED)
def resend_verification(user: CurrentUser = Depends(current_user)) -> DetailOut:
    """Send a new verification link to the logged-in user. Earlier links keep working until they expire."""
    ratelimit.hit(limits.VERIFY_RESEND_PER_USER, str(user.user_id))
    fresh = service.new_verification(user.user_id)
    if fresh is not None:
        email, token = fresh
        tenant = next(t for t in service.user_tenants(user.user_id) if t.id == user.tenant_id)
        queue_verify_email(user.user_id, email, token, tenant.name)
    return DetailOut(detail="If your email is not verified yet, a new link is on its way.")


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED)
def forgot_password(body: ForgotPasswordIn, request: Request) -> DetailOut:
    """Identical work for every address: rate limits, one queued job, 202.

    No database lookup here, so neither the answer nor the response time says
    whether an account exists. The email worker looks the address up and sends
    a reset link only if it does.
    """
    ratelimit.hit(limits.RECOVERY_PER_IP, _client_ip(request))
    ratelimit.hit(limits.RECOVERY_PER_EMAIL, body.email)
    queue_reset_request(body.email)
    return DetailOut(detail="If an account exists for that email, a reset link is on its way.")


@router.post("/reset-password", responses={400: {"description": "Unknown, expired or already used link"}})
def reset_password(body: ResetPasswordIn) -> DetailOut:
    """Set a new password from the emailed link. Ends every session; does not log in."""
    new_hash = hash_password(body.password)  # before the token is consumed, so a slow hash cannot waste it
    result = service.reset_password(body.token, new_hash)
    if result is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="invalid or expired link")
    user_id, email = result
    # Whoever was locked out by failed logins has now proved control of the email.
    ratelimit.reset_all(limits.LOGIN_FAILURES_PER_PAIR, email)
    ratelimit.reset(limits.LOGIN_FAILURES_PER_EMAIL, email)
    queue_password_changed_email(user_id, email)
    return DetailOut(detail="Password changed. Log in with your new password.")

