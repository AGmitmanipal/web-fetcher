"""Repeatable local benchmark comparing 1 worker vs multiple workers.

Starts a controlled local HTTP server on 127.0.0.1 with 12 pages across 1 host,
simulating a 50ms server response latency per page.

Run:
    python benchmark.py
"""

from __future__ import annotations

import asyncio
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from crawler_engine import Crawler

TOTAL_PAGES = 12
LATENCY_S = 0.05


class BenchmarkHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/robots.txt":
            self.send_response(404)
            self.end_headers()
            return
        time.sleep(LATENCY_S)
        links = "".join(f"<a href='/page/{i}'>Page {i}</a>" for i in range(1, TOTAL_PAGES))
        body = (
            f"<html><head><title>Bench {self.path}</title></head>"
            f"<body><main><p>Benchmark content</p>{links}</main></body></html>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


async def run_case(start_url: str, workers: int, delay: float) -> tuple[float, int, int]:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / f"bench_{workers}.db"
        t0 = time.perf_counter()
        crawler = Crawler(
            start_url=start_url,
            max_pages=TOTAL_PAGES,
            max_depth=1,
            workers=workers,
            delay=delay,
            use_sitemaps=False,
            database=str(db_path),
            quiet=True,
        )
        summary = await crawler.run()
        elapsed = time.perf_counter() - t0
        return elapsed, int(summary["ok_pages"]), int(summary["error_pages"])


async def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), BenchmarkHandler)
    addr = server.server_address
    port = addr[1] if isinstance(addr, tuple) else 0
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    start_url = f"http://127.0.0.1:{port}/"
    try:
        print(f"Benchmark: {TOTAL_PAGES} pages, 1 host, {LATENCY_S*1000:.0f}ms simulated latency, delay=0.0s")
        for workers in (1, 4):
            elapsed, ok_pages, err_pages = await run_case(start_url, workers=workers, delay=0.0)
            print(f"  workers={workers}: elapsed={elapsed:.3f}s  ok={ok_pages}  errors={err_pages}")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    asyncio.run(main())
