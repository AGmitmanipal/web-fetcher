# Async Website Crawler (`web-fetcher`)

A clean, polite, asynchronous Python website crawler built with `asyncio`, `HTTPX`, `BeautifulSoup`, and `SQLite`.

Given a starting URL, it reads `robots.txt` and XML sitemaps, crawls same-site HTML pages concurrently up to a configurable depth and page limit, respects request rate limits, retries transient failures, extracts readable page text and links, and stores everything in SQLite (with optional JSONL export).

---

## Project Structure

- [crawler.py](file:///d:/web-fetcher/crawler.py) — CLI entry point (`argparse`), validation, crawl summary, and `--inspect` / `--export-jsonl` options.
- [crawler_engine.py](file:///d:/web-fetcher/crawler_engine.py) — Async BFS worker queue, `asyncio.Semaphore` concurrency, rate limiting, `robots.txt` checking, same-site redirect handling, retries with jitter, and HTML text/link extraction.
- [crawler_sitemaps.py](file:///d:/web-fetcher/crawler_sitemaps.py) — Discovers seed URLs from `robots.txt` `Sitemap:` directives or `/sitemap.xml` (including `<sitemapindex>`).
- [crawler_storage.py](file:///d:/web-fetcher/crawler_storage.py) — SQLite storage (`pages` and `links` tables), automatic schema migration, summary queries, and JSONL export.
- [crawler_urls.py](file:///d:/web-fetcher/crawler_urls.py) — URL normalization (removing fragments, credentials, default ports) and non-page extension filtering.
- [demo.py](file:///d:/web-fetcher/demo.py) — Self-contained local demo server + crawler run so you can verify everything works offline in seconds.
- [tests/test_crawler.py](file:///d:/web-fetcher/tests/test_crawler.py) — Automated `pytest` suite covering URL logic, HTML extraction, SQLite storage, robots, sitemaps, redirects, retries, and CLI.

---

## Quick Start (Windows PowerShell)

### 1. Install Dependencies

```powershell
python -m pip install -r requirements.txt
```

For running tests and type checks:

```powershell
python -m pip install -r requirements-dev.txt
```

### 2. Run the Offline Demo (Guaranteed to Work Anywhere)

```powershell
python demo.py
```

This starts a temporary local HTTP server on `127.0.0.1`, crawls it with `robots.txt` + `sitemap.xml` + multi-depth links + redirects + blocked paths, saves to SQLite, exports JSONL, and prints the summary.

### 3. Crawl a Website via CLI

```powershell
# Crawl up to 15 pages at depth <= 2, saving to crawler.db
python crawler.py https://quotes.toscrape.com/ --max-pages 15 --max-depth 2 --delay 0.5 --fresh

# Inspect saved results anytime without re-crawling
python crawler.py --inspect --database crawler.db

# Export saved pages to JSON Lines (.jsonl)
python crawler.py --inspect --database crawler.db --export-jsonl pages.jsonl
```

---

## CLI Options

| Flag | Default | Description |
|---|---|---|
| `url` | — | Starting URL (`http://` or `https://`), optional with `--inspect` |
| `--max-pages` | `20` | Maximum unique URLs to enqueue and process |
| `--max-depth` | `2` | Maximum link hop depth from seed URLs |
| `--workers` | `3` | Maximum concurrent HTTP requests (`asyncio.Semaphore`) |
| `--delay` | `1.0` | Minimum seconds between request starts |
| `--timeout` | `10.0` | Per-request HTTP timeout in seconds |
| `--retries` | `2` | Retries on transient errors (`408`, `429`, `5xx`, timeouts) |
| `--no-robots` | `False` | Skip `robots.txt` checks (not recommended for public sites) |
| `--database` | `crawler.db` | SQLite database file path |
| `--fresh` | `False` | Clear existing rows in `--database` before crawling |
| `--export-jsonl` | — | Export stored pages to a `.jsonl` file |
| `--inspect` | `False` | Print summary of `--database` without crawling |

---

## Running Tests & Type Checks

```powershell
python -m pytest -v
python -m mypy crawler.py crawler_engine.py crawler_sitemaps.py crawler_storage.py crawler_urls.py demo.py tests/test_crawler.py
```

