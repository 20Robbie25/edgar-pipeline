"""Token-protected FastAPI read API over the local EDGAR SQLite store."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel

from edgar_pipeline.config import Settings, get_settings
from edgar_pipeline.logging_utils import audit, configure_logging
from edgar_pipeline.rate_limit import SlidingWindowLimiter
from edgar_pipeline.security import normalize_ticker, parse_bearer_token, tokens_match
from edgar_pipeline.store import Store
from edgar_pipeline.summary import DEFAULT_YEARS, MAX_YEARS, MIN_YEARS, summarize_company

logger = logging.getLogger(__name__)


class CompanyOut(BaseModel):
    cik: str
    ticker: str
    name: str
    exchange: str | None = None
    updated_at: str


class FilingOut(BaseModel):
    accession_number: str
    form: str
    filing_date: str
    report_date: str | None = None
    primary_document: str | None = None
    accepted_at: str | None = None


class FactOut(BaseModel):
    concept: str
    fiscal_year: int
    fiscal_period: str
    end_date: str
    value: float
    unit: str
    form: str | None = None
    filed_date: str | None = None


class RatioOut(BaseModel):
    fiscal_year: int
    net_margin: float | None = None
    debt_to_assets: float | None = None
    yoy_revenue_growth: float | None = None
    computed_at: str


class SummaryOut(BaseModel):
    ticker: str
    name: str
    years: int
    summary: list[str]


def create_app(
    settings: Settings | None = None,
    store: Store | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    own_store = store is None
    store = store or Store(settings.database_path)
    limiter = SlidingWindowLimiter(settings.api_rate_limit_per_minute, window_seconds=60.0)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        if own_store:
            store.close()

    app = FastAPI(
        title="EDGAR Pipeline API",
        description="Read-only access to locally ingested SEC EDGAR facts and filings.",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.store = store
    app.state.limiter = limiter

    @app.middleware("http")
    async def audit_and_rate_limit(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        request.state.request_id = request_id
        request.state.authorized = False
        start = time.perf_counter()

        public_paths = {"/health", "/docs", "/openapi.json", "/redoc"}
        if request.url.path not in public_paths:
            client_key = request.client.host if request.client else "unknown"
            allowed, remaining, retry_after = limiter.allow(client_key)
            if not allowed:
                audit(
                    logger,
                    "api_rate_limited",
                    request_id=request_id,
                    method=request.method,
                    path=request.url.path,
                    client_ip=client_key,
                )
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded"},
                    headers={
                        "Retry-After": str(retry_after),
                        "X-Request-ID": request_id,
                        "X-RateLimit-Remaining": "0",
                    },
                )
            request.state.rate_remaining = remaining
        else:
            request.state.rate_remaining = None

        response = await call_next(request)
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        if request.state.rate_remaining is not None:
            response.headers["X-RateLimit-Remaining"] = str(request.state.rate_remaining)
        audit(
            logger,
            "api_request",
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            duration_ms=duration_ms,
            client_ip=request.client.host if request.client else None,
            authorized=bool(getattr(request.state, "authorized", False)),
        )
        return response

    def require_token(request: Request) -> None:
        expected = request.app.state.settings.token_sha256
        if not expected:
            raise HTTPException(status_code=503, detail="API token is not configured")
        provided = parse_bearer_token(request.headers.get("Authorization"))
        if not tokens_match(provided or "", expected):
            request.state.authorized = False
            raise HTTPException(status_code=401, detail="Invalid or missing bearer token")
        request.state.authorized = True

    def _company_or_404(ticker: str) -> dict[str, Any]:
        try:
            ticker = normalize_ticker(ticker)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        company = store.get_company(ticker)
        if company is None:
            raise HTTPException(status_code=404, detail=f"Unknown ticker: {ticker}")
        return company

    def _wants_plain_text(request: Request) -> bool:
        accept = request.headers.get("accept") or ""
        parts = [part.strip().split(";", 1)[0].strip().lower() for part in accept.split(",") if part.strip()]
        if "text/plain" not in parts:
            return False
        if "application/json" in parts:
            return parts.index("text/plain") < parts.index("application/json")
        return True


    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/companies", response_model=list[CompanyOut], dependencies=[Depends(require_token)])
    def list_companies() -> list[dict[str, Any]]:
        return store.list_companies()

    @app.get("/companies/{ticker}", response_model=CompanyOut, dependencies=[Depends(require_token)])
    def get_company(ticker: str) -> dict[str, Any]:
        return _company_or_404(ticker)

    @app.get(
        "/companies/{ticker}/filings",
        response_model=list[FilingOut],
        dependencies=[Depends(require_token)],
    )
    def get_filings(
        ticker: str,
        limit: int = Query(default=25, ge=1, le=100),
    ) -> list[dict[str, Any]]:
        company = _company_or_404(ticker)
        return store.list_filings(company["cik"], limit=limit)

    @app.get(
        "/companies/{ticker}/facts",
        response_model=list[FactOut],
        dependencies=[Depends(require_token)],
    )
    def get_facts(ticker: str) -> list[dict[str, Any]]:
        company = _company_or_404(ticker)
        return store.list_facts(company["cik"])


    @app.get(
        "/companies/{ticker}/ratios",
        response_model=list[RatioOut],
        dependencies=[Depends(require_token)],
    )
    def get_ratios(ticker: str) -> list[dict[str, Any]]:
        company = _company_or_404(ticker)
        return store.list_ratios(company["cik"])

    @app.get(
        "/companies/{ticker}/summary",
        response_model=SummaryOut,
        dependencies=[Depends(require_token)],
        responses={200: {"content": {"application/json": {}, "text/plain": {}}}},
    )
    def get_summary(
        request: Request,
        ticker: str,
        years: int = Query(default=DEFAULT_YEARS, ge=MIN_YEARS, le=MAX_YEARS),
    ) -> SummaryOut | PlainTextResponse:
        company = _company_or_404(ticker)
        result = summarize_company(
            company["name"],
            store.list_ratios(company["cik"]),
            facts=store.list_facts(company["cik"]),
            years=years,
        )
        if _wants_plain_text(request):
            return PlainTextResponse(result.text)
        return SummaryOut(
            ticker=company["ticker"],
            name=company["name"],
            years=years,
            summary=result.paragraphs,
        )

    return app


def get_app() -> FastAPI:
    return create_app()
