"""Refusals of the team endpoints: a status, a stable code and a message.

They extend BookingError because main.py already turns that into
{"detail", "code"} for every route.
"""
from ..booking.errors import BookingError


class NotAllowed(BookingError):
    status, code, message = 403, "not_allowed", "your role does not allow this"


class EmailNotVerified(BookingError):
    status, code, message = 403, "email_not_verified", "confirm your own email address before inviting others"


class AlreadyMember(BookingError):
    status, code, message = 409, "already_member", "this person already belongs to the business"


class InvitationPending(BookingError):
    status, code, message = 409, "invitation_pending", "this address already has an open invitation; resend that one"


class InvitationClosed(BookingError):
    status, code, message = 409, "invitation_closed", "this invitation was already accepted or revoked"


class InvalidInvitation(BookingError):
    status, code, message = 400, "invalid_invitation", "invalid or expired invitation"


class WrongAccount(BookingError):
    status, code, message = 403, "wrong_account", "this invitation is for a different email address"


class AccountExists(BookingError):
    status, code, message = 409, "account_exists", "this address already has an account; log in to accept"


class NoAccount(BookingError):
    status, code, message = 409, "no_account", "this address has no account yet; choose a password to accept"


class WrongPassword(BookingError):
    # 403, not 401: a 401 would make the web app refresh its session and send
    # the same wrong password a second time, counting two failures.
    status, code, message = 403, "wrong_password", "that password is not right"


class PasswordRequired(BookingError):
    status, code, message = 422, "password_required", "enter your password to make someone an owner"


class OwnRole(BookingError):
    status, code, message = 409, "own_role", "you cannot change your own role"


class RemoveSelf(BookingError):
    status, code, message = 409, "remove_self", "to remove yourself, leave the business instead"


class LastOwner(BookingError):
    status, code, message = 409, "last_owner", "a business needs an owner; make someone else an owner first"
