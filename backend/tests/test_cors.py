"""CORS: only the configured web app origins may call the API with credentials."""
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings
from app.main import app

WEB = "http://localhost:3000"  # the development default


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def preflight(client, origin, method="POST", headers="content-type"):
    return client.options(
        "/auth/refresh",
        headers={"Origin": origin, "Access-Control-Request-Method": method, "Access-Control-Request-Headers": headers},
    )


def test_preflight_from_the_web_app_allows_credentials(client):
    r = preflight(client, WEB, headers="authorization, content-type, idempotency-key")
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == WEB  # the exact origin, never "*"
    assert r.headers["access-control-allow-credentials"] == "true"
    assert {h.strip().lower() for h in r.headers["access-control-allow-headers"].split(",")} >= {
        "authorization", "content-type", "idempotency-key",
    }
    assert r.headers["access-control-max-age"] == "600"


def test_real_request_from_the_web_app_gets_the_origin_back(client):
    r = client.get("/health", headers={"Origin": WEB})
    assert r.headers["access-control-allow-origin"] == WEB
    assert r.headers["access-control-allow-credentials"] == "true"
    assert r.headers["vary"].lower().count("origin") == 1
    assert "retry-after" in r.headers["access-control-expose-headers"].lower()


@pytest.mark.parametrize("origin", ["https://evil.example", "http://localhost:3001", "http://localhost:3000.evil.example",
                                    "null"])
def test_other_origins_get_no_cors_headers(client, origin):
    r = preflight(client, origin)
    assert r.status_code == 400
    assert "access-control-allow-origin" not in r.headers
    # Without Access-Control-Allow-Origin naming it, the browser keeps the response
    # from that site. (Starlette still sends Allow-Credentials on every response;
    # browsers ignore it when the origin does not match.)
    r = client.get("/health", headers={"Origin": origin})
    assert "access-control-allow-origin" not in r.headers


def test_methods_outside_the_list_are_refused(client):
    assert preflight(client, WEB, method="TRACE").status_code == 400


def test_defaults_per_environment():
    assert Settings().cors_origins == [WEB]
    assert Settings(environment="production", jwt_secret="x" * 40, email_provider="resend",
                    resend_api_key="k").cors_origins == []


def test_origins_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", '["https://app.hourloom.in", "https://www.hourloom.in"]')
    prod = Settings(environment="production", jwt_secret="x" * 40, email_provider="resend", resend_api_key="k")
    assert prod.cors_origins == ["https://app.hourloom.in", "https://www.hourloom.in"]


@pytest.mark.parametrize(
    "origins,environment",
    [
        (["*"], "development"),
        (["https://*.hourloom.in"], "development"),
        (["https://app.hourloom.in/"], "development"),  # trailing slash never matches a browser Origin
        (["https://app.hourloom.in/login"], "development"),
        (["app.hourloom.in"], "development"),
        (["ftp://app.hourloom.in"], "development"),
        (["https://user:pw@app.hourloom.in"], "development"),
        (["http://app.hourloom.in"], "production"),  # plain http only for local development
    ],
)
def test_unsafe_or_malformed_origins_are_refused(origins, environment):
    extra = {} if environment == "development" else {"jwt_secret": "x" * 40, "email_provider": "resend",
                                                      "resend_api_key": "k"}
    with pytest.raises(ValidationError):
        Settings(environment=environment, cors_origins=origins, **extra)


TEST_ENV = {"environment": "test", "jwt_secret": "x" * 40, "email_provider": "test"}


@pytest.mark.parametrize("origin", ["http://localhost:3100", "http://127.0.0.1:3100"])
def test_plain_http_loopback_is_allowed_in_test(origin):
    assert Settings(cors_origins=[origin], **TEST_ENV).cors_origins == [origin]


@pytest.mark.parametrize("origin", [
    "http://app.hourloom.in",
    "http://192.168.1.20:3100",  # this network is not this machine
    "http://0.0.0.0:3100",
    "http://localhost.evil.example:3100",
    "http://127.0.0.1.evil.example",
    "http://localhost@evil.example",
])
def test_plain_http_beyond_loopback_is_refused_in_test(origin):
    with pytest.raises(ValidationError):
        Settings(cors_origins=[origin], **TEST_ENV)


@pytest.mark.parametrize("environment", ["production", "staging", "Test", "testing"])
@pytest.mark.parametrize("origin", ["http://localhost:3100", "http://127.0.0.1:3100"])
def test_plain_http_loopback_is_refused_outside_test_and_development(environment, origin):
    with pytest.raises(ValidationError, match="must use https"):
        Settings(environment=environment, cors_origins=[origin], jwt_secret="x" * 40, email_provider="resend",
                 resend_api_key="k")


def test_no_origin_is_allowed_by_default_in_test():
    assert Settings(**TEST_ENV).cors_origins == []
