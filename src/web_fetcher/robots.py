"""robots.txt parser and cache according to RFC 9309 (Robots Exclusion Protocol)."""

import asyncio
from collections import defaultdict
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from web_fetcher.ratelimit import HostRateLimiter

DISALLOW_ALL = ["User-agent: *", "Disallow: /"]


class RobotsCache:
    """Fetches, parses, and caches robots.txt rules per origin.

    Conforms to RFC 9309:
    - 2xx: Parse rules and evaluate permissions for user-agent.
    - 3xx: Follow redirects up to 5 hops (RFC 9309 section 2.3.1.2).
    - 4xx (e.g. 404): No robots.txt, full access allowed (RFC 9309 section 2.3.1.4).
    - 5xx (Server Error): Disallow all access until error clears (RFC 9309 section 2.3.1.5).
    - Network / Timeout Error: Unreachable server, disallow all (RFC 9309 section 2.3.1.5).
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        user_agent: str,
        limiter: HostRateLimiter | None = None,
    ) -> None:
        self._client = client
        self._user_agent = user_agent
        self._limiter = limiter
        self._parsers: dict[str, RobotFileParser] = {}
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def allowed(self, url: str) -> bool:
        """Check whether `url` is allowed to be fetched under its origin's robots.txt."""
        parts = urlsplit(url)
        if not parts.scheme or not parts.netloc:
            return True  # Malformed or relative URL handled by fetcher URL validation
        origin = f"{parts.scheme}://{parts.netloc}"

        async with self._locks[origin]:
            if origin not in self._parsers:
                self._parsers[origin] = await self._load(origin)

        return self._parsers[origin].can_fetch(self._user_agent, url)

    async def _load(self, origin: str) -> RobotFileParser:
        parser = RobotFileParser()
        parts = urlsplit(origin)
        host = parts.netloc

        if self._limiter is not None:
            await self._limiter.wait(host)

        robots_url = f"{origin}/robots.txt"
        redirect_hops = 0
        max_hops = 5  # RFC 9309 section 2.3.1.2 limit

        while redirect_hops <= max_hops:
            try:
                response = await self._client.get(robots_url, follow_redirects=False)
            except httpx.HTTPError:
                # Network, DNS, or connect error -> RFC 9309 section 2.3.1.5: disallow all
                parser.parse(DISALLOW_ALL)
                return parser

            # Handle redirects manually up to 5 hops
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location")
                if not location:
                    parser.parse(DISALLOW_ALL)
                    return parser
                robots_url = urljoin(robots_url, location)
                redirect_hops += 1
                new_host = urlsplit(robots_url).netloc
                if self._limiter is not None and new_host != host:
                    await self._limiter.wait(new_host)
                continue

            if response.status_code >= 500:
                # 5xx server error -> disallow all per RFC 9309
                parser.parse(DISALLOW_ALL)
                return parser
            elif response.status_code >= 400:
                # 4xx client error -> allow all per RFC 9309
                parser.parse([])
                return parser
            else:
                # 2xx success -> parse robots content
                parser.parse(response.text.splitlines())
                return parser

        # Redirect loop or exceeded 5 hops -> disallow all
        parser.parse(DISALLOW_ALL)
        return parser
