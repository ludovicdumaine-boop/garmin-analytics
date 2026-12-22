"""Unit tests for the common logging utilities."""
from __future__ import annotations

from garmin_analytics_common.logging import truncate_for_log


def test_truncate_short_value_not_truncated() -> None:
    result = truncate_for_log("hello world")
    assert result["value"] == "hello world"
    assert result["truncated"] is False


def test_truncate_long_value_is_truncated() -> None:
    long_string = "x" * 300
    result = truncate_for_log(long_string, max_chars=200)
    assert len(result["value"]) == 200
    assert result["truncated"] is True


def test_truncate_exactly_at_limit() -> None:
    exact = "y" * 200
    result = truncate_for_log(exact, max_chars=200)
    assert result["truncated"] is False
    assert len(result["value"]) == 200


def test_truncate_non_string_value() -> None:
    result = truncate_for_log({"key": "value"}, max_chars=200)
    assert isinstance(result["value"], str)
    assert result["truncated"] is False
