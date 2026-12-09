"""Runnable live demo: reads seed links from url.txt and bot rules from robot.txt,
fetches real pages and discovered links concurrently, and saves everything to SQLite.

Run:
    python demo.py
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from crawler import print_summary
from crawler_engine import Crawler
from crawler_storage import PageStore
from crawler_urls import load_urls_file


async def run_demo() -> None:
    urls_path = Path("url.txt")
    robots_path = Path("robot.txt")
    db_path = Path("crawler.db")

    seed_urls = load_urls_file(urls_path)
    print(f"Loaded {len(seed_urls)} seed URLs from {urls_path}:")
    for u in seed_urls:
        print(f"  - {u}")
    print(f"Using bot rules from {robots_path} (alongside each site's remote /robots.txt)\n")

    crawler = Crawler(
        start_urls=seed_urls,
        robots_file=robots_path,
        use_sitemaps=False,
        max_pages=12,
        max_depth=1,
        workers=3,
        delay=0.5,
        database=str(db_path),
        fresh=True,
    )
    summary = await crawler.run()
    print_summary(summary, str(db_path))

    with PageStore(str(db_path)) as store:
        sample_links = store.conn.execute(
            "SELECT source, destination FROM links LIMIT 10"
        ).fetchall()
        if sample_links:
            print("\nSample discovered links saved in SQLite (`links` table):")
            for row in sample_links:
                print(f"  {row['source']}  -->  {row['destination']}")


if __name__ == "__main__":
    asyncio.run(run_demo())
