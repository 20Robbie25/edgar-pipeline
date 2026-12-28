"""Companies rename revenue labels mid-life; later labels must only fill gaps."""

from __future__ import annotations

from edgar_pipeline.ingest import CONCEPT_ALIASES, extract_annual_series


def _point(year: int, val: float) -> dict[str, object]:
    return {
        "start": f"{year}-01-01",
        "end": f"{year}-12-31",
        "val": val,
        "form": "10-K",
        "fp": "FY",
        "filed": f"{year + 1}-02-01",
    }


def _facts(blocks: dict[str, list[dict[str, object]]]) -> dict[str, object]:
    return {
        "facts": {
            "us-gaap": {
                name: {"units": {"USD": points}} for name, points in blocks.items()
            }
        }
    }


def test_later_label_fills_missing_years_only() -> None:
    first, second = CONCEPT_ALIASES["Revenue"][0], CONCEPT_ALIASES["Revenue"][1]
    facts = _facts(
        {
            # Old label stops after 2022; new label starts in 2022 and overlaps.
            second: [_point(2021, 10), _point(2022, 20)],
            first: [_point(2022, 999), _point(2023, 30), _point(2024, 40)],
        }
    )
    series = extract_annual_series(facts, CONCEPT_ALIASES["Revenue"])

    # Every year is present: the later label filled 2021 and 2022's gap-free tail.
    assert sorted(series) == [2021, 2022, 2023, 2024]
    # The earlier alias wins the overlapping year; 999 never overwrites 20.
    assert series[2022]["value"] == 999
    assert series[2021]["value"] == 10
    assert series[2023]["value"] == 30


def test_first_label_is_not_overwritten_by_any_later_label() -> None:
    aliases = CONCEPT_ALIASES["Revenue"]
    facts = _facts({name: [_point(2024, i)] for i, name in enumerate(aliases)})
    series = extract_annual_series(facts, aliases)
    assert series[2024]["value"] == 0.0


def test_gap_in_first_label_is_filled_not_dropped() -> None:
    first, second = CONCEPT_ALIASES["Revenue"][0], CONCEPT_ALIASES["Revenue"][1]
    facts = _facts({first: [_point(2020, 1)], second: [_point(2021, 2)]})
    series = extract_annual_series(facts, CONCEPT_ALIASES["Revenue"])
    assert {y: series[y]["value"] for y in series} == {2020: 1.0, 2021: 2.0}
