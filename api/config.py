"""Application settings loaded from environment variables (and .env)."""

from __future__ import annotations

from typing import List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for the API service."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Micro-Allocator"
    environment: str = "development"
    database_url: str = (
        "postgresql+psycopg://micro_allocator:micro_allocator@localhost:5432/micro_allocator"
    )
    config_path: str = "config.yaml"

    alpaca_paper: bool = True
    alpaca_api_key: str = ""
    alpaca_secret_key: str = ""

    #: OpenAI-compatible LLM endpoint (omlx server) for the AI risk gate.
    llm_host: str = ""
    llm_api_key: str = ""
    llm_model: str = "Qwen4-35B-A3B-Uncensored-oQ4e-mtp"
    #: The 32768-context extraction call runs ~220s on the MTP model's
    #: reasoning loop (the 2026-11-11 Navy Federal preview) — 60s cut it
    #: off mid-generation and the answer came back empty.
    llm_timeout: float = 300.0

    app_username: str = ""
    app_password_hash: str = ""
    session_secret: str = ""
    cookie_secure: bool = False
    session_max_age_seconds: int = 60 * 60 * 8

    cors_origins: List[str] = Field(default_factory=list)
    login_max_failures: int = 5
    login_lockout_seconds: int = 60

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_cors_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("DATABASE_URL must not be empty")
        return value.strip()


def get_settings() -> Settings:
    """Return a fresh Settings instance (env overrides stay predictable)."""
    return Settings()
