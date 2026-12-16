from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_ready_with_database(owner_engine):
    assert client.get("/health/ready").json() == {"status": "ready", "database": "ok", "rate_limiting": "ok"}
