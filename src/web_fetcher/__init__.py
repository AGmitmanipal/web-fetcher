"""web_fetcher: Asynchronous, polite, robust web content fetcher and cleaner."""

from web_fetcher.clean import html_to_text
from web_fetcher.config import DEFAULT_MAX_RESPONSE_BYTES, DEFAULT_USER_AGENT, FetchConfig
from web_fetcher.fetch import Fetcher
from web_fetcher.log import log_debug, log_error, log_info, log_warning, setup_logging
from web_fetcher.models import Page, Status
from web_fetcher.output import JsonlWriter, read_pages
from web_fetcher.ratelimit import HostRateLimiter
from web_fetcher.robots import RobotsCache

__all__ = [
    "Fetcher",
    "FetchConfig",
    "Page",
    "Status",
    "setup_logging",
    "DEFAULT_USER_AGENT",
    "DEFAULT_MAX_RESPONSE_BYTES",
    "JsonlWriter",
    "read_pages",
    "HostRateLimiter",
    "RobotsCache",
    "html_to_text",
    "log_info",
    "log_warning",
    "log_error",
    "log_debug",
]
