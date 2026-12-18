from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    database_url: str = "sqlite:///./dejaops.db"
    azure_pilot: bool = False
    demo_mode: bool = False
    schema_auto_create: bool = True
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    auth_cookie_secure: bool = True
    auth_session_hours: int = Field(default=8, ge=1, le=24)
    auth_provider: Literal["local", "entra"] = "local"
    entra_tenant_id: str = ""
    entra_client_id: str = ""
    azure_monitor_enabled: bool = False
    azure_monitor_mappings: str = "{}"
    azure_monitor_max_age_minutes: int = Field(default=10, ge=1, le=60)
    azure_monitor_timeout_seconds: int = Field(default=8, ge=1, le=30)
    hindsight_url: str = ""
    hindsight_enabled: bool = False
    hindsight_api_key: str = ""
    hindsight_bank_id: str = "dejaops-incidents"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    llm_provider: Literal["disabled", "groq", "ollama", "openai_compatible"] = "disabled"
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: str = ""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def browser_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip() and origin.strip() != "*"]

    def validate_azure_pilot(self) -> None:
        if not self.azure_pilot:
            return
        if self.demo_mode or self.schema_auto_create:
            raise RuntimeError("Azure pilot requires migrations and demo mode disabled")
        if self.auth_provider != "entra" or not self.auth_cookie_secure:
            raise RuntimeError("Azure pilot requires Entra authentication and HTTPS cookie settings")
        try:
            if not UUID(self.entra_tenant_id).int or not UUID(self.entra_client_id).int:
                raise ValueError
        except ValueError:
            raise RuntimeError("Azure pilot requires valid Entra tenant and client IDs") from None
        try:
            database = make_url(self.database_url)
        except (ArgumentError, ValueError):
            raise RuntimeError("Azure pilot requires a valid PostgreSQL URL") from None
        if (database.get_backend_name() != "postgresql" or not database.host
                or database.query.get("sslmode") != "verify-full"):
            raise RuntimeError("Azure pilot requires PostgreSQL with sslmode=verify-full")
        origins = [value.strip() for value in self.cors_origins.split(",") if value.strip()]
        if len(origins) != 1:
            raise RuntimeError("Azure pilot requires exactly one HTTPS dashboard origin")
        try:
            origin = urlsplit(origins[0])
            valid_origin = (
                origin.scheme == "https" and origin.hostname and origin.username is None
                and not origin.path and not origin.query and not origin.fragment
                and origin.hostname not in {"localhost", "127.0.0.1", "::1"}
            )
        except ValueError:
            valid_origin = False
        if not valid_origin:
            raise RuntimeError("Azure pilot requires an HTTPS dashboard origin")


@lru_cache
def get_settings() -> Settings:
    return Settings()
