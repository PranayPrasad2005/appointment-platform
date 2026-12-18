from urllib.parse import urlsplit

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "dev-only-insecure-jwt-secret-change-me-0123456789"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://app_user:app_password@localhost:5432/platform"
    migrate_database_url: str = "postgresql+psycopg://owner:owner_password@localhost:5432/platform"
    redis_url: str = "redis://localhost:6379/0"
    environment: str = "development"
    # The web app; links in emails point here.
    app_base_url: str = "http://localhost:3000"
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

    # Email: "console" prints messages (development); "resend" sends them.
    email_provider: str = "console"
    resend_api_key: str = ""
    email_from: str = "Appointment Platform <no-reply@localhost>"

    @model_validator(mode="after")
    def _check(self) -> "Settings":
        if self.environment != "development" and self.jwt_secret == DEV_JWT_SECRET:
            raise ValueError("JWT_SECRET must be set outside development")
        if len(self.jwt_secret.encode()) < 32:
            raise ValueError("JWT_SECRET must be at least 32 bytes")
        if self.email_provider not in ("console", "resend"):
            raise ValueError("EMAIL_PROVIDER must be console or resend")
        if self.email_provider == "console" and self.environment != "development":
            raise ValueError("EMAIL_PROVIDER=console only in development: emails would never be sent")
        if self.email_provider == "resend" and not self.resend_api_key:
            raise ValueError("RESEND_API_KEY must be set when EMAIL_PROVIDER=resend")
        if self.cors_origins is None:
            self.cors_origins = ["http://localhost:3000"] if self.environment == "development" else []
        for origin in self.cors_origins:
            _check_origin(origin, self.environment)
        return self


def _check_origin(origin: str, environment: str) -> None:
    """An origin is exactly scheme://host[:port]: what browsers send in the Origin header."""
    if origin == "*" or "*" in origin:
        raise ValueError("CORS_ORIGINS cannot contain '*': list each web app origin")
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"CORS origin {origin!r} must look like https://app.example.com")
    if origin != f"{parts.scheme}://{parts.netloc}" or parts.username or parts.password:
        raise ValueError(f"CORS origin {origin!r} must have no path, query or trailing slash")
    if parts.scheme == "http" and environment != "development":
        raise ValueError(f"CORS origin {origin!r} must use https outside development")


settings = Settings()
