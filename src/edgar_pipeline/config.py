"""Application settings loaded from environment variables and an optional .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve paths relative to the repo root (two levels above this file: src/edgar_pipeline).
REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime configuration. Secrets come only from the environment or a local .env file."""

    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    sec_user_agent: str = Field(
        ...,
        description="Descriptive User-Agent required by SEC fair-access rules.",
    )
    edgar_api_token: str | None = Field(
        default=None,
        description="Raw API token. Hashed in memory at startup and never logged.",
    )
    edgar_api_token_sha256: str | None = Field(
        default=None,
        description="SHA-256 hex digest of the API token. Preferred over the raw token.",
    )
    database_path: Path = Field(default=Path("data/edgar.db"))
    tickers_file: Path = Field(default=Path("config/tickers.yaml"))
    request_timeout_seconds: float = 30.0
    max_requests_per_second: float = 10.0
    max_retries: int = 4
    api_rate_limit_per_minute: int = 60
    log_level: str = "INFO"

    @field_validator("database_path", "tickers_file", mode="before")
    @classmethod
    def _resolve_path(cls, value: str | Path) -> Path:
        path = Path(value)
        if not path.is_absolute():
            path = REPO_ROOT / path
        return path

    @field_validator("max_requests_per_second")
    @classmethod
    def _cap_sec_rate(cls, value: float) -> float:
        # SEC fair-access: do not exceed 10 requests per second.
        if value <= 0:
            raise ValueError("max_requests_per_second must be positive")
        return min(value, 10.0)

    @property
    def token_sha256(self) -> str | None:
        """Return the expected token digest, or None if no token is configured."""
        if self.edgar_api_token_sha256:
            digest = self.edgar_api_token_sha256.strip().lower()
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError("EDGAR_API_TOKEN_SHA256 must be a 64-character hex digest")
            return digest
        if self.edgar_api_token:
            import hashlib

            return hashlib.sha256(self.edgar_api_token.encode("utf-8")).hexdigest()
        return None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def clear_settings_cache() -> None:
    get_settings.cache_clear()
