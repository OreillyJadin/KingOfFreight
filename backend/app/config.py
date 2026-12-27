from functools import lru_cache
import os
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


_PLACEHOLDER_SECRETS = {
    "development-secret-change-me",
    "replace-with-a-long-random-value",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        extra="ignore",
        case_sensitive=False,
    )

    database_url: str = "postgresql+psycopg://freight:freight@localhost:5432/freight"
    broker_password: str
    secret_key: str = "development-secret-change-me"
    broker_name: str = "Freight Broker"
    broker_company: str = "Freight Brokerage"
    broker_timezone: str = "America/Chicago"
    public_base_url: str = Field(
        default_factory=lambda: os.environ.get(
            "RENDER_EXTERNAL_URL", "http://localhost:8000"
        )
    )
    cors_origins: str = "http://localhost:5173"
    checkin_offset_minutes: int = 60
    no_reply_alert_minutes: int = 30
    checkin_default_channel: str = "sms"
    scheduler_enabled: bool = True
    scheduler_interval_seconds: int = 60
    bootstrap_username: str | None = None
    kof_sync_enabled: bool = False
    kof_username: str | None = None
    kof_password: str | None = None
    kof_base_url: str = "https://kingsoffreight.com/"
    kof_sync_interval_minutes: int = Field(default=15, ge=1)
    kof_full_sync_hour_utc: int = Field(default=8, ge=0, le=23)
    sms_provider: str = "auto"
    twilio_account_sid: str | None = None
    twilio_auth_token: str | None = None
    twilio_from_number: str | None = None
    email_provider: str = "auto"
    outlook_client_id: str | None = None
    outlook_client_secret: str | None = None
    graph_tenant_id: str | None = None
    graph_client_id: str | None = None
    graph_client_secret: str | None = None
    graph_mailbox: str | None = None
    llm_provider: str = "auto"
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-sonnet-4-5"
    worker_api_key: str | None = None
    fmcsa_provider: str = "mock"
    fmcsa_webkey: str | None = None
    env: str = Field(
        default="development", validation_alias=AliasChoices("APP_ENV", "ENV", "env")
    )

    @field_validator(
        "sms_provider",
        "email_provider",
        "llm_provider",
        "fmcsa_provider",
        "checkin_default_channel",
    )
    @classmethod
    def normalize_mode(cls, value: str) -> str:
        return value.lower()

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        if value.startswith("postgres://"):
            return value.replace("postgres://", "postgresql+psycopg://", 1)
        if value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+psycopg://", 1)
        return value

    @model_validator(mode="after")
    def require_production_secret(self) -> "Settings":
        if self.env.lower() == "production" and (
            self.secret_key in _PLACEHOLDER_SECRETS or len(self.secret_key) < 32
        ):
            raise ValueError(
                "SECRET_KEY must be set to a random value of at least 32 characters in production"
            )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [
            origin.strip() for origin in self.cors_origins.split(",") if origin.strip()
        ]


@lru_cache
def get_settings() -> Settings:
    return Settings()
