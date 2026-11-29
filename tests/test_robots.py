"""Tests for RFC 9309 robots.txt checking, caching, and policies."""

import httpx
import pytest

from web_fetcher.robots import RobotsCache


@pytest.mark.asyncio
async def test_robots_allowed_and_disallowed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            content = "User-agent: *\nDisallow: /private/\nDisallow: /admin\n"
            return httpx.Response(200, text=content, request=request)
        return httpx.Response(404, request=request)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        cache = RobotsCache(client, "AnayBot/0.1")

        assert await cache.allowed("https://example.com/public/page") is True
        assert await cache.allowed("https://example.com/private/secret") is False
        assert await cache.allowed("https://example.com/admin") is False


@pytest.mark.asyncio
async def test_robots_404_allows_all() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, request=request)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        cache = RobotsCache(client, "AnayBot/0.1")
        assert await cache.allowed("https://example.com/anything") is True


@pytest.mark.asyncio
async def test_robots_500_disallows_all() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, request=request)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        cache = RobotsCache(client, "AnayBot/0.1")
        # RFC 9309 section 2.3.1.5: 5xx server error -> disallow
        assert await cache.allowed("https://example.com/page") is False


@pytest.mark.asyncio
async def test_robots_network_error_disallows_all() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Failed to connect", request=request)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        cache = RobotsCache(client, "AnayBot/0.1")
        # RFC 9309 section 2.3.1.5: network error -> disallow
        assert await cache.allowed("https://example.com/page") is False


@pytest.mark.asyncio
async def test_robots_redirect_followed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(
                301,
                headers={"Location": "https://example.com/real-robots.txt"},
                request=request,
            )
        if request.url.path == "/real-robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /blocked\n", request=request)
        return httpx.Response(404, request=request)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        cache = RobotsCache(client, "AnayBot/0.1")
        assert await cache.allowed("https://example.com/allowed") is True
        assert await cache.allowed("https://example.com/blocked") is False


@pytest.mark.asyncio
async def test_robots_cached_per_origin() -> None:
    fetch_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal fetch_count
        if request.url.path == "/robots.txt":
            fetch_count += 1
            return httpx.Response(200, text="User-agent: *\nDisallow: /no\n", request=request)
        return httpx.Response(200, request=request)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        cache = RobotsCache(client, "AnayBot/0.1")
        await cache.allowed("https://example.com/1")
        await cache.allowed("https://example.com/2")
        await cache.allowed("https://example.com/3")
        assert fetch_count == 1
