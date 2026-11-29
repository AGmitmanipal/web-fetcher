"""Retry strategies and delay policies: exponential backoff, jitter, and Retry-After."""

import random
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

# Status codes representing temporary failures that may succeed on retry
RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504})

# Network and protocol exceptions considered transient
RETRY_ERRORS = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)


def is_retryable(response: httpx.Response | None, error: Exception | None) -> bool:
    """Return True if the failure is temporary and safe to retry."""
    if error is not None:
        return isinstance(error, RETRY_ERRORS)
    return response is not None and response.status_code in RETRY_STATUSES


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """Parse a Retry-After header value into seconds.

    Supports both RFC 9110 formats:
    - Decimal integer/float seconds, e.g. "120"
    - HTTP-date string, e.g. "Wed, 21 Oct 2015 07:28:00 GMT"
    Returns None if missing or unparseable.
    """
    if not value or not value.strip():
        return None
    cleaned = value.strip()
    try:
        seconds = float(cleaned)
        return max(0.0, seconds)
    except ValueError:
        pass

    try:
        dt = parsedate_to_datetime(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        current = now if now is not None else datetime.now(UTC)
        diff = (dt - current).total_seconds()
        return max(0.0, diff)
    except Exception:
        return None


def is_retry_after_acceptable(retry_after: float | None, max_allowed: float) -> bool:
    """Check if the server's requested delay is within our configured threshold.

    If the server requests a delay longer than max_allowed, we should not retry
    earlier than requested, but instead abort retries to respect the server.
    """
    if retry_after is None:
        return True
    return retry_after <= max_allowed


def backoff_delay(
    attempt: int,
    base: float,
    cap: float,
    retry_after: float | None = None,
    rand: Callable[[], float] = random.random,
) -> float:
    """Calculate sleep time in seconds for attempt number `attempt` (1, 2, ...).

    If the server provided a valid Retry-After, we return it directly.
    Otherwise, we use exponential backoff with full jitter:
    sleep = rand() * min(cap, base * 2^(attempt - 1))
    """
    if retry_after is not None:
        return retry_after
    ceiling = min(cap, base * (2.0 ** max(0, attempt - 1)))
    return rand() * ceiling
