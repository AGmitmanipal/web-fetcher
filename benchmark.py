"""Repeatable local benchmark comparing 1 worker vs multiple workers.

Starts a controlled local HTTP server on 127.0.0.1 with 12 pages across 1 host,
simulating a 50ms server response latency per page. Repeats each configuration
five times and reports observed server-side request overlap and median elapsed time.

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
REPEATS = 5


class BenchmarkHandler(BaseHTTPRequestHandler):
    active_requests = 0
    peak_requests = 0
    request_count = 0
    metrics_lock = threading.Lock()

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/robots.txt":
            self.send_response(404)
            self.end_headers()
            return

        with self.metrics_lock:
            type(self).active_requests += 1
            type(self).request_count += 1
            type(self).peak_requests = max(type(self).peak_requests, type(self).active_requests)
        try:
            time.sleep(LATENCY_S)
            links = "".join(
                f"<a href='/page/{i}'>Page {i}</a>" for i in range(1, TOTAL_PAGES)
            )
            body = (
                f"<html><head><title>Bench {self.path}</title></head>"
                f"<body><main><p>Benchmark content</p>{links}</main></body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        finally:
            with self.metrics_lock:
                type(self).active_requests -= 1

    def log_message(self, format: str, *args: object) -> None:
        return


async def run_case(
    start_url: str, workers: int, delay: float
) -> tuple[float, int, int, int, int]:
    with BenchmarkHandler.metrics_lock:
        BenchmarkHandler.active_requests = 0
        BenchmarkHandler.peak_requests = 0
        BenchmarkHandler.request_count = 0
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
        with BenchmarkHandler.metrics_lock:
            peak_requests = BenchmarkHandler.peak_requests
            request_count = BenchmarkHandler.request_count
        return (
            elapsed,
            int(summary["ok_pages"]),
            int(summary["error_pages"]),
            peak_requests,
            request_count,
        )


async def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), BenchmarkHandler)
    addr = server.server_address
    port = addr[1] if isinstance(addr, tuple) else 0
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    start_url = f"http://127.0.0.1:{port}/"
    try:
        print(
            f"Benchmark conditions: {TOTAL_PAGES} max pages, 1 local host, "
            f"{LATENCY_S * 1000:.0f}ms simulated page latency, delay=0.0s, "
            f"{REPEATS} repetitions per worker count"
        )
        results: dict[int, list[tuple[float, int, int, int, int]]] = {}
        for workers in (1, 4):
            cases = []
            for repetition in range(1, REPEATS + 1):
                case = await run_case(start_url, workers=workers, delay=0.0)
                cases.append(case)
                elapsed, ok_pages, err_pages, peak, requests = case
                print(
                    f"  workers={workers} run={repetition}: elapsed={elapsed:.3f}s "
                    f"ok={ok_pages} errors={err_pages} peak_concurrent={peak} "
                    f"page_requests={requests}"
                )
            results[workers] = cases

        for workers, cases in results.items():
            elapsed_values = [case[0] for case in cases]
            ok_total = sum(case[1] for case in cases)
            error_total = sum(case[2] for case in cases)
            peak_values = [case[3] for case in cases]
            print(
                f"  workers={workers} median={sorted(elapsed_values)[len(cases) // 2]:.3f}s "
                f"aggregate_ok={ok_total} aggregate_errors={error_total} "
                f"peak_concurrent_max={max(peak_values)} "
                f"parallelism_verified={max(peak_values) >= 2}"
            )
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == "__main__":
    asyncio.run(main())
