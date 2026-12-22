"""Give the end-to-end tests an empty, migrated database and an empty Redis database.

    python scripts/e2e_database.py

Reads MIGRATE_DATABASE_URL (owner) and REDIS_URL. `npm run e2e` in frontend/
runs it. It DROPS the database it is given, so it refuses any name that does
not end in _e2e, and Redis database 0, where development data lives.
"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import redis  # noqa: E402
from sqlalchemy import create_engine, make_url, text  # noqa: E402

from app.config import settings  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]


def main() -> None:
    owner = make_url(settings.migrate_database_url)
    name = owner.database or ""
    client = redis.Redis.from_url(settings.redis_url)
    if settings.environment != "test" or not name.endswith("_e2e") or not name.replace("_", "").isalnum():
        sys.exit(f"refusing to recreate database {name!r}: needs ENVIRONMENT=test and a name ending in _e2e")
    if client.connection_pool.connection_kwargs.get("db", 0) == 0:
        sys.exit("refusing to empty Redis database 0: use another number in REDIS_URL")

    admin = create_engine(owner.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        connection.execute(text(f'CREATE DATABASE "{name}"'))
        connection.execute(text((BACKEND.parent / "infra/postgres/roles.sql").read_text(encoding="utf-8")))
    admin.dispose()
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, check=True)
    client.flushdb()
    print(f"database {name} recreated and migrated, Redis database emptied")


if __name__ == "__main__":
    main()
