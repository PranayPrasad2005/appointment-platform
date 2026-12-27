"""The service credential: what n8n shows to call the internal API.

    python -m app.automation.credential create
    python -m app.automation.credential rotate [--overlap-hours 24]
    python -m app.automation.credential list
    python -m app.automation.credential revoke <id | all>

It is nobody's login: it opens the internal API and nothing else, and a user's
token does not open that. Only its SHA-256 is stored. The token is printed once,
alone on standard output, so it can go straight into a variable; everything else
goes to standard error.

These commands connect as the database owner (MIGRATE_DATABASE_URL). The app's
own role can only ask whether one hash is valid, so whoever controls the app
still cannot make a credential.
"""
import argparse
import logging
import sys
import uuid

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import create_engine, text

from ..auth.tokens import hash_token, new_opaque_token
from ..config import settings
from ..db import scoped_session

log = logging.getLogger(__name__)
_bearer = HTTPBearer(auto_error=False)
_VALID = "revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())"


def service_credential(given: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> uuid.UUID:
    """The id of the credential of this request; 401 if it is missing, unknown, expired or revoked."""
    found = None
    if given is not None:
        with scoped_session() as s:
            found = s.execute(
                text("SELECT automation_check_credential(:h)"), {"h": hash_token(given.credentials)}
            ).scalar_one_or_none()
    if found is None:
        log.warning("internal API call refused: %s credential", "missing" if given is None else "invalid")
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, detail="invalid service credential", headers={"WWW-Authenticate": "Bearer"}
        )
    return found


# --- commands -----------------------------------------------------------------------------

def _insert(c) -> str:
    token = new_opaque_token()
    c.execute(text("INSERT INTO service_credentials (token_hash) VALUES (:h)"), {"h": hash_token(token)})
    return token


def create(c) -> str:
    c.execute(text("LOCK TABLE service_credentials IN SHARE ROW EXCLUSIVE MODE"))
    if c.execute(text(f"SELECT 1 FROM service_credentials WHERE {_VALID}")).first():
        raise SystemExit("a credential already exists: use rotate, or revoke it first")
    return _insert(c)


def rotate(c, overlap_hours: float) -> str:
    """A new credential; the current ones keep working for the overlap, so nothing stops meanwhile."""
    c.execute(text("LOCK TABLE service_credentials IN SHARE ROW EXCLUSIVE MODE"))
    c.execute(
        text(
            f"UPDATE service_credentials SET expires_at = least(expires_at, now() + make_interval(secs => :s)) WHERE {_VALID}"
        ),
        {"s": overlap_hours * 3600},
    )
    return _insert(c)


def revoke(c, which: str) -> int:
    condition, params = ("true", {}) if which == "all" else ("id = :id", {"id": uuid.UUID(which)})
    return c.execute(
        text(f"UPDATE service_credentials SET revoked_at = now() WHERE revoked_at IS NULL AND {condition}"), params
    ).rowcount


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.automation.credential")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create")
    commands.add_parser("rotate").add_argument("--overlap-hours", type=float, default=24)
    commands.add_parser("list")
    commands.add_parser("revoke").add_argument("id")
    args = parser.parse_args(argv)
    if args.command == "rotate" and not 0 <= args.overlap_hours <= 24 * 30:
        parser.error("--overlap-hours must be between 0 and 720")
    if args.command == "revoke" and args.id != "all":
        try:
            uuid.UUID(args.id)
        except ValueError:
            parser.error("give an id from `list`, or `all`")

    engine = create_engine(settings.migrate_database_url)
    token = None
    with engine.begin() as c:
        if args.command == "create":
            token = create(c)
        elif args.command == "rotate":
            token = rotate(c, args.overlap_hours)
        elif args.command == "revoke":
            print(f"revoked: {revoke(c, args.id)}", file=sys.stderr)
        else:
            rows = c.execute(
                text(
                    "SELECT id, created_at, expires_at, revoked_at, last_used_at, "
                    f"({_VALID}) AS valid FROM service_credentials ORDER BY created_at"
                )
            ).all()
            for r in rows:
                state = "valid" if r.valid else "revoked" if r.revoked_at else "expired"
                print(f"{r.id}  {state:7}  created {r.created_at:%Y-%m-%d %H:%M}  "
                      f"expires {r.expires_at or 'never'}  last used {r.last_used_at or 'never'}")
    engine.dispose()
    if token:  # after the commit: a token that was printed works
        print("This token is given only once. Store it now.", file=sys.stderr)
        print(token)


if __name__ == "__main__":
    main()
