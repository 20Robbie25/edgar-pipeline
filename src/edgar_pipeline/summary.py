"""Turn stored financial ratios into short plain-English paragraphs."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

DEFAULT_YEARS = 3
MIN_YEARS = 1
MAX_YEARS = 10
# Treat year-over-year change as flat when the absolute ratio is under 0.05%.
FLAT_GROWTH_ABS = 0.0005
NULL_NOTE = (
    "Some older years are left blank because the filing did not include every "
    "number needed; the pipeline does not guess."
)

RATIO_FIELDS = ("net_margin", "debt_to_assets", "yoy_revenue_growth")


@dataclass(frozen=True)
class CompanySummary:
    """Paragraphs plus a single text blob suitable for stdout or text/plain."""

    paragraphs: list[str]
    text: str


def validate_years(years: int) -> int:
    if years < MIN_YEARS or years > MAX_YEARS:
        raise ValueError(f"years must be between {MIN_YEARS} and {MAX_YEARS}")
    return years


def as_percent(value: float, digits: int = 1) -> float:
    """Convert a ratio (0.276...) to a percentage rounded to one decimal (27.6)."""
    return round(value * 100, digits)


def format_percent(value: float, digits: int = 1) -> str:
    return f"{as_percent(value, digits)}%"


def format_end_date(end_date: str) -> str | None:
    """Format an ISO date as 'September 26, 2026'. Returns None if unparseable."""
    raw = (end_date or "").strip()
    if not raw:
        return None
    try:
        parsed = date.fromisoformat(raw[:10])
    except ValueError:
        return None
    return f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}"


def fiscal_year_end_dates(facts: Iterable[Mapping[str, Any]] | None) -> dict[int, str]:
    """Map fiscal year to a period-end date from Revenue or Assets FY facts.

    Prefers a Revenue fact over Assets when both exist. If several FY rows
    share a year and concept, the latest end date is kept.
    """
    if not facts:
        return {}
    by_year: dict[int, dict[str, str]] = {}
    for fact in facts:
        period = str(fact.get("fiscal_period") or "").upper()
        if period and period != "FY":
            continue
        concept = fact.get("concept")
        if concept not in {"Revenue", "Assets"}:
            continue
        year = fact.get("fiscal_year")
        end = fact.get("end_date")
        if year is None or not end:
            continue
        year_i = int(year)
        end_s = str(end)[:10]
        current = by_year.setdefault(year_i, {})
        previous = current.get(str(concept))
        if previous is None or end_s > previous:
            current[str(concept)] = end_s
    return {year: dates.get("Revenue") or dates["Assets"] for year, dates in by_year.items() if dates}


def _end_dates_from_facts(facts: Any) -> dict[int, str]:
    if not facts:
        return {}
    if isinstance(facts, Mapping):
        # Already a year -> ISO date map, or a facts_by_concept tree (no dates).
        sample_key = next(iter(facts), None)
        sample_val = facts[sample_key] if sample_key is not None else None
        if isinstance(sample_key, int) and isinstance(sample_val, str):
            return {int(year): str(value)[:10] for year, value in facts.items() if value}
        return {}
    return fiscal_year_end_dates(facts)


def _ratio_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for row in rows:
        year = row.get("fiscal_year")
        if year is None:
            continue
        cleaned.append(
            {
                "fiscal_year": int(year),
                "net_margin": row.get("net_margin"),
                "debt_to_assets": row.get("debt_to_assets"),
                "yoy_revenue_growth": row.get("yoy_revenue_growth"),
            }
        )
    cleaned.sort(key=lambda item: item["fiscal_year"], reverse=True)
    return cleaned


def _has_value(row: Mapping[str, Any]) -> bool:
    return any(row.get(field) is not None for field in RATIO_FIELDS)


def _has_null(row: Mapping[str, Any]) -> bool:
    return any(row.get(field) is None for field in RATIO_FIELDS)


def _opener(company_name: str, year: int, end_date: str | None) -> str:
    if end_date:
        formatted = format_end_date(end_date)
        if formatted:
            return f"In fiscal {year}, which ended {formatted}, {company_name}"
    return f"In fiscal {year}, {company_name}"


def _net_margin_clause(margin: float) -> str:
    cents = f"{as_percent(margin):.1f}"
    pct = format_percent(margin)
    if margin < 0:
        return f"lost {cents.lstrip('-')} cents per dollar of revenue (net margin {pct})"
    return f"kept {cents} cents of profit per dollar of revenue (net margin {pct})"


def _debt_sentence(current: float, prior: float | None) -> str:
    current_pct = format_percent(current)
    sentence = f"Liabilities were {current_pct} of assets"
    if prior is None:
        return f"{sentence}."
    current_display = as_percent(current)
    prior_display = as_percent(prior)
    prior_pct = format_percent(prior)
    if current_display < prior_display:
        direction = "down from"
    elif current_display > prior_display:
        direction = "up from"
    else:
        direction = "unchanged from"
    return f"{sentence}, {direction} {prior_pct} the year before."


def _growth_sentence(growth: float) -> str:
    if abs(growth) < FLAT_GROWTH_ABS:
        return "Revenue was about flat versus the prior year."
    pct = format_percent(abs(growth))
    if growth < 0:
        return f"Revenue fell {pct} from the prior year."
    return f"Revenue grew {pct} from the prior year."


def summarize_year(
    company_name: str,
    row: Mapping[str, Any],
    prior_row: Mapping[str, Any] | None = None,
    end_date: str | None = None,
) -> str | None:
    """Build one paragraph for a fiscal year, or None if every ratio is null."""
    if not _has_value(row):
        return None
    year = int(row["fiscal_year"])
    opener = _opener(company_name, year, end_date)
    sentences: list[str] = []

    margin = row.get("net_margin")
    if margin is not None:
        sentences.append(f"{opener} {_net_margin_clause(float(margin))}.")

    debt = row.get("debt_to_assets")
    if debt is not None:
        prior_debt = prior_row.get("debt_to_assets") if prior_row is not None else None
        prior_value = float(prior_debt) if prior_debt is not None else None
        debt_sentence = _debt_sentence(float(debt), prior_value)
        if not sentences:
            # Possessive reads naturally when net margin is missing.
            name = company_name if company_name.endswith("s") else f"{company_name}'s"
            # Re-open without repeating the bare company name at the end of the opener.
            if end_date and format_end_date(end_date):
                lead = f"In fiscal {year}, which ended {format_end_date(end_date)}, {name}"
            else:
                lead = f"In fiscal {year}, {name}"
            # "Apple Inc.'s liabilities were ..." — lowercase the start of the clause.
            debt_sentence = debt_sentence[0].lower() + debt_sentence[1:]
            sentences.append(f"{lead} {debt_sentence}")
        else:
            sentences.append(debt_sentence)

    growth = row.get("yoy_revenue_growth")
    if growth is not None:
        growth_sentence = _growth_sentence(float(growth))
        if not sentences:
            if end_date and format_end_date(end_date):
                lead = f"In fiscal {year}, which ended {format_end_date(end_date)}, {company_name}'s"
            else:
                lead = f"In fiscal {year}, {company_name}'s"
            sentences.append(f"{lead} {growth_sentence[0].lower() + growth_sentence[1:]}")
        else:
            sentences.append(growth_sentence)

    return " ".join(sentences)


def summarize_company(
    company_name: str,
    ratio_rows: Sequence[Mapping[str, Any]],
    facts: Any = None,
    years: int = DEFAULT_YEARS,
) -> CompanySummary:
    """Summarize the latest ``years`` fiscal-year ratio rows for a company.

    ``facts`` may be a list of fact dicts from ``Store.list_facts`` (used to
    attach fiscal year-end dates) or a ``fiscal_year -> end_date`` mapping.
    The ``facts_by_concept`` tree is accepted but has no dates, so year-end
    clauses are omitted.
    """
    years = validate_years(years)
    rows = _ratio_rows(ratio_rows)
    by_year = {row["fiscal_year"]: row for row in rows}
    selected = rows[:years]
    end_dates = _end_dates_from_facts(facts)

    paragraphs: list[str] = []
    saw_null = False
    for row in selected:
        if _has_null(row):
            saw_null = True
        prior = by_year.get(row["fiscal_year"] - 1)
        paragraph = summarize_year(
            company_name,
            row,
            prior_row=prior,
            end_date=end_dates.get(row["fiscal_year"]),
        )
        if paragraph:
            paragraphs.append(paragraph)

    if saw_null:
        paragraphs.append(NULL_NOTE)

    text = "\n\n".join(paragraphs)
    return CompanySummary(paragraphs=paragraphs, text=text)
