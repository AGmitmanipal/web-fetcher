from __future__ import annotations

import asyncio
import ipaddress
import json
import random
import socket
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup, Tag

from crawler_sitemaps import sitemap_urls
from crawler_storage import PageStore
from crawler_urls import (
    USER_AGENT,
    is_page_url,
    load_local_robots,
    normalize_url,
)

RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
RETRY_ERRORS = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)
NOISE_TAGS = ("script", "style", "noscript", "nav", "header", "footer", "aside", "svg")


@dataclass(slots=True)
class CrawlResult:
    url: str
    final_url: str | None
    depth: int
    status: int | None
    title: str | None
    word_count: int
    text: str | None
    error: str | None
    links: list[str]
    fetched_at: str


def extract_html_content(html: str, base_url: str) -> tuple[str | None, str, list[str]]:
    """Extract document title, clean readable text, and normalized links from HTML."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else None
    if title == "":
        title = None

    # Extract links before stripping navigation/header/footer noise so BFS discovers site pages.
    links: list[str] = []
    seen_links: set[str] = set()
    for tag in soup.find_all("a", href=True):
        if not isinstance(tag, Tag):
            continue
        href = tag.get("href")
        if not isinstance(href, str):
            continue
        target = normalize_url(urljoin(base_url, href))
        if target and target not in seen_links:
            seen_links.add(target)
            links.append(target)

    for tag in soup(list(NOISE_TAGS)):
        tag.decompose()

    root = soup.select_one("main, [role=main], article") or soup.body or soup
    lines = (" ".join(line.split()) for line in root.get_text(separator="\n").splitlines())
    text = "\n".join(line for line in lines if line)
    return title, text, links


def _parse_retry_after_seconds(value: str | None) -> float | None:
    """Parse Retry-After in either decimal seconds or RFC 9110 HTTP-date format."""
    if not value or not value.strip():
        return None
    cleaned = value.strip()
    try:
        return max(0.0, float(cleaned))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return max(0.0, (dt - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def is_restricted_host(hostname: str) -> bool:
    """Return True when the host resolves to an IP address that is not globally routable."""
    clean = hostname.strip().strip("[]").split("%", 1)[0].lower()
    if clean == "localhost" or clean.endswith(".localhost"):
        return True

    def restricted(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        return not ip.is_global

    try:
        ip = ipaddress.ip_address(clean)
        return restricted(ip)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(clean, None)
        for info in infos:
            addr = str(info[4][0]).split("%")[0]
            ip = ipaddress.ip_address(addr)
            if restricted(ip):
                return True
    except OSError:
        return False
    return False


class Crawler:
    """Asynchronous, polite web crawler supporting seed files, local/remote robots, and SQLite."""

    def __init__(
        self,
        start_url: str | None = None,
        max_pages: int = 20,
        max_depth: int = 2,
        workers: int = 3,
        delay: float = 1.0,
        database: str = "crawler.db",
        *,
        start_urls: Sequence[str] | None = None,
        robots_file: str | Path | None = None,
        use_sitemaps: bool = True,
        timeout: float = 10.0,
        retries: int = 2,
        max_redirects: int = 5,
        max_response_bytes: int = 5 * 1024 * 1024,
        user_agent: str = USER_AGENT,
        respect_robots: bool = True,
        fresh: bool = False,
        resume: bool = False,
        block_private_ips: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        quiet: bool = False,
    ) -> None:
        raw_seeds: list[str] = []
        if start_url is not None:
            raw_seeds.append(start_url)
        if start_urls is not None:
            raw_seeds.extend(start_urls)

        seed_urls: list[str] = []
        seen_seeds: set[str] = set()
        for raw in raw_seeds:
            normalized = normalize_url(raw)
            if not normalized:
                raise ValueError(f"Start URL must be a valid HTTP or HTTPS URL: {raw!r}")
            if normalized not in seen_seeds:
                seen_seeds.add(normalized)
                seed_urls.append(normalized)

        if not seed_urls:
            raise ValueError("At least one valid HTTP or HTTPS start URL is required")
        if max_pages < 1:
            raise ValueError("max_pages must be at least 1")
        if max_depth < 0:
            raise ValueError("max_depth must be non-negative")
        if workers < 1:
            raise ValueError("workers must be at least 1")
        if delay < 0:
            raise ValueError("delay must be non-negative")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if retries < 0:
            raise ValueError("retries must be non-negative")

        self.seed_urls = seed_urls
        self.start_url = seed_urls[0]
        parts = urlsplit(self.start_url)
        self.origin = (parts.scheme, parts.netloc)
        self.base = f"{parts.scheme}://{parts.netloc}"
        self.allowed_origins: set[tuple[str, str]] = {
            (p.scheme, p.netloc) for u in self.seed_urls for p in [urlsplit(u)]
        }
        self.allowed_hosts: set[str] = {urlsplit(u).netloc for u in self.seed_urls}

        self.max_pages = max_pages
        self.max_depth = max_depth
        self.workers = workers
        self.delay = delay
        self.use_sitemaps = use_sitemaps
        self.timeout = timeout
        self.retries = retries
        self.max_redirects = max_redirects
        self.max_response_bytes = max_response_bytes
        self.user_agent = user_agent
        self.respect_robots = respect_robots
        self.fresh = fresh
        self.resume = resume
        self.block_private_ips = block_private_ips
        self.transport = transport
        self.sleep = sleep
        self.quiet = quiet

        self.local_robot: RobotFileParser | None = None
        if robots_file is not None:
            self.local_robot, local_delay = load_local_robots(robots_file, user_agent)
            if local_delay is not None:
                self.delay = max(self.delay, local_delay)

        self.rate_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.next_requests: dict[str, float] = {}
        self.semaphore = asyncio.Semaphore(workers)
        self.remote_robots: dict[str, RobotFileParser | None] = {}
        self.robot_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.store = PageStore(database)
        self.client: httpx.AsyncClient | None = None

    def _log(self, message: str) -> None:
        if not self.quiet:
            print(message)

    def same_site(self, url: str) -> bool:
        """Return whether a URL's host belongs to one of the seed hosts."""
        parts = urlsplit(url)
        return parts.scheme in {"http", "https"} and parts.netloc in self.allowed_hosts

    def _effective_delay(self, url: str) -> float:
        parts = urlsplit(url)
        origin_base = f"{parts.scheme}://{parts.netloc}"
        delay = self.delay
        parser = self.remote_robots.get(origin_base)
        if parser is not None:
            remote_delay = parser.crawl_delay(self.user_agent)
            if isinstance(remote_delay, (int, float)):
                delay = max(delay, float(remote_delay))
        return delay

    def _check_outbound_host(self, url: str) -> None:
        if not self.block_private_ips:
            return
        hostname = urlsplit(url).hostname
        if hostname is None or is_restricted_host(hostname):
            raise httpx.RequestError(
                "Request to restricted/private host blocked",
                request=httpx.Request("GET", url),
            )

    async def request(self, url: str) -> httpx.Response:
        """Send a GET request while enforcing worker concurrency and per-host spacing."""
        assert self.client is not None, "Crawler client not initialized"
        self._check_outbound_host(url)
        host = urlsplit(url).netloc
        delay = self._effective_delay(url)

        async with self.semaphore:
            if delay > 0:
                async with self.rate_locks[host]:
                    now = time.monotonic()
                    next_allowed = self.next_requests.get(host, 0.0)
                    wait = max(0.0, next_allowed - now)
                    self.next_requests[host] = max(now, next_allowed) + delay
                if wait > 0:
                    await self.sleep(wait)
            return await self.client.get(url)

    async def _request_with_retries(self, url: str) -> httpx.Response:
        """Retry transient HTTP/network failures with exponential backoff and jitter."""
        attempts = self.retries + 1
        last_exc: httpx.HTTPError | None = None
        for attempt in range(1, attempts + 1):
            try:
                response = await self.request(url)
            except RETRY_ERRORS as exc:
                last_exc = exc
                if attempt == attempts:
                    raise
                delay = min(8.0, 0.5 * (2 ** (attempt - 1))) * random.random()
                await self.sleep(delay)
                continue

            if response.status_code in RETRY_STATUSES and attempt < attempts:
                retry_after = _parse_retry_after_seconds(response.headers.get("retry-after"))
                if retry_after is not None:
                    if retry_after > 60.0:
                        return response
                    delay = retry_after
                else:
                    delay = min(8.0, 0.5 * (2 ** (attempt - 1))) * random.random()
                await self.sleep(delay)
                continue
            return response

        assert last_exc is not None
        raise last_exc

    async def load_robots_for_origin(self, origin_base: str) -> RobotFileParser | None:
        """Fetch, parse, and cache the origin's robots.txt policy."""
        if not self.respect_robots:
            parser = RobotFileParser()
            parser.parse([])
            return parser

        async with self.robot_locks[origin_base]:
            if origin_base in self.remote_robots:
                return self.remote_robots[origin_base]

            robots_url = origin_base + "/robots.txt"
            parser = RobotFileParser()
            try:
                for _ in range(6):
                    response = await self._request_with_retries(robots_url)
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            self._log(f"robots.txt redirect missing Location for {origin_base}; skipping.")
                            self.remote_robots[origin_base] = None
                            return None
                        next_url = normalize_url(urljoin(robots_url, location))
                        if not next_url:
                            self.remote_robots[origin_base] = None
                            return None
                        robots_url = next_url
                        continue

                    if response.status_code in (401, 403):
                        self._log(f"robots.txt denies access for {origin_base}; skipping.")
                        self.remote_robots[origin_base] = None
                        return None
                    if 400 <= response.status_code < 500:
                        parser.parse([])
                        self.remote_robots[origin_base] = parser
                        return parser

                    response.raise_for_status()
                    parser.parse(response.text.splitlines())
                    self.remote_robots[origin_base] = parser
                    return parser

                self._log(f"robots.txt exceeded redirect limit for {origin_base}; skipping.")
                self.remote_robots[origin_base] = None
                return None
            except httpx.HTTPError as exc:
                self._log(f"Could not read robots.txt for {origin_base}; skipping: {exc}")
                self.remote_robots[origin_base] = None
                return None

    async def check_allowed(self, url: str) -> tuple[bool, str | None]:
        """Check local robot.txt rules and remote /robots.txt for `url`."""
        if self.local_robot is not None and not self.local_robot.can_fetch(self.user_agent, url):
            return False, "Blocked by local robot.txt"

        if self.respect_robots:
            parts = urlsplit(url)
            origin_base = f"{parts.scheme}://{parts.netloc}"
            parser = await self.load_robots_for_origin(origin_base)
            if parser is None:
                return False, "Blocked by robots.txt policy"
            if not parser.can_fetch(self.user_agent, url):
                return False, "Blocked by robots.txt"

        return True, None

    async def _fetch_once_streaming(
        self, url: str
    ) -> tuple[int, httpx.Headers, str | None, bytes | None, str | None]:
        """Perform one rate-limited, semaphore-bounded streaming GET, enforcing max_response_bytes."""
        assert self.client is not None, "Crawler client not initialized"
        self._check_outbound_host(url)
        host = urlsplit(url).netloc
        delay = self._effective_delay(url)

        async with self.semaphore:
            if delay > 0:
                async with self.rate_locks[host]:
                    now = time.monotonic()
                    next_allowed = self.next_requests.get(host, 0.0)
                    wait = max(0.0, next_allowed - now)
                    self.next_requests[host] = max(now, next_allowed) + delay
                if wait > 0:
                    await self.sleep(wait)

            async with self.client.stream("GET", url) as response:
                status = response.status_code
                headers = response.headers
                if response.is_redirect or status in RETRY_STATUSES or not response.is_success:
                    return status, headers, response.encoding, None, None

                content_length = headers.get("content-length", "")
                if content_length.isdigit() and int(content_length) > self.max_response_bytes:
                    return status, headers, response.encoding, None, "Response exceeds max size limit"

                content_type = headers.get("content-type", "").lower()
                if "html" not in content_type:
                    return (
                        status,
                        headers,
                        response.encoding,
                        None,
                        f"Not HTML ({content_type or 'unknown'})",
                    )

                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > self.max_response_bytes:
                        return (
                            status,
                            headers,
                            response.encoding,
                            None,
                            "Response body exceeds max size limit",
                        )
                    chunks.append(chunk)
                return status, headers, response.encoding, b"".join(chunks), None

    async def _stream_with_retries(
        self, url: str
    ) -> tuple[int, httpx.Headers, str | None, bytes | None, str | None]:
        """Retry transient HTTP/network failures while streaming."""
        attempts = self.retries + 1
        last_exc: httpx.HTTPError | None = None
        for attempt in range(1, attempts + 1):
            try:
                status, headers, encoding, body, err = await self._fetch_once_streaming(url)
            except RETRY_ERRORS as exc:
                last_exc = exc
                if attempt == attempts:
                    raise
                delay = min(8.0, 0.5 * (2 ** (attempt - 1))) * random.random()
                await self.sleep(delay)
                continue

            if status in RETRY_STATUSES and attempt < attempts:
                retry_after = _parse_retry_after_seconds(headers.get("retry-after"))
                if retry_after is not None:
                    if retry_after > 60.0:
                        return status, headers, encoding, body, err
                    delay = retry_after
                else:
                    delay = min(8.0, 0.5 * (2 ** (attempt - 1))) * random.random()
                await self.sleep(delay)
                continue
            return status, headers, encoding, body, err

        assert last_exc is not None
        raise last_exc

    async def fetch_page(self, url: str, depth: int) -> CrawlResult:
        """Fetch one page (following safe same-site redirects) and extract text & links."""
        fetched_at = datetime.now(UTC).isoformat(timespec="seconds")
        if self.block_private_ips and is_restricted_host(urlsplit(url).hostname or ""):
            return CrawlResult(
                url, None, depth, None, None, 0, None, "Blocked restricted/private host", [], fetched_at
            )

        allowed, reason = await self.check_allowed(url)
        if not allowed:
            return CrawlResult(url, None, depth, None, None, 0, None, reason, [], fetched_at)

        current_url = url
        try:
            status: int | None = None
            headers: httpx.Headers | None = None
            encoding: str | None = None
            body: bytes | None = None
            stream_err: str | None = None

            for _ in range(self.max_redirects + 1):
                status, headers, encoding, body, stream_err = await self._stream_with_retries(
                    current_url
                )
                if status in {301, 302, 303, 307, 308}:
                    location = headers.get("location")
                    if not location:
                        return CrawlResult(
                            url, current_url, depth, status,
                            None, 0, None, "Redirect missing Location header", [], fetched_at,
                        )
                    next_url = normalize_url(urljoin(current_url, location))
                    if not next_url:
                        return CrawlResult(
                            url, current_url, depth, status,
                            None, 0, None, "Invalid redirect target", [], fetched_at,
                        )
                    if self.block_private_ips and is_restricted_host(urlsplit(next_url).hostname or ""):
                        return CrawlResult(
                            url, next_url, depth, status,
                            None, 0, None, "Redirect to restricted/private host blocked", [], fetched_at,
                        )
                    if not self.same_site(next_url):
                        return CrawlResult(
                            url, next_url, depth, status,
                            None, 0, None, f"Off-site redirect to {next_url}", [], fetched_at,
                        )
                    allowed_next, reason_next = await self.check_allowed(next_url)
                    if not allowed_next:
                        return CrawlResult(
                            url, next_url, depth, status,
                            None, 0, None, f"Redirect {reason_next}", [], fetched_at,
                        )
                    current_url = next_url
                    continue
                break
            else:
                return CrawlResult(
                    url, current_url, depth, status,
                    None, 0, None, "Too many redirects", [], fetched_at,
                )

            assert status is not None
            if status >= 400:
                return CrawlResult(
                    url, current_url, depth, status,
                    None, 0, None, f"HTTP {status}", [], fetched_at,
                )

            if stream_err is not None:
                return CrawlResult(
                    url, current_url, depth, status,
                    None, 0, None, stream_err, [], fetched_at,
                )

            assert body is not None
            html = body.decode(encoding or "utf-8", errors="replace")
            title, text, links = extract_html_content(html, current_url)
            word_count = len(text.split()) if text else 0
            return CrawlResult(
                url, current_url, depth, status,
                title, word_count, text, None, links, fetched_at,
            )
        except httpx.HTTPError as exc:
            return CrawlResult(
                url, current_url, depth, None,
                None, 0, None, str(exc), [], fetched_at,
            )

    async def run(self) -> dict[str, Any]:
        """Crawl seed URLs and discovered links using a worker pool and SQLite."""
        if self.fresh:
            self.store.clear()

        crawl_started = False
        try:
            async with httpx.AsyncClient(
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout,
                follow_redirects=False,
                transport=self.transport,
            ) as client:
                self.client = client

                previous_status = self.store.get_crawl_meta("status")
                previous_seed_urls = self.store.get_crawl_meta("seed_urls")
                if self.resume and previous_seed_urls is not None:
                    try:
                        saved_seeds = json.loads(previous_seed_urls)
                    except json.JSONDecodeError as exc:
                        raise ValueError("Cannot resume: saved seed URL metadata is invalid") from exc
                    if saved_seeds != self.seed_urls:
                        raise ValueError("Cannot resume: seed URLs differ from the saved crawl")
                previous_max_pages_value = self.store.get_crawl_meta("max_pages")
                previous_max_pages = (
                    int(previous_max_pages_value)
                    if previous_max_pages_value is not None
                    else self.max_pages
                )
                previous_sitemaps = self.store.get_crawl_meta("use_sitemaps")

                seed_origins = list(
                    dict.fromkeys(
                        f"{p.scheme}://{p.netloc}" for u in self.seed_urls for p in [urlsplit(u)]
                    )
                )
                active_origins: set[str] = set()
                for origin_base in seed_origins:
                    parser = await self.load_robots_for_origin(origin_base)
                    if parser is not None:
                        active_origins.add(origin_base)

                if not active_origins:
                    return self.store.get_summary()

                queue: asyncio.Queue[tuple[str, int] | None] = asyncio.Queue()
                seen: set[str] = set()

                self.store.save_crawl_meta("status", "running")
                self.store.save_crawl_meta("seed_urls", json.dumps(self.seed_urls))
                self.store.save_crawl_meta("max_pages", str(self.max_pages))
                self.store.save_crawl_meta("max_depth", str(self.max_depth))
                self.store.save_crawl_meta("use_sitemaps", str(self.use_sitemaps).lower())
                crawl_started = True

                if self.resume:
                    seen = self.store.get_visited_urls()
                    for pending_url, pending_depth in self.store.get_pending_frontier():
                        if pending_depth <= self.max_depth:
                            queue.put_nowait((pending_url, pending_depth))

                    for link_depth, link_url in self.store.get_saved_links():
                        if (
                            link_depth <= self.max_depth
                            and link_url not in seen
                            and self.same_site(link_url)
                            and is_page_url(link_url)
                            and len(seen) < self.max_pages
                        ):
                            seen.add(link_url)
                            self.store.enqueue_frontier(link_url, link_depth)
                            queue.put_nowait((link_url, link_depth))

                if not self.resume or queue.empty():
                    for seed in self.seed_urls:
                        p = urlsplit(seed)
                        origin_base = f"{p.scheme}://{p.netloc}"
                        if (
                            origin_base in active_origins
                            and seed not in seen
                            and len(seen) < self.max_pages
                        ):
                            seen.add(seed)
                            self.store.enqueue_frontier(seed, 0)
                            queue.put_nowait((seed, 0))

                self.store.commit()
                refresh_sitemaps = (
                    not self.resume
                    or previous_status != "completed"
                    or self.max_pages > previous_max_pages
                    or previous_sitemaps != str(self.use_sitemaps).lower()
                )
                if self.use_sitemaps and refresh_sitemaps:
                    for origin_base in active_origins:
                        if len(seen) >= self.max_pages:
                            break
                        parser = self.remote_robots.get(origin_base)
                        if parser is None:
                            continue
                        origin_host = urlsplit(origin_base).netloc

                        def same_origin(url: str, target_host: str = origin_host) -> bool:
                            parts = urlsplit(url)
                            return parts.scheme in {"http", "https"} and parts.netloc == target_host

                        discovered = await sitemap_urls(
                            origin_base,
                            self.max_pages - len(seen),
                            parser,
                            same_origin,
                            self._request_with_retries,
                            user_agent=self.user_agent,
                        )
                        for url in discovered:
                            if url not in seen and len(seen) < self.max_pages:
                                seen.add(url)
                                self.store.enqueue_frontier(url, 0)
                                queue.put_nowait((url, 0))

                self.store.commit()
                if queue.empty():
                    self.store.save_crawl_meta("status", "completed")
                    return self.store.get_summary()

                processed_since_commit = 0

                async def worker() -> None:
                    nonlocal processed_since_commit
                    while True:
                        item = await queue.get()
                        if item is None:
                            queue.task_done()
                            break
                        url, depth = item
                        try:
                            result = await self.fetch_page(url, depth)
                            self._log(
                                f"depth={result.depth} status={result.status} "
                                f"words={result.word_count} {result.url} {result.error or ''}"
                            )
                            self.store.save_page(
                                result.url,
                                result.depth,
                                result.status,
                                result.title,
                                result.error,
                                final_url=result.final_url,
                                word_count=result.word_count,
                                text=result.text,
                                fetched_at=result.fetched_at,
                            )
                            self.store.save_links(result.url, result.links)
                            self.store.mark_frontier_done(result.url)

                            if depth < self.max_depth:
                                for link in result.links:
                                    if len(seen) >= self.max_pages:
                                        break
                                    if (
                                        link not in seen
                                        and self.same_site(link)
                                        and is_page_url(link)
                                    ):
                                        seen.add(link)
                                        self.store.enqueue_frontier(link, depth + 1)
                                        queue.put_nowait((link, depth + 1))

                            processed_since_commit += 1
                            if processed_since_commit >= 5:
                                self.store.commit()
                                processed_since_commit = 0
                        finally:
                            queue.task_done()

                workers = [asyncio.create_task(worker()) for _ in range(self.workers)]
                join_task = asyncio.create_task(queue.join())
                try:
                    done, _ = await asyncio.wait(
                        [join_task, *workers],
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    finished_workers = [task for task in workers if task in done]
                    for task in finished_workers:
                        task.result()
                        raise RuntimeError("Crawler worker exited before the frontier was drained")
                    await join_task
                    for task in workers:
                        if task.done():
                            task.result()
                            raise RuntimeError(
                                "Crawler worker exited before the frontier was drained"
                            )
                    self.store.save_crawl_meta("status", "completed")
                finally:
                    if not join_task.done():
                        join_task.cancel()
                    await asyncio.gather(join_task, return_exceptions=True)
                    if (
                        join_task.done()
                        and not join_task.cancelled()
                        and join_task.exception() is None
                    ):
                        for _ in workers:
                            queue.put_nowait(None)
                    else:
                        for task in workers:
                            task.cancel()
                    await asyncio.gather(*workers, return_exceptions=True)

                self.store.commit()
                self._log(f"Finished: {len(seen)} URLs processed or checked.")
                return self.store.get_summary()
        except BaseException:
            if crawl_started:
                self.store.save_crawl_meta("status", "interrupted")
            raise
        finally:
            self.client = None
            self.store.commit()
            self.store.close()
