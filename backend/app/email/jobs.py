"""Queue one email per function. The worker renders the template and sends it.

A payload holds the template name, the address, the user it concerns (for
auth_email_log) and what the template needs. Raw tokens live only here, in the
short-lived job; the database has hashes.
"""
import uuid

from ..config import settings
from ..queue import EMAIL_QUEUE, enqueue

VERIFY_EMAIL = "verify_email"
ACCOUNT_EXISTS = "account_exists"


def queue_verify_email(user_id: uuid.UUID, to: str, token: str, business_name: str) -> str:
    return enqueue(
        EMAIL_QUEUE,
        "email",
        {
            "template": VERIFY_EMAIL,
            "user_id": str(user_id),
            "to": to,
            "context": {
                "business_name": business_name,
                # In the fragment: browsers never send it to a server, so it stays out of
                # access logs and Referer headers. The page posts it in the body.
                "verify_url": f"{settings.app_base_url}/verify-email#token={token}",
            },
        },
    )


def queue_account_exists_email(user_id: uuid.UUID, to: str) -> str:
    """Someone tried to sign up with this address: tell the owner, offer a reset."""
    return enqueue(
        EMAIL_QUEUE,
        "email",
        {
            "template": ACCOUNT_EXISTS,
            "user_id": str(user_id),
            "to": to,
            "context": {"reset_url": f"{settings.app_base_url}/forgot-password"},
        },
    )


RESET_PASSWORD = "reset_password"
PASSWORD_CHANGED = "password_changed"


def queue_reset_email(user_id: uuid.UUID, to: str, token: str) -> str:
    return enqueue(
        EMAIL_QUEUE,
        "email",
        {
            "template": RESET_PASSWORD,
            "user_id": str(user_id),
            "to": to,
            "context": {"reset_url": f"{settings.app_base_url}/reset-password#token={token}"},  # fragment, as above
        },
    )


def queue_password_changed_email(user_id: uuid.UUID, to: str) -> str:
    """After a reset: tell the user, with a way to report it if it was not them."""
    return enqueue(
        EMAIL_QUEUE,
        "email",
        {
            "template": PASSWORD_CHANGED,
            "user_id": str(user_id),
            "to": to,
            "context": {"report_url": f"{settings.app_base_url}/account-security"},
        },
    )


# A job kind, not a template: the worker looks the address up and, only if an
# account exists, creates the reset token and queues a reset_password email.
# The API then does the same work for every address, so neither its answer nor
# its timing reveals whether an account exists.
PASSWORD_RESET_REQUESTED = "password_reset_requested"


def queue_reset_request(email: str) -> str:
    return enqueue(EMAIL_QUEUE, PASSWORD_RESET_REQUESTED, {"email": email})
