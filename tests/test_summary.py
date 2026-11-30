from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from edgar_pipeline.cli import main
from edgar_pipeline.store import Store, utcnow
from edgar_pipeline.summary import (
    NULL_NOTE,
    format_percent,
    summarize_company,
    summarize_year,
    validate_years,
)

AAPL_ROWS = [
    {
        "fiscal_year": 2026,
        "net_margin": 0.27603511864236874,
        "debt_to_assets": 0.7229179232130675,
        "yoy_revenue_growth": 0.1505979656911628,
    },
    {
        "fiscal_year": 2025,
        "net_margin": 0.2691506412181824,
        "debt_to_assets": 0.7947533828265705,
        "yoy_revenue_growth": 0.0642551178283274,
    },
    {
        "fiscal_year": 2024,
        "net_margin": 0.23971255769943867,
        "debt_to_assets": 0.8439640528248123,
        "yoy_revenue_growth": 0.020219940775141214,
    },
    {
        "fiscal_year": 2023,
        "net_margin": 0.2530623426432028,
        "debt_to_assets": 0.8237407929480435,
        "yoy_revenue_growth": -0.028004605303199367,
    },
]


AAPL_FACTS = [
    {"concept": "Revenue", "fiscal_year": 2026, "fiscal_period": "FY", "end_date": "2026-09-26"},
    {"concept": "Assets", "fiscal_year": 2026, "fiscal_period": "FY", "end_date": "2026-09-26"},
    {"concept": "Revenue", "fiscal_year": 2025, "fiscal_period": "FY", "end_date": "2025-09-27"},
    {"concept": "Revenue", "fiscal_year": 2024, "fiscal_period": "FY", "end_date": "2024-09-28"},
    {"concept": "Revenue", "fiscal_year": 2023, "fiscal_period": "FY", "end_date": "2023-09-30"},
]


def test_format_percent_rounds_to_one_decimal() -> None:
    assert format_percent(0.27603511864236874) == "27.6%"
    assert format_percent(0.7229179232130675) == "72.3%"
    assert format_percent(0.1505979656911628) == "15.1%"
    assert "0.27603511864236874" not in format_percent(0.27603511864236874)


def test_latest_year_sentences_include_end_date_and_prior_debt() -> None:
    result = summarize_company("Apple Inc.", AAPL_ROWS, facts=AAPL_FACTS, years=3)
    first = result.paragraphs[0]
    assert first == (
        "In fiscal 2026, which ended September 26, 2026, Apple Inc. kept "
        "27.6 cents of profit per dollar of revenue (net margin 27.6%). "
        "Liabilities were 72.3% of assets, down from 79.5% the year before. "
        "Revenue grew 15.1% from the prior year."
    )
    assert "debt" not in first.lower()
    assert result.text == "\n\n".join(result.paragraphs)
    assert NULL_NOTE not in result.paragraphs


def test_negative_growth_uses_fell() -> None:
    paragraph = summarize_year(
        "Apple Inc.",
        AAPL_ROWS[3],
        prior_row={"fiscal_year": 2022, "debt_to_assets": 0.8563535598361469},
        end_date="2023-09-30",
    )
    assert paragraph is not None
    assert "Revenue fell 2.8% from the prior year." in paragraph
    assert "grew" not in paragraph
    assert "which ended September 30, 2023" in paragraph


def test_flat_growth_band_and_signed_growth_near_threshold() -> None:
    flat = summarize_year(
        "Apple Inc.",
        {"fiscal_year": 2024, "net_margin": 0.2, "debt_to_assets": None, "yoy_revenue_growth": 0.0004},
    )
    assert flat is not None
    assert "Revenue was about flat versus the prior year." in flat
    just_over = summarize_year(
        "Apple Inc.",
        {"fiscal_year": 2024, "net_margin": 0.2, "debt_to_assets": None, "yoy_revenue_growth": 0.0005},
    )
    assert just_over is not None
    assert "Revenue was about flat" not in just_over
    assert "Revenue grew 0.1% from the prior year." in just_over
    slight_drop = summarize_year(
        "Apple Inc.",
        {"fiscal_year": 2024, "net_margin": 0.2, "debt_to_assets": None, "yoy_revenue_growth": -0.0004},
    )
    assert slight_drop is not None
    assert "Revenue was about flat versus the prior year." in slight_drop


def test_null_ratios_are_omitted_and_empty_years_are_skipped() -> None:
    rows = [
        {
            "fiscal_year": 2024,
            "net_margin": 0.21,
            "debt_to_assets": None,
            "yoy_revenue_growth": None,
        },
        {
            "fiscal_year": 2023,
            "net_margin": None,
            "debt_to_assets": None,
            "yoy_revenue_growth": None,
        },
        {
            "fiscal_year": 2022,
            "net_margin": None,
            "debt_to_assets": 0.60,
            "yoy_revenue_growth": None,
        },
    ]
    result = summarize_company("Apple Inc.", rows, years=3)
    assert len(result.paragraphs) == 3  # two years + the null note
    assert result.paragraphs[0] == (
        "In fiscal 2024, Apple Inc. kept 21.0 cents of profit per dollar of revenue (net margin 21.0%)."
    )
    assert "Liabilities" not in result.paragraphs[0]
    assert "Revenue" not in result.paragraphs[0]
    assert result.paragraphs[1] == "In fiscal 2022, Apple Inc.'s liabilities were 60.0% of assets."
    assert "fiscal 2023" not in result.text
    assert result.paragraphs[-1] == NULL_NOTE


def test_validate_years_bounds() -> None:
    assert validate_years(1) == 1
    assert validate_years(10) == 10
    with pytest.raises(ValueError, match="between 1 and 10"):
        validate_years(0)
    with pytest.raises(ValueError, match="between 1 and 10"):
        validate_years(11)


def _seed_summary_store(store: Store) -> None:
    store.upsert_company("0000320193", "AAPL", "Apple Inc.", "Nasdaq")
    for year, end_date, revenue in (
        (2026, "2026-09-26", 478_834_000_000),
        (2025, "2025-09-27", 416_161_000_000),
        (2024, "2024-09-28", 391_035_000_000),
    ):
        store.upsert_fact(
            {
                "cik": "0000320193",
                "concept": "Revenue",
                "fiscal_year": year,
                "fiscal_period": "FY",
                "end_date": end_date,
                "value": revenue,
                "unit": "USD",
                "form": "10-K",
                "filed_date": end_date,
            }
        )
    store.replace_ratios(
        "0000320193",
        [
            {
                "cik": "0000320193",
                "fiscal_year": year,
                "net_margin": margin,
                "debt_to_assets": debt,
                "yoy_revenue_growth": growth,
                "computed_at": utcnow(),
            }
            for year, margin, debt, growth in (
                (2026, 0.27603511864236874, 0.7229179232130675, 0.1505979656911628),
                (2025, 0.2691506412181824, 0.7947533828265705, 0.0642551178283274),
                (2024, 0.23971255769943867, 0.8439640528248123, 0.020219940775141214),
            )
        ],
    )


def test_summary_endpoint_requires_token_and_validates_ticker(
    app_client: TestClient, store: Store, auth_headers
) -> None:
    _seed_summary_store(store)
    assert app_client.get("/companies/AAPL/summary").status_code == 401
    bad = app_client.get("/companies/AAPL/summary", headers={"Authorization": "Bearer wrong"})
    assert bad.status_code == 401

    response = app_client.get("/companies/AAPL/summary?years=3", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["ticker"] == "AAPL"
    assert body["name"] == "Apple Inc."
    assert body["years"] == 3
    assert body["summary"][0].startswith(
        "In fiscal 2026, which ended September 26, 2026, Apple Inc. kept 27.6 cents"
    )
    assert "Liabilities were 72.3% of assets, down from 79.5% the year before." in body["summary"][0]
    assert "0.27603511864236874" not in response.text

    # Existing JSON endpoint is unchanged.
    ratios = app_client.get("/companies/AAPL/ratios", headers=auth_headers)
    assert ratios.status_code == 200
    assert ratios.json()[0]["fiscal_year"] == 2026
    assert ratios.json()[0]["net_margin"] == 0.27603511864236874

    plain = app_client.get(
        "/companies/AAPL/summary",
        headers={**auth_headers, "Accept": "text/plain"},
    )
    assert plain.status_code == 200
    assert plain.headers["content-type"].startswith("text/plain")
    assert "In fiscal 2026, which ended September 26, 2026" in plain.text
    assert plain.text == "\n\n".join(body["summary"])

    assert app_client.get("/companies/BAD TICKER/summary", headers=auth_headers).status_code == 422
    assert app_client.get("/companies/AAPL/summary?years=0", headers=auth_headers).status_code == 422
    assert app_client.get("/companies/AAPL/summary?years=11", headers=auth_headers).status_code == 422
    assert app_client.get("/companies/MSFT/summary", headers=auth_headers).status_code == 404


def test_summarize_cli_uses_local_store(settings, store: Store, capsys, monkeypatch) -> None:
    _seed_summary_store(store)
    monkeypatch.chdir(settings.database_path.parent)
    assert main(["summarize", "AAPL", "--years", "1"]) == 0
    out = capsys.readouterr().out
    assert "In fiscal 2026, which ended September 26, 2026, Apple Inc. kept 27.6 cents" in out
    assert main(["summarize", "MSFT"]) == 1
    err = capsys.readouterr().err
    assert "No data for MSFT" in err
    assert "ingest --tickers MSFT" in err
    assert main(["summarize", "BAD TICKER"]) == 2
