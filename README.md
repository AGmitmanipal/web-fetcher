# Async Website Crawler (`web-fetcher`)

A clean, polite, asynchronous Python web crawler built with `asyncio`, `HTTPX`, `BeautifulSoup`, and `SQLite`.

It reads seed URLs from `url.txt` (or a CLI URL), applies bot rules from `robot.txt` alongside each target website's remote `/robots.txt`, fetches pages and discovers links concurrently, extracts readable page text, and stores pages and link graphs in SQLite (`crawler.db`).

---

## Project Structure

- [url.txt](file:///d:/web-fetcher/url.txt) — Seed URLs to crawl (one per line; `#` comments supported).
- [robot.txt](file:///d:/web-fetcher/robot.txt) — Local bot rules (`User-agent`, `Crawl-delay`, `Disallow`, `Allow`) enforced alongside each site's `/robots.txt`.
- [crawler.py](file:///d:/web-fetcher/crawler.py) — CLI entry point (`argparse`), reading `url.txt` / `robot.txt` or a single URL, printing summaries, and exporting JSONL.
- [crawler_engine.py](file:///d:/web-fetcher/crawler_engine.py) — Async BFS worker queue, `asyncio.Semaphore` concurrency, per-host rate limiting, local + remote `robots.txt` checking, same-site redirect handling, retries with jitter, and HTML text/link extraction.
- [crawler_sitemaps.py](file:///d:/web-fetcher/crawler_sitemaps.py) — Discovers seed URLs from `robots.txt` `Sitemap:` directives or `/sitemap.xml`.
- [crawler_storage.py](file:///d:/web-fetcher/crawler_storage.py) — SQLite storage (`pages` and `links` tables), automatic schema migration, summary queries, and JSONL export.
- [crawler_urls.py](file:///d:/web-fetcher/crawler_urls.py) — URL normalization, file extension filtering, `url.txt` loader, and `robot.txt` parser.
- [demo.py](file:///d:/web-fetcher/demo.py) — Live runnable demo that loads `url.txt` + `robot.txt`, fetches real web pages and links, and saves them to `crawler.db`.
- [tests/test_crawler.py](file:///d:/web-fetcher/tests/test_crawler.py) — Automated `pytest` suite.

---

## Quick Start (Windows PowerShell)

### 1. Install Dependencies

```powershell
python -m pip install -r requirements.txt
```

For tests and type checks:

```powershell
python -m pip install -r requirements-dev.txt
```

### 2. Run the Live Demo (`url.txt` + `robot.txt` -> `crawler.db`)

Edit [url.txt](file:///d:/web-fetcher/url.txt) and [robot.txt](file:///d:/web-fetcher/robot.txt) as desired, then run:

```powershell
python demo.py
```

### 3. Use the CLI Directly

```powershell
# Crawl using url.txt and robot.txt, saving to crawler.db
python crawler.py --urls-file url.txt --robots-file robot.txt --max-pages 15 --max-depth 1 --fresh

# Or crawl a single starting URL (uses sitemap.xml + remote robots.txt)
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
| `url` | — | Optional single starting URL (`http://` or `https://`) |
| `--urls-file` | `url.txt` (when `url` omitted) | Path to file containing seed URLs |
| `--robots-file` | `robot.txt` (when present with `url.txt`) | Path to local bot rules file |
| `--max-pages` | `20` | Maximum unique URLs to enqueue and process |
| `--max-depth` | `2` | Maximum link hop depth from seed URLs |
| `--workers` | `3` | Maximum concurrent HTTP requests (`asyncio.Semaphore`) |
| `--delay` | `1.0` | Minimum seconds between request starts per host |
| `--timeout` | `10.0` | Per-request HTTP timeout in seconds |
| `--retries` | `2` | Retries on transient errors (`408`, `429`, `5xx`, timeouts) |
| `--no-robots` | `False` | Ignore remote `/robots.txt` rules |
| `--sitemaps` / `--no-sitemaps` | auto | Enable/disable `sitemap.xml` discovery |
| `--database` | `crawler.db` | SQLite database file path |
| `--fresh` | `False` | Clear existing rows in `--database` before crawling |
| `--export-jsonl` | — | Export stored pages to a `.jsonl` file |
| `--inspect` | `False` | Print summary of `--database` without crawling |

---

## Running Tests & Type Checks

```powershell
python -m pytest -v
python -m mypy --strict crawler.py crawler_engine.py crawler_sitemaps.py crawler_storage.py crawler_urls.py demo.py tests/test_crawler.py
```
