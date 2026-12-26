"""Structured, privacy-safe application logging for Sophia.

Only allowlisted metadata is emitted. Request bodies, headers, credentials,
phone numbers, transcripts, recordings and exception messages are never logged.
"""
from __future__ import annotations

import contextvars
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_ALLOWED_FIELDS = {
    "method", "route", "status_code", "duration_ms", "actor",
    "action", "outcome", "reason", "error_type", "attempts",
}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": record.getMessage()[:100],
            "request_id": request_id_var.get(),
        }
        fields = getattr(record, "event_fields", {})
        for key, value in fields.items():
            if key not in _ALLOWED_FIELDS:
                continue
            if isinstance(value, str):
                value = "".join(ch if ch >= " " and ch != "\x7f" else " " for ch in value)[:160]
            elif not isinstance(value, (int, float, bool)) and value is not None:
                continue
            payload[key] = value
        return json.dumps(payload, ensure_ascii=True, separators=(",", ":"))


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("sophia")
    logger.handlers.clear()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    # Avoid duplicate access logs; Sophia's middleware emits one safe access event.
    logging.getLogger("uvicorn.access").disabled = True


def new_request_id(value: str | None) -> str:
    return value if value and _REQUEST_ID.fullmatch(value) else uuid4().hex


def log_event(event: str, *, level: int = logging.INFO, **fields: Any) -> None:
    safe = {key: value for key, value in fields.items() if key in _ALLOWED_FIELDS}
    logging.getLogger("sophia").log(level, event, extra={"event_fields": safe})
