"""Password hashing and token helpers (no database)."""
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from argon2 import PasswordHasher

from app.auth import passwords
from app.auth.passwords import DUMMY_HASH, hash_password, needs_rehash, verify_password
from app.auth.tokens import (
    InvalidAccessToken,
    create_access_token,
    decode_access_token,
    hash_token,
    new_opaque_token,
)
from app.config import DEV_JWT_SECRET, Settings, settings

# --- passwords --------------------------------------------------------------

def test_hash_is_argon2id_with_pinned_parameters():
    h = hash_password("correct horse battery staple")
    assert h.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert not needs_rehash(h)


def test_same_password_gets_different_salts():
    assert hash_password("same password!") != hash_password("same password!")


def test_verify_right_and_wrong_password():
    h = hash_password("correct horse battery staple")
    assert verify_password(h, "correct horse battery staple") is True
    assert verify_password(h, "wrong horse battery staple") is False


def test_verify_garbage_hash_returns_false_instead_of_raising():
    assert verify_password("not-a-hash", "anything") is False


def test_old_parameters_need_rehash():
    weak = PasswordHasher(time_cost=1, memory_cost=8 * 1024, parallelism=1).hash("pw")
    assert needs_rehash(weak)
    assert verify_password(weak, "pw") is True  # still verifies, so login can upgrade it


def test_unknown_email_path_runs_a_real_argon2_verify(monkeypatch):
    """No stored hash: one full verify against the dummy hash, then failure."""
    verified = []
    real = passwords._hasher

    class Spy:
        def verify(self, stored, password):
            verified.append(stored)
            return real.verify(stored, password)

    monkeypatch.setattr(passwords, "_hasher", Spy())
    assert verify_password(None, "whatever") is False
    assert verified == [DUMMY_HASH]


def test_unknown_email_fails_even_with_the_dummy_password():
    assert verify_password(None, "dummy password for timing equalisation") is False


def test_dummy_hash_costs_the_same_as_a_real_hash():
    real = hash_password("x")
    params = lambda h: h.split("$")[3]  # noqa: E731  "m=65536,t=3,p=4"
    assert params(DUMMY_HASH) == params(real)
    assert not needs_rehash(DUMMY_HASH)


# --- opaque tokens ----------------------------------------------------------

def test_opaque_tokens_have_32_random_bytes_and_are_unique():
    tokens = {new_opaque_token() for _ in range(100)}
    assert len(tokens) == 100
    assert all(len(t) == 43 for t in tokens)  # 32 bytes, base64url without padding


def test_hash_token_is_sha256_hex_and_deterministic():
    t = new_opaque_token()
    assert hash_token(t) == hash_token(t)
    assert len(hash_token(t)) == 64
    assert hash_token(t) != hash_token(new_opaque_token())


# --- access tokens ----------------------------------------------------------

def test_access_token_round_trip():
    uid, tid = uuid.uuid4(), uuid.uuid4()
    claims = decode_access_token(create_access_token(uid, tid))
    assert (claims.user_id, claims.tenant_id) == (uid, tid)


def test_access_token_lasts_fifteen_minutes():
    token = create_access_token(uuid.uuid4(), uuid.uuid4())
    raw = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    assert abs(raw["exp"] - raw["iat"] - 15 * 60) < 1  # exp is whole seconds, iat is not


def test_expired_access_token_is_rejected():
    old = datetime.now(UTC) - timedelta(minutes=16)
    with pytest.raises(InvalidAccessToken):
        decode_access_token(create_access_token(uuid.uuid4(), uuid.uuid4(), now=old))


def test_tampered_access_token_is_rejected():
    token = create_access_token(uuid.uuid4(), uuid.uuid4())
    header, payload, signature = token.split(".")
    other = create_access_token(uuid.uuid4(), uuid.uuid4()).split(".")[1]
    with pytest.raises(InvalidAccessToken):
        decode_access_token(f"{header}.{other}.{signature}")


def test_token_signed_with_another_secret_is_rejected():
    now = datetime.now(UTC)
    forged = jwt.encode(
        {"sub": str(uuid.uuid4()), "tid": str(uuid.uuid4()), "typ": "access", "iat": now, "exp": now + timedelta(minutes=5)},
        "another-secret-that-is-at-least-32-bytes",
        algorithm="HS256",
    )
    with pytest.raises(InvalidAccessToken):
        decode_access_token(forged)


def test_unsigned_alg_none_token_is_rejected():
    now = datetime.now(UTC)
    unsigned = jwt.encode(
        {"sub": str(uuid.uuid4()), "tid": str(uuid.uuid4()), "typ": "access", "iat": now, "exp": now + timedelta(minutes=5)},
        None,
        algorithm="none",
    )
    with pytest.raises(InvalidAccessToken):
        decode_access_token(unsigned)


@pytest.mark.parametrize("drop", ["sub", "tid", "typ", "exp"])
def test_access_token_missing_a_claim_is_rejected(drop):
    now = datetime.now(UTC)
    claims = {"sub": str(uuid.uuid4()), "tid": str(uuid.uuid4()), "typ": "access", "iat": now, "exp": now + timedelta(minutes=5)}
    del claims[drop]
    with pytest.raises(InvalidAccessToken):
        decode_access_token(jwt.encode(claims, settings.jwt_secret, algorithm="HS256"))


def test_token_of_another_type_is_rejected():
    now = datetime.now(UTC)
    claims = {"sub": str(uuid.uuid4()), "tid": str(uuid.uuid4()), "typ": "refresh", "iat": now, "exp": now + timedelta(minutes=5)}
    with pytest.raises(InvalidAccessToken):
        decode_access_token(jwt.encode(claims, settings.jwt_secret, algorithm="HS256"))


def test_malformed_ids_are_rejected():
    now = datetime.now(UTC)
    claims = {"sub": "not-a-uuid", "tid": str(uuid.uuid4()), "typ": "access", "iat": now, "exp": now + timedelta(minutes=5)}
    with pytest.raises(InvalidAccessToken):
        decode_access_token(jwt.encode(claims, settings.jwt_secret, algorithm="HS256"))


# --- settings ---------------------------------------------------------------

def test_default_jwt_secret_refused_outside_development():
    with pytest.raises(ValueError, match="JWT_SECRET must be set"):
        Settings(environment="production", jwt_secret=DEV_JWT_SECRET)


def test_short_jwt_secret_refused():
    with pytest.raises(ValueError, match="at least 32 bytes"):
        Settings(jwt_secret="short")
