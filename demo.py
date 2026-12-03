"""Self-contained runnable demo showing the async web crawler end-to-end.

Starts a local HTTP test server on 127.0.0.1 with:
- /robots.txt (disallowing /private/ and pointing to /sitemap.xml)
- /sitemap.xml (advertising /docs/entropy)
- Multi-depth HTML pages about Information Theory & Coding
- A same-site redirect (/old-home -> /docs/huffman)
- A non-HTML asset (/diagram.png)
- A disallowed URL (/private/secret)

Run:
    python demo.py
"""

from __future__ import annotations

import asyncio
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from crawler import print_summary
from crawler_engine import Crawler
from crawler_storage import PageStore

ROUTES: dict[str, tuple[int, str, bytes, dict[str, str]]] = {
    "/robots.txt": (
        200,
        "text/plain",
        b"User-agent: *\nDisallow: /private/\nSitemap: http://127.0.0.1:{port}/sitemap.xml\n",
        {},
    ),
    "/sitemap.xml": (
        200,
        "application/xml",
        (
            b'<?xml version="1.0" encoding="UTF-8"?>\n'
            b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            b"  <url><loc>http://127.0.0.1:{port}/docs/entropy</loc></url>\n"
            b"</urlset>\n"
        ),
        {},
    ),
    "/": (
        200,
        "text/html; charset=utf-8",
        (
            b"<html><head><title>Info Theory Home</title></head><body>"
            b"<nav><a href='/docs/huffman'>Huffman</a> | <a href='/old-home'>Old Link</a></nav>"
            b"<main><h1>Information Theory Study Hub</h1>"
            b"<p>Explore entropy, source coding, and error correction.</p>"
            b"<a href='/private/secret'>Secret Notes</a> | "
            b"<a href='/diagram.png'>Diagram</a></main>"
            b"</body></html>"
        ),
        {},
    ),
    "/docs/entropy": (
        200,
        "text/html; charset=utf-8",
        (
            b"<html><head><title>Shannon Entropy</title></head><body><main>"
            b"<h1>Shannon Entropy</h1>"
            b"<p>Entropy quantifies the average uncertainty of a random variable in bits.</p>"
            b"<a href='/docs/channel-capacity'>Channel Capacity</a>"
            b"</main></body></html>"
        ),
        {},
    ),
    "/docs/huffman": (
        200,
        "text/html; charset=utf-8",
        (
            b"<html><head><title>Huffman Coding</title></head><body><main>"
            b"<h1>Huffman Coding</h1>"
            b"<p>Huffman coding constructs optimal prefix-free variable-length codes.</p>"
            b"</main></body></html>"
        ),
        {},
    ),
    "/docs/channel-capacity": (
        200,
        "text/html; charset=utf-8",
        (
            b"<html><head><title>Channel Capacity</title></head><body><main>"
            b"<h1>Channel Capacity</h1>"
            b"<p>The noisy-channel coding theorem establishes reliable communication limits.</p>"
            b"</main></body></html>"
        ),
        {},
    ),
    "/old-home": (
        301,
        "text/html",
        b"Moved",
        {"Location": "/docs/huffman"},
    ),
    "/private/secret": (
        200,
        "text/html",
        b"<html><head><title>Secret</title></head><body><p>Should never be fetched.</p></body></html>",
        {},
    ),
    "/diagram.png": (
        200,
        "image/png",
        b"\x89PNG\r\n\x1a\n",
        {},
    ),
}


class DemoHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        route = ROUTES.get(self.path)
        if route is None:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not Found")
            return

        status, content_type, body, extra_headers = route
        addr = self.server.server_address
        port = addr[1] if isinstance(addr, tuple) else 0
        body = body.replace(b"{port}", str(port).encode("ascii"))
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra_headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return  # Keep terminal output focused on the crawler logs


async def run_demo() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), DemoHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "demo_crawler.db"
        jsonl_path = Path(tmpdir) / "demo_pages.jsonl"
        start_url = f"http://127.0.0.1:{port}/"
        print(f"Starting demo crawl against local server: {start_url}\n")

        try:
            crawler = Crawler(
                start_url=start_url,
                max_pages=20,
                max_depth=2,
                workers=3,
                delay=0.1,
                database=str(db_path),
                fresh=True,
            )
            summary = await crawler.run()
            print_summary(summary, str(db_path))

            with PageStore(str(db_path)) as store:
                exported = store.export_jsonl(jsonl_path)
                print(f"\nExported {exported} records to {jsonl_path}")
                print("Sample JSONL line:")
                print(" ", jsonl_path.read_text(encoding="utf-8").splitlines()[0])
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    asyncio.run(run_demo())
