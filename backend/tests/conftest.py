import os
import pathlib
import subprocess
import uuid

import pytest
from sqlalchemy import create_engine, text

ROOT = pathlib.Path(__file__).resolve().parents[2]
OWNER_URL = os.environ.get("TEST_OWNER_URL", "postgresql+psycopg://postgres@localhost:5432/platform_test")
APP_URL = os.environ.get("TEST_APP_URL", "postgresql+psycopg://app_user:app_password@localhost:5432/platform_test")

os.environ["DATABASE_URL"] = APP_URL
os.environ["MIGRATE_DATABASE_URL"] = OWNER_URL


@pytest.fixture(scope="session")
def owner_engine():
    admin = create_engine(OWNER_URL.rsplit("/", 1)[0] + "/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text("DROP DATABASE IF EXISTS platform_test WITH (FORCE)"))
        c.execute(text("CREATE DATABASE platform_test"))
        c.execute(text((ROOT / "infra/postgres/roles.sql").read_text()))
    env = {**os.environ}
    subprocess.run(["alembic", "upgrade", "head"], cwd=ROOT / "backend", env=env, check=True)
    return create_engine(OWNER_URL)


@pytest.fixture(scope="session")
def app_engine(owner_engine):
    return create_engine(APP_URL)


@pytest.fixture()
def make_tenant(app_engine):
    from app.db import tenant_session

    def _make(slug_prefix="t"):
        tid = uuid.uuid4()
        with tenant_session(tid, bind=app_engine) as s:
            s.execute(
                text("INSERT INTO tenants (id, slug, name) VALUES (:id, :slug, :name)"),
                {"id": tid, "slug": f"{slug_prefix}-{tid.hex[:8]}", "name": "Test business"},
            )
        return tid

    return _make
