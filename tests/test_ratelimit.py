"""Tests for deterministic host rate limiting."""

import pytest

from web_fetcher.ratelimit import HostRateLimiter


@pytest.mark.asyncio
async def test_ratelimiter_spacing_same_host() -> None:
    current_time = 100.0
    slept_total = 0.0

    def mock_clock() -> float:
        return current_time

    async def mock_sleep(duration: float) -> None:
        nonlocal current_time, slept_total
        slept_total += duration
        current_time += duration

    # 2 requests per second -> 0.5s interval
    limiter = HostRateLimiter(rps=2.0, clock=mock_clock, sleep=mock_sleep)

    # First request: immediate
    await limiter.wait("example.com")
    assert slept_total == 0.0

    # Second request immediately after: must sleep 0.5s
    await limiter.wait("example.com")
    assert slept_total == 0.5

    # Third request immediately after: must sleep another 0.5s
    await limiter.wait("example.com")
    assert slept_total == 1.0


@pytest.mark.asyncio
async def test_ratelimiter_independent_hosts() -> None:
    current_time = 100.0
    slept_total = 0.0

    def mock_clock() -> float:
        return current_time

    async def mock_sleep(duration: float) -> None:
        nonlocal current_time, slept_total
        slept_total += duration
        current_time += duration

    limiter = HostRateLimiter(rps=1.0, clock=mock_clock, sleep=mock_sleep)

    # Request to host A
    await limiter.wait("alpha.com")
    assert slept_total == 0.0

    # Request to host B should not wait on host A
    await limiter.wait("beta.com")
    assert slept_total == 0.0


@pytest.mark.asyncio
async def test_ratelimiter_disabled_when_zero_rps() -> None:
    slept = False

    async def mock_sleep(duration: float) -> None:
        nonlocal slept
        slept = True

    limiter = HostRateLimiter(rps=0.0, sleep=mock_sleep)
    await limiter.wait("example.com")
    await limiter.wait("example.com")
    assert slept is False
