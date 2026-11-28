"""HTTP client for the SEC's free EDGAR APIs, with fair-access rate limiting and retries."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

import httpx

from edgar_pipeline.config import Settings
from edgar_pipeline.logging_utils import audit

logger = logging.getLogger(__name__)

TICKER_MAP_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
COMPANY_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


def pad_cik(cik: int | str) -> str:
    return str(cik).strip().zfill(10)


def _http_error_message(response: httpx.Response, url: str) -> str:
    detail = f"SEC request failed: {response.status_code} for {url}"
    body = response.text or ""
    lowered = body.lower()
    if response.status_code == 403 and "undeclared automated tool" in lowered:
        return (
            f"{detail}. The SEC rejected this User-Agent or source IP as an "
            "undeclared automated tool. Set SEC_USER_AGENT to a name plus contact "
            "email (no URL), and retry from a non-datacenter network if the header "
            "is already set."
        )
    if response.status_code == 403 and "rate threshold" in lowered:
        return (
            f"{detail}. The SEC rate-limit or IP threshold was exceeded. Wait and "
            "retry; keep traffic at or below 10 requests per second."
        )
    return detail


class RateLimiter:
    """Serialize requests so we stay at or below max_per_second (SEC cap is 10)."""

    def __init__(self, max_per_second: float) -> None:
        if max_per_second <= 0:
            raise ValueError("max_per_second must be positive")
        self.min_interval = 1.0 / max_per_second
        self._lock = threading.Lock()
        self._next_time = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            sleep_for = self._next_time - now
            if sleep_for > 0:
                time.sleep(sleep_for)
                now = time.monotonic()
            self._next_time = now + self.min_interval


class SecClient:
    """Thin wrapper around data.sec.gov and the ticker-to-CIK map."""

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        user_agent = settings.sec_user_agent.strip()
        if not user_agent:
            raise ValueError("SEC_USER_AGENT must be a non-empty descriptive string")
        self.settings = settings
        self._headers = {
            "User-Agent": user_agent,
            "Accept-Encoding": "gzip, deflate",
            "Accept": "application/json",
        }
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=settings.request_timeout_seconds,
            follow_redirects=True,
        )
        self._limiter = RateLimiter(settings.max_requests_per_second)
        self._ticker_map: dict[str, dict[str, str]] | None = None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> SecClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def get_json(self, url: str) -> Any:
        last_error: Exception | None = None
        attempts = self.settings.max_retries + 1
        for attempt in range(1, attempts + 1):
            self._limiter.wait()
            try:
                response = self._client.get(url, headers=self._headers)
            except httpx.HTTPError as exc:
                last_error = exc
                self._backoff(attempt, attempts, url, reason=str(exc))
                continue

            if response.status_code in RETRYABLE_STATUS:
                last_error = httpx.HTTPStatusError(
                    f"SEC returned {response.status_code}",
                    request=response.request,
                    response=response,
                )
                retry_after = response.headers.get("Retry-After")
                self._backoff(
                    attempt,
                    attempts,
                    url,
                    reason=f"status {response.status_code}",
                    retry_after=retry_after,
                )
                continue

            if response.status_code >= 400:
                raise httpx.HTTPStatusError(
                    _http_error_message(response, url),
                    request=response.request,
                    response=response,
                )
            return response.json()

        raise RuntimeError(f"SEC request failed after {attempts} attempts: {url}") from last_error

    def _backoff(
        self,
        attempt: int,
        attempts: int,
        url: str,
        reason: str,
        retry_after: str | None = None,
    ) -> None:
        if attempt >= attempts:
            return
        delay = 2 ** (attempt - 1)
        if retry_after:
            try:
                delay = max(delay, float(retry_after))
            except ValueError:
                pass
        audit(
            logger,
            "sec_retry",
            url=url,
            attempt=attempt,
            reason=reason,
            sleep_seconds=delay,
        )
        time.sleep(delay)

    def load_ticker_map(self, force: bool = False) -> dict[str, dict[str, str]]:
        """Return {TICKER: {cik, ticker, name}} from the SEC company tickers file."""
        if self._ticker_map is not None and not force:
            return self._ticker_map
        raw = self.get_json(TICKER_MAP_URL)
        mapping: dict[str, dict[str, str]] = {}
        if isinstance(raw, dict):
            rows = raw.values()
        elif isinstance(raw, list):
            rows = raw
        else:
            raise ValueError("Unexpected ticker map format from SEC")
        for row in rows:
            ticker = str(row.get("ticker", "")).strip().upper()
            if not ticker:
                continue
            mapping[ticker] = {
                "cik": pad_cik(row["cik_str"]),
                "ticker": ticker,
                "name": str(row.get("title", "")).strip(),
            }
        self._ticker_map = mapping
        return mapping

    def resolve_ticker(self, ticker: str) -> dict[str, str]:
        ticker = ticker.strip().upper()
        mapping = self.load_ticker_map()
        if ticker not in mapping:
            raise KeyError(f"Ticker not found in SEC company map: {ticker}")
        return mapping[ticker]

    def fetch_submissions(self, cik: str) -> dict[str, Any]:
        return self.get_json(SUBMISSIONS_URL.format(cik=pad_cik(cik)))

    def fetch_company_facts(self, cik: str) -> dict[str, Any]:
        return self.get_json(COMPANY_FACTS_URL.format(cik=pad_cik(cik)))
