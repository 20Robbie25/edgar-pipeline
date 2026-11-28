from edgar_pipeline.ratios import compute_annual_ratios


def test_computes_margin_leverage_and_growth() -> None:
    facts = {
        "Revenue": {2023: 100.0, 2024: 110.0},
        "NetIncome": {2023: 10.0, 2024: 22.0},
        "Assets": {2023: 200.0, 2024: 200.0},
        "Liabilities": {2023: 50.0, 2024: 80.0},
    }
    rows = {row["fiscal_year"]: row for row in compute_annual_ratios(facts)}
    assert rows[2024]["net_margin"] == 0.2
    assert rows[2024]["debt_to_assets"] == 0.4
    assert abs(rows[2024]["yoy_revenue_growth"] - 0.1) < 1e-12
    assert rows[2023]["yoy_revenue_growth"] is None


def test_missing_or_zero_denominator_is_null() -> None:
    facts = {"Revenue": {2024: 0.0}, "NetIncome": {2024: 5.0}}
    row = compute_annual_ratios(facts)[0]
    assert row["net_margin"] is None
    assert row["debt_to_assets"] is None
    assert row["yoy_revenue_growth"] is None
