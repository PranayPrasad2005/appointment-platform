"""The end-to-end tests' email provider: what it stores, and that it cannot run anywhere real."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.config import Settings
from app.email import providers
from app.email.jobs import queue_verify_email
from app.email.providers import EmailMessage, TestOutboxProvider, provider_from_settings
from app.email.worker import EmailWorker
from app.queue import EMAIL_QUEUE, redis_client
from settings_helpers import SECRETS, SECRETS_ENV

BACKEND = Path(__file__).resolve().parents[1]
REFUSED = "EMAIL_PROVIDER=test only with ENVIRONMENT=test"


@pytest.fixture()
def test_environment(monkeypatch):
    monkeypatch.setattr(providers.settings, "environment", "test")
    monkeypatch.setattr(providers.settings, "email_provider", "test")


@pytest.fixture()
def outbox():
    key = TestOutboxProvider.KEY_PREFIX + "outbox@example.com"
    redis_client().delete(key)
    yield lambda: [json.loads(m) for m in redis_client().lrange(key, 0, -1)]
    redis_client().delete(key)


def test_stores_emails_in_order_per_recipient_and_expires_them(test_environment, outbox):
    provider = provider_from_settings()
    for subject in ("first", "second"):
        provider.send(EmailMessage(to="Outbox@Example.com", subject=subject, text="t", html="h", idempotency_key="k"))
    assert [m["subject"] for m in outbox()] == ["first", "second"]
    assert 0 < redis_client().ttl(TestOutboxProvider.KEY_PREFIX + "outbox@example.com") <= TestOutboxProvider.TTL


def test_the_real_worker_puts_the_verify_link_in_the_outbox(test_environment, outbox, make_user):
    redis_client().delete(EMAIL_QUEUE)
    queue_verify_email(make_user(), "outbox@example.com", "raw-token", "Acme Hair")
    assert EmailWorker(provider_from_settings()).run_once(timeout=0.1) == "sent"
    assert "/verify-email#token=raw-token" in outbox()[0]["text"]


@pytest.mark.parametrize("environment", ["development", "staging", "production", "Test", ""])
def test_settings_refuse_it_outside_the_test_environment(environment):
    with pytest.raises(ValueError, match=REFUSED):
        Settings(environment=environment, email_provider="test", **SECRETS)


def test_the_provider_itself_refuses_too():
    with pytest.raises(RuntimeError, match="ENVIRONMENT=test"):
        TestOutboxProvider()  # the test suite runs as ENVIRONMENT=development


@pytest.mark.parametrize("environment", [None, "production"])  # None: not set at all
@pytest.mark.parametrize("command", [["-c", "import app.main"], ["-m", "app.email.worker"]], ids=["api", "worker"])
def test_the_processes_do_not_start_with_it(command, environment):
    """The real thing: the API and the worker exit with an error before serving anything."""
    env = {k: v for k, v in os.environ.items() if k != "ENVIRONMENT"}
    env |= {"EMAIL_PROVIDER": "test", **SECRETS_ENV}
    if environment:
        env["ENVIRONMENT"] = environment
    result = subprocess.run([sys.executable, *command], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode != 0
    assert REFUSED in result.stderr


def test_the_api_starts_with_it_in_the_test_environment():
    env = {**os.environ, "ENVIRONMENT": "test", "EMAIL_PROVIDER": "test", **SECRETS_ENV}
    result = subprocess.run([sys.executable, "-c", "import app.main"], cwd=BACKEND, env=env, capture_output=True,
                            text=True, timeout=60)
    assert result.returncode == 0, result.stderr
