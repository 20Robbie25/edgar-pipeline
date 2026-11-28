from __future__ import annotations

import httpx
import pytest

from edgar_pipeline.sec_client import TICKER_MAP_URL, RateLimiter, SecClient, pad_cik
from tests.conftest import load_fixture


def test_pad_cik() -> None:
    assert pad_cik(320193) == "0000320193"
    assert pad_cik("0000320193") == "0000320193"


def test_rate_limiter_spacing() -> None:
    limiter = RateLimiter(max_per_second=100)
    import time

    start = time.monotonic()
    for _ in range(3):
        limiter.wait()
    elapsed = time.monotonic() - start
    # 3 waits, 2 gaps of 10ms each — allow generous CI jitter
    assert elapsed >= 0.015


def test_load_ticker_map_and_resolve(settings, monkeypatch) -> None:
    payload = load_fixture("ticker_map.json")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["User-Agent"] == settings.sec_user_agent
        assert str(request.url) == TICKER_MAP_URL
        return httpx.Response(200, json=payload)

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    with SecClient(settings, client=client) as sec:
        mapping = sec.load_ticker_map()
        assert mapping["AAPL"]["cik"] == "0000320193"
        assert sec.resolve_ticker("aapl")["name"] == "Apple Inc."
        with pytest.raises(KeyError):
            sec.resolve_ticker("ZZZZ")


def test_retries_on_429_then_succeeds(settings) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, json={"error": "slow down"})
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    # Avoid actually sleeping in tests
    import edgar_pipeline.sec_client as mod

    original_sleep = mod.time.sleep
    mod.time.sleep = lambda _s: None
    try:
        with SecClient(settings, client=client) as sec:
            assert sec.get_json("https://data.sec.gov/example") == {"ok": True}
            assert calls["n"] == 2
    finally:
        mod.time.sleep = original_sleep


def test_non_retryable_error_raises(settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "missing"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with SecClient(settings, client=client) as sec:
        with pytest.raises(httpx.HTTPStatusError):
            sec.get_json("https://data.sec.gov/missing")
