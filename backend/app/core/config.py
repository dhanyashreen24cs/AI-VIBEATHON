"""Application configuration using pydantic-settings."""

import secrets
from pathlib import Path

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent
STORAGE_DIR = BASE_DIR / "storage"
DATA_DIR = BASE_DIR / "data"

STORAGE_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables and .env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    PROJECT_NAME: str = "REVERSE AI 2.0"
    TAGLINE: str = "Discover. Investigate. Prove."
    VERSION: str = "2.0.0"
    API_PREFIX: str = "/api"

    ENV: str = Field(default="development", validation_alias=AliasChoices("REVERSE_AI_ENV", "ENV"))
    DEBUG: bool = Field(default=False, validation_alias=AliasChoices("REVERSE_AI_DEBUG", "DEBUG"))
    RATE_LIMIT_PER_MIN: int = Field(
        default=120, validation_alias=AliasChoices("REVERSE_AI_RATE_LIMIT", "RATE_LIMIT_PER_MIN")
    )
    AUTH_RATE_LIMIT_PER_MIN: int = Field(
        default=5, validation_alias=AliasChoices("REVERSE_AI_AUTH_RATE_LIMIT", "AUTH_RATE_LIMIT_PER_MIN")
    )
    REQUIRE_AUTH: bool | None = Field(
        default=None, validation_alias=AliasChoices("REVERSE_AI_REQUIRE_AUTH", "REQUIRE_AUTH")
    )
    SECRET_KEY: str = Field(
        default_factory=lambda: secrets.token_urlsafe(32),
        validation_alias=AliasChoices("REVERSE_AI_SECRET_KEY", "SECRET_KEY"),
    )
    TOKEN_EXPIRE_MINUTES: int = Field(
        default=1440, validation_alias=AliasChoices("REVERSE_AI_TOKEN_EXPIRE_MINUTES", "TOKEN_EXPIRE_MINUTES")
    )
    TRUSTED_PROXY: bool = Field(
        default=False, validation_alias=AliasChoices("REVERSE_AI_TRUSTED_PROXY", "TRUSTED_PROXY")
    )

    # Storage
    STORAGE_DIR: Path = STORAGE_DIR
    DATA_DIR: Path = DATA_DIR
    DATABASE_URL: str = f"sqlite:///{STORAGE_DIR / 'reverse_ai.db'}"

    # Upload limits
    MAX_UPLOAD_SIZE_BYTES: int = 50 * 1024 * 1024
    ALLOWED_EXTENSIONS: set[str] = {".csv", ".json", ".xlsx", ".txt"}

    # CORS (explicit origins only — no wildcard with credentials)
    CORS_ORIGINS: list[str] = [
        "http://localhost:5173",
        "http://localhost:3000",
        "http://localhost:8000",
        "http://localhost:8080",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:8000",
        "http://127.0.0.1:8080",
    ]

    # AI Integration layer
    OPENAI_API_KEY: str | None = None
    GEMINI_API_KEY: str | None = None
    ANTHROPIC_API_KEY: str | None = None

    @model_validator(mode="after")
    def _validate_security_defaults(self) -> "Settings":
        is_prod = self.ENV.strip().lower() == "production"
        if self.REQUIRE_AUTH is None:
            self.REQUIRE_AUTH = is_prod
        if is_prod:
            if "SECRET_KEY" not in self.model_fields_set or len(self.SECRET_KEY.strip()) < 32:
                raise ValueError("REVERSE_AI_SECRET_KEY (minimum 32 characters) must be set in production.")
        return self


settings = Settings()
