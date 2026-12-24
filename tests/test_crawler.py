from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import json
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest

from crawler_engine import Crawler, _parse_retry_after_seconds, extract_html_content
from crawler_storage import PageStore
from crawler_urls import is_page_url, load_local_robots, load_urls_file, normalize_url


def test_normalize_url_valid_and_invalid() -> None:
    assert normalize_url("https://Example.COM:443/docs#intro") == "https://example.com/docs"
    assert normalize_url("http://example.com:80") == "http://example.com/"
    assert normalize_url("https://example.com:8443/a?x=1") == "https://example.com:8443/a?x=1"
    assert normalize_url("mailto:test@example.com") is None
    assert normalize_url("javascript:void(0)") is None
    assert normalize_url("https://user:pass@example.com/") is None
    assert normalize_url("   ") is None


def test_is_page_url() -> None:
    assert is_page_url("https://example.com/docs/entropy") is True
    assert is_page_url("https://example.com/page.html") is True
    assert is_page_url("https://example.com/diagram.png") is False
    assert is_page_url("https://example.com/paper.PDF") is False
    assert is_page_url("https://example.com/archive.zip") is False


def test_extract_html_content_keeps_nav_links_and_strips_noise() -> None:
    html = """
    <html>
      <head><title>Entropy Notes</title></head>
      <body>
        <nav><a href="/about">About</a></nav>
        <script>console.log("ignore");</script>
        <main>
          <h1>Entropy</h1>
          <p>Uncertainty measured in bits.</p>
          <a href="/next#section">Next</a>
        </main>
        <footer>Footer text</footer>
      </body>
    </html>
    """
    title, text, links = extract_html_content(html, "https://example.com/docs/start")
    assert title == "Entropy Notes"
    assert "Uncertainty measured in bits." in text
    assert "ignore" not in text
    assert "Footer text" not in text
    assert links == ["https://example.com/about", "https://example.com/next"]


def test_page_store_migration_and_jsonl_export(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE pages (
            url TEXT PRIMARY KEY,
            depth INTEGER,
            status INTEGER,
            title TEXT,
            error TEXT
        );
        CREATE TABLE links (
            source TEXT NOT NULL,
            destination TEXT NOT NULL,
            PRIMARY KEY (source, destination)
        );
        """
    )
    conn.close()

    with PageStore(str(db_path)) as store:
        store.save_page(
            "https://example.com/",
            0,
            200,
            "Home",
            None,
            final_url="https://example.com/",
            word_count=5,
            text="Hello world from crawler",
            fetched_at="2026-12-03T12:00:00+00:00",
        )
        store.save_links("https://example.com/", ["https://example.com/a"])
        store.commit()

        summary = store.get_summary()
        assert summary["total_pages"] == 1
        assert summary["ok_pages"] == 1
        assert summary["total_words"] == 5
        assert summary["total_links"] == 1

        jsonl_path = tmp_path / "out.jsonl"
        count = store.export_jsonl(jsonl_path)
        assert count == 1
        record = json.loads(jsonl_path.read_text(encoding="utf-8").strip())
        assert record["title"] == "Home"
        assert record["word_count"] == 5


def test_crawler_end_to_end_robots_sitemap_redirects_and_limits(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(
                200,
                text=(
                    "User-agent: *\n"
                    "Disallow: /blocked\n"
                    "Sitemap: https://example.com/sitemap.xml\n"
                ),
                request=request,
            )
        if path == "/sitemap.xml":
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                "<url><loc>https://example.com/from-sitemap</loc></url>"
                "</urlset>"
            )
            return httpx.Response(200, text=xml, request=request)
        if path == "/":
            html = (
                "<html><head><title>Root</title></head><body>"
                "<a href='/redirect-me'>Go</a>"
                "<a href='/blocked'>Secret</a>"
                "<a href='https://other.org/ext'>External</a>"
                "<a href='/pic.jpg'>Image</a>"
                "</body></html>"
            )
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text=html,
                request=request,
            )
        if path == "/from-sitemap":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text="<html><head><title>Sitemap Page</title></head><body><p>Indexed</p></body></html>",
                request=request,
            )
        if path == "/redirect-me":
            return httpx.Response(
                301,
                headers={"Location": "/final-page"},
                request=request,
            )
        if path == "/final-page":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text="<html><head><title>Final</title></head><body><p>Reached after redirect</p></body></html>",
                request=request,
            )
        return httpx.Response(404, request=request)

    db_path = tmp_path / "crawl.db"
    transport = httpx.MockTransport(handler)
    crawler = Crawler(
        start_url="https://example.com/",
        max_pages=10,
        max_depth=2,
        workers=2,
        delay=0.0,
        database=str(db_path),
        transport=transport,
        quiet=True,
    )
    summary = asyncio.run(crawler.run())
    pages_by_url = {p["url"]: p for p in summary["pages"]}

    assert pages_by_url["https://example.com/"]["status"] == 200
    assert pages_by_url["https://example.com/from-sitemap"]["title"] == "Sitemap Page"
    assert pages_by_url["https://example.com/redirect-me"]["final_url"] == "https://example.com/final-page"
    assert pages_by_url["https://example.com/blocked"]["error"] == "Blocked by robots.txt"
    assert "https://other.org/ext" not in pages_by_url
    assert "https://example.com/pic.jpg" not in pages_by_url


def test_crawler_retries_transient_503_and_respects_offsite_redirect(tmp_path: Path) -> None:
    attempts = 0
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        if request.url.path == "/":
            attempts += 1
            if attempts < 3:
                return httpx.Response(503, request=request)
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text="<html><head><title>Recovered</title></head><body><a href='/leave'>Leave</a></body></html>",
                request=request,
            )
        if request.url.path == "/leave":
            return httpx.Response(
                302,
                headers={"Location": "https://outside.example.org/"},
                request=request,
            )
        return httpx.Response(404, request=request)

    crawler = Crawler(
        start_url="https://example.com/",
        max_pages=5,
        max_depth=1,
        workers=2,
        delay=0.0,
        retries=3,
        database=str(tmp_path / "retry.db"),
        transport=httpx.MockTransport(handler),
        sleep=fake_sleep,
        quiet=True,
    )
    summary = asyncio.run(crawler.run())
    pages_by_url = {p["url"]: p for p in summary["pages"]}

    assert attempts == 3
    assert len(slept) == 2
    assert pages_by_url["https://example.com/"]["status"] == 200
    assert "Off-site redirect" in pages_by_url["https://example.com/leave"]["error"]


def test_crawler_stops_when_robots_forbids_crawl(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(403, request=request)
        raise AssertionError("Should not fetch pages when robots.txt returns 403")

    crawler = Crawler(
        start_url="https://example.com/",
        max_pages=5,
        max_depth=1,
        workers=1,
        delay=0.0,
        database=str(tmp_path / "stopped.db"),
        transport=httpx.MockTransport(handler),
        quiet=True,
    )
    summary = asyncio.run(crawler.run())
    assert summary["total_pages"] == 0


def test_crawler_validation_errors() -> None:
    with pytest.raises(ValueError, match="Start URL"):
        Crawler("ftp://example.com", 5, 1, 1, 0.0, ":memory:")
    with pytest.raises(ValueError, match="max_pages"):
        Crawler("https://example.com", 0, 1, 1, 0.0, ":memory:")


def test_load_urls_file_and_local_robots(tmp_path: Path) -> None:
    urls_file = tmp_path / "url.txt"
    urls_file.write_text(
        "# comment\n\nhttps://Example.COM/a#top\nhttps://example.com/a\nhttps://other.org/b\n",
        encoding="utf-8",
    )
    loaded = load_urls_file(urls_file)
    assert loaded == ["https://example.com/a", "https://other.org/b"]

    robots_file = tmp_path / "robot.txt"
    robots_file.write_text(
        "User-agent: RynoviLearningBot\nCrawl-delay: 0.75\nDisallow: /private/\nAllow: /\n",
        encoding="utf-8",
    )
    parser, delay = load_local_robots(robots_file, "RynoviLearningBot/1.0")
    assert delay == 0.75
    assert parser.can_fetch("RynoviLearningBot/1.0", "https://example.com/public") is True
    assert parser.can_fetch("RynoviLearningBot/1.0", "https://example.com/private/x") is False


def test_crawler_multi_seed_and_local_robots_file(tmp_path: Path) -> None:
    urls_file = tmp_path / "url.txt"
    urls_file.write_text("https://alpha.test/\nhttps://beta.test/\n", encoding="utf-8")

    robots_file = tmp_path / "robot.txt"
    robots_file.write_text(
        "User-agent: *\nCrawl-delay: 0.0\nDisallow: /secret\n",
        encoding="utf-8",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(404, request=request)
        if host == "alpha.test" and path == "/":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text="<html><head><title>Alpha</title></head><body><a href='/secret'>Secret</a><a href='/open'>Open</a></body></html>",
                request=request,
            )
        if host == "alpha.test" and path == "/open":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text="<html><head><title>Alpha Open</title></head><body><p>Allowed</p></body></html>",
                request=request,
            )
        if host == "beta.test" and path == "/":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text="<html><head><title>Beta</title></head><body><p>Beta content</p></body></html>",
                request=request,
            )
        return httpx.Response(404, request=request)

    crawler = Crawler(
        start_urls=load_urls_file(urls_file),
        robots_file=robots_file,
        use_sitemaps=False,
        max_pages=10,
        max_depth=1,
        workers=2,
        delay=0.0,
        database=str(tmp_path / "multi.db"),
        transport=httpx.MockTransport(handler),
        quiet=True,
    )
    summary = asyncio.run(crawler.run())
    pages_by_url = {p["url"]: p for p in summary["pages"]}

    assert pages_by_url["https://alpha.test/"]["status"] == 200
    assert pages_by_url["https://alpha.test/open"]["status"] == 200
    assert pages_by_url["https://alpha.test/secret"]["error"] == "Blocked by local robot.txt"
    assert pages_by_url["https://beta.test/"]["status"] == 200


def test_cli_help_and_inspect(tmp_path: Path) -> None:
    help_proc = subprocess.run(
        [sys.executable, "crawler.py", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_proc.returncode == 0
    assert "--max-pages" in help_proc.stdout

    db_path = tmp_path / "cli_test.db"
    with PageStore(str(db_path)) as store:
        store.save_page("https://example.com/", 0, 200, "CLI Test", None, word_count=3)
        store.commit()

    inspect_proc = subprocess.run(
        [sys.executable, "crawler.py", "--inspect", "--database", str(db_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert inspect_proc.returncode == 0
    assert "CLI Test" in inspect_proc.stdout


def test_parse_retry_after_http_date_and_seconds() -> None:
    assert _parse_retry_after_seconds("15") == 15.0
    future = datetime.now(UTC) + timedelta(seconds=30)
    parsed = _parse_retry_after_seconds(format_datetime(future, usegmt=True))
    assert parsed is not None
    assert 20.0 <= parsed <= 31.0
    assert _parse_retry_after_seconds("not-a-date") is None


def test_streaming_oversized_response_aborts_without_content_length(tmp_path: Path) -> None:
    class ChunkedStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            for _ in range(20):
                yield b"x" * 200

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            stream=ChunkedStream(),
            request=request,
        )

    crawler = Crawler(
        start_url="https://example.com/",
        max_pages=2,
        max_depth=0,
        workers=1,
        delay=0.0,
        max_response_bytes=500,
        database=str(tmp_path / "oversized.db"),
        transport=httpx.MockTransport(handler),
        quiet=True,
    )
    summary = asyncio.run(crawler.run())
    assert summary["pages"][0]["error"] == "Response body exceeds max size limit"


def test_ssrf_block_private_ips(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        return httpx.Response(
            302,
            headers={"Location": "http://127.0.0.1:8080/admin"},
            request=request,
        )

    crawler = Crawler(
        start_url="https://example.com/",
        max_pages=2,
        max_depth=0,
        workers=1,
        delay=0.0,
        block_private_ips=True,
        database=str(tmp_path / "ssrf.db"),
        transport=httpx.MockTransport(handler),
        quiet=True,
    )
    summary = asyncio.run(crawler.run())
    assert "restricted/private host blocked" in summary["pages"][0]["error"]


def test_resume_crawls_pending_frontier_only(tmp_path: Path) -> None:
    db_path = tmp_path / "resume.db"
    with PageStore(str(db_path)) as store:
        store.save_page("https://example.com/", 0, 200, "Home", None, word_count=5)
        store.enqueue_frontier("https://example.com/", 0)
        store.mark_frontier_done("https://example.com/")
        store.enqueue_frontier("https://example.com/next", 1)
        store.commit()

    fetched: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        fetched.append(str(request.url))
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            text="<html><head><title>Next</title></head><body><p>Resumed page</p></body></html>",
            request=request,
        )

    crawler = Crawler(
        start_url="https://example.com/",
        max_pages=5,
        max_depth=1,
        workers=1,
        delay=0.0,
        resume=True,
        use_sitemaps=False,
        database=str(db_path),
        transport=httpx.MockTransport(handler),
        quiet=True,
    )
    summary = asyncio.run(crawler.run())
    assert fetched == ["https://example.com/next"]
    assert summary["total_pages"] == 2
    assert summary["pending_pages"] == 0
    assert summary["crawl_status"] == "completed"
