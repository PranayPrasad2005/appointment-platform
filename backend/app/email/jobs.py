"""Queue one email per function. The worker renders the template and sends it.

A payload holds the template name, the address and what the template needs.
Raw tokens live only here, in the short-lived job; the database has hashes.
"""
from ..config import settings
from ..queue import EMAIL_QUEUE, enqueue

VERIFY_EMAIL = "verify_email"
ACCOUNT_EXISTS = "account_exists"


def queue_verify_email(to: str, token: str, business_name: str) -> str:
    return enqueue(
        EMAIL_QUEUE,
        "email",
        {
            "template": VERIFY_EMAIL,
            "to": to,
            "context": {
                "business_name": business_name,
                "verify_url": f"{settings.app_base_url}/verify-email?token={token}",
            },
        },
    )


def queue_account_exists_email(to: str) -> str:
    """Someone tried to sign up with this address: tell the owner, offer a reset."""
    return enqueue(
        EMAIL_QUEUE,
        "email",
        {
            "template": ACCOUNT_EXISTS,
            "to": to,
            "context": {"reset_url": f"{settings.app_base_url}/forgot-password"},
        },
    )
