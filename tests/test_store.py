from edgar_pipeline.store import Store, utcnow


def test_upsert_is_idempotent(store: Store) -> None:
    store.upsert_company("0000320193", "AAPL", "Apple Inc.", "Nasdaq")
    store.upsert_company("0000320193", "AAPL", "Apple Inc.", "NASDAQ")
    companies = store.list_companies()
    assert len(companies) == 1
    assert companies[0]["exchange"] == "NASDAQ"

    filing = {
        "cik": "0000320193",
        "accession_number": "0000320193-24-000123",
        "form": "10-K",
        "filing_date": "2024-11-01",
        "report_date": "2024-09-28",
        "primary_document": "aapl-20240928.htm",
        "accepted_at": "2024-11-01T16:30:00.000Z",
    }
    store.upsert_filing(filing)
    filing["primary_document"] = "updated.htm"
    store.upsert_filing(filing)
    rows = store.list_filings("0000320193")
    assert len(rows) == 1
    assert rows[0]["primary_document"] == "updated.htm"


def test_replace_ratios(store: Store) -> None:
    store.upsert_company("0000320193", "AAPL", "Apple Inc.")
    store.replace_ratios(
        "0000320193",
        [
            {
                "cik": "0000320193",
                "fiscal_year": 2024,
                "net_margin": 0.2,
                "debt_to_assets": 0.5,
                "yoy_revenue_growth": 0.1,
                "computed_at": utcnow(),
            }
        ],
    )
    store.replace_ratios(
        "0000320193",
        [
            {
                "cik": "0000320193",
                "fiscal_year": 2024,
                "net_margin": 0.25,
                "debt_to_assets": 0.4,
                "yoy_revenue_growth": None,
                "computed_at": utcnow(),
            }
        ],
    )
    rows = store.list_ratios("0000320193")
    assert len(rows) == 1
    assert rows[0]["net_margin"] == 0.25
