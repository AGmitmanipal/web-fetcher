from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import deque
from collections.abc import Awaitable, Callable
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import httpx

from crawler_urls import USER_AGENT, is_page_url, normalize_url


async def sitemap_urls(
    base: str,
    max_pages: int,
    robot: RobotFileParser,
    same_site: Callable[[str], bool],
    request: Callable[[str], Awaitable[httpx.Response]],
    user_agent: str = USER_AGENT,
) -> list[str]:
    """Collect same-site page URLs from robots.txt Sitemap directives or /sitemap.xml."""
    pending = deque(robot.site_maps() or [base + "/sitemap.xml"])
    seen_sitemaps: set[str] = set()
    pages: list[str] = []
    seen_pages: set[str] = set()

    while pending and len(seen_sitemaps) < 10 and len(pages) < max_pages:
        sitemap = normalize_url(pending.popleft())
        if not sitemap or sitemap in seen_sitemaps or not same_site(sitemap):
            continue

        seen_sitemaps.add(sitemap)
        if not robot.can_fetch(user_agent, sitemap):
            continue

        try:
            response = await _fetch_sitemap(sitemap, same_site, request)
            if response is None:
                continue
            response.raise_for_status()
            root = ET.fromstring(response.content)
        except (httpx.HTTPError, ET.ParseError) as exc:
            print(f"Sitemap unavailable: {sitemap} ({exc})")
            continue

        kind = root.tag.rsplit("}", 1)[-1]
        for element in root:
            loc = next(
                (
                    child.text
                    for child in element
                    if child.tag.rsplit("}", 1)[-1] == "loc"
                ),
                None,
            )
            if not loc:
                continue

            url = normalize_url(urljoin(str(response.url), loc.strip()))
            if not url or not same_site(url):
                continue

            if kind == "sitemapindex":
                pending.append(url)
            elif kind == "urlset" and is_page_url(url) and url not in seen_pages:
                seen_pages.add(url)
                pages.append(url)
                if len(pages) >= max_pages:
                    break

    return pages


async def _fetch_sitemap(
    sitemap_url: str,
    same_site: Callable[[str], bool],
    request: Callable[[str], Awaitable[httpx.Response]],
    max_redirects: int = 3,
) -> httpx.Response | None:
    """Fetch a sitemap while safely following same-site redirects."""
    current = sitemap_url
    for _ in range(max_redirects + 1):
        response = await request(current)
        if response.is_redirect:
            location = response.headers.get("location")
            if not location:
                return None
            next_url = normalize_url(urljoin(current, location))
            if not next_url or not same_site(next_url):
                return None
            current = next_url
            continue
        return response
    return None
