"""/auth routes: signup, login, tenant selection, and who-am-I.

Handlers are plain def functions: FastAPI runs them in a thread pool, so the
~50-100 ms Argon2 work does not block the event loop.
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import text

from ..config import settings
from ..db import tenant_session
from ..email.jobs import queue_account_exists_email, queue_verify_email
from . import service
from .deps import CurrentUser, current_user
from .passwords import hash_password, needs_rehash, verify_password
from .schemas import LoginIn, MeOut, SelectTenantIn, SessionOut, SignupIn, SignupOut, TenantChoiceOut, TenantOut
from .tokens import InvalidAccessToken, create_access_token, create_selection_token, decode_selection_token

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE = "refresh_token"


def _start_session(response: Response, user_id: uuid.UUID, tenant: TenantOut) -> SessionOut:
    """Access token in the body; refresh token only in an HttpOnly cookie."""
    response.set_cookie(
        REFRESH_COOKIE,
        service.issue_refresh_token(user_id, tenant.id),
        max_age=settings.refresh_token_days * 24 * 3600,
        httponly=True,  # page JavaScript cannot read it, so XSS cannot steal it
        secure=settings.environment != "development",  # HTTPS only outside local development
        samesite="strict",  # never sent on requests started by other sites
        path="/auth",  # sent only to the auth endpoints that need it
    )
    return SessionOut(
        access_token=create_access_token(user_id, tenant.id),
        expires_in=settings.access_token_minutes * 60,
        tenant=tenant,
    )


@router.post("/signup", status_code=status.HTTP_202_ACCEPTED)
def signup(body: SignupIn) -> SignupOut:
    """Same status, body and (roughly) time whether or not the email is registered.

    The password is hashed first in both cases: Argon2 dominates the response
    time, so an existing email does not answer noticeably faster.
    """
    password_hash = hash_password(body.password)
    try:
        verify_token = service.create_account(body.email, password_hash, body.business_name)
    except service.EmailTaken:
        queue_account_exists_email(body.email)
    else:
        queue_verify_email(body.email, verify_token, body.business_name)
    return SignupOut()


@router.post("/login")
def login(body: LoginIn, response: Response) -> SessionOut | TenantChoiceOut:
    user_id, stored_hash = service.find_login(body.email)
    # Exactly one Argon2 verify whether or not the email exists (dummy hash if not).
    if not verify_password(stored_hash, body.password):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid email or password")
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
                "SELECT u.email, u.email_verified_at IS NOT NULL AS verified, t.name "
                "FROM users u CROSS JOIN tenants t WHERE u.id = :u"
            ),
            {"u": user.user_id},
        ).one()
    return MeOut(
        user_id=user.user_id,
        email=row.email,
        email_verified=row.verified,
        tenant=TenantOut(id=user.tenant_id, name=row.name, role=user.role),
    )
