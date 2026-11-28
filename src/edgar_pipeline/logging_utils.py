"""Structured JSON audit logging. Secret-like fields are redacted."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

REDACT_KEYS = re.compile(
    r"(token|secret|password|passwd|authorization|api[_-]?key|user[_-]?agent_email)",
    re.IGNORECASE,
)
REDACTED = "***"


def _scrub(value: Any, key: str | None = None) -> Any:
    if key and REDACT_KEYS.search(key):
        return REDACTED
    if isinstance(value, dict):
        return {k: _scrub(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


class JsonFormatter(logging.Formatter):
    """Emit one JSON object per log line for audit trails."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": getattr(record, "event", record.getMessage()),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        reserved = {
            "name",
            "msg",
            "args",
            "levelname",
            "levelno",
            "pathname",
            "filename",
            "module",
            "exc_info",
            "exc_text",
            "stack_info",
            "lineno",
            "funcName",
            "created",
            "msecs",
            "relativeCreated",
            "thread",
            "threadName",
            "processName",
            "process",
            "taskName",
            "message",
            "event",
        }
        extras = {k: v for k, v in record.__dict__.items() if k not in reserved}
        if extras:
            payload.update(extras)
        return json.dumps(_scrub(payload), default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())


def audit(logger: logging.Logger, event: str, **fields: Any) -> None:
    """Write a structured audit event (no secrets — fields are scrubbed)."""
    logger.info(event, extra={"event": event, **_scrub(fields)})
