"""Shared pieces for the booking routes: roles, the tenant session, the clock."""
import uuid
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..auth.deps import CurrentUser, require_role
from ..db import tenant_session

# Owners and managers set the business up and manage every booking; staff
# read the setup and work with their own bookings only.
MANAGERS = ("owner", "manager")
manager = require_role(*MANAGERS)


def session_for(user: CurrentUser):
    """The tenant transaction for an authenticated request."""
    return tenant_session(user.tenant_id, user_id=user.user_id)


def utc_now() -> datetime:
    return datetime.now(UTC)


def own_staff_id(s: Session, user: CurrentUser) -> uuid.UUID | None:
    """For role staff: the staff member this login is linked to (None if not linked)."""
    return s.execute(text("SELECT id FROM staff_members WHERE user_id = :u"), {"u": user.user_id}).scalar_one_or_none()
