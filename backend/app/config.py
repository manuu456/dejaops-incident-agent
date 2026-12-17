from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./dejaops.db"
    demo_mode: bool = False
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    auth_cookie_secure: bool = True
    auth_session_hours: int = Field(default=8, ge=1, le=24)
    hindsight_url: str = ""
    hindsight_api_key: str = ""
    hindsight_bank_id: str = "dejaops-incidents"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def browser_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip() and origin.strip() != "*"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
