from __future__ import annotations

from pathlib import Path
from urllib.parse import urldefrag, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

USER_AGENT = "RynoviLearningBot/1.0 (+https://github.com/AGmitmanipal/web-fetcher)"

SKIP_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".mp4",
    ".mp3",
    ".wav",
    ".webm",
    ".css",
    ".js",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".exe",
}


def normalize_url(url: str) -> str | None:
    """Normalize HTTP(S) URLs, stripping whitespace, fragments, credentials, and default ports."""
    cleaned = url.strip()
    if not cleaned:
        return None
    try:
        parts = urlsplit(urldefrag(cleaned)[0])

        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
            return None
        if parts.username or parts.password:
            return None

        scheme = parts.scheme.lower()
        host = parts.hostname.lower()
        if ":" in host:
            host = f"[{host}]"

        port = parts.port
        if (
            port is None
            or (scheme == "http" and port == 80)
            or (scheme == "https" and port == 443)
        ):
            netloc = host
        else:
            netloc = f"{host}:{port}"

        return urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))
    except ValueError:
        return None


def is_page_url(url: str) -> bool:
    """Return whether a URL does not end in a skipped non-page file extension."""
    path = urlsplit(url).path.lower()
    return not any(path.endswith(extension) for extension in SKIP_EXTENSIONS)


def load_urls_file(path: str | Path) -> list[str]:
    """Read and normalize seed URLs from a text file, skipping comments and duplicates."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"URL file not found: {file_path}")

    urls: list[str] = []
    seen: set[str] = set()
    for raw_line in file_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        normalized = normalize_url(line)
        if not normalized:
            raise ValueError(f"Invalid URL in {file_path}: {line!r}")
        if normalized not in seen:
            seen.add(normalized)
            urls.append(normalized)

    if not urls:
        raise ValueError(f"No URLs found in {file_path}")
    return urls


def load_local_robots(path: str | Path, user_agent: str) -> tuple[RobotFileParser, float | None]:
    """Parse local bot rules from robot.txt, returning (RobotFileParser, crawl_delay)."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Robots rules file not found: {file_path}")

    lines = file_path.read_text(encoding="utf-8").splitlines()
    parser = RobotFileParser()
    parser.parse(lines)

    # Stdlib RobotFileParser only parses integer Crawl-delay; support float delays too.
    crawl_delay: float | None = None
    ua_lower = user_agent.lower()
    active_group = False
    for raw_line in lines:
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        key_lower = key.lower()
        if key_lower == "user-agent":
            agent = value.lower()
            active_group = agent == "*" or ua_lower.startswith(agent) or agent in ua_lower
        elif key_lower == "crawl-delay" and active_group:
            try:
                crawl_delay = max(0.0, float(value))
            except ValueError:
                pass

    return parser, crawl_delay
