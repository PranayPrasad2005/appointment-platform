"""Request and response bodies for members and invitations."""
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from ..auth.schemas import Password

Role = Literal["owner", "manager", "staff"]
InvitedRole = Literal["manager", "staff"]


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    role: Role
    joined_at: datetime
    # The team member customers book, if this login is linked to one.
    staff_id: uuid.UUID | None
    staff_name: str | None


class MemberPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role
    current_password: str | None = Field(
        default=None, max_length=128, description="Your own password. Required to make someone an owner."
    )


class InvitationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    role: InvitedRole
    staff_id: uuid.UUID | None = Field(default=None, description="The team member this login will belong to.")


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: InvitedRole
    status: Literal["pending", "expired"]
    staff_id: uuid.UUID | None
    staff_name: str | None
    invited_by_email: str | None
    expires_at: datetime
    created_at: datetime


class InvitationTokenIn(BaseModel):
    token: str = Field(max_length=200)


class AcceptNewIn(InvitationTokenIn):
    password: str = Password


class AcceptLoginIn(InvitationTokenIn):
    # No minimum, as in LoginIn.
    password: str = Field(max_length=128)


class InvitationLookupOut(BaseModel):
    business_name: str
    email: str
    role: InvitedRole
    has_account: bool
