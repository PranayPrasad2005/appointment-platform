"""Every rule about members and invitations.

Role checks run twice. The routes refuse the wrong role early; then, inside the
transaction that writes, the roles are read again under row locks, because
someone else may be changing them at this moment.
"""
import uuid
from datetime import UTC, datetime

from psycopg import errors as pg_errors
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import ratelimit
from ..auth.deps import CurrentUser
from ..auth.tokens import hash_token, new_opaque_token
from ..booking.catalog import StaffUserTaken, get_staff
from ..booking.errors import NotFound
from ..booking.outbox import MEMBER_INVITED, MEMBER_JOINED, MEMBER_REMOVED, add_event
from ..db import scoped_session, set_tenant, tenant_session
from . import limits
from .errors import (
    AccountExists,
    AlreadyMember,
    EmailNotVerified,
    InvalidInvitation,
    InvitationClosed,
    InvitationPending,
    LastOwner,
    NotAllowed,
    OwnRole,
    RemoveSelf,
    WrongAccount,
)
from .schemas import InvitationIn, InvitationOut, MemberOut

INVITATION_DAYS = 7

# The roles each role may invite, and whose invitations it may resend or revoke.
MAY_INVITE = {"owner": ("manager", "staff"), "manager": ("staff",)}


def _violates(exc: IntegrityError, constraint: str) -> bool:
    return isinstance(exc.orig, pg_errors.UniqueViolation) and exc.orig.diag.constraint_name == constraint


# --- members ----------------------------------------------------------------------------

MEMBER_SELECT = """
    SELECT m.user_id, u.email, m.role, m.created_at AS joined_at, st.id AS staff_id, st.name AS staff_name
    FROM memberships m
    JOIN users u ON u.id = m.user_id
    LEFT JOIN staff_members st ON st.tenant_id = m.tenant_id AND st.user_id = m.user_id
"""


def list_members(s: Session) -> list[MemberOut]:
    rows = s.execute(
        text(
            MEMBER_SELECT
            + " ORDER BY array_position(ARRAY['owner', 'manager', 'staff'], m.role), lower(u.email)"
        )
    ).all()
    return [MemberOut(**r._mapping) for r in rows]


def _lock_roles(s: Session, *user_ids: uuid.UUID) -> dict[uuid.UUID, str]:
    """Lock the memberships of these users and of every owner; return their roles as they are now.

    One statement, always in the same order, so two of these cannot deadlock.
    A second caller waits here; when it gets the locks, PostgreSQL re-reads the
    rows, so it sees the roles the first one committed, not older ones.
    """
    rows = s.execute(
        text(
            "SELECT user_id, role FROM memberships WHERE role = 'owner' OR user_id = ANY(:ids) "
            "ORDER BY user_id FOR UPDATE"
        ),
        {"ids": list(user_ids)},
    ).all()
    return {r.user_id: r.role for r in rows}


def _keep_an_owner(roles: dict[uuid.UUID, str], leaving: uuid.UUID) -> None:
    if roles[leaving] == "owner" and list(roles.values()).count("owner") == 1:
        raise LastOwner


def _revoke_invitations_of(s: Session, user_id: uuid.UUID, roles: tuple[str, ...]) -> None:
    """Close the pending invitations this person sent for these roles.

    Without this, someone about to be removed could invite their own second
    address and come back.
    """
    s.execute(
        text(
            "UPDATE invitations SET status = 'revoked', updated_at = now() "
            "WHERE invited_by = :u AND status = 'pending' AND role = ANY(:roles)"
        ),
        {"u": user_id, "roles": list(roles)},
    )


def change_role(user: CurrentUser, target: uuid.UUID, role: str) -> MemberOut:
    """Owners only. For role owner, the route has already checked the actor's password."""
    with tenant_session(user.tenant_id, user_id=user.user_id) as s:
        roles = _lock_roles(s, user.user_id, target)
        if roles.get(user.user_id) != "owner":
            raise NotAllowed
        if target == user.user_id:
            raise OwnRole
        if target not in roles:
            raise NotFound("member not found")
        if role != "owner":
            _keep_an_owner(roles, target)
        if role != roles[target]:
            s.execute(text("UPDATE memberships SET role = :r WHERE user_id = :u"), {"r": role, "u": target})
            still_allowed = MAY_INVITE.get(role, ())
            _revoke_invitations_of(s, target, tuple(r for r in MAY_INVITE["owner"] if r not in still_allowed))
        row = s.execute(text(MEMBER_SELECT + " WHERE m.user_id = :u"), {"u": target}).one()
        return MemberOut(**row._mapping)


def remove_member(user: CurrentUser, target: uuid.UUID) -> None:
    """Owners remove anyone else, managers remove staff."""
    with tenant_session(user.tenant_id, user_id=user.user_id) as s:
        roles = _lock_roles(s, user.user_id, target)
        actor = roles.get(user.user_id)
        if actor not in ("owner", "manager"):
            raise NotAllowed
        if target == user.user_id:
            raise RemoveSelf
        if target not in roles:
            raise NotFound("member not found")
        if actor == "manager" and roles[target] != "staff":
            raise NotAllowed("managers can remove staff only")
        _keep_an_owner(roles, target)
        _delete_membership(s, user.tenant_id, target, roles[target], reason="removed")


def leave(user: CurrentUser) -> None:
    with tenant_session(user.tenant_id, user_id=user.user_id) as s:
        roles = _lock_roles(s, user.user_id)
        if user.user_id not in roles:
            raise NotFound("member not found")
        _keep_an_owner(roles, user.user_id)
        _delete_membership(s, user.tenant_id, user.user_id, roles[user.user_id], reason="left")


def _delete_membership(s: Session, tenant_id: uuid.UUID, user_id: uuid.UUID, role: str, reason: str) -> None:
    """Deleting the row does the rest, through foreign keys:

    - refresh_tokens of this user in this tenant are deleted (ON DELETE CASCADE).
      Not marked revoked: presenting a revoked token counts as a replay, which
      would end the person's sessions in their other businesses too;
    - staff_members.user_id becomes NULL; the staff member and bookings stay.
    current_user re-checks the membership, so access tokens stop working at once.
    """
    _revoke_invitations_of(s, user_id, MAY_INVITE["owner"])
    s.execute(text("DELETE FROM memberships WHERE user_id = :u"), {"u": user_id})
    add_event(
        s, tenant_id, MEMBER_REMOVED, user_id, {"user_id": str(user_id), "role": role, "reason": reason}
    )


# --- invitations: sending -----------------------------------------------------------------

# "expired" is worked out when read; the stored status catches up when the row is next written.
INVITATION_SELECT = """
    SELECT i.id, i.email, i.role,
           CASE WHEN i.status = 'pending' AND i.expires_at <= now() THEN 'expired' ELSE i.status END AS status,
           i.staff_member_id AS staff_id, st.name AS staff_name, u.email AS invited_by_email,
           i.expires_at, i.created_at
    FROM invitations i
    LEFT JOIN staff_members st ON st.tenant_id = i.tenant_id AND st.id = i.staff_member_id
    LEFT JOIN users u ON u.id = i.invited_by
"""


def list_invitations(s: Session) -> list[InvitationOut]:
    """Those someone can still act on: pending, and expired (which can be resent)."""
    rows = s.execute(
        text(INVITATION_SELECT + " WHERE i.status IN ('pending', 'expired') ORDER BY i.created_at DESC, i.id")
    ).all()
    return [InvitationOut(**r._mapping) for r in rows]


def _get_invitation(s: Session, invitation_id: uuid.UUID) -> InvitationOut:
    row = s.execute(text(INVITATION_SELECT + " WHERE i.id = :id"), {"id": invitation_id}).one()
    return InvitationOut(**row._mapping)


def _check_inviter(s: Session, user: CurrentUser) -> str:
    """The inviter's role and verified email, now. The share lock makes a removal or demotion wait."""
    row = s.execute(
        text(
            "SELECT m.role, u.email_verified_at IS NOT NULL AS verified "
            "FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.user_id = :u FOR SHARE OF m"
        ),
        {"u": user.user_id},
    ).first()
    if row is None or row.role not in MAY_INVITE:
        raise NotAllowed
    if not row.verified:
        raise EmailNotVerified
    return row.role


def _refuse_members(s: Session, email: str) -> None:
    member = s.execute(
        text("SELECT 1 FROM memberships m JOIN users u ON u.id = m.user_id WHERE lower(u.email) = lower(:e)"),
        {"e": email},
    ).first()
    if member:
        raise AlreadyMember


def _count_email(user: CurrentUser, email: str) -> None:
    """Count one email. Last before the write, so a refused invitation uses nothing up."""
    ratelimit.hit(limits.INVITE_PER_TENANT, str(user.tenant_id))
    ratelimit.hit(limits.INVITE_PER_EMAIL, email)


def create_invitation(user: CurrentUser, body: InvitationIn) -> tuple[InvitationOut, str]:
    """The invitation and its raw token, for the email. The token is stored only as a hash."""
    token = new_opaque_token()
    email = body.email.strip()
    with tenant_session(user.tenant_id, user_id=user.user_id) as s:
        if body.role not in MAY_INVITE[_check_inviter(s, user)]:
            raise NotAllowed("managers can invite staff only")
        _refuse_members(s, email)
        if body.staff_id is not None and get_staff(s, body.staff_id).user_id is not None:
            raise StaffUserTaken("that team member already has a login")
        s.execute(
            text(
                "UPDATE invitations SET status = 'expired', updated_at = now() "
                "WHERE lower(email) = lower(:e) AND status = 'pending' AND expires_at <= now()"
            ),
            {"e": email},
        )
        if s.execute(
            text("SELECT 1 FROM invitations WHERE lower(email) = lower(:e) AND status = 'pending'"), {"e": email}
        ).first():
            raise InvitationPending
        _count_email(user, email)
        try:
            invitation_id = s.execute(
                text(
                    "INSERT INTO invitations (tenant_id, email, role, staff_member_id, invited_by, token_hash, expires_at) "
                    "VALUES (:t, :e, :r, :st, :by, :h, now() + make_interval(days => :days)) RETURNING id"
                ),
                {
                    "t": user.tenant_id, "e": email, "r": body.role, "st": body.staff_id,
                    "by": user.user_id, "h": hash_token(token), "days": INVITATION_DAYS,
                },
            ).scalar_one()
        except IntegrityError as exc:  # two people invited the same address at once
            if _violates(exc, "invitations_one_pending"):
                raise InvitationPending from None
            raise
        add_event(
            s, user.tenant_id, MEMBER_INVITED, invitation_id,
            {"invitation_id": str(invitation_id), "role": body.role, "invited_by": str(user.user_id)},
        )
        return _get_invitation(s, invitation_id), token


def _lock_open_invitation(s: Session, role: str, invitation_id: uuid.UUID):
    row = s.execute(
        text("SELECT email, role, status FROM invitations WHERE id = :id FOR UPDATE"), {"id": invitation_id}
    ).first()
    if row is None:
        raise NotFound("invitation not found")
    if row.role not in MAY_INVITE[role]:
        raise NotAllowed("managers can manage staff invitations only")
    if row.status not in ("pending", "expired"):
        raise InvitationClosed
    return row


def resend_invitation(user: CurrentUser, invitation_id: uuid.UUID) -> tuple[InvitationOut, str]:
    """A new link for another 7 days. The old link stops working: only the hash was kept.

    The person who resends becomes the inviter: they now answer for it, so
    removing them revokes it.
    """
    token = new_opaque_token()
    with tenant_session(user.tenant_id, user_id=user.user_id) as s:
        row = _lock_open_invitation(s, _check_inviter(s, user), invitation_id)
        _refuse_members(s, row.email)
        ratelimit.hit(limits.RESEND_PER_INVITATION, str(invitation_id))
        _count_email(user, row.email)
        try:
            s.execute(
                text(
                    "UPDATE invitations SET token_hash = :h, expires_at = now() + make_interval(days => :days), "
                    "status = 'pending', invited_by = :by, updated_at = now() WHERE id = :id"
                ),
                {"h": hash_token(token), "days": INVITATION_DAYS, "by": user.user_id, "id": invitation_id},
            )
        except IntegrityError as exc:  # this one had expired and a newer one is open
            if _violates(exc, "invitations_one_pending"):
                raise InvitationPending from None
            raise
        return _get_invitation(s, invitation_id), token


def revoke_invitation(user: CurrentUser, invitation_id: uuid.UUID) -> None:
    with tenant_session(user.tenant_id, user_id=user.user_id) as s:
        role = _lock_roles(s, user.user_id).get(user.user_id)
        if role not in MAY_INVITE:
            raise NotAllowed
        _lock_open_invitation(s, role, invitation_id)
        s.execute(
            text("UPDATE invitations SET status = 'revoked', updated_at = now() WHERE id = :id"), {"id": invitation_id}
        )


# --- invitations: accepting ------------------------------------------------------------------

def find_invitation(token: str):
    """What the token is for (tenant_name, email, role, has_account), without using it up."""
    with scoped_session() as s:
        row = s.execute(
            text("SELECT tenant_name, email, role, has_account FROM auth_find_invitation(:h)"),
            {"h": hash_token(token)},
        ).first()
    if row is None:
        raise InvalidInvitation
    return row


def _consume(s: Session, token: str):
    row = s.execute(
        text("SELECT id, tenant_id, email, role, staff_member_id FROM auth_consume_invitation(:h)"),
        {"h": hash_token(token)},
    ).first()
    if row is None:
        raise InvalidInvitation
    return row


def accept_as_new_user(token: str, password_hash: str) -> uuid.UUID:
    """Create the account and the membership, in one transaction with using up the invitation."""
    user_id = uuid.uuid4()
    now = datetime.now(UTC)
    try:
        with scoped_session(user_id=user_id) as s:
            invitation = _consume(s, token)
            s.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, password_changed_at) VALUES (:id, :e, :h, :now)"
                ),
                {"id": user_id, "e": invitation.email, "h": password_hash, "now": now},
            )
            _join(s, user_id, invitation)
    except IntegrityError as exc:  # signed up since the page was opened; the invitation is still open
        if _violates(exc, "users_email_lower"):
            raise AccountExists from None
        raise
    return user_id


def accept_as_existing_user(token: str, user_id: uuid.UUID) -> uuid.UUID:
    """For a user who has proved who they are. Returns the tenant. Any refusal leaves the invitation open."""
    with scoped_session(user_id=user_id) as s:
        invitation = _consume(s, token)
        own = s.execute(
            text("SELECT 1 FROM users WHERE id = :u AND lower(email) = lower(:e)"),
            {"u": user_id, "e": invitation.email},
        ).first()
        if own is None:
            raise WrongAccount
        _join(s, user_id, invitation)
        return invitation.tenant_id


def _join(s: Session, user_id: uuid.UUID, invitation) -> None:
    # The link proves control of the mailbox, exactly as the verification link does.
    s.execute(
        text("UPDATE users SET email_verified_at = coalesce(email_verified_at, now()) WHERE id = :u"), {"u": user_id}
    )
    set_tenant(s, invitation.tenant_id)
    # DO NOTHING, never DO UPDATE: an invitation must not change the role of someone already in.
    joined = s.execute(
        text(
            "INSERT INTO memberships (tenant_id, user_id, role) VALUES (:t, :u, :r) "
            "ON CONFLICT (tenant_id, user_id) DO NOTHING"
        ),
        {"t": invitation.tenant_id, "u": user_id, "r": invitation.role},
    ).rowcount
    if not joined:
        raise AlreadyMember("you already belong to this business")
    if invitation.staff_member_id is not None:
        # If someone linked that team member meanwhile, the person still joins, unlinked.
        s.execute(
            text("UPDATE staff_members SET user_id = :u WHERE id = :st AND user_id IS NULL"),
            {"u": user_id, "st": invitation.staff_member_id},
        )
    add_event(
        s, invitation.tenant_id, MEMBER_JOINED, user_id,
        {"user_id": str(user_id), "role": invitation.role, "invitation_id": str(invitation.id)},
    )
