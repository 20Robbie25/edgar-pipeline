"""Compute a small set of annual financial ratios from stored facts."""

from __future__ import annotations

from typing import Any

from edgar_pipeline.store import utcnow


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None or denominator == 0:
        return None
    return numerator / denominator


def compute_annual_ratios(facts_by_concept: dict[str, dict[int, float]]) -> list[dict[str, Any]]:
    """Build per-fiscal-year ratio rows from Revenue, NetIncome, Assets, and Liabilities."""
    years: set[int] = set()
    for series in facts_by_concept.values():
        years.update(series.keys())

    revenue = facts_by_concept.get("Revenue", {})
    net_income = facts_by_concept.get("NetIncome", {})
    assets = facts_by_concept.get("Assets", {})
    liabilities = facts_by_concept.get("Liabilities", {})

    rows: list[dict[str, Any]] = []
    for year in sorted(years):
        prior_rev = revenue.get(year - 1)
        current_rev = revenue.get(year)
        yoy = None
        if current_rev is not None and prior_rev not in (None, 0):
            yoy = (current_rev - prior_rev) / prior_rev
        rows.append(
            {
                "fiscal_year": year,
                "net_margin": _ratio(net_income.get(year), current_rev),
                "debt_to_assets": _ratio(liabilities.get(year), assets.get(year)),
                "yoy_revenue_growth": yoy,
                "computed_at": utcnow(),
            }
        )
    return rows
