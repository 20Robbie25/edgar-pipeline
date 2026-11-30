from __future__ import annotations

from fastapi.testclient import TestClient

from edgar_pipeline.api import create_app
from edgar_pipeline.config import Settings
from edgar_pipeline.store import Store, utcnow
from tests.conftest import TEST_TOKEN


def _seed(store: Store) -> None:
    store.upsert_company("0000320193", "AAPL", "Apple Inc.", "Nasdaq")
    store.upsert_filing(
        {
            "cik": "0000320193",
            "accession_number": "0000320193-24-000123",
            "form": "10-K",
            "filing_date": "2024-11-01",
            "report_date": "2024-09-28",
            "primary_document": "aapl-20240928.htm",
            "accepted_at": "2024-11-01T16:30:00.000Z",
        }
    )
    store.upsert_fact(
        {
            "cik": "0000320193",
            "concept": "Revenue",
            "fiscal_year": 2024,
            "fiscal_period": "FY",
            "end_date": "2024-09-28",
            "value": 391035000000,
            "unit": "USD",
            "form": "10-K",
            "filed_date": "2024-11-01",
        }
    )
    store.replace_ratios(
        "0000320193",
        [
            {
                "cik": "0000320193",
                "fiscal_year": 2024,
                "net_margin": 0.24,
                "debt_to_assets": 0.84,
                "yoy_revenue_growth": 0.02,
                "computed_at": utcnow(),
            }
        ],
    )


def test_health_is_public(app_client: TestClient) -> None:
    response = app_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert "X-Request-ID" in response.headers


def test_companies_require_bearer_token(app_client: TestClient, store: Store, auth_headers) -> None:
    _seed(store)
    assert app_client.get("/companies").status_code == 401
    assert app_client.get("/companies", headers={"Authorization": "Bearer wrong"}).status_code == 401
    response = app_client.get("/companies", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body[0]["ticker"] == "AAPL"
    assert TEST_TOKEN not in str(response.content)


def test_company_endpoints_and_validation(app_client: TestClient, store: Store, auth_headers) -> None:
    _seed(store)
    assert app_client.get("/companies/AAPL", headers=auth_headers).status_code == 200
    assert app_client.get("/companies/MSFT", headers=auth_headers).status_code == 404
    assert app_client.get("/companies/BAD TICKER", headers=auth_headers).status_code == 422

    facts = app_client.get("/companies/aapl/facts", headers=auth_headers)
    assert facts.status_code == 200
    assert facts.json()[0]["concept"] == "Revenue"

    filings = app_client.get("/companies/AAPL/filings?limit=1", headers=auth_headers)
    assert filings.status_code == 200
    assert len(filings.json()) == 1

    assert app_client.get("/companies/AAPL/filings?limit=0", headers=auth_headers).status_code == 422
    assert app_client.get("/companies/AAPL/filings?limit=500", headers=auth_headers).status_code == 422

    ratios = app_client.get("/companies/AAPL/ratios", headers=auth_headers)
    assert ratios.status_code == 200
    assert ratios.json()[0]["net_margin"] == 0.24


def test_rate_limit_returns_429(settings: Settings, store: Store, auth_headers) -> None:
    settings.api_rate_limit_per_minute = 3
    app = create_app(settings=settings, store=store)
    with TestClient(app) as client:
        statuses = [client.get("/companies", headers=auth_headers).status_code for _ in range(4)]
    assert statuses[:3] == [200, 200, 200]
    assert statuses[3] == 429


def test_refuses_to_serve_without_token(tmp_path, monkeypatch) -> None:
    from edgar_pipeline.config import Settings, clear_settings_cache

    monkeypatch.setenv("SEC_USER_AGENT", "tests tests@example.com")
    monkeypatch.delenv("EDGAR_API_TOKEN", raising=False)
    monkeypatch.delenv("EDGAR_API_TOKEN_SHA256", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "edgar.db"))
    clear_settings_cache()
    settings = Settings(_env_file=None)
    store = Store(settings.database_path)
    app = create_app(settings=settings, store=store)
    with TestClient(app) as client:
        response = client.get("/companies", headers={"Authorization": "Bearer anything"})
    assert response.status_code == 503
    store.close()
    clear_settings_cache()
