"""Runtime configuration, read from ``FIREPLAN_*`` environment variables (and ``.env``)."""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def _split_csv(value: object) -> object:
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FIREPLAN_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["development", "production", "test"] = "development"

    # Master secret. Session-state signing and at-rest encryption keys are derived from it.
    secret_key: SecretStr

    database_url: str = "postgresql+asyncpg://fireplan:fireplan@127.0.0.1:5432/fireplan"

    # Public URL of the API (used to build OIDC redirect URIs) and of the web app.
    # In production behind the bundled nginx both are the same origin.
    public_url: str = "http://localhost:8000"
    frontend_url: str = "http://localhost:8081"
    cors_origins: Annotated[list[str], NoDecode] = []

    # Who may log in (comma-separated). Invited emails may log in too.
    allowed_emails: Annotated[list[str], NoDecode] = []

    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None

    # Any other OIDC provider (Authentik, Keycloak, Entra ID, ...).
    oidc_name: str = "SSO"
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None

    # Break-glass local login. Hash with `fireplan hash-password`.
    local_admin_email: str | None = None
    local_admin_password_hash: SecretStr | None = None

    # Optional EODHD price provider (instruments with price source "eodhd").
    eodhd_api_key: SecretStr | None = None
    # Daily FX + price refresh and revaluation (cron, Europe/London). Empty disables it.
    daily_refresh_cron: str = "30 22 * * *"

    session_ttl_days: int = 30
    log_level: str = "INFO"
    log_json: bool = True

    _csv = field_validator("cors_origins", "allowed_emails", mode="before")(_split_csv)

    @field_validator("allowed_emails")
    @classmethod
    def _lowercase_emails(cls, value: list[str]) -> list[str]:
        return [email.lower() for email in value]

    @field_validator("local_admin_email")
    @classmethod
    def _lowercase_email(cls, value: str | None) -> str | None:
        return value.strip().lower() if value else value

    @field_validator("secret_key")
    @classmethod
    def _secret_long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("FIREPLAN_SECRET_KEY must be at least 32 characters")
        return value

    @property
    def cookie_secure(self) -> bool:
        return self.public_url.startswith("https://")

    @property
    def local_login_enabled(self) -> bool:
        return bool(self.local_admin_email and self.local_admin_password_hash)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # populated from the environment
