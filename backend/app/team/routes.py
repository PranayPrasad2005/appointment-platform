"""Members and invitations: /members, /invitations, and /auth/invitations for the invited person."""
import uuid

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import text

from .. import ratelimit
from ..auth import service as auth_service
from ..auth.deps import CurrentUser, current_user, require_role
from ..auth.login import check_password
from ..auth.passwords import hash_password
from ..auth.routes import start_session
from ..auth.schemas import DetailOut, SessionOut, TenantOut
from ..booking.deps import manager, session_for
from ..email.jobs import queue_invitation_email
from ..names import safe_business_name
from ..net import client_ip
from . import limits, service
from .errors import AccountExists, NoAccount, PasswordRequired, WrongPassword
from .schemas import (
    AcceptLoginIn,
    AcceptNewIn,
    InvitationIn,
    InvitationLookupOut,
    InvitationOut,
    InvitationTokenIn,
    MemberOut,
    MemberPatch,
)

router = APIRouter(tags=["team"])
owner = require_role("owner")


# --- members ----------------------------------------------------------------------------

@router.get("/members")
def list_members(user: CurrentUser = Depends(manager)) -> list[MemberOut]:
    with session_for(user) as s:
        return service.list_members(s)


@router.patch("/members/{user_id}")
def change_role(
    user_id: uuid.UUID, body: MemberPatch, request: Request, user: CurrentUser = Depends(owner)
) -> MemberOut:
    """Change someone's role. Making an owner needs your password: an owner can remove you,
    so an unattended open session must not be enough. Checked before the transaction,
    so no row is locked during the slow hash."""
    if body.role == "owner":
        if not body.current_password:
            raise PasswordRequired
        with session_for(user) as s:
            email = s.execute(text("SELECT email FROM users WHERE id = :u"), {"u": user.user_id}).scalar_one()
        if check_password(email, client_ip(request), body.current_password) != user.user_id:
            raise WrongPassword
    return service.change_role(user, user_id, body.role)


@router.post("/members/leave", status_code=status.HTTP_204_NO_CONTENT)
def leave(user: CurrentUser = Depends(current_user)) -> Response:
    """Leave the current business. Refused for its last owner."""
    service.leave(user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(user_id: uuid.UUID, user: CurrentUser = Depends(manager)) -> Response:
    """Ends their access at once and unlinks their team member; bookings stay."""
    service.remove_member(user, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- invitations ----------------------------------------------------------------------------

def _send(user: CurrentUser, invitation: InvitationOut, token: str) -> None:
    """After the commit. Nothing here depends on whether the address has an account."""
    with session_for(user) as s:
        name = s.execute(text("SELECT name FROM tenants")).scalar_one()
    queue_invitation_email(user.tenant_id, invitation.email, token, name, invitation.role)


@router.get("/invitations")
def list_invitations(user: CurrentUser = Depends(manager)) -> list[InvitationOut]:
    with session_for(user) as s:
        return service.list_invitations(s)


@router.post("/invitations", status_code=status.HTTP_201_CREATED)
def invite(body: InvitationIn, user: CurrentUser = Depends(manager)) -> InvitationOut:
    invitation, token = service.create_invitation(user, body)
    _send(user, invitation, token)
    return invitation


@router.post("/invitations/{invitation_id}/resend")
def resend(invitation_id: uuid.UUID, user: CurrentUser = Depends(manager)) -> InvitationOut:
    """A new link, valid for another 7 days; the previous link stops working."""
    invitation, token = service.resend_invitation(user, invitation_id)
    _send(user, invitation, token)
    return invitation


@router.post("/invitations/{invitation_id}/revoke", status_code=status.HTTP_204_NO_CONTENT)
def revoke(invitation_id: uuid.UUID, user: CurrentUser = Depends(manager)) -> Response:
    service.revoke_invitation(user, invitation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- the invited person --------------------------------------------------------------------------
# Under /auth: they are not logged in to this business yet. The token travels in
# POST bodies only.

@router.post("/auth/invitations/lookup")
def lookup(body: InvitationTokenIn, request: Request) -> InvitationLookupOut:
    """What the accept page shows. Does not use the invitation up."""
    ratelimit.hit(limits.OPEN_PER_IP, client_ip(request))
    found = service.find_invitation(body.token)
    return InvitationLookupOut(
        business_name=safe_business_name(found.tenant_name),
        email=found.email,
        role=found.role,
        has_account=found.has_account,
    )


@router.post("/auth/invitations/accept-new", status_code=status.HTTP_201_CREATED)
def accept_new(body: AcceptNewIn, request: Request) -> DetailOut:
    """No account yet: create it with this password, and join. Does not log in."""
    ratelimit.hit(limits.OPEN_PER_IP, client_ip(request))
    if service.find_invitation(body.token).has_account:  # before the slow hash: a made-up token costs little
        raise AccountExists
    service.accept_as_new_user(body.token, hash_password(body.password))
    return DetailOut(detail="Your account is ready. Log in with your new password.")


@router.post("/auth/invitations/accept-login")
def accept_login(body: AcceptLoginIn, request: Request, response: Response) -> SessionOut:
    """Has an account, not logged in: check the invited address's password, join, and start a session.

    One step, because a person who belongs to no business (they were removed
    from their only one) gets no session from logging in first.
    """
    ip = client_ip(request)
    ratelimit.hit(limits.OPEN_PER_IP, ip)
    found = service.find_invitation(body.token)
    if not found.has_account:
        raise NoAccount
    user_id = check_password(found.email, ip, body.password)
    if user_id is None:
        raise WrongPassword
    tenant_id = service.accept_as_existing_user(body.token, user_id)
    tenant = next(t for t in auth_service.user_tenants(user_id) if t.id == tenant_id)
    return start_session(response, user_id, tenant)


@router.post("/auth/invitations/accept")
def accept(body: InvitationTokenIn, request: Request, user: CurrentUser = Depends(current_user)) -> TenantOut:
    """Already logged in, as the invited address. The session stays where it is; switch with /auth/switch-tenant."""
    ratelimit.hit(limits.OPEN_PER_IP, client_ip(request))
    tenant_id = service.accept_as_existing_user(body.token, user.user_id)
    return next(t for t in auth_service.user_tenants(user.user_id) if t.id == tenant_id)
