"""Checking a password, with every limit that protects it.

Login, accepting an invitation and making someone an owner all ask for a
password. They share this function and its counters, so none of them is a way
around the lockouts of the others.
"""
import uuid

from .. import ratelimit
from . import limits, service
from .passwords import hash_password, needs_rehash, verify_password


def check_password(email: str, ip: str, password: str) -> uuid.UUID | None:
    """The user's id, or None if the email or password is wrong. Raises RateLimited when locked out."""
    # Limits first, so a blocked attempt costs no Argon2 work.
    ratelimit.hit(limits.LOGIN_PER_IP, ip)
    ratelimit.check(limits.LOGIN_FAILURES_PER_PAIR, limits.pair(email, ip))
    ratelimit.check(limits.LOGIN_FAILURES_PER_EMAIL, email)

    user_id, stored_hash = service.find_login(email)
    # Exactly one Argon2 verify whether or not the email exists (dummy hash if not).
    if not verify_password(stored_hash, password):
        ratelimit.record(limits.LOGIN_FAILURES_PER_PAIR, limits.pair(email, ip))
        ratelimit.record(limits.LOGIN_FAILURES_PER_EMAIL, email)
        return None
    ratelimit.reset(limits.LOGIN_FAILURES_PER_PAIR, limits.pair(email, ip))
    if needs_rehash(stored_hash):
        service.update_hash_after_rehash(user_id, hash_password(password))
    return user_id
