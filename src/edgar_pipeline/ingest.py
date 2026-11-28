"""Ingest company facts and recent filing metadata from SEC EDGAR into SQLite."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

import yaml

from edgar_pipeline.config import Settings
from edgar_pipeline.logging_utils import audit
from edgar_pipeline.ratios import compute_annual_ratios
from edgar_pipeline.sec_client import SecClient, pad_cik
from edgar_pipeline.security import normalize_ticker
from edgar_pipeline.store import Store

logger = logging.getLogger(__name__)

# Preferred US-GAAP (or IFRS) concepts for each normalized fact name, in order.
CONCEPT_ALIASES: dict[str, tuple[str, ...]] = {
    "Revenue": (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "SalesRevenueGoodsNet",
    ),
    "NetIncome": (
        "NetIncomeLoss",
        "ProfitLoss",
        "NetIncomeLossAvailableToCommonStockholdersBasic",
    ),
    "Assets": ("Assets",),
    "Liabilities": ("Liabilities",),
    "OperatingCashFlow": (
        "NetCashProvidedByUsedInOperatingActivities",
        "CashGeneratedByOperatingActivities",
    ),
}

LIABILITY_FALLBACKS = ("LiabilitiesCurrent", "LiabilitiesNoncurrent")

INTERESTING_FORMS = frozenset({"10-K", "10-K/A", "10-Q", "10-Q/A", "8-K", "8-K/A", "20-F", "6-K"})
MAX_FILINGS_PER_COMPANY = 40


def load_tickers(settings: Settings, tickers: list[str] | None = None) -> list[str]:
    if tickers:
        return [normalize_ticker(t) for t in tickers]
    path = settings.tickers_file
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    values = raw.get("tickers", raw) if isinstance(raw, dict) else raw
    if not isinstance(values, list) or not values:
        raise ValueError(f"No tickers found in {path}")
    return [normalize_ticker(str(t)) for t in values]


def _unit_entries(concept_block: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    units = concept_block.get("units") or {}
    entries: list[tuple[str, dict[str, Any]]] = []
    for unit, points in units.items():
        if unit not in {"USD", "USD/shares"} and not unit.startswith("USD"):
            continue
        if "share" in unit.lower():
            continue
        for point in points or []:
            entries.append((unit, point))
    return entries


def _period_days(point: dict[str, Any]) -> int | None:
    start = point.get("start")
    end = point.get("end")
    if not start or not end:
        return None
    try:
        start_date = date.fromisoformat(str(start)[:10])
        end_date = date.fromisoformat(str(end)[:10])
        return (end_date - start_date).days
    except ValueError:
        return None


def _is_annual(point: dict[str, Any]) -> bool:
    """Return True for an annual duration or a fiscal year-end instant.

    In SEC XBRL, `fy`/`fp` belong to the *filing*, not always the reported amount.
    A 10-K includes prior-year comparatives that share the filing's fy/fp, so we
    cannot treat every fp=FY point as the filing's fiscal year.
    """
    days = _period_days(point)
    if days is not None:
        form = str(point.get("form") or "")
        fp = str(point.get("fp") or "").upper()
        # 10-Q trailing-twelve-month figures can last ~365 days; only use annual filings.
        if form not in {"10-K", "10-K/A", "20-F", "20-F/A"} and fp != "FY":
            return False
        frame = str(point.get("frame") or "")
        # Duration frames like CY2024Q3 are quarterly, not annual.
        if frame and (not frame.startswith("CY") or "Q" in frame):
            return False
        return 300 <= days <= 400
    # Instant (balance-sheet) values. Apple's fiscal year ends in calendar Q3, so
    # a 10-K year-end instant may carry a frame like CY2026Q3I. Key by end date.
    if point.get("end"):
        form = str(point.get("form") or "")
        fp = str(point.get("fp") or "").upper()
        if form in {"10-K", "10-K/A", "20-F", "20-F/A"}:
            return True
        return fp == "FY"
    return False


def _fiscal_year(point: dict[str, Any]) -> int | None:
    # Prefer the period end date. SEC calendar "frame" values (CY2025 for a
    # year ending 2026-01-25) follow the calendar, not the company's fiscal year.
    end = str(point.get("end") or "")
    if len(end) >= 4 and end[:4].isdigit():
        return int(end[:4])
    frame = str(point.get("frame") or "")
    if frame.startswith("CY") and "Q" not in frame:
        digits = "".join(ch for ch in frame[2:] if ch.isdigit())
        if len(digits) >= 4:
            return int(digits[:4])
    fy = point.get("fy")
    return int(fy) if fy is not None else None


def extract_annual_series(
    company_facts: dict[str, Any], aliases: tuple[str, ...]
) -> dict[int, dict[str, Any]]:
    """Pick the best annual USD value per fiscal year from a list of concept aliases."""
    facts = company_facts.get("facts") or {}
    taxonomies = [facts.get("us-gaap") or {}, facts.get("ifrs-full") or {}]
    best: dict[int, dict[str, Any]] = {}
    for taxonomy in taxonomies:
        for alias in aliases:
            block = taxonomy.get(alias)
            if not block:
                continue
            for unit, point in _unit_entries(block):
                if not _is_annual(point):
                    continue
                year = _fiscal_year(point)
                val = point.get("val")
                if year is None or val is None:
                    continue
                filed = str(point.get("filed") or "")
                existing = best.get(year)
                if existing is None or filed > existing.get("filed_date", ""):
                    best[year] = {
                        "fiscal_year": year,
                        "fiscal_period": "FY",
                        "end_date": str(point.get("end") or f"{year}-12-31"),
                        "value": float(val),
                        "unit": unit,
                        "form": point.get("form"),
                        "filed_date": filed or None,
                    }
            if best:
                # Prefer the first alias that produced any annual values.
                return best
    return best


def extract_liabilities(company_facts: dict[str, Any]) -> dict[int, dict[str, Any]]:
    direct = extract_annual_series(company_facts, CONCEPT_ALIASES["Liabilities"])
    if direct:
        return direct
    current = extract_annual_series(company_facts, ("LiabilitiesCurrent",))
    noncurrent = extract_annual_series(company_facts, ("LiabilitiesNoncurrent",))
    years = set(current) | set(noncurrent)
    combined: dict[int, dict[str, Any]] = {}
    for year in years:
        parts = [p for p in (current.get(year), noncurrent.get(year)) if p]
        if len(parts) != 2:
            continue
        combined[year] = {
            "fiscal_year": year,
            "fiscal_period": "FY",
            "end_date": parts[0]["end_date"],
            "value": parts[0]["value"] + parts[1]["value"],
            "unit": parts[0]["unit"],
            "form": parts[0].get("form"),
            "filed_date": max(p.get("filed_date") or "" for p in parts) or None,
        }
    return combined


def extract_facts(cik: str, company_facts: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for concept, aliases in CONCEPT_ALIASES.items():
        series = (
            extract_liabilities(company_facts)
            if concept == "Liabilities"
            else extract_annual_series(company_facts, aliases)
        )
        for point in series.values():
            rows.append({"cik": cik, "concept": concept, **point})
    return rows


def extract_filings(
    cik: str, submissions: dict[str, Any], limit: int = MAX_FILINGS_PER_COMPANY
) -> list[dict[str, Any]]:
    recent = (submissions.get("filings") or {}).get("recent") or {}
    accession = recent.get("accessionNumber") or []
    forms = recent.get("form") or []
    filing_dates = recent.get("filingDate") or []
    report_dates = recent.get("reportDate") or []
    documents = recent.get("primaryDocument") or []
    accepted = recent.get("acceptanceDateTime") or []
    rows: list[dict[str, Any]] = []
    for i, accn in enumerate(accession):
        form = forms[i] if i < len(forms) else ""
        if form not in INTERESTING_FORMS:
            continue
        rows.append(
            {
                "cik": cik,
                "accession_number": accn,
                "form": form,
                "filing_date": filing_dates[i] if i < len(filing_dates) else "",
                "report_date": report_dates[i] if i < len(report_dates) else None,
                "primary_document": documents[i] if i < len(documents) else None,
                "accepted_at": accepted[i] if i < len(accepted) else None,
            }
        )
        if len(rows) >= limit:
            break
    return rows


def company_exchange(submissions: dict[str, Any]) -> str | None:
    exchanges = submissions.get("exchanges") or []
    return str(exchanges[0]) if exchanges else None


def ingest_ticker(client: SecClient, store: Store, ticker: str) -> dict[str, int]:
    identity = client.resolve_ticker(ticker)
    cik = pad_cik(identity["cik"])
    submissions = client.fetch_submissions(cik)
    facts_payload = client.fetch_company_facts(cik)

    name = submissions.get("name") or identity["name"]
    store.upsert_company(
        cik=cik, ticker=identity["ticker"], name=name, exchange=company_exchange(submissions)
    )

    filings = extract_filings(cik, submissions)
    for filing in filings:
        store.upsert_filing(filing)

    facts = extract_facts(cik, facts_payload)
    for fact in facts:
        store.upsert_fact(fact)

    ratio_rows = compute_annual_ratios(store.facts_by_concept(cik))
    for row in ratio_rows:
        row["cik"] = cik
    store.replace_ratios(cik, ratio_rows)

    return {
        "companies": 1,
        "filings": len(filings),
        "facts": len(facts),
        "ratios": len(ratio_rows),
    }


def run_ingest(
    settings: Settings,
    store: Store,
    client: SecClient,
    tickers: list[str] | None = None,
) -> dict[str, Any]:
    targets = load_tickers(settings, tickers)
    run_id = store.start_ingest_run(targets)
    audit(logger, "ingest_start", run_id=run_id, tickers=targets, ticker_count=len(targets))
    totals = {"companies": 0, "filings": 0, "facts": 0}
    errors: list[str] = []
    try:
        for ticker in targets:
            try:
                counts = ingest_ticker(client, store, ticker)
                for key in totals:
                    totals[key] += counts[key]
                audit(logger, "ingest_ticker_ok", run_id=run_id, ticker=ticker, **counts)
            except Exception as exc:
                errors.append(f"{ticker}: {exc}")
                audit(logger, "ingest_ticker_error", run_id=run_id, ticker=ticker, error=str(exc))
                logger.exception("ingest failed for %s", ticker)
        status = "success" if not errors else ("partial" if totals["companies"] else "failed")
        error_text = "; ".join(errors) if errors else None
        store.finish_ingest_run(run_id, status, **totals, error=error_text)
        result = {"run_id": run_id, "status": status, "tickers": targets, **totals, "errors": errors}
        audit(
            logger,
            "ingest_finish",
            **{k: v for k, v in result.items() if k != "errors"},
            error_count=len(errors),
        )
        return result
    except Exception as exc:
        store.finish_ingest_run(run_id, "failed", **totals, error=str(exc))
        audit(logger, "ingest_finish", run_id=run_id, status="failed", error=str(exc))
        raise
