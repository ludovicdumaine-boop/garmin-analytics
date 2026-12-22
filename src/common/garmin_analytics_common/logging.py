"""Structured logging configuration using structlog.

Call `configure_logging()` once at Lambda/app cold-start.  Everywhere else,
use `get_logger(__name__)` to obtain a bound logger.

Logging rules (from coding-standards §7):
- Every entry includes: timestamp, level, module, event.
- Lambda handlers add: aws_request_id, function_name, run_id.
- Never log credentials, tokens, raw PII, or full Garmin API responses.
- Garmin response bodies may be logged truncated to 200 chars with truncated=True.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog


def configure_logging(log_level: str = "INFO") -> None:
    """Configure structlog for JSON output to stdout.

    Call once per Lambda cold-start or application startup.

    Args:
        log_level: One of DEBUG, INFO, WARNING, ERROR, CRITICAL.
    """
    log_level_int = getattr(logging, log_level.upper(), logging.INFO)

    # Redirect stdlib logging through structlog so third-party libraries
    # (e.g. botocore) also emit structured JSON.
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=log_level_int,
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.UnicodeDecoder(),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(log_level_int),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.BoundLogger:
    """Return a bound structlog logger for the given module name.

    Args:
        name: Typically ``__name__`` of the calling module.

    Returns:
        A structlog BoundLogger instance.
    """
    return structlog.get_logger(name)  # type: ignore[return-value]


def truncate_for_log(value: Any, max_chars: int = 200) -> dict[str, Any]:
    """Safely truncate an arbitrary value to at most *max_chars* characters
    for use in log entries that must not contain full Garmin API responses.

    Returns a dict with ``value`` (truncated string) and ``truncated`` (bool).

    Args:
        value:     The value to truncate (will be str-converted).
        max_chars: Maximum number of characters to retain.
    """
    text = str(value)
    if len(text) <= max_chars:
        return {"value": text, "truncated": False}
    return {"value": text[:max_chars], "truncated": True}
