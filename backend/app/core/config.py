"""
Application configuration loaded from environment variables and ``.env``.

Provides a validated Pydantic v2 ``Settings`` model and a cached
``get_settings()`` accessor suitable for FastAPI dependency injection and
isolated pytest overrides via ``get_settings.cache_clear()``.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated, Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def _parse_str_list(value: Any) -> list[str]:
    """Parse either a list of strings, a JSON array string, or comma-separated text."""
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        if raw.startswith("["):
            parsed = json.loads(raw)
            if not isinstance(parsed, list):
                raise ValueError("Expected a JSON list of strings.")
            return [str(item).strip() for item in parsed if str(item).strip()]
        return [item.strip() for item in raw.split(",") if item.strip()]
    raise ValueError(f"Cannot parse string list from {type(value).__name__}")


INSECURE_DEFAULT_JWT_SECRET = "dev-insecure-change-in-production-secret-key-min-32b"


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables and ``.env``."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    APP_NAME: str = "Enterprise Autonomous AI IT Support"
    APP_ENV: str = "development"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"

    # Google Gemini LLM
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    GEMINI_TIMEOUT_SECONDS: float = Field(default=45.0, gt=0.0)
    GEMINI_MAX_RETRIES: int = Field(default=2, ge=0, le=10)

    # Database & Redis
    DATABASE_URL: str = "sqlite:///./enterprise_it_support.db"
    REDIS_URL: str = "redis://localhost:6379/0"

    # Authentication & JWT
    JWT_SECRET_KEY: str = INSECURE_DEFAULT_JWT_SECRET
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=480, ge=1)

    # File Uploads
    UPLOAD_DIR: str = "./uploads"
    MAX_UPLOAD_BYTES: int = Field(default=5 * 1024 * 1024, ge=1)
    ALLOWED_UPLOAD_EXTENSIONS: Annotated[list[str], NoDecode] = Field(
        default=[".txt", ".log", ".json", ".csv", ".md", ".png", ".jpg", ".pdf"]
    )

    # Web Security & Governance
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default=["http://localhost:5173", "http://localhost:3000"]
    )
    APPROVAL_EXPIRY_MINUTES: int = Field(default=30, ge=1)
    RATE_LIMIT_REQUESTS_PER_MINUTE: int = Field(default=120, ge=1)
    AUTH_RATE_LIMIT_REQUESTS_PER_MINUTE: int = Field(default=10, ge=1)

    @field_validator("APP_ENV", mode="before")
    @classmethod
    def _normalize_app_env(cls, value: Any) -> str:
        return str(value or "development").strip().lower()

    @field_validator("LOG_LEVEL", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: Any) -> str:
        return str(value or "INFO").strip().upper()

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _normalize_database_url(cls, value: Any) -> str:
        raw = str(value or "").strip()
        if not raw:
            return "sqlite:///./enterprise_it_support.db"
        if raw.startswith("postgres://"):
            return "postgresql+psycopg://" + raw[len("postgres://") :]
        if raw.startswith("postgresql://"):
            return "postgresql+psycopg://" + raw[len("postgresql://") :]
        return raw

    @field_validator("ALLOWED_UPLOAD_EXTENSIONS", mode="before")
    @classmethod
    def _normalize_upload_extensions(cls, value: Any) -> list[str]:
        items = _parse_str_list(value)
        normalized: list[str] = []
        for item in items:
            ext = item.lower()
            if not ext.startswith("."):
                ext = f".{ext}"
            if ext not in normalized:
                normalized.append(ext)
        return normalized

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _normalize_cors_origins(cls, value: Any) -> list[str]:
        return _parse_str_list(value)

    @property
    def is_sqlite(self) -> bool:
        """Return True when the configured database URL uses SQLite."""
        return self.DATABASE_URL.lower().startswith("sqlite")

    @property
    def is_production(self) -> bool:
        """Return True when running in production mode."""
        return self.APP_ENV == "production"

    def validate_production_security(self) -> None:
        """Refuse to boot in production with debug mode or weak/default JWT secrets."""
        if not self.is_production:
            return
        if self.DEBUG:
            raise RuntimeError("DEBUG must be false when APP_ENV=production.")
        if (
            self.JWT_SECRET_KEY == INSECURE_DEFAULT_JWT_SECRET
            or len(self.JWT_SECRET_KEY.strip()) < 32
        ):
            raise RuntimeError(
                "JWT_SECRET_KEY must be set to a unique secret of at least 32 characters when APP_ENV=production."
            )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached ``Settings`` singleton (call ``.cache_clear()`` in tests)."""
    return Settings()
