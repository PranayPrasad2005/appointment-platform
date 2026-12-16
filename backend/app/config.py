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

    # Signs access tokens (HS256). At least 32 bytes; a fixed default only in development.
    jwt_secret: str = DEV_JWT_SECRET
    access_token_minutes: int = 15
    refresh_token_days: int = 30
    reset_token_minutes: int = 30
    verify_token_hours: int = 48

    @model_validator(mode="after")
    def _real_secret_outside_development(self) -> "Settings":
        if self.environment != "development" and self.jwt_secret == DEV_JWT_SECRET:
            raise ValueError("JWT_SECRET must be set outside development")
        if len(self.jwt_secret.encode()) < 32:
            raise ValueError("JWT_SECRET must be at least 32 bytes")
        return self


settings = Settings()
