"""Argon2id password hashing, and a dummy verify so unknown emails cost the same time."""
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

# RFC 9106 second recommended option (also argon2-cffi's default), pinned here
# so a library upgrade cannot change the cost silently. ~50-100 ms per hash.
_hasher = PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=4, hash_len=32, salt_len=16, type=Type.ID)

# Computed once at import with the same parameters as real hashes, so verifying
# against it takes as long as verifying a real password.
DUMMY_HASH = _hasher.hash("dummy password for timing equalisation")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str | None, password: str) -> bool:
    """Check a password. With no stored hash (unknown email), burn the same time and fail.

    Login calls this exactly once, whether or not the account exists, so the
    response time does not reveal which emails are registered.
    """
    try:
        _hasher.verify(stored_hash or DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return False
    return stored_hash is not None


def needs_rehash(stored_hash: str) -> bool:
    """True when the hash used older parameters; login re-hashes it then."""
    return _hasher.check_needs_rehash(stored_hash)
