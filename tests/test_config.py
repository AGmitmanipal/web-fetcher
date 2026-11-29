"""Tests for FetchConfig validation and defaults."""

from typing import Any

import pytest

from web_fetcher.config import DEFAULT_USER_AGENT, FetchConfig


def test_default_config_valid() -> None:
    cfg = FetchConfig()
    assert cfg.concurrency == 10
    assert cfg.per_host_rps == 10.0
    assert cfg.timeout_s == 10.0
    assert cfg.max_attempts == 4
    assert cfg.backoff_base_s == 0.5
    assert cfg.backoff_cap_s == 8.0
    assert cfg.max_retry_after_s == 60.0
    assert cfg.max_redirects == 10
    assert cfg.respect_robots is True
    assert cfg.user_agent == DEFAULT_USER_AGENT
    assert cfg.allow_private_ips is False


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"concurrency": 0}, "concurrency must be >= 1"),
        ({"per_host_rps": -1.0}, "per_host_rps must be >= 0"),
        ({"timeout_s": 0.0}, "timeout_s must be > 0"),
        ({"timeout_s": -2.0}, "timeout_s must be > 0"),
        ({"max_attempts": 0}, "max_attempts must be >= 1"),
        ({"backoff_base_s": 0.0}, "backoff_base_s must be > 0"),
        ({"backoff_base_s": 5.0, "backoff_cap_s": 2.0}, "backoff_cap_s .* cannot be less"),
        ({"max_retry_after_s": -1.0}, "max_retry_after_s must be >= 0"),
        ({"max_redirects": -1}, "max_redirects must be >= 0"),
        ({"max_response_bytes": 500}, "max_response_bytes must be >= 1024"),
        ({"clean_workers": -1}, "clean_workers must be >= 0"),
        ({"user_agent": "   "}, "user_agent must not be empty"),
    ],
)
def test_invalid_config_raises(kwargs: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        FetchConfig(**kwargs)
