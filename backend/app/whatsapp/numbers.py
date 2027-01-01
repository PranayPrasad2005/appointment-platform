"""Which business a WhatsApp number belongs to.

    python -m app.whatsapp.numbers assign <slug> <phone_number_id>
    python -m app.whatsapp.numbers list
    python -m app.whatsapp.numbers release <phone_number_id>

phone_number_id is Meta's id of the number, not the number itself: App Dashboard,
WhatsApp, API Setup. Every message that arrives at the number belongs to that
business, so these commands connect as the database owner (MIGRATE_DATABASE_URL);
the app itself can only read which number is its own.

A released number keeps its row and its conversations. Assigned to another business
it starts afresh: messages written before that moment are not shown to the new one.

Only one number may be active for now, because there is one access token
(credentials.py). Before launch, businesses connect their own numbers themselves.
"""
import argparse
import re

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection

from ..config import settings

_ACTIVE = "SELECT phone_number_id FROM whatsapp_numbers WHERE released_at IS NULL"


def assign(c: Connection, slug: str, phone_number_id: str) -> None:
    c.execute(text("LOCK TABLE whatsapp_numbers IN SHARE ROW EXCLUSIVE MODE"))
    tenant_id = c.execute(text("SELECT id FROM tenants WHERE slug = :s"), {"s": slug}).scalar_one_or_none()
    if tenant_id is None:
        raise SystemExit(f"no business has the slug {slug!r}")
    if c.execute(text(_ACTIVE)).first():
        raise SystemExit("a number is already active, and there is only one access token: release it first (see `list`)")
    c.execute(
        text("INSERT INTO whatsapp_numbers (tenant_id, phone_number_id) VALUES (:t, :p)"),
        {"t": tenant_id, "p": phone_number_id},
    )


def release(c: Connection, phone_number_id: str) -> bool:
    return bool(
        c.execute(
            text("UPDATE whatsapp_numbers SET released_at = now() WHERE phone_number_id = :p AND released_at IS NULL"),
            {"p": phone_number_id},
        ).rowcount
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.whatsapp.numbers")
    commands = parser.add_subparsers(dest="command", required=True)
    given = commands.add_parser("assign")
    given.add_argument("slug")
    given.add_argument("phone_number_id")
    commands.add_parser("list")
    commands.add_parser("release").add_argument("phone_number_id")
    args = parser.parse_args(argv)
    if args.command != "list" and not re.fullmatch(r"[0-9]{5,30}", args.phone_number_id):
        parser.error("phone_number_id is Meta's id: digits only, without + or spaces")

    engine = create_engine(settings.migrate_database_url)
    try:
        with engine.begin() as c:
            # Without the right to look across businesses this is an error, not an empty answer.
            c.execute(text("SET LOCAL row_security = off"))
            if args.command == "assign":
                assign(c, args.slug, args.phone_number_id)
                print(f"{args.phone_number_id} now belongs to {args.slug}")
            elif args.command == "release":
                if not release(c, args.phone_number_id):
                    raise SystemExit(f"{args.phone_number_id} is not active")
                print(f"{args.phone_number_id} released")
            else:
                for r in c.execute(
                    text(
                        "SELECT n.*, t.slug FROM whatsapp_numbers n JOIN tenants t ON t.id = n.tenant_id "
                        "ORDER BY n.assigned_at"
                    )
                ):
                    state = f"released {r.released_at:%Y-%m-%d %H:%M}" if r.released_at else "active"
                    print(f"{r.phone_number_id}  {r.slug}  assigned {r.assigned_at:%Y-%m-%d %H:%M}  {state}  (record {r.id})")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
