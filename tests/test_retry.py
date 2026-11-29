"""Tests for retry classification, backoff calculation, and Retry-After parsing."""

from datetime import UTC, datetime

import httpx

from web_fetcher.retry import (
    backoff_delay,
    is_retry_after_acceptable,
    is_retryable,
    parse_retry_after,
)


def test_is_retryable_status_codes() -> None:
    req = httpx.Request("GET", "https://example.com")
    # Retryable statuses
    for code in (408, 429, 500, 502, 503, 504):
        resp = httpx.Response(code, request=req)
        assert is_retryable(resp, None) is True

    # Non-retryable statuses
    for code in (200, 301, 400, 401, 403, 404, 405, 501, 505):
        resp = httpx.Response(code, request=req)
        assert is_retryable(resp, None) is False


def test_is_retryable_exceptions() -> None:
    req = httpx.Request("GET", "https://example.com")
    assert is_retryable(None, httpx.ConnectTimeout("timeout", request=req)) is True
    assert is_retryable(None, httpx.ReadTimeout("timeout", request=req)) is True
    assert is_retryable(None, httpx.NetworkError("network down", request=req)) is True
    assert is_retryable(None, httpx.RemoteProtocolError("bad protocol", request=req)) is True
    assert is_retryable(None, ValueError("not an http error")) is False


def test_parse_retry_after_seconds() -> None:
    assert parse_retry_after(None) is None
    assert parse_retry_after("") is None
    assert parse_retry_after("invalid") is None
    assert parse_retry_after("10") == 10.0
    assert parse_retry_after(" 120.5 ") == 120.5
    assert parse_retry_after("-5") == 0.0


def test_parse_retry_after_http_date() -> None:
    # Target date: 2026-11-29 12:00:30 UTC
    http_date = "Sun, 29 Nov 2026 12:00:30 GMT"
    now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)
    parsed = parse_retry_after(http_date, now=now)
    assert parsed == 30.0

    # Past date
    past_now = datetime(2026, 11, 29, 12, 1, 0, tzinfo=UTC)
    assert parse_retry_after(http_date, now=past_now) == 0.0


def test_is_retry_after_acceptable() -> None:
    assert is_retry_after_acceptable(None, 60.0) is True
    assert is_retry_after_acceptable(30.0, 60.0) is True
    assert is_retry_after_acceptable(60.0, 60.0) is True
    assert is_retry_after_acceptable(60.1, 60.0) is False


def test_backoff_delay_exponential_with_jitter() -> None:
    # rand = 1.0 -> returns full ceiling
    assert backoff_delay(1, base=0.5, cap=8.0, rand=lambda: 1.0) == 0.5
    assert backoff_delay(2, base=0.5, cap=8.0, rand=lambda: 1.0) == 1.0
    assert backoff_delay(3, base=0.5, cap=8.0, rand=lambda: 1.0) == 2.0
    assert backoff_delay(4, base=0.5, cap=8.0, rand=lambda: 1.0) == 4.0
    assert backoff_delay(5, base=0.5, cap=8.0, rand=lambda: 1.0) == 8.0
    assert backoff_delay(6, base=0.5, cap=8.0, rand=lambda: 1.0) == 8.0  # capped

    # rand = 0.5 -> returns half of ceiling
    assert backoff_delay(3, base=0.5, cap=8.0, rand=lambda: 0.5) == 1.0

    # retry_after overrides exponential calculation
    assert backoff_delay(1, base=0.5, cap=8.0, retry_after=12.0) == 12.0
