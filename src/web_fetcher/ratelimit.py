"""Per-host rate limiting: ensures at least 1/rps seconds between requests to the same host."""

import asyncio
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable


class HostRateLimiter:
    """Limits request rate on a per-host basis.

    Each host is tracked independently with its own lock so slow or rate-limited
    hosts do not block requests to other hosts. The lock ensures that when tasks
    wait on concurrency slots and are released together, they do not bunch
    together when sending requests to the same destination host.
    """

    def __init__(
        self,
        rps: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._interval = 1.0 / rps if rps > 0 else 0.0
        self._clock = clock
        self._sleep = sleep
        self._last_scheduled: dict[str, float] = {}
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    @property
    def rps(self) -> float:
        return 1.0 / self._interval if self._interval > 0 else 0.0

    async def wait(self, host: str) -> None:
        """Wait until enough time has passed to safely issue a request to `host`."""
        if self._interval <= 0 or not host:
            return

        async with self._locks[host]:
            now = self._clock()
            last = self._last_scheduled.get(host, 0.0)
            earliest = last + self._interval
            if now < earliest:
                delay = earliest - now
                await self._sleep(delay)
                now = self._clock()
            self._last_scheduled[host] = now
