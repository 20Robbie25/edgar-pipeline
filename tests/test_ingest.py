from __future__ import annotations

import httpx
import pytest

from edgar_pipeline.ingest import extract_facts, extract_filings, run_ingest
from edgar_pipeline.sec_client import (
    COMPANY_FACTS_URL,
    SUBMISSIONS_URL,
    TICKER_MAP_URL,
    SecClient,
    pad_cik,
)
from tests.conftest import load_fixture


def test_extract_filings_filters_forms_and_caps() -> None:
    rows = extract_filings("0000320193", load_fixture("submissions_aapl.json"))
    forms = {r["form"] for r in rows}
    assert forms == {"10-K", "10-Q", "8-K"}
    assert all(r["accession_number"] for r in rows)


def test_extract_facts_uses_annual_usd_and_aliases() -> None:
    rows = extract_facts("0000320193", load_fixture("companyfacts_aapl.json"))
    by_concept = {(r["concept"], r["fiscal_year"]): r["value"] for r in rows}
    assert by_concept[("Revenue", 2024)] == 391_035_000_000
    assert by_concept[("NetIncome", 2023)] == 96_995_000_000
    assert by_concept[("OperatingCashFlow", 2024)] == 118_254_000_000
    assert all(r["fiscal_period"] == "FY" for r in rows)


def test_liability_fallback_sums_current_and_noncurrent() -> None:
    rows = extract_facts("0000320193", load_fixture("companyfacts_liabilities_fallback.json"))
    liabilities = [r for r in rows if r["concept"] == "Liabilities"]
    assert len(liabilities) == 1
    assert liabilities[0]["value"] == 100


def _mock_sec(settings) -> SecClient:
    ticker_map = load_fixture("ticker_map.json")
    submissions = load_fixture("submissions_aapl.json")
    facts = load_fixture("companyfacts_aapl.json")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == TICKER_MAP_URL:
            return httpx.Response(200, json=ticker_map)
        if url == SUBMISSIONS_URL.format(cik=pad_cik(320193)):
            return httpx.Response(200, json=submissions)
        if url == COMPANY_FACTS_URL.format(cik=pad_cik(320193)):
            return httpx.Response(200, json=facts)
        return httpx.Response(404, json={"error": url})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return SecClient(settings, client=client)


def test_run_ingest_persists_company_filings_facts_and_ratios(settings, store) -> None:
    with _mock_sec(settings) as client:
        result = run_ingest(settings, store, client, tickers=["AAPL"])

    assert result["status"] == "success"
    assert result["companies"] == 1
    assert result["filings"] == 3
    assert result["facts"] >= 8

    company = store.get_company("AAPL")
    assert company["cik"] == "0000320193"
    assert company["name"] == "Apple Inc."
    assert company["exchange"] == "Nasdaq"

    filings = store.list_filings(company["cik"])
    assert {f["form"] for f in filings} == {"10-K", "10-Q", "8-K"}

    ratios = {r["fiscal_year"]: r for r in store.list_ratios(company["cik"])}
    assert ratios[2024]["net_margin"] == pytest.approx(93_736_000_000 / 391_035_000_000)
    assert ratios[2024]["debt_to_assets"] == pytest.approx(308_030_000_000 / 364_980_000_000)
    assert ratios[2024]["yoy_revenue_growth"] == pytest.approx(
        (391_035_000_000 - 383_285_000_000) / 383_285_000_000
    )
    assert ratios[2023]["yoy_revenue_growth"] is None


def test_run_ingest_partial_when_one_ticker_missing(settings, store) -> None:
    with _mock_sec(settings) as client:
        result = run_ingest(settings, store, client, tickers=["AAPL", "ZZZZ"])
    assert result["status"] == "partial"
    assert result["companies"] == 1
    assert any("ZZZZ" in err for err in result["errors"])


def test_extract_facts_uses_period_end_not_filing_fy() -> None:
    """A 10-K restates prior years under the filing's fy; we must not collapse them."""
    facts = {
        "cik": 320193,
        "entityName": "Apple Inc.",
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            {
                                "start": "2023-10-01",
                                "end": "2024-09-28",
                                "val": 100,
                                "fy": 2026,
                                "fp": "FY",
                                "form": "10-K",
                                "filed": "2026-11-03",
                                "frame": "CY2024",
                            },
                            {
                                "start": "2024-09-29",
                                "end": "2025-09-27",
                                "val": 110,
                                "fy": 2026,
                                "fp": "FY",
                                "form": "10-K",
                                "filed": "2026-11-03",
                                "frame": "CY2025",
                            },
                            {
                                "start": "2025-09-28",
                                "end": "2026-09-26",
                                "val": 120,
                                "fy": 2026,
                                "fp": "FY",
                                "form": "10-K",
                                "filed": "2026-11-03",
                                "frame": "CY2026",
                            },
                            {
                                "start": "2025-09-28",
                                "end": "2026-06-27",
                                "val": 80,
                                "fy": 2026,
                                "fp": "Q3",
                                "form": "10-Q",
                                "filed": "2026-07-31",
                            },
                        ]
                    }
                }
            }
        },
    }
    rows = extract_facts("0000320193", facts)
    revenue = {r["fiscal_year"]: r["value"] for r in rows if r["concept"] == "Revenue"}
    assert revenue == {2024: 100, 2025: 110, 2026: 120}


def test_january_fiscal_year_uses_period_end_not_calendar_frame() -> None:
    facts = {
        "cik": 1045810,
        "entityName": "NVIDIA CORP",
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            {
                                "start": "2025-01-27",
                                "end": "2026-01-25",
                                "val": 215_938_000_000,
                                "fy": 2026,
                                "fp": "FY",
                                "form": "10-K",
                                "filed": "2026-02-25",
                                "frame": "CY2025",
                            }
                        ]
                    }
                }
            }
        },
    }
    rows = extract_facts("0001045810", facts)
    revenue = {r["fiscal_year"]: r["value"] for r in rows if r["concept"] == "Revenue"}
    assert revenue == {2026: 215_938_000_000}
