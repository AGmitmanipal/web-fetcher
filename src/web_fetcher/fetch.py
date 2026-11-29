"""Core asynchronous web fetcher with concurrency, rate limiting, retries, and robots.txt."""

import asyncio
import ipaddress
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from types import TracebackType
from typing import Self
from urllib.parse import urljoin, urlsplit

import httpx

from web_fetcher.clean import html_to_text
from web_fetcher.config import FetchConfig
from web_fetcher.log import log_debug, log_info, log_warning
from web_fetcher.models import Page, Status
from web_fetcher.ratelimit import HostRateLimiter
from web_fetcher.retry import (
    backoff_delay,
    is_retry_after_acceptable,
    is_retryable,
    parse_retry_after,
)
from web_fetcher.robots import RobotsCache

Sleep = Callable[[float], Awaitable[None]]


@dataclass(slots=True)
class Outcome:
    """Outcome of attempting to fetch a URL, across attempts and redirects."""

    response: httpx.Response | None = None
    error: Exception | None = None
    attempts: int = 0
    redirect_count: int = 0
    final_url: str | None = None
    started: float = 0.0
    status_override: Status | None = None


def is_private_host(hostname: str) -> bool:
    """Check if a hostname or IP string resolves to a private, loopback, or link-local address."""
    clean_host = hostname.split(":")[0].strip("[]")
    if clean_host.lower() in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        ip = ipaddress.ip_address(clean_host)
        return ip.is_private or ip.is_loopback or ip.is_reserved or ip.is_link_local
    except ValueError:
        return False


def describe_failure(response: httpx.Response | None, error: Exception | None) -> str:
    if error is not None:
        return f"{type(error).__name__}: {error}".rstrip(": ")
    return f"HTTP {response.status_code}" if response is not None else "unknown"


class Fetcher:
    """Asynchronous HTTP fetcher managing bounded concurrency, rate limits, and retries."""

    def __init__(
        self,
        config: FetchConfig,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self.config = config
        self._sleep = sleep
        self._semaphore = asyncio.Semaphore(config.concurrency)
        self._limiter = HostRateLimiter(config.per_host_rps, sleep=sleep)
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(config.timeout_s, pool=None),
            follow_redirects=False,  # Redirects are handled manually for host-level policies
            headers={"User-Agent": config.user_agent},
            limits=httpx.Limits(
                max_connections=config.concurrency,
                max_keepalive_connections=config.concurrency,
            ),
        )
        self._robots = RobotsCache(self._client, config.user_agent, limiter=self._limiter)
        self._pool: ProcessPoolExecutor | None = (
            ProcessPoolExecutor(config.clean_workers) if config.clean_workers > 0 else None
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self._client.aclose()
        if self._pool is not None:
            self._pool.shutdown(wait=True, cancel_futures=True)

    async def fetch_many(self, urls: Iterable[str]) -> AsyncGenerator[Page, None]:
        """Fetch URLs concurrently using a bounded worker queue and yield results as they complete.

        Avoids unbounded task creation: a fixed pool of workers processes the URLs,
        preventing memory exhaustion on large input sets. All workers are cleanly cancelled
        and awaited if the consumer interrupts early.
        """
        urls_list = list(urls) if not isinstance(urls, list) else urls
        if not urls_list:
            return

        worker_count = min(self.config.concurrency, len(urls_list))
        # Bounded queue prevents unbounded buffering
        in_queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=self.config.concurrency * 2)
        out_queue: asyncio.Queue[Page] = asyncio.Queue()

        async def worker() -> None:
            while True:
                try:
                    item = await in_queue.get()
                except asyncio.CancelledError:
                    break
                if item is None:
                    in_queue.task_done()
                    break
                try:
                    page = await self.fetch_one(item)
                    await out_queue.put(page)
                except asyncio.CancelledError:
                    break
                finally:
                    in_queue.task_done()

        async def producer() -> None:
            try:
                for u in urls_list:
                    await in_queue.put(u)
            except asyncio.CancelledError:
                return
            finally:
                for _ in range(worker_count):
                    try:
                        await in_queue.put(None)
                    except asyncio.CancelledError:
                        break

        workers = [asyncio.create_task(worker()) for _ in range(worker_count)]
        producer_task = asyncio.create_task(producer())

        completed = 0
        total = len(urls_list)
        try:
            while completed < total:
                page = await out_queue.get()
                yield page
                completed += 1
        finally:
            producer_task.cancel()
            for w in workers:
                w.cancel()
            await asyncio.wait([*workers, producer_task], timeout=0.5)

    async def fetch_one(self, url: str) -> Page:
        """Fetch a single URL with robots checks, retries, redirects, and text extraction."""
        page = Page(
            url=url,
            status=Status.OK,
            attempts=0,
            elapsed_ms=0,
            fetched_at=datetime.now(UTC),
        )

        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            page.status = Status.INVALID_URL
            page.error = f"Unsupported or invalid URL scheme: {url!r}"
            return page

        if not self.config.allow_private_ips and is_private_host(parts.netloc):
            page.status = Status.BLOCKED
            page.error = f"Access to private/loopback host blocked: {parts.netloc}"
            return page

        if self.config.respect_robots and not await self._robots.allowed(url):
            page.status = Status.BLOCKED
            page.error = "Blocked by robots.txt rules"
            log_info("blocked by robots.txt", url=url)
            return page

        outcome = await self._execute_with_retries(url)
        page.attempts = outcome.attempts
        page.redirect_count = outcome.redirect_count
        page.final_url = outcome.final_url or url

        if outcome.status_override is not None:
            page.status = outcome.status_override
            page.error = describe_failure(outcome.response, outcome.error)
        elif outcome.response is None:
            page.status = Status.NETWORK_ERROR
            page.error = describe_failure(None, outcome.error)
            log_warning("gave up", url=url, error=page.error)
        else:
            await self._process_response(page, outcome.response)

        if outcome.started > 0:
            page.elapsed_ms = round((asyncio.get_running_loop().time() - outcome.started) * 1000)
        return page

    async def _execute_with_retries(self, initial_url: str) -> Outcome:
        """Execute request with retries, respecting backoff, Retry-After, and redirects."""
        outcome = Outcome()
        cfg = self.config
        loop = asyncio.get_running_loop()

        for attempt in range(1, cfg.max_attempts + 1):
            outcome.attempts = attempt
            if outcome.started == 0.0:
                outcome.started = loop.time()

            resp, err, status_override, final_url, redirect_hops = await self._fetch_with_redirects(
                initial_url
            )
            outcome.response = resp
            outcome.error = err
            outcome.status_override = status_override
            outcome.final_url = final_url
            outcome.redirect_count = redirect_hops

            # Permanent redirect loop or terminal status override -> do not retry
            if status_override is not None:
                return outcome

            # Terminal success or non-retryable failure
            if not is_retryable(outcome.response, outcome.error) or attempt == cfg.max_attempts:
                return outcome

            # Handle Retry-After header
            retry_after: float | None = None
            if outcome.response is not None:
                header_val = outcome.response.headers.get("retry-after")
                retry_after = parse_retry_after(header_val)

            if retry_after is not None and not is_retry_after_acceptable(
                retry_after, cfg.max_retry_after_s
            ):
                # Server requested delay longer than policy allows: abort retries
                log_warning(
                    "retry_after_exceeds_policy",
                    url=initial_url,
                    requested_s=retry_after,
                    max_allowed_s=cfg.max_retry_after_s,
                )
                outcome.status_override = Status.RETRY_LIMIT
                outcome.error = ValueError(
                    f"Server Retry-After ({retry_after}s) exceeds policy "
                    f"maximum ({cfg.max_retry_after_s}s)"
                )
                return outcome

            delay = backoff_delay(attempt, cfg.backoff_base_s, cfg.backoff_cap_s, retry_after)
            reason = describe_failure(outcome.response, outcome.error)
            log_warning(
                "retrying",
                url=initial_url,
                attempt=attempt,
                reason=reason,
                sleep_s=round(delay, 2),
            )
            await self._sleep(delay)

        return outcome

    async def _fetch_with_redirects(
        self, start_url: str
    ) -> tuple[httpx.Response | None, Exception | None, Status | None, str, int]:
        """Manually follow redirects, verifying robots.txt and rate limits on destination hosts."""
        current_url = start_url
        hops = 0
        cfg = self.config

        while True:
            parts = urlsplit(current_url)
            host = parts.netloc

            # Ensure rate limiting and concurrency slot coordination
            async with self._semaphore:
                await self._limiter.wait(host)
                try:
                    response = await self._client.get(current_url)
                except httpx.HTTPError as exc:
                    return None, exc, None, current_url, hops

            # Check for redirect status
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("location")
                if not location:
                    return response, None, None, current_url, hops

                next_url = urljoin(current_url, location)
                hops += 1

                if hops > cfg.max_redirects:
                    return response, None, Status.REDIRECT_LOOP, next_url, hops

                next_parts = urlsplit(next_url)
                if next_parts.scheme not in {"http", "https"}:
                    return response, None, Status.INVALID_URL, next_url, hops

                if not cfg.allow_private_ips and is_private_host(next_parts.netloc):
                    return response, None, Status.BLOCKED, next_url, hops

                # If redirected to a new host, check destination robots.txt
                if cfg.respect_robots and next_parts.netloc != host:
                    allowed = await self._robots.allowed(next_url)
                    if not allowed:
                        log_info("redirect blocked by robots.txt", url=next_url)
                        return response, None, Status.BLOCKED, next_url, hops

                current_url = next_url
                continue

            return response, None, None, current_url, hops

    async def _process_response(self, page: Page, response: httpx.Response) -> None:
        """Process HTTP response: validate size, inspect content type, and extract text."""
        page.http_status = response.status_code
        content_type = response.headers.get("content-type", "")
        page.content_type = content_type

        # Check response size limit
        content_length_str = response.headers.get("content-length")
        if (
            content_length_str
            and content_length_str.isdigit()
            and int(content_length_str) > self.config.max_response_bytes
        ):
            page.status = Status.TOO_LARGE
            page.error = (
                f"Response size ({content_length_str} bytes) exceeds limit "
                f"({self.config.max_response_bytes} bytes)"
            )
            return

        body_bytes = response.content
        if len(body_bytes) > self.config.max_response_bytes:
            page.status = Status.TOO_LARGE
            page.error = (
                f"Response body ({len(body_bytes)} bytes) exceeds limit "
                f"({self.config.max_response_bytes} bytes)"
            )
            return

        if not response.is_success:
            page.status = Status.HTTP_ERROR
            page.error = describe_failure(response, None)
            log_warning("http error", url=page.url, status=page.http_status)
            return

        if "html" not in content_type.lower():
            page.status = Status.NOT_HTML
            return

        title, text = await self._clean(response.text)
        page.title = title
        page.text = text
        page.word_count = len(text.split()) if text else 0
        log_debug("fetched", url=page.url, status=page.status)

    async def _clean(self, html: str) -> tuple[str | None, str]:
        """Parse and extract text using thread pool or process pool."""
        if self._pool is None:
            return await asyncio.to_thread(html_to_text, html)
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._pool, html_to_text, html)
