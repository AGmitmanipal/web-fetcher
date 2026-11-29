"""Comprehensive integration and unit tests for Fetcher."""

import httpx
import pytest

from web_fetcher.config import FetchConfig
from web_fetcher.fetch import Fetcher
from web_fetcher.models import Status


@pytest.mark.asyncio
async def test_fetch_one_html_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html; charset=utf-8"},
            text=(
                "<html><head><title>Success</title></head>"
                "<body><main><p>Hello World</p></main></body></html>"
            ),
            request=request,
        )

    transport = httpx.MockTransport(handler)
    config = FetchConfig(concurrency=2, respect_robots=True)
    async with Fetcher(config, transport=transport) as fetcher:
        page = await fetcher.fetch_one("https://example.com/test")
        assert page.status == Status.OK
        assert page.title == "Success"
        assert page.text == "Hello World"
        assert page.word_count == 2
        assert page.http_status == 200
        assert page.attempts == 1


@pytest.mark.asyncio
async def test_fetch_one_non_html() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        return httpx.Response(
            200,
            headers={"Content-Type": "application/json"},
            text='{"message": "not html"}',
            request=request,
        )

    transport = httpx.MockTransport(handler)
    async with Fetcher(FetchConfig(), transport=transport) as fetcher:
        page = await fetcher.fetch_one("https://example.com/api")
        assert page.status == Status.NOT_HTML
        assert page.http_status == 200
        assert page.title is None
        assert page.text is None


@pytest.mark.asyncio
async def test_fetch_one_http_error_non_retryable() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        attempts += 1
        return httpx.Response(404, text="Not Found", request=request)

    transport = httpx.MockTransport(handler)
    async with Fetcher(FetchConfig(max_attempts=3), transport=transport) as fetcher:
        page = await fetcher.fetch_one("https://example.com/missing")
        assert page.status == Status.HTTP_ERROR
        assert page.http_status == 404
        assert page.attempts == 1  # 404 is not retryable
        assert attempts == 1


@pytest.mark.asyncio
async def test_fetch_one_transient_retry_success() -> None:
    attempts = 0
    slept = []

    async def mock_sleep(duration: float) -> None:
        slept.append(duration)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        attempts += 1
        if attempts < 3:
            return httpx.Response(503, text="Unavailable", request=request)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            text="<html><head><title>Recovered</title></head><body><p>OK</p></body></html>",
            request=request,
        )

    transport = httpx.MockTransport(handler)
    # per_host_rps=0 disables rate limiter sleeps so slept only counts retry backoff
    config = FetchConfig(max_attempts=4, backoff_base_s=0.1, backoff_cap_s=1.0, per_host_rps=0.0)
    async with Fetcher(config, transport=transport, sleep=mock_sleep) as fetcher:
        page = await fetcher.fetch_one("https://example.com/flaky")
        assert page.status == Status.OK
        assert page.attempts == 3
        assert len(slept) == 2  # Slept twice before third attempt succeeded


@pytest.mark.asyncio
async def test_fetch_one_retry_after_exceeds_policy_aborts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        return httpx.Response(
            429,
            headers={"Retry-After": "300"},  # Server asks for 300s
            request=request,
        )

    transport = httpx.MockTransport(handler)
    # Policy cap is 60s, so 300s exceeds max_retry_after_s
    config = FetchConfig(max_attempts=3, max_retry_after_s=60.0)
    async with Fetcher(config, transport=transport) as fetcher:
        page = await fetcher.fetch_one("https://example.com/rate-limited")
        assert page.status == Status.RETRY_LIMIT
        assert page.attempts == 1  # Did not hammer server, stopped retrying


@pytest.mark.asyncio
async def test_fetch_one_response_too_large() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        return httpx.Response(
            200,
            headers={"Content-Length": "20000000"},  # 20MB
            content=b"x" * 2000,
            request=request,
        )

    transport = httpx.MockTransport(handler)
    config = FetchConfig(max_response_bytes=1024 * 1024)  # 1MB limit
    async with Fetcher(config, transport=transport) as fetcher:
        page = await fetcher.fetch_one("https://example.com/big-file")
        assert page.status == Status.TOO_LARGE


@pytest.mark.asyncio
async def test_fetch_one_redirect_with_destination_robots_check() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        if "/robots.txt" in url_str:
            if "target.org" in url_str:
                return httpx.Response(
                    200, text="User-agent: *\nDisallow: /blocked\n", request=request
                )
            return httpx.Response(404, request=request)
        if url_str == "https://source.com/go":
            return httpx.Response(
                302, headers={"Location": "https://target.org/blocked"}, request=request
            )
        return httpx.Response(200, text="<html><body>content</body></html>", request=request)

    transport = httpx.MockTransport(handler)
    config = FetchConfig(respect_robots=True)
    async with Fetcher(config, transport=transport) as fetcher:
        page = await fetcher.fetch_one("https://source.com/go")
        # Target host robots disallows /blocked -> should be blocked!
        assert page.status == Status.BLOCKED
        assert page.final_url == "https://target.org/blocked"
        assert page.redirect_count == 1


@pytest.mark.asyncio
async def test_fetch_one_redirect_loop() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        # Infinite redirect loop
        return httpx.Response(
            302, headers={"Location": "https://example.com/loop"}, request=request
        )

    transport = httpx.MockTransport(handler)
    config = FetchConfig(max_redirects=3)
    async with Fetcher(config, transport=transport) as fetcher:
        page = await fetcher.fetch_one("https://example.com/loop")
        assert page.status == Status.REDIRECT_LOOP
        assert page.redirect_count > 3


@pytest.mark.asyncio
async def test_fetch_one_private_ip_blocked() -> None:
    transport = httpx.MockTransport(lambda req: httpx.Response(404, request=req))
    config = FetchConfig(allow_private_ips=False)
    async with Fetcher(config, transport=transport) as fetcher:
        page = await fetcher.fetch_one("http://127.0.0.1:8080/secret")
        assert page.status == Status.BLOCKED
        assert "private/loopback" in str(page.error)

        page_local = await fetcher.fetch_one("http://localhost:3000")
        assert page_local.status == Status.BLOCKED


@pytest.mark.asyncio
async def test_fetch_many_bounded_worker_queue() -> None:
    urls = [f"https://example.com/page/{i}" for i in range(10)]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            text=(
                f"<html><head><title>Page {request.url.path}</title></head>"
                "<body><p>Content</p></body></html>"
            ),
            request=request,
        )

    transport = httpx.MockTransport(handler)
    config = FetchConfig(concurrency=3, per_host_rps=0.0)
    results = []
    async with Fetcher(config, transport=transport) as fetcher:
        async for p in fetcher.fetch_many(urls):
            results.append(p)

    assert len(results) == 10
    assert all(p.status == Status.OK for p in results)


@pytest.mark.asyncio
async def test_fetch_many_early_cancellation_cleanup() -> None:
    urls = [f"https://example.com/page/{i}" for i in range(20)]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, request=request)

    transport = httpx.MockTransport(handler)
    config = FetchConfig(concurrency=3, per_host_rps=0.0)
    collected = []
    async with Fetcher(config, transport=transport) as fetcher:
        gen = fetcher.fetch_many(urls)
        try:
            async for p in gen:
                collected.append(p)
                if len(collected) == 2:
                    break  # Interrupt early
        finally:
            await gen.aclose()
    assert len(collected) == 2
