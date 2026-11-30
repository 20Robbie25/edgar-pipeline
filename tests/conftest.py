"""Shared fixtures. HTTP is mocked in unit tests; no live SEC calls here."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from edgar_pipeline.config import Settings, clear_settings_cache
from edgar_pipeline.security import sha256_hex
from edgar_pipeline.store import Store

TEST_TOKEN = "dev-test-token-not-for-production"
TEST_TOKEN_SHA256 = sha256_hex(TEST_TOKEN)
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    tickers = tmp_path / "tickers.yaml"
    tickers.write_text("tickers:\n  - AAPL\n  - MSFT\n", encoding="utf-8")
    monkeypatch.setenv("SEC_USER_AGENT", "EDGAR-Pipeline-Tests tests@example.com")
    monkeypatch.setenv("EDGAR_API_TOKEN", TEST_TOKEN)
    monkeypatch.delenv("EDGAR_API_TOKEN_SHA256", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "edgar.db"))
    monkeypatch.setenv("TICKERS_FILE", str(tickers))
    monkeypatch.setenv("API_RATE_LIMIT_PER_MINUTE", "60")
    clear_settings_cache()
    # Ignore the developer's local .env so EDGAR_API_TOKEN_SHA256 cannot leak into tests.
    settings = Settings(_env_file=None)
    yield settings
    clear_settings_cache()


@pytest.fixture
def store(settings: Settings) -> Store:
    with Store(settings.database_path) as s:
        yield s


@pytest.fixture
def app_client(settings: Settings, store: Store) -> TestClient:
    from edgar_pipeline.api import create_app

    app = create_app(settings=settings, store=store)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {TEST_TOKEN}"}


def load_fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))
