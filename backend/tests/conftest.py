import json
import os
import pathlib
import subprocess
import sys
import uuid

import pytest
from sqlalchemy import create_engine, text

ROOT = pathlib.Path(__file__).resolve().parents[2]
OWNER_URL = os.environ.get("TEST_OWNER_URL", "postgresql+psycopg://postgres@localhost:5432/platform_test")
# Its name must contain "test": the database is dropped and recreated. Two runs with
# different names (and TEST_APP_URL, TEST_REDIS_URL to match) do not disturb each other.
DB_NAME = OWNER_URL.rsplit("/", 1)[1]
assert "test" in DB_NAME and DB_NAME.replace("_", "").isalnum(), DB_NAME
APP_URL = os.environ.get("TEST_APP_URL", "postgresql+psycopg://app_user:app_password@localhost:5432/platform_test")

# Database 15 keeps test jobs away from development data in database 0.
REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")

os.environ["SETTINGS_FILE"] = ""  # never read backend/.env (app/config.py)
os.environ["DATABASE_URL"] = APP_URL
os.environ["MIGRATE_DATABASE_URL"] = OWNER_URL
os.environ["REDIS_URL"] = REDIS_URL


@pytest.fixture(scope="session")
def owner_engine():
    admin = create_engine(OWNER_URL.rsplit("/", 1)[0] + "/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {DB_NAME} WITH (FORCE)"))
        c.execute(text(f"CREATE DATABASE {DB_NAME}"))
        c.execute(text((ROOT / "infra/postgres/roles.sql").read_text()))
    env = {**os.environ}
    # Run Alembic with this interpreter, so it uses the same venv as pytest
    # even when the venv is not activated.
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT / "backend", env=env, check=True)
    admin.dispose()
    engine = create_engine(OWNER_URL)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def app_engine(owner_engine):
    engine = create_engine(APP_URL)
    yield engine
    engine.dispose()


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


@pytest.fixture()
def make_user(app_engine):
    """Create a global user the way signup will: as that user, with no tenant."""
    from app.db import user_session

    def _make(email=None, password_hash="not-a-real-hash"):
        uid = uuid.uuid4()
        with user_session(uid, bind=app_engine) as s:
            s.execute(
                text("INSERT INTO users (id, email, password_hash) VALUES (:id, :email, :h)"),
                {"id": uid, "email": email or f"user-{uid.hex[:8]}@example.com", "h": password_hash},
            )
        return uid

    return _make


@pytest.fixture()
def add_member(app_engine):
    from app.db import tenant_session

    def _add(tenant_id, user_id, role="owner"):
        with tenant_session(tenant_id, bind=app_engine) as s:
            s.execute(
                text("INSERT INTO memberships (tenant_id, user_id, role) VALUES (:t, :u, :r)"),
                {"t": tenant_id, "u": user_id, "r": role},
            )

    return _add


@pytest.fixture()
def email_jobs():
    """Empty the email queue now; call the result to get the jobs queued since."""
    from app.queue import EMAIL_QUEUE, redis_client

    redis_client().delete(EMAIL_QUEUE)

    def _jobs():
        # LPUSH adds to the left, so reverse for oldest first.
        return [json.loads(j) for j in reversed(redis_client().lrange(EMAIL_QUEUE, 0, -1))]

    return _jobs


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """Every test starts with empty rate-limit counters (they share one client IP)."""
    from app.queue import redis_client

    keys = list(redis_client().scan_iter("rl:*"))
    if keys:
        redis_client().delete(*keys)


@pytest.fixture()
def api(owner_engine):
    """The FastAPI app over HTTPS (so Secure cookies would be sent too)."""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, base_url="https://testserver") as c:
        yield c


@pytest.fixture()
def member(make_tenant, make_user, add_member):
    """member(role, tenant_id=None): a user with that role in a (new) tenant, and their auth headers."""
    from types import SimpleNamespace

    from app.auth.tokens import create_access_token

    def _member(role="owner", tenant_id=None):
        tid = tenant_id or make_tenant()
        uid = make_user()
        add_member(tid, uid, role)
        token = create_access_token(uid, tid)
        return SimpleNamespace(tenant_id=tid, user_id=uid, headers={"Authorization": f"Bearer {token}"})

    return _member


@pytest.fixture()
def team(api, owner_engine, make_tenant, make_user, add_member, email_jobs):
    from team_helpers import Team

    return Team(api, owner_engine, make_tenant, make_user, add_member, email_jobs)


@pytest.fixture()
def world(owner_engine, app_engine, make_tenant, monkeypatch):
    """WhatsApp switched on, with a fake Meta to talk to."""
    from whatsapp_helpers import open_world

    with open_world(owner_engine, make_tenant, monkeypatch) as w:
        yield w
