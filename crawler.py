from __future__ import annotations

import argparse
import asyncio
import time
from pathlib import Path
from typing import Any

from crawler_engine import Crawler
from crawler_storage import PageStore
from crawler_urls import USER_AGENT, load_urls_file


def print_summary(summary: dict[str, Any], database: str, elapsed_s: float | None = None) -> None:
    """Print a readable crawl summary from SQLite stats."""
    print("\n--- Crawl Summary ---")
    print(f"Database:    {database}")
    print(
        f"Total pages: {summary['total_pages']} "
        f"(ok={summary['ok_pages']}, errors={summary['error_pages']}, "
        f"pending={summary.get('pending_pages', 0)})"
    )
    print(f"Crawl state: {summary.get('crawl_status', 'unknown')}")
    print(f"Total words: {summary['total_words']:,}")
    print(f"Total links: {summary['total_links']:,}")
    if elapsed_s is not None:
        print(f"Elapsed:     {elapsed_s:.2f}s")

    pages = summary.get("pages", [])
    if pages:
        print("\nPages:")
        for row in pages[:25]:
            status = row["status"] if row["status"] is not None else "ERR"
            title = (row["title"] or "-")[:45]
            note = row["error"] or f"{row['word_count']} words"
            print(f"  [d={row['depth']} {status}] {row['url']} | {title} ({note})")
        if len(pages) > 25:
            print(f"  ... and {len(pages) - 25} more pages")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Crawl websites asynchronously from a URL or url.txt and save to SQLite."
    )
    parser.add_argument("url", nargs="?", help="Starting URL, including http:// or https://")
    parser.add_argument(
        "--urls-file",
        help="Path to a text file of seed URLs (e.g. url.txt)",
    )
    parser.add_argument(
        "--robots-file",
        help="Path to a local bot rules file (e.g. robot.txt)",
    )
    parser.add_argument(
        "--max-pages", type=int, default=20, help="Maximum URLs to crawl (default: 20)"
    )
    parser.add_argument(
        "--max-depth", type=int, default=2, help="Maximum link depth from seed URLs (default: 2)"
    )
    parser.add_argument(
        "--workers", type=int, default=3, help="Concurrent worker tasks (default: 3)"
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.0,
        help="Minimum seconds between request starts per host (default: 1.0)",
    )
    parser.add_argument(
        "--timeout", type=float, default=10.0, help="HTTP timeout in seconds (default: 10.0)"
    )
    parser.add_argument(
        "--retries", type=int, default=2, help="Retries for transient failures (default: 2)"
    )
    parser.add_argument("--user-agent", default=USER_AGENT, help="User-Agent header")
    parser.add_argument("--no-robots", action="store_true", help="Ignore remote /robots.txt rules")
    parser.add_argument(
        "--sitemaps",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Discover seed URLs from sitemap.xml (default: enabled for single URL, disabled for --urls-file)",
    )
    parser.add_argument(
        "--database", default="crawler.db", help="SQLite output file (default: crawler.db)"
    )
    parser.add_argument(
        "--fresh", action="store_true", help="Clear existing database rows before crawling"
    )
    parser.add_argument(
        "--resume", action="store_true", help="Resume an interrupted crawl from --database"
    )
    parser.add_argument(
        "--block-private-ips",
        action="store_true",
        help="Block requests to loopback, private, or link-local IP addresses (SSRF guard)",
    )
    parser.add_argument("--export-jsonl", help="Optional path to export crawled pages as JSONL")
    parser.add_argument(
        "--inspect",
        action="store_true",
        help="Inspect an existing --database without crawling",
    )
    args = parser.parse_args()

    if args.inspect:
        with PageStore(args.database) as store:
            summary = store.get_summary()
            print_summary(summary, args.database)
            if args.export_jsonl:
                count = store.export_jsonl(args.export_jsonl)
                print(f"\nExported {count} pages to {args.export_jsonl}")
        return

    seed_urls: list[str] = []
    if args.urls_file:
        try:
            seed_urls.extend(load_urls_file(args.urls_file))
        except (OSError, ValueError) as exc:
            parser.error(str(exc))

    if not args.url and not seed_urls:
        default_urls_file = Path("url.txt")
        if default_urls_file.is_file():
            try:
                seed_urls.extend(load_urls_file(default_urls_file))
            except (OSError, ValueError) as exc:
                parser.error(str(exc))
        else:
            parser.error("Provide a starting URL or --urls-file (e.g. url.txt)")

    if (
        args.max_pages < 1
        or args.max_depth < 0
        or args.workers < 1
        or args.delay < 0
        or args.timeout <= 0
        or args.retries < 0
    ):
        parser.error(
            "max-pages, workers, and timeout must be positive; "
            "max-depth, delay, and retries must be non-negative"
        )

    robots_file: str | None = args.robots_file
    if robots_file is None and Path("robot.txt").is_file() and (args.urls_file or not args.url):
        robots_file = "robot.txt"

    use_sitemaps = args.sitemaps if args.sitemaps is not None else (args.url is not None and not args.urls_file)

    try:
        crawler = Crawler(
            start_url=args.url,
            start_urls=seed_urls or None,
            robots_file=robots_file,
            use_sitemaps=use_sitemaps,
            max_pages=args.max_pages,
            max_depth=args.max_depth,
            workers=args.workers,
            delay=args.delay,
            database=args.database,
            timeout=args.timeout,
            retries=args.retries,
            user_agent=args.user_agent,
            respect_robots=not args.no_robots,
            fresh=args.fresh,
            resume=args.resume,
            block_private_ips=args.block_private_ips,
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    started = time.perf_counter()
    try:
        summary = asyncio.run(crawler.run())
    except KeyboardInterrupt:
        print("\nInterrupted by user; partial results saved.")
        return

    elapsed = time.perf_counter() - started
    print_summary(summary, args.database, elapsed_s=elapsed)

    if args.export_jsonl:
        with PageStore(args.database) as store:
            count = store.export_jsonl(args.export_jsonl)
            print(f"\nExported {count} pages to {args.export_jsonl}")


if __name__ == "__main__":
    main()
