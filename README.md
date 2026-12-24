# Async Web Crawler (`web-fetcher`)

A single-machine, polite, asynchronous Python web crawler built with `asyncio`, `HTTPX`, `BeautifulSoup`, and `SQLite`.

It is designed for learning backend engineering concepts (async I/O, worker pools, per-host rate limiting, `robots.txt` handling, retries, and SQLite persistence) and collecting readable text and link graphs from trusted websites.

---

## Features

- **Seed URLs via CLI or File**: Accepts a single URL argument or a list of seed URLs in [url.txt](url.txt) (`--urls-file`).
- **Async Worker Pool**: Creates up to `--workers` worker tasks to process the dynamically growing URL frontier. The `asyncio.Queue` itself is not bounded; the semaphore caps concurrent HTTP requests.
- **Local & Remote `robots.txt`**: Applies each site's `/robots.txt` rules along with optional local bot rules in [robot.txt](robot.txt) (`--robots-file`). This is not a claim of full RFC 9309 compliance.
- **Per-Host Rate Limiting**: Enforces `--delay` (and `Crawl-delay` if larger) independently per host without holding locks across `asyncio.sleep()`.
- **Redirects & Optional Private-IP Filter**: Follows same-host page redirects up to `--max-redirects`, checks `robots.txt` on targets, and offers a best-effort `--block-private-ips` filter for restricted destinations on outbound requests.
- **Streaming Size Limit**: Enforces `max_response_bytes` (default 5 MB) while streaming response chunks, aborting oversized downloads before buffering into memory.
- **Retries with Backoff & `Retry-After`**: Retries transient `408`, `429`, `5xx`, and network/timeout errors using exponential backoff with jitter, and parses `Retry-After` in both seconds and HTTP-date formats.
- **SQLite Persistence & Resumability**: Stores `pages`, `links`, `frontier`, and `crawl_state` in SQLite, supporting `--resume` after interruption and `--export-jsonl`.

---

## Architecture & Request Flow

```text
Seed URLs (CLI / url.txt)
        │
        ▼
  [frontier table + asyncio.Queue] ◄──(discovered same-host links, depth < max_depth)
        │
        ▼ (up to --workers worker tasks)
  [robots.txt check (local robot.txt + remote /robots.txt)]
        │
        ▼
  [Semaphore + Per-Host Rate Limiter]
        │
        ▼
  [Streaming HTTPX GET + Retries + Same-Host Redirects + Size Guard]
        │
        ▼
  [BeautifulSoup: extract links -> strip noise -> extract title & text]
        │
        ▼
  [SQLite: pages, links, frontier, crawl_state] ──► (optional JSONL export)
```

---

## Project Structure

- [url.txt](url.txt) — Seed URLs (one per line; `#` comments ignored).
- [robot.txt](robot.txt) — Local bot rules (`User-agent`, `Crawl-delay`, `Disallow`, `Allow`).
- [crawler.py](crawler.py) — CLI entry point (`argparse`), validation, summary, and JSONL export.
- [crawler_engine.py](crawler_engine.py) — Async worker pool, rate limiter, robots, streaming fetch, retries, and HTML extraction.
- [crawler_sitemaps.py](crawler_sitemaps.py) — XML sitemap (`<urlset>` and `<sitemapindex>`) discovery.
- [crawler_storage.py](crawler_storage.py) — SQLite storage, schema migrations, resumable frontier, and JSONL export.
- [crawler_urls.py](crawler_urls.py) — URL normalization, extension filtering, `url.txt` loader, and `robot.txt` parser.
- [demo.py](demo.py) — Live runnable demo using `url.txt` and `robot.txt`.
- [benchmark.py](benchmark.py) — Controlled local HTTP server benchmark comparing `workers=1` vs `workers=4`.
- [tests/test_crawler.py](tests/test_crawler.py) — Automated `pytest` suite using mocked HTTP responses.

---

## Setup & Usage (Windows PowerShell)

```powershell
# 1. Create and activate virtual environment
python -m venv .venv
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
python -m pip install -r requirements.txt -r requirements-dev.txt

# 3. Run the live demo (reads url.txt and robot.txt, saves to crawler.db)
python demo.py
```

### Common CLI Commands

```powershell
# Crawl using url.txt and robot.txt
python crawler.py --urls-file url.txt --robots-file robot.txt --max-pages 20 --max-depth 1 --fresh

# Crawl a single website
python crawler.py https://quotes.toscrape.com/ --max-pages 15 --max-depth 2 --delay 0.5 --fresh

# Resume an interrupted crawl
python crawler.py --urls-file url.txt --robots-file robot.txt --resume --database crawler.db

# Inspect saved results or export to JSONL
python crawler.py --inspect --database crawler.db --export-jsonl pages.jsonl
```

### Example Output

```text
--- Crawl Summary ---
Database:    crawler.db
Total pages: 12 (ok=11, errors=1, pending=0)
Crawl state: completed
Total words: 14,903
Total links: 1,640
```

---

## Operational Policies

- **URL Normalization**: Strips whitespace, `#fragments`, userinfo credentials, and default ports (`:80`, `:443`), lowercases scheme/host, and keeps query parameters intact.
- **robots.txt**: `401`/`403`/`5xx` or unreachable `/robots.txt` blocks crawling for that origin; `404` allows crawling.
- **Resumability**: `--resume` restores `pending` URLs from the `frontier` table and visited URLs from `pages` + `frontier`. In-flight URLs remain pending if interrupted before their result is saved. Increasing `max_pages` or `max_depth` reconsiders saved links; changing the seed URL list is rejected to prevent mixing separate crawls. URLs beyond a lowered `max_depth` remain pending.

---

## Running Tests & Benchmark

```powershell
python -m pytest -v
python -m mypy --strict crawler.py crawler_engine.py crawler_sitemaps.py crawler_storage.py crawler_urls.py demo.py benchmark.py tests/test_crawler.py
python benchmark.py
```

---

## Limitations & Security Boundaries

- **Trusted-User CLI Only**: Do not expose this CLI as a public URL-fetching service or accept untrusted URLs. `--block-private-ips` checks IP literals and DNS resolutions, including IPv6, across crawler request paths, but the check is not a complete SSRF defense: DNS can change between validation and connection, and user-space validation cannot guarantee the address used by the HTTP client. Network-level egress controls are required for stronger protection.
- **Robots Policy Is Best-Effort**: The crawler honors rules using Python's `RobotFileParser` and its own fetch/error policy; it does not implement or claim complete RFC 9309 compliance.
- **Single-Machine & SQLite**: Designed for single-process `asyncio` crawling; SQLite is not intended for multi-machine distributed writes.
- **Static HTML Only**: Does not execute JavaScript (SPAs require a headless browser like Playwright).

## Future Improvements

- Add structured JSON logging (`--log-level`).
- Support headless browser rendering for JavaScript-heavy pages.
- Add content-hash deduplication across URLs.
