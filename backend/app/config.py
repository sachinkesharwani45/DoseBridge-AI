"""Application configuration loaded strictly from environment variables."""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for DoseBridge AI."""

    app_name: str = "DoseBridge AI"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_timeout_seconds: float = 30.0
    max_upload_bytes: int = 5 * 1024 * 1024  # 5 MB
    max_text_chars: int = 4000
    rate_limit_requests: int = 20
    rate_limit_window_seconds: int = 60
    min_legibility_confidence: float = 0.80
    allowed_origins: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
