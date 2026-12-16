from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://app_user:app_password@localhost:5432/platform"
    migrate_database_url: str = "postgresql+psycopg://owner:owner_password@localhost:5432/platform"
    redis_url: str = "redis://localhost:6379/0"
    environment: str = "development"


settings = Settings()
