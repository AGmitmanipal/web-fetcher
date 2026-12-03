from urllib.parse import urldefrag, urlsplit, urlunsplit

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
