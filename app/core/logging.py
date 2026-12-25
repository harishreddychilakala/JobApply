"""Structured JSON logging configuration with credential redaction."""

import json
import logging
import re
import sys
from datetime import datetime, timezone
from typing import Any

_STANDARD_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)

_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(app_key=)[^&\s\"']+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(app_id=)[^&\s\"']+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(api_key=)[^&\s\"']+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"([?&]key=)[^&\s\"']+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(jooble\.org/api/)[^/?\s\"']+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(api\.telegram\.org/bot)[^/\s\"']+(/)", re.IGNORECASE), r"\1[REDACTED]\2"),
    (re.compile(r"(api\.telegram\.org/file/bot)[^/\s\"']+(/)", re.IGNORECASE), r"\1[REDACTED]\2"),
    (re.compile(r"(telegram_bot_token=)[^&\s\"']+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(postgres(?:ql)?(?:\+\w+)?://[^:\s]+:)[^@\s]+(@)", re.IGNORECASE), r"\1[REDACTED]\2"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(Basic\s+)[A-Za-z0-9+/=]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"\bgsk_[A-Za-z0-9_-]{10,}\b"), "[REDACTED_GROQ_KEY]"),
    (re.compile(r"\bxai-[A-Za-z0-9_-]{10,}\b"), "[REDACTED_XAI_KEY]"),
    (re.compile(r"\bAIza[A-Za-z0-9_-]{15,}\b"), "[REDACTED_GEMINI_KEY]"),
    (re.compile(r"\bAQ\.[A-Za-z0-9_-]{15,}\b"), "[REDACTED_GEMINI_KEY]"),
]


def redact_sensitive_text(text: str) -> str:
    """Redact common API credentials, tokens, and database passwords from log text."""
    redacted = text
    for pattern, replacement in _REDACTION_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON objects with sensitive values redacted."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive_text(record.getMessage()),
        }

        for key, value in record.__dict__.items():
            if key not in _STANDARD_RECORD_ATTRS and not key.startswith("_"):
                if isinstance(value, str):
                    payload[key] = redact_sensitive_text(value)
                else:
                    payload[key] = value

        if record.exc_info:
            payload["exception"] = redact_sensitive_text(self.formatException(record.exc_info))

        return json.dumps(payload, default=str)


def configure_logging(log_level: str = "INFO") -> None:
    """Configure root and application loggers to emit redacted structured JSON logs."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(StructuredJsonFormatter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))

    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(logger_name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True

    # Prevent third-party HTTP clients from logging full URLs containing API keys/query secrets.
    for noisy_logger in ("httpx", "httpcore"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)
