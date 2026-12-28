-- What was each company's best year for net margin?
WITH ranked AS (
    SELECT
        c.ticker,
        r.fiscal_year,
        ROUND(r.net_margin * 100, 1) AS net_margin_pct,
        ROW_NUMBER() OVER (
            PARTITION BY r.cik
            ORDER BY r.net_margin DESC
        ) AS rn
    FROM financial_ratios r
    JOIN companies c ON c.cik = r.cik
    WHERE r.net_margin IS NOT NULL
)
SELECT ticker, fiscal_year, net_margin_pct
FROM ranked
WHERE rn = 1;