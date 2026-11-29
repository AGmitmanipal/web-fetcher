"""Configuration options and validation for the web fetcher."""

from dataclasses import dataclass
from typing import Final

DEFAULT_USER_AGENT: Final[str] = "AnayBot/0.1 (+mailto:ghodeanay@gmail.com)"
DEFAULT_MAX_RESPONSE_BYTES: Final[int] = 10 * 1024 * 1024  # 10 MB limit


@dataclass(frozen=True, slots=True)
class FetchConfig:
    concurrency: int = 10  # Maximum concurrent requests across all hosts (>= 1)
    per_host_rps: float = 10.0  # Max requests per second to any single host (0 = unlimited)
    timeout_s: float = 10.0  # HTTP request timeout in seconds (connect/read/write) (> 0)
    max_attempts: int = 4  # Total attempts per URL: 1 initial try + retries (>= 1)
    backoff_base_s: float = 0.5  # Base retry backoff in seconds (> 0)
    backoff_cap_s: float = 8.0  # Maximum backoff delay in seconds (>= backoff_base_s)
    max_retry_after_s: float = (
        60.0  # Maximum Retry-After delay to wait; aborts retry if server requests longer
    )
    max_redirects: int = 10  # Maximum number of redirects to follow per URL (>= 0)
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES  # Max bytes to download per page (>= 1024)
    clean_workers: int = 0  # HTML cleaning workers: 0 uses thread pool; >0 uses ProcessPoolExecutor
    respect_robots: bool = True  # Whether to check and respect robots.txt rules
    user_agent: str = DEFAULT_USER_AGENT  # Identifiable User-Agent header
    allow_private_ips: bool = (
        False  # When False, blocks requests to loopback/private IP ranges (SSRF protection)
    )

    def __post_init__(self) -> None:
        if self.concurrency < 1:
            raise ValueError(f"concurrency must be >= 1, got {self.concurrency}")
        if self.per_host_rps < 0:
            raise ValueError(f"per_host_rps must be >= 0, got {self.per_host_rps}")
        if self.timeout_s <= 0:
            raise ValueError(f"timeout_s must be > 0, got {self.timeout_s}")
        if self.max_attempts < 1:
            raise ValueError(f"max_attempts must be >= 1, got {self.max_attempts}")
        if self.backoff_base_s <= 0:
            raise ValueError(f"backoff_base_s must be > 0, got {self.backoff_base_s}")
        if self.backoff_cap_s < self.backoff_base_s:
            raise ValueError(
                f"backoff_cap_s ({self.backoff_cap_s}) cannot be less than "
                f"backoff_base_s ({self.backoff_base_s})"
            )
        if self.max_retry_after_s < 0:
            raise ValueError(f"max_retry_after_s must be >= 0, got {self.max_retry_after_s}")
        if self.max_redirects < 0:
            raise ValueError(f"max_redirects must be >= 0, got {self.max_redirects}")
        if self.max_response_bytes < 1024:
            raise ValueError(f"max_response_bytes must be >= 1024, got {self.max_response_bytes}")
        if self.clean_workers < 0:
            raise ValueError(f"clean_workers must be >= 0, got {self.clean_workers}")
        if not self.user_agent.strip():
            raise ValueError("user_agent must not be empty")
