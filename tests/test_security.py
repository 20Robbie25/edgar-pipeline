from edgar_pipeline.security import (
    generate_token,
    normalize_ticker,
    parse_bearer_token,
    sha256_hex,
    tokens_match,
)


def test_tokens_match_accepts_correct_token() -> None:
    token = "correct-horse-battery"
    assert tokens_match(token, sha256_hex(token)) is True


def test_tokens_match_rejects_wrong_and_empty() -> None:
    expected = sha256_hex("correct-horse-battery")
    assert tokens_match("wrong-token", expected) is False
    assert tokens_match("", expected) is False
    assert tokens_match("correct-horse-battery", "") is False


def test_generate_token_is_unique() -> None:
    assert generate_token() != generate_token()


def test_normalize_ticker() -> None:
    assert normalize_ticker(" aapl ") == "AAPL"


def test_normalize_ticker_rejects_bad_input() -> None:
    import pytest

    with pytest.raises(ValueError):
        normalize_ticker("AAPL;DROP TABLE")
    with pytest.raises(ValueError):
        normalize_ticker("")
    with pytest.raises(ValueError):
        normalize_ticker("../etc")


def test_parse_bearer_token() -> None:
    assert parse_bearer_token("Bearer abc.123") == "abc.123"
    assert parse_bearer_token("bearer abc.123") == "abc.123"
    assert parse_bearer_token("Basic abc") is None
    assert parse_bearer_token(None) is None
    assert parse_bearer_token("Bearer") is None
