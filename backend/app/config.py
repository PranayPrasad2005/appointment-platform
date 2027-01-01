import os
import re
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .product import PRODUCT_NAME

# Hosts that are always this machine. "localhost.evil.example" is not one of them:
# the whole hostname is compared.
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1"})

DEV_JWT_SECRET = "dev-only-insecure-jwt-secret-change-me-0123456789"
DEV_OPERATOR_EMAIL = "operator@localhost"
META_API_URL = "https://graph.facebook.com"
DEV_UNSUBSCRIBE_SECRET = "dev-only-insecure-unsubscribe-secret-0123456789"


class Settings(BaseSettings):
    # SETTINGS_FILE names another file; empty means none. The tests set it to empty, for
    # themselves and every program they start, so a developer's .env cannot change a result.
    model_config = SettingsConfigDict(
        env_file=os.environ.get("SETTINGS_FILE", ".env") or None, extra="ignore",
        hide_input_in_errors=True,  # an error about one setting must not print the secrets of the others
    )

    database_url: str = "postgresql+psycopg://app_user:app_password@localhost:5432/platform"
    migrate_database_url: str = "postgresql+psycopg://owner:owner_password@localhost:5432/platform"
    redis_url: str = "redis://localhost:6379/0"
    environment: str = "development"
    # The web app; links in emails point here.
    app_base_url: str = "http://localhost:3000"
    # This API as mail providers reach it: the one-click unsubscribe header points here.
    api_public_url: str = "http://localhost:8000"
    # Browser origins allowed to call the API with credentials (the refresh cookie).
    # CORS_ORIGINS='["https://app.example.com"]' (a JSON list). Never "*": with
    # credentials that would let any site act as the logged-in user. None means
    # the default: the local web app in development, nothing elsewhere.
    cors_origins: list[str] | None = None

    # Signs access tokens (HS256). At least 32 bytes; a fixed default only in development.
    jwt_secret: str = DEV_JWT_SECRET
    access_token_minutes: int = 15
    refresh_token_days: int = 30
    reset_token_minutes: int = 30
    verify_token_hours: int = 48

    # Signs unsubscribe links. Apart from JWT_SECRET, because those links have no expiry:
    # changing this breaks the unsubscribe link in every email already sent.
    unsubscribe_secret: str = DEV_UNSUBSCRIBE_SECRET

    # Email: "console" prints messages (development); "resend" sends them;
    # "test" keeps them in Redis for the end-to-end tests to read, links included,
    # so it is refused unless ENVIRONMENT=test.
    email_provider: str = "console"
    resend_api_key: str = ""
    email_from: str = f"{PRODUCT_NAME} <no-reply@localhost>"

    # Who runs the platform: told when an n8n workflow fails or n8n stops polling.
    operator_email: str = DEV_OPERATOR_EMAIL
    # A publisher reports a silent n8n only after running this long, so that a full
    # restart gives n8n time to poll. 0 reports at once.
    silence_alarm_grace_minutes: int = Field(default=20, ge=0)

    # WhatsApp (app/whatsapp). Off by default: nothing below is needed then. Which number
    # belongs to which business is in the database: python -m app.whatsapp.numbers
    whatsapp_enabled: bool = False
    # "console" prints messages (development), "meta" sends them, "test" keeps them in Redis.
    whatsapp_provider: str = "console"
    whatsapp_app_secret: str = ""  # Meta signs every webhook with it
    whatsapp_verify_token: str = ""  # our own word, repeated by Meta when the webhook is set up
    whatsapp_access_token: str = ""  # only for "meta"
    whatsapp_api_version: str = "v27.0"
    # Another address only in development and tests, and only on this machine: whoever is
    # called here receives the access token.
    whatsapp_api_url: str = META_API_URL

    @model_validator(mode="after")
    def _check(self) -> "Settings":
        if self.environment != "development" and self.jwt_secret == DEV_JWT_SECRET:
            raise ValueError("JWT_SECRET must be set outside development")
        if len(self.jwt_secret.encode()) < 32:
            raise ValueError("JWT_SECRET must be at least 32 bytes")
        if self.environment != "development" and self.unsubscribe_secret == DEV_UNSUBSCRIBE_SECRET:
            raise ValueError("UNSUBSCRIBE_SECRET must be set outside development")
        if len(self.unsubscribe_secret.encode()) < 32:
            raise ValueError("UNSUBSCRIBE_SECRET must be at least 32 bytes")
        self.api_public_url = self.api_public_url.rstrip("/")
        if self.environment not in ("development", "test") and not self.api_public_url.startswith("https://"):
            raise ValueError("API_PUBLIC_URL must be this API's public https:// address outside development")
        if self.environment != "development" and self.operator_email == DEV_OPERATOR_EMAIL:
            raise ValueError("OPERATOR_EMAIL must be set outside development: who hears that the automation stopped")
        if not re.fullmatch(r"[^@\s<>,;]+@[^@\s<>,;]+", self.operator_email):
            raise ValueError("OPERATOR_EMAIL must be one plain address, like ops@example.com")
        if self.email_provider not in ("console", "resend", "test"):
            raise ValueError("EMAIL_PROVIDER must be console or resend")
        if self.email_provider == "test" and self.environment != "test":
            raise ValueError("EMAIL_PROVIDER=test only with ENVIRONMENT=test: it stores verify and reset links")
        if self.email_provider == "console" and self.environment != "development":
            raise ValueError("EMAIL_PROVIDER=console only in development: emails would never be sent")
        if self.email_provider == "resend" and not self.resend_api_key:
            raise ValueError("RESEND_API_KEY must be set when EMAIL_PROVIDER=resend")
        if self.whatsapp_enabled:
            self._check_whatsapp()
        if self.cors_origins is None:
            self.cors_origins = ["http://localhost:3000"] if self.environment == "development" else []
        for origin in self.cors_origins:
            _check_origin(origin, self.environment)
        return self

    def _check_whatsapp(self) -> None:
        local = self.environment in ("development", "test")
        if self.whatsapp_provider not in ("console", "meta", "test"):
            raise ValueError("WHATSAPP_PROVIDER must be console or meta")
        if self.whatsapp_provider == "console" and self.environment != "development":
            raise ValueError("WHATSAPP_PROVIDER=console only in development: messages would never be sent")
        if self.whatsapp_provider == "test" and not local:
            raise ValueError("WHATSAPP_PROVIDER=test only in development and tests: messages would never be sent")
        needed = {"WHATSAPP_APP_SECRET": self.whatsapp_app_secret, "WHATSAPP_VERIFY_TOKEN": self.whatsapp_verify_token}
        if self.whatsapp_provider == "meta":
            needed["WHATSAPP_ACCESS_TOKEN"] = self.whatsapp_access_token
        missing = [name for name, value in needed.items() if not value]
        if missing:
            raise ValueError(f"WHATSAPP_ENABLED=true also needs {', '.join(missing)}")
        if not re.fullmatch(r"v\d+\.\d+", self.whatsapp_api_version):
            raise ValueError("WHATSAPP_API_VERSION must look like v27.0")
        if self.whatsapp_api_url != META_API_URL:
            parts = urlsplit(self.whatsapp_api_url)
            if not local or parts.hostname not in LOOPBACK_HOSTS or self.whatsapp_api_url.endswith("/"):
                raise ValueError("WHATSAPP_API_URL may be changed only in development, to this machine: it gets the token")


def _check_origin(origin: str, environment: str) -> None:
    """An origin is exactly scheme://host[:port]: what browsers send in the Origin header."""
    if origin == "*" or "*" in origin:
        raise ValueError("CORS_ORIGINS cannot contain '*': list each web app origin")
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"CORS origin {origin!r} must look like https://app.example.com")
    if origin != f"{parts.scheme}://{parts.netloc}" or parts.username or parts.password:
        raise ValueError(f"CORS origin {origin!r} must have no path, query or trailing slash")
    # Plain http: local development, and the end-to-end tests on this machine only.
    http_allowed = environment == "development" or (environment == "test" and parts.hostname in LOOPBACK_HOSTS)
    if parts.scheme == "http" and not http_allowed:
        raise ValueError(f"CORS origin {origin!r} must use https outside development")


settings = Settings()
