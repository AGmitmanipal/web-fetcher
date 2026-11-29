"""Structured machine-readable JSON logging."""

import json
import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from rich.console import Console

log = logging.getLogger("web_fetcher")

SENSITIVE_PARAM_NAMES = frozenset(
    {"token", "secret", "password", "key", "api_key", "apikey", "auth", "access_token"}
)


def sanitize_url(url: str) -> str:
    """Sanitize URL by removing userinfo credentials and masking sensitive query params."""
    try:
        parts = urlsplit(url)
        # Remove userinfo (username:password)
        netloc = parts.netloc
        if "@" in netloc:
            netloc = netloc.split("@")[-1]

        # Mask sensitive query params
        if parts.query:
            params = parse_qsl(parts.query, keep_blank_values=True)
            sanitized_params = [
                (k, "[REDACTED]" if k.lower() in SENSITIVE_PARAM_NAMES else v) for k, v in params
            ]
            query = urlencode(sanitized_params)
        else:
            query = ""

        return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))
    except Exception:
        return url


class JsonFormatter(logging.Formatter):
    """Formats log records as one JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        fields = getattr(record, "fields", {})
        cleaned_fields: dict[str, Any] = {}
        for k, v in fields.items():
            if k == "url" and isinstance(v, str):
                cleaned_fields[k] = sanitize_url(v)
            else:
                cleaned_fields[k] = v

        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "event": record.getMessage(),
            **cleaned_fields,
        }
        return json.dumps(payload, default=str)


class ConsoleHandler(logging.Handler):
    """Prints through Rich console to stderr, preventing disruption of progress bars."""

    def __init__(self, console: Console) -> None:
        super().__init__()
        self.console = console

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self.console.print(msg, markup=False, highlight=False, soft_wrap=True)
        except Exception:
            self.handleError(record)


def log_debug(event: str, **fields: object) -> None:
    log.debug(event, extra={"fields": fields})


def log_info(event: str, **fields: object) -> None:
    log.info(event, extra={"fields": fields})


def log_warning(event: str, **fields: object) -> None:
    log.warning(event, extra={"fields": fields})


def log_error(event: str, **fields: object) -> None:
    log.error(event, extra={"fields": fields})


def setup_logging(console: Console, level: str = "info") -> None:
    handler = ConsoleHandler(console)
    handler.setFormatter(JsonFormatter())
    log.handlers = [handler]
    log.setLevel(level.upper())
    log.propagate = False
