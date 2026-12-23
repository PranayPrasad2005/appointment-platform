"""Request and response bodies for /auth."""
import uuid
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from ..names import BusinessName

# 128 caps the work one request can force on Argon2; 10 is the minimum length.
Password = Field(min_length=10, max_length=128)


class SignupIn(BaseModel):
    email: EmailStr
    password: str = Password
    business_name: BusinessName


class SignupOut(BaseModel):
    """Identical for new and already-registered emails."""

    detail: str = "Check your email to continue."


class VerifyEmailIn(BaseModel):
    token: str = Field(max_length=200)


class DetailOut(BaseModel):
    detail: str


class ForgotPasswordIn(BaseModel):
    email: EmailStr


class ResetPasswordIn(BaseModel):
    token: str = Field(max_length=200)
    password: str = Password


class LoginIn(BaseModel):
    email: EmailStr
    # No minimum here: a wrong short password must get the same 401 as any other.
    password: str = Field(max_length=128)


class SelectTenantIn(BaseModel):
    selection_token: str
    tenant_id: uuid.UUID


class SwitchTenantIn(BaseModel):
    tenant_id: uuid.UUID


class TenantOut(BaseModel):
    id: uuid.UUID
    name: str
    role: str


class SessionOut(BaseModel):
    """Logged in to one tenant. The refresh token travels only in its cookie."""

    status: Literal["authenticated"] = "authenticated"
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    tenant: TenantOut


class TenantChoiceOut(BaseModel):
    """Correct password, several tenants: pick one with POST /auth/select-tenant."""

    status: Literal["select_tenant"] = "select_tenant"
    selection_token: str
    tenants: list[TenantOut]


class NoBusinessOut(BaseModel):
    """Correct password, but no business: they left it or were removed.

    Not a session. The token, sent as the bearer token, can only create a
    business with POST /auth/businesses.
    """

    status: Literal["no_business"] = "no_business"
    selection_token: str


class BusinessIn(BaseModel):
    name: BusinessName


class MeTenantOut(TenantOut):
    """The current tenant, with its slug: the dashboard builds the public booking link from it.

    Only /auth/me returns it. Login and the tenant list keep TenantOut, because
    auth_user_tenants (auth_lookup) may read just the id and name of tenants.
    """

    slug: str


class MeOut(BaseModel):
    user_id: uuid.UUID
    email: str
    email_verified: bool
    tenant: MeTenantOut
