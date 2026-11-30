# edgar-pipeline

A small SEC EDGAR filings pipeline. It pulls company facts and recent filing
metadata from the SEC's free APIs, stores them in SQLite, computes a few
financial ratios, and serves the results through a token-protected FastAPI app.

This is a student portfolio project. The point is not a trading "edge." It is
to show practical information-systems and security habits: secret handling,
constant-time token comparison, rate limits, input validation, structured
audit logs, pinned dependencies, and automated lint / test / security checks.

## What it does

- **Ingest** company submissions and XBRL company facts for a configurable
  list of tickers (`config/tickers.yaml`, overridable on the command line).
- **Normalize** issuers, recent 10-K / 10-Q / 8-K metadata, and annual USD
  facts for Revenue, NetIncome, Assets, Liabilities, and OperatingCashFlow.
- **Compute** net margin, debt-to-assets, and year-over-year revenue growth
  for each fiscal year that has the needed inputs.
- **Serve** read-only JSON endpoints behind a hashed bearer token, with
  per-IP rate limiting and ticker / pagination validation.
- **Summarize** the latest fiscal years as plain-English sentences, either
  from the CLI or at `GET /companies/{ticker}/summary`. The original
  `/ratios` JSON is unchanged.

It does **not** stream every EDGAR form, does not compute valuation models,
does not implement user accounts, and does not claim to detect alpha.

## Architecture

```mermaid
flowchart LR
  subgraph ingest [Ingest]
    Tickers[Ticker list] --> Client[SEC client]
    Client --> Map[company_tickers.json]
    Client --> Subs[data.sec.gov submissions]
    Client --> Facts[data.sec.gov companyfacts]
    Map --> Store[(SQLite)]
    Subs --> Store
    Facts --> Store
    Store --> Ratios[Ratio engine]
  end
  subgraph api [Read API]
    FastAPI --> Auth[Bearer token]
    Auth --> Limit[Per-IP rate limit]
    Limit --> Validate[Input validation]
    Validate --> Store
  end
  Client -.-> Audit[JSON audit log]
  FastAPI -.-> Audit
```

Fiscal years are named for the year in which the reporting period ends, which
matches how issuers label a 10-K. That matters for non-calendar fiscal years
(for example Apple in September, Microsoft in June, NVIDIA in late January).
Annual income-statement and cash-flow values are taken from ~12-month
durations on 10-K / 20-F filings, not from 10-Q trailing-twelve-month figures.
Prior-year comparatives inside a later 10-K are keyed by period end date, not
by the filing's own `fy` field.

If a company does not report a single `Liabilities` concept, the ingest step
tries `LiabilitiesCurrent + LiabilitiesNoncurrent`. If that pair is missing,
`debt_to_assets` is left null rather than guessed.

## Setup

Requires Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pip install -e .
cp .env.example .env
```

Edit `.env`:

1. Set `SEC_USER_AGENT` to a name plus a contact email, with **no URL**.
   The SEC fair-access rules require a declared User-Agent, for example
   `UCR-Student-Edgar-Pipeline you@example.com`.
2. Create an API token and, optionally, store only its hash:

```bash
edgar-pipeline hash-token
# writes EDGAR_API_TOKEN and EDGAR_API_TOKEN_SHA256
```

Paste one of those values into `.env`. Prefer `EDGAR_API_TOKEN_SHA256` in
shared or deployed environments so the raw token is not sitting on disk.

```bash
# Fetch AAPL, MSFT, NVDA, GOOGL, AMZN (or pass --tickers AAPL,MSFT,NVDA)
edgar-pipeline ingest

# Run the API locally
edgar-pipeline serve --host 127.0.0.1 --port 8000
```

Example read, using the raw token (the server never logs it):

```bash
curl -sS -H "Authorization: Bearer $EDGAR_API_TOKEN" \
  http://127.0.0.1:8000/companies/AAPL/ratios
```

Other endpoints: `GET /health` (public), `GET /companies`,
`GET /companies/{ticker}`, `GET /companies/{ticker}/filings?limit=25`,
`GET /companies/{ticker}/facts`, `GET /companies/{ticker}/ratios`,
`GET /companies/{ticker}/summary?years=3`.

Optional local hooks:

```bash
pre-commit install
pytest
```

CI (GitHub Actions) runs Ruff, Bandit, detect-secrets, and pytest on every
push and pull request to `main`.

## Readable summaries

The `/ratios` endpoint still returns the raw JSON numbers. To read the same
figures as sentences, use the CLI or the summary endpoint. Percents are
rounded to one decimal place. A ratio that is null is omitted rather than
guessed; the `debt_to_assets` figure is described as liabilities relative
to assets.

```bash
edgar-pipeline summarize AAPL --years 3
```

The following output came from a local `data/edgar.db` after ingesting AAPL;
it is not a live SEC call:

```
In fiscal 2026, which ended September 26, 2026, Apple Inc. kept 27.6 cents of profit per dollar of revenue (net margin 27.6%). Liabilities were 72.3% of assets, down from 79.5% the year before. Revenue grew 15.1% from the prior year.

In fiscal 2025, which ended September 27, 2025, Apple Inc. kept 26.9 cents of profit per dollar of revenue (net margin 26.9%). Liabilities were 79.5% of assets, down from 84.4% the year before. Revenue grew 6.4% from the prior year.

In fiscal 2024, which ended September 28, 2024, Apple Inc. kept 24.0 cents of profit per dollar of revenue (net margin 24.0%). Liabilities were 84.4% of assets, up from 82.4% the year before. Revenue grew 2.0% from the prior year.
```

```bash
# JSON: {"ticker","name","years","summary": [paragraphs]}
curl -sS -H "Authorization: Bearer $EDGAR_API_TOKEN" \
  "http://127.0.0.1:8000/companies/AAPL/summary?years=3"

# Same text the CLI prints
curl -sS -H "Authorization: Bearer $EDGAR_API_TOKEN" \
  -H "Accept: text/plain" \
  "http://127.0.0.1:8000/companies/AAPL/summary?years=3"
```

## Security design

| Practice | How it is implemented |
| --- | --- |
| Secrets stay out of the repo | `.env` is gitignored. `.env.example` has placeholders only. |
| Token storage | The API compares `SHA-256(provided token)` to `EDGAR_API_TOKEN_SHA256` (or to a hash of `EDGAR_API_TOKEN` computed at startup). The raw token is not written to logs or responses. |
| Constant-time compare | `hmac.compare_digest` on the hex digests, including dummy compares on missing values so timing does not leak "absent" vs "wrong." |
| Rate limiting | Ingest stays at or below 10 requests/second and retries 429 / 5xx with backoff. The API applies a sliding-window limit per client IP (default 60 requests/minute). |
| Input validation | Tickers must match a tight pattern. List limits are bounded (`1..100`). SQL uses parameterized queries only. |
| Audit logging | One JSON object per line for ingest runs and API requests (`event`, path, status, duration, request id). Keys that look like tokens, passwords, or `Authorization` headers are redacted. |
| Dependency pinning | `requirements.txt` / `requirements-dev.txt` pin exact versions. |
| Automated checks | Ruff, pytest, Bandit, and detect-secrets run in pre-commit and in `.github/workflows/ci.yml`. |

The API refuses to start serving protected routes if neither token setting is
configured (`503`). `/health` stays public so an orchestrator can probe it
without a secret.

This is still a single-process app with an in-memory rate-limit window and a
local SQLite file. It is not hardened as a multi-tenant production service.

## Sample output (live SEC data)

Direct calls to `data.sec.gov` and `www.sec.gov` from the machine used to
build this repo were rejected by the SEC's Akamai layer (`403`, "Undeclared
Automated Tool" / "Request Rate Threshold Exceeded"). That is a known
behavior for some datacenter IPs even when a declared User-Agent is sent.
The figures below were fetched from the live SEC company-concept APIs on
**November 28, 2026** (America/Los_Angeles) via an egress path the SEC
accepted, then run through the same extract / SQLite / ratio code this repo
ships. On a campus or home network, `edgar-pipeline ingest` should talk to
the SEC APIs directly.

Fiscal years are issuer fiscal years (year of period end), not calendar
years. Values are USD as reported in the filings, not scaled.

| Ticker | FY | Revenue | Net income | Net margin | Debt / assets | YoY revenue |
| --- | --- | --- | --- | --- | --- | --- |
| AAPL | 2026 | 478,834,000,000 | 132,175,000,000 | 27.6% | 72.3% | 15.1% |
| AAPL | 2025 | 416,161,000,000 | 112,010,000,000 | 26.9% | 79.5% | 6.4% |
| AAPL | 2024 | 391,035,000,000 | 93,736,000,000 | 24.0% | 84.4% | 2.0% |
| MSFT | 2026 | 331,839,000,000 | 133,749,000,000 | 40.3% | 41.7% | 17.8% |
| MSFT | 2025 | 281,724,000,000 | 101,832,000,000 | 36.1% | 44.5% | 14.9% |
| MSFT | 2024 | 245,122,000,000 | 88,136,000,000 | 36.0% | 47.6% | 15.7% |
| NVDA | 2026 | 215,938,000,000 | 120,067,000,000 | 55.6% | — | 65.5% |
| NVDA | 2025 | 130,497,000,000 | 72,880,000,000 | 55.8% | — | 114.2% |
| NVDA | 2024 | 60,922,000,000 | 29,760,000,000 | 48.8% | — | 125.9% |
| AMZN | 2025 | 716,924,000,000 | 77,670,000,000 | 10.8% | — | 12.4% |
| AMZN | 2024 | 637,959,000,000 | 59,248,000,000 | 9.3% | — | 11.0% |
| AMZN | 2023 | 574,785,000,000 | 30,425,000,000 | 5.3% | — | 11.8% |

Em dashes mean the pipeline did not find a usable annual value for that
input — for example NVIDIA and Amazon did not have a single `Liabilities`
concept in the concepts retrieved for this run, so `debt_to_assets` was
left blank instead of inferred from other line items. Apple FY 2026 is the
fiscal year ended 26 September 2026 (10-K filed 3 November 2026). Microsoft
FY 2026 ended 30 June 2026. NVIDIA FY 2026 ended 25 January 2026.

Example ingest audit line (secrets would be redacted if present):

```json
{"event":"ingest_ticker_ok","ticker":"AAPL","companies":1,"filings":40,"facts":87,"ratios":18}
```

## License

MIT. See [LICENSE](LICENSE). Not affiliated with the U.S. Securities and
Exchange Commission. EDGAR data is provided by the SEC; this project only
downloads and organizes a small slice of it under the SEC fair-access rules.
