import json
import logging

from edgar_pipeline.logging_utils import JsonFormatter, audit


def test_json_formatter_redacts_secrets(caplog) -> None:
    logger = logging.getLogger("test.audit")
    record = logger.makeRecord(
        "test.audit",
        logging.INFO,
        __file__,
        1,
        "api_request",
        (),
        None,
    )
    record.event = "api_request"
    record.authorization = "Bearer super-secret"
    record.token = "super-secret"
    record.path = "/companies"
    formatted = JsonFormatter().format(record)
    payload = json.loads(formatted)
    assert payload["event"] == "api_request"
    assert payload["path"] == "/companies"
    assert payload["authorization"] == "***"
    assert payload["token"] == "***"
    assert "super-secret" not in formatted


def test_audit_helper_does_not_leak_token(caplog) -> None:
    logger = logging.getLogger("test.audit2")
    caplog.set_level(logging.INFO, logger="test.audit2")
    audit(logger, "ingest_start", tickers=["AAPL"], token="should-not-appear")
    assert "should-not-appear" not in caplog.text
