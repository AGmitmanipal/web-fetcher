from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup, Tag

from crawler_sitemaps import sitemap_urls
from crawler_storage import PageStore
from crawler_urls import USER_AGENT, is_page_url, normalize_url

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
    if not value:
        return None
    try:
        return max(0.0, float(value.strip()))
    except ValueError:
        return None


class Crawler:
    """Asynchronous, polite single-website crawler backed by SQLite."""

    def __init__(
        self,
        start_url: str,
        max_pages: int,
        max_depth: int,
        workers: int,
        delay: float,
        database: str,
        *,
        timeout: float = 10.0,
        retries: int = 2,
        max_redirects: int = 5,
        max_response_bytes: int = 5 * 1024 * 1024,
        user_agent: str = USER_AGENT,
        respect_robots: bool = True,
        fresh: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        quiet: bool = False,
    ) -> None:
        normalized = normalize_url(start_url)
        if not normalized:
            raise ValueError("Start URL must be a valid HTTP or HTTPS URL")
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

        self.start_url = normalized
        parts = urlsplit(self.start_url)
        self.origin = (parts.scheme, parts.netloc)
        self.base = f"{parts.scheme}://{parts.netloc}"
        self.max_pages = max_pages
        self.max_depth = max_depth
        self.workers = workers
        self.delay = delay
        self.timeout = timeout
        self.retries = retries
        self.max_redirects = max_redirects
        self.max_response_bytes = max_response_bytes
        self.user_agent = user_agent
        self.respect_robots = respect_robots
        self.fresh = fresh
        self.transport = transport
        self.sleep = sleep
        self.quiet = quiet

        self.rate_lock = asyncio.Lock()
        self.next_request = 0.0
        self.semaphore = asyncio.Semaphore(workers)
        self.robot = RobotFileParser()
        self.store = PageStore(database)
        self.client: httpx.AsyncClient | None = None

    def _log(self, message: str) -> None:
        if not self.quiet:
            print(message)

    def same_site(self, url: str) -> bool:
        """Return whether a URL has the same scheme and host as the start URL."""
        parts = urlsplit(url)
        return (parts.scheme, parts.netloc) == self.origin

    async def request(self, url: str) -> httpx.Response:
        """Send a GET request while enforcing concurrency and minimum request spacing."""
        assert self.client is not None, "Crawler client not initialized"
        async with self.semaphore:
            if self.delay > 0:
                async with self.rate_lock:
                    now = time.monotonic()
                    wait = max(0.0, self.next_request - now)
                    self.next_request = max(now, self.next_request) + self.delay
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

    async def load_robots(self) -> bool:
        """Load robots.txt per RFC 9309, returning whether crawling may proceed."""
        if not self.respect_robots:
            self.robot.parse([])
            return True

        robots_url = self.base + "/robots.txt"
        try:
            for _ in range(6):
                response = await self._request_with_retries(robots_url)
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        self._log("robots.txt redirect missing Location; stopping.")
                        return False
                    next_url = normalize_url(urljoin(robots_url, location))
                    if not next_url:
                        return False
                    robots_url = next_url
                    continue

                if response.status_code in (401, 403):
                    self._log("robots.txt denies access; stopping.")
                    return False
                if 400 <= response.status_code < 500:
                    self.robot.parse([])
                    return True

                response.raise_for_status()
                self.robot.parse(response.text.splitlines())
                return True

            self._log("robots.txt exceeded redirect limit; stopping.")
            return False
        except httpx.HTTPError as exc:
            self._log(f"Could not read robots.txt; stopping: {exc}")
            return False

    async def sitemap_urls(self) -> list[str]:
        return await sitemap_urls(
            self.base,
            self.max_pages,
            self.robot,
            self.same_site,
            self._request_with_retries,
            user_agent=self.user_agent,
        )

    async def fetch_page(self, url: str, depth: int) -> CrawlResult:
        """Fetch one page (following safe same-site redirects) and extract text & links."""
        fetched_at = datetime.now(UTC).isoformat(timespec="seconds")
        if self.respect_robots and not self.robot.can_fetch(self.user_agent, url):
            return CrawlResult(url, None, depth, None, None, 0, None, "Blocked by robots.txt", [], fetched_at)

        current_url = url
        try:
            response: httpx.Response | None = None
            for _ in range(self.max_redirects + 1):
                response = await self._request_with_retries(current_url)
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        return CrawlResult(
                            url, current_url, depth, response.status_code,
                            None, 0, None, "Redirect missing Location header", [], fetched_at,
                        )
                    next_url = normalize_url(urljoin(current_url, location))
                    if not next_url:
                        return CrawlResult(
                            url, current_url, depth, response.status_code,
                            None, 0, None, "Invalid redirect target", [], fetched_at,
                        )
                    if not self.same_site(next_url):
                        return CrawlResult(
                            url, next_url, depth, response.status_code,
                            None, 0, None, f"Off-site redirect to {next_url}", [], fetched_at,
                        )
                    if self.respect_robots and not self.robot.can_fetch(self.user_agent, next_url):
                        return CrawlResult(
                            url, next_url, depth, response.status_code,
                            None, 0, None, "Redirect blocked by robots.txt", [], fetched_at,
                        )
                    current_url = next_url
                    continue
                break
            else:
                return CrawlResult(
                    url, current_url, depth, response.status_code if response else None,
                    None, 0, None, "Too many redirects", [], fetched_at,
                )

            assert response is not None
            response.raise_for_status()

            content_length = response.headers.get("content-length", "")
            if content_length.isdigit() and int(content_length) > self.max_response_bytes:
                return CrawlResult(
                    url, current_url, depth, response.status_code,
                    None, 0, None, "Response exceeds max size limit", [], fetched_at,
                )
            if len(response.content) > self.max_response_bytes:
                return CrawlResult(
                    url, current_url, depth, response.status_code,
                    None, 0, None, "Response body exceeds max size limit", [], fetched_at,
                )

            content_type = response.headers.get("content-type", "").lower()
            if "html" not in content_type:
                return CrawlResult(
                    url, current_url, depth, response.status_code,
                    None, 0, None, f"Not HTML ({content_type or 'unknown'})", [], fetched_at,
                )

            title, text, links = extract_html_content(response.text, current_url)
            word_count = len(text.split()) if text else 0
            return CrawlResult(
                url, current_url, depth, response.status_code,
                title, word_count, text, None, links, fetched_at,
            )
        except httpx.HTTPStatusError as exc:
            return CrawlResult(
                url, current_url, depth, exc.response.status_code,
                None, 0, None, str(exc), [], fetched_at,
            )
        except httpx.HTTPError as exc:
            return CrawlResult(
                url, current_url, depth, None,
                None, 0, None, str(exc), [], fetched_at,
            )

    async def run(self) -> dict[str, Any]:
        """Crawl pages concurrently via a bounded worker queue and save results to SQLite."""
        if self.fresh:
            self.store.clear()

        try:
            async with httpx.AsyncClient(
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout,
                follow_redirects=False,
                transport=self.transport,
            ) as client:
                self.client = client
                if not await self.load_robots():
                    return self.store.get_summary()

                queue: asyncio.Queue[tuple[str, int] | None] = asyncio.Queue()
                seen: set[str] = {self.start_url}
                queue.put_nowait((self.start_url, 0))

                for url in await self.sitemap_urls():
                    if url not in seen and len(seen) < self.max_pages:
                        seen.add(url)
                        queue.put_nowait((url, 0))

                worker_count = min(self.workers, self.max_pages)

                async def worker() -> None:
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
                                        queue.put_nowait((link, depth + 1))
                        finally:
                            queue.task_done()

                workers = [asyncio.create_task(worker()) for _ in range(worker_count)]
                try:
                    await queue.join()
                finally:
                    for _ in range(worker_count):
                        queue.put_nowait(None)
                    await asyncio.gather(*workers, return_exceptions=True)

                self.store.commit()
                self._log(f"Finished: {len(seen)} URLs processed or checked.")
                return self.store.get_summary()
        finally:
            self.client = None
            self.store.commit()
            self.store.close()
