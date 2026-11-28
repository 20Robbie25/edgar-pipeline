"""Token hashing, constant-time comparison, and request input validation."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets

TICKER_RE = re.compile(r"^[A-Z]{1,5}(?:[.-][A-Z]{1,2})?$")


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_token(nbytes: int = 32) -> str:
    """Generate a URL-safe random token for local setup."""
    return secrets.token_urlsafe(nbytes)


def tokens_match(provided_token: str, expected_sha256: str) -> bool:
    """Return True if sha256(provided_token) equals expected_sha256, in constant time."""
    if not provided_token or not expected_sha256:
        # Still run a compare so timing does not leak "missing token" vs "bad token"
        dummy = sha256_hex("invalid")
        hmac.compare_digest(dummy, dummy)
        return False
    provided = sha256_hex(provided_token)
    expected = expected_sha256.strip().lower()
    if len(provided) != len(expected):
        hmac.compare_digest(provided, provided)
        return False
    return hmac.compare_digest(provided, expected)


def normalize_ticker(ticker: str) -> str:
    if ticker is None:
        raise ValueError("ticker is required")
    cleaned = ticker.strip().upper()
    if not TICKER_RE.match(cleaned):
        raise ValueError(f"invalid ticker: {ticker!r}")
    return cleaned


def parse_bearer_token(authorization_header: str | None) -> str | None:
    if not authorization_header:
        return None
    scheme, _, remainder = authorization_header.partition(" ")
    if scheme.lower() != "bearer" or not remainder.strip():
        return None
    return remainder.strip()
