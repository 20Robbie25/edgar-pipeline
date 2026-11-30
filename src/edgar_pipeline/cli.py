"""Command-line interface for ingest, summaries, token hashing, and the API server."""

from __future__ import annotations

import argparse
import json
import sys

from edgar_pipeline.config import get_settings
from edgar_pipeline.logging_utils import configure_logging
from edgar_pipeline.security import generate_token, normalize_ticker, sha256_hex
from edgar_pipeline.summary import DEFAULT_YEARS, MAX_YEARS, MIN_YEARS


def _cmd_ingest(args: argparse.Namespace) -> int:
    from edgar_pipeline.ingest import run_ingest
    from edgar_pipeline.sec_client import SecClient
    from edgar_pipeline.store import Store

    settings = get_settings()
    configure_logging(settings.log_level)
    tickers = [t.strip() for t in args.tickers.split(",") if t.strip()] if args.tickers else None
    with Store(settings.database_path) as store, SecClient(settings) as client:
        result = run_ingest(settings, store, client, tickers=tickers)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] in {"success", "partial"} else 1


def _cmd_hash_token(args: argparse.Namespace) -> int:
    token = args.token or generate_token()
    digest = sha256_hex(token)
    if args.token:
        # Do not echo a user-supplied token back to the terminal.
        print(f"EDGAR_API_TOKEN_SHA256={digest}")
    else:
        print("Generated a new token. Store the raw value in a secret manager or a local .env file.")
        print(f"EDGAR_API_TOKEN={token}")
        print(f"EDGAR_API_TOKEN_SHA256={digest}")
    return 0


def _bounded_years(value: str) -> int:
    try:
        years = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("years must be an integer") from exc
    if years < MIN_YEARS or years > MAX_YEARS:
        raise argparse.ArgumentTypeError(f"years must be between {MIN_YEARS} and {MAX_YEARS}")
    return years


def _cmd_summarize(args: argparse.Namespace) -> int:
    from edgar_pipeline.store import Store
    from edgar_pipeline.summary import summarize_company

    settings = get_settings()
    configure_logging(settings.log_level)
    try:
        ticker = normalize_ticker(args.ticker)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2

    with Store(settings.database_path) as store:
        company = store.get_company(ticker)
        if company is None:
            print(
                f"No data for {ticker} in {settings.database_path}. "
                f"Run `edgar-pipeline ingest --tickers {ticker}` first.",
                file=sys.stderr,
            )
            return 1
        ratios = store.list_ratios(company["cik"])
        facts = store.list_facts(company["cik"])
        if not ratios:
            print(
                f"No ratio data for {ticker} in {settings.database_path}. "
                f"Run `edgar-pipeline ingest --tickers {ticker}` first.",
                file=sys.stderr,
            )
            return 1
        result = summarize_company(company["name"], ratios, facts=facts, years=args.years)
    print(result.text)
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    settings = get_settings()
    if not settings.token_sha256:
        print("Refusing to start: set EDGAR_API_TOKEN or EDGAR_API_TOKEN_SHA256.", file=sys.stderr)
        return 2
    uvicorn.run(
        "edgar_pipeline.api:get_app",
        factory=True,
        host=args.host,
        port=args.port,
        log_level=settings.log_level.lower(),
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="edgar-pipeline", description="SEC EDGAR filings pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", help="Fetch SEC data for configured tickers into SQLite")
    ingest.add_argument("--tickers", help="Comma-separated tickers (overrides config/tickers.yaml)")
    ingest.set_defaults(func=_cmd_ingest)

    hashed = sub.add_parser("hash-token", help="Generate a token or print the SHA-256 of one")
    hashed.add_argument("--token", help="Existing token to hash. If omitted, a new token is generated.")
    hashed.set_defaults(func=_cmd_hash_token)

    summarize = sub.add_parser("summarize", help="Print a plain-English summary of stored ratios")
    summarize.add_argument("ticker", help="Ticker symbol already ingested into the local database")
    summarize.add_argument(
        "--years",
        type=_bounded_years,
        default=DEFAULT_YEARS,
        help=f"Latest fiscal years to include ({MIN_YEARS}-{MAX_YEARS}, default {DEFAULT_YEARS})",
    )
    summarize.set_defaults(func=_cmd_summarize)

    serve = sub.add_parser("serve", help="Run the token-protected read API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(func=_cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
