from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_DEFAULT_SECRET = "dev-only-change-me-to-a-long-random-secret-value-0123456789"  # noqa: S105


class Settings(BaseSettings):
    """Fail-fast application configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    env: Literal["development", "test", "production"] = "development"
    is_serverless: bool = False
    db_serverless_null_pool: bool = False
    log_level: str = "INFO"

    database_url: str = Field(
        default="postgresql+asyncpg://twiggy:twiggy_dev@127.0.0.1:5432/twiggy",
        min_length=1,
    )
    database_url_direct: str = Field(
        default="postgresql+asyncpg://twiggy:twiggy_dev@127.0.0.1:5432/twiggy",
        min_length=1,
    )

    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    allowed_hosts: str = "localhost:*,127.0.0.1:*"
    app_secret_key: SecretStr = Field(default_factory=lambda: SecretStr(DEV_DEFAULT_SECRET))

    mcp_internal_url: str = "http://127.0.0.1:8000/mcp"

    simulator_step_seconds: int = Field(default=15, ge=1, le=300)
    confirmation_ttl_seconds: int = Field(default=300, ge=30, le=3600)
    session_token_ttl_seconds: int = Field(default=86400, ge=300, le=604800)
    eval_token_ttl_seconds: int = Field(default=7200, ge=60, le=86400)
    high_value_threshold_inr: int = Field(default=2000, gt=0)

    llm_provider: Literal["google", "groq", "openrouter"] = "google"
    llm_model: str = "gemini-2.5-flash"
    google_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None

    voice_stt_enabled: bool = True
    voice_stt_model: str = "whisper-large-v3-turbo"
    voice_max_bytes: int = Field(default=3_500_000, ge=10_000, le=4_000_000)

    @property
    def allowed_origins_list(self) -> list[str]:
        return [
            item.strip().rstrip("/")
            for item in self.allowed_origins.split(",")
            if item.strip()
        ]

    @property
    def allowed_hosts_list(self) -> list[str]:
        return [item.strip() for item in self.allowed_hosts.split(",") if item.strip()]

    @model_validator(mode="after")
    def validate_security_invariants(self) -> Settings:
        if not self.database_url.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL must use the postgresql+asyncpg:// scheme")
        if not self.database_url_direct.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL_DIRECT must use the postgresql+asyncpg:// scheme")

        if self.env == "production":
            secret = self.app_secret_key.get_secret_value()
            if secret == DEV_DEFAULT_SECRET or len(secret) < 32:
                raise ValueError("APP_SECRET_KEY must be a non-default secret >= 32 chars in prod")
            if "*" in self.allowed_origins_list:
                raise ValueError("ALLOWED_ORIGINS cannot contain wildcard '*' in production")
            hosts = self.allowed_hosts_list
            if not hosts or "*" in hosts:
                raise ValueError("ALLOWED_HOSTS must list explicit host patterns in production")
            if all(h.startswith(("localhost", "127.0.0.1")) for h in hosts):
                raise ValueError("ALLOWED_HOSTS must include your public host in production")
            if not self.mcp_internal_url.startswith("https://"):
                raise ValueError("MCP_INTERNAL_URL must use https:// in production")
        elif not self.mcp_internal_url.startswith(("http://", "https://")):
            raise ValueError("MCP_INTERNAL_URL must start with http:// or https://")

        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
