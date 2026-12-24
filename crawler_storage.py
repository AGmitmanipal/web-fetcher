from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import TracebackType
from typing import Any


class PageStore:
    """SQLite storage for crawled pages, link relationships, and resumable frontier state."""

    def __init__(self, database: str) -> None:
        self.database = database
        if database != ":memory:":
            Path(database).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(database)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS pages (
                url TEXT PRIMARY KEY,
                final_url TEXT,
                depth INTEGER NOT NULL,
                status INTEGER,
                title TEXT,
                word_count INTEGER NOT NULL DEFAULT 0,
                text TEXT,
                error TEXT,
                fetched_at TEXT
            );

            CREATE TABLE IF NOT EXISTS links (
                source TEXT NOT NULL,
                destination TEXT NOT NULL,
                PRIMARY KEY (source, destination)
            );

            CREATE TABLE IF NOT EXISTS frontier (
                url TEXT PRIMARY KEY,
                depth INTEGER NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending'
            );

            CREATE TABLE IF NOT EXISTS crawl_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        # Migrate older databases gracefully if extra columns are missing.
        existing = {
            row["name"] for row in self.conn.execute("PRAGMA table_info(pages)").fetchall()
        }
        migrations = {
            "final_url": "TEXT",
            "word_count": "INTEGER NOT NULL DEFAULT 0",
            "text": "TEXT",
            "fetched_at": "TEXT",
        }
        for col, col_type in migrations.items():
            if col not in existing:
                self.conn.execute(f"ALTER TABLE pages ADD COLUMN {col} {col_type}")
        self.conn.commit()

    def __enter__(self) -> PageStore:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def clear(self) -> None:
        """Delete all stored pages, links, frontier, and crawl state for a fresh crawl."""
        self.conn.executescript(
            "DELETE FROM links; DELETE FROM pages; DELETE FROM frontier; DELETE FROM crawl_state;"
        )
        self.conn.commit()

    def save_crawl_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO crawl_state (key, value) VALUES (?, ?)",
            (key, value),
        )

    def get_crawl_meta(self, key: str) -> str | None:
        row = self.conn.execute(
            "SELECT value FROM crawl_state WHERE key = ?",
            (key,),
        ).fetchone()
        return str(row["value"]) if row is not None else None

    def enqueue_frontier(self, url: str, depth: int) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO frontier (url, depth, state) VALUES (?, ?, 'pending')",
            (url, depth),
        )

    def mark_frontier_done(self, url: str) -> None:
        self.conn.execute(
            "UPDATE frontier SET state = 'done' WHERE url = ?",
            (url,),
        )

    def get_pending_frontier(self) -> list[tuple[str, int]]:
        rows = self.conn.execute(
            "SELECT url, depth FROM frontier WHERE state = 'pending' ORDER BY depth ASC, rowid ASC"
        ).fetchall()
        return [(str(r["url"]), int(r["depth"])) for r in rows]

    def get_visited_urls(self) -> set[str]:
        page_rows = self.conn.execute("SELECT url FROM pages").fetchall()
        frontier_rows = self.conn.execute("SELECT url FROM frontier").fetchall()
        return {str(r["url"]) for r in page_rows} | {str(r["url"]) for r in frontier_rows}

    def get_saved_links(self) -> list[tuple[int, str]]:
        rows = self.conn.execute(
            """
            SELECT pages.depth + 1 AS depth, links.destination
            FROM pages
            JOIN links ON links.source = pages.url
            WHERE pages.error IS NULL AND pages.status BETWEEN 200 AND 299
            ORDER BY pages.depth ASC, links.destination ASC
            """
        ).fetchall()
        return [(int(row["depth"]), str(row["destination"])) for row in rows]

    def save_page(
        self,
        url: str,
        depth: int,
        status: int | None,
        title: str | None,
        error: str | None,
        *,
        final_url: str | None = None,
        word_count: int = 0,
        text: str | None = None,
        fetched_at: str | None = None,
    ) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO pages
                (url, final_url, depth, status, title, word_count, text, error, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (url, final_url, depth, status, title, word_count, text, error, fetched_at),
        )

    def save_links(self, source: str, destinations: list[str]) -> None:
        if not destinations:
            return
        self.conn.executemany(
            "INSERT OR IGNORE INTO links VALUES (?, ?)",
            [(source, destination) for destination in destinations],
        )

    def commit(self) -> None:
        self.conn.commit()

    def get_summary(self) -> dict[str, Any]:
        """Return aggregate statistics and sample rows from the SQLite store."""
        total_pages = self.conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
        ok_pages = self.conn.execute(
            "SELECT COUNT(*) FROM pages WHERE error IS NULL AND status BETWEEN 200 AND 299"
        ).fetchone()[0]
        error_pages = total_pages - ok_pages
        pending_count = self.conn.execute(
            "SELECT COUNT(*) FROM frontier WHERE state = 'pending'"
        ).fetchone()[0]
        total_words = self.conn.execute(
            "SELECT COALESCE(SUM(word_count), 0) FROM pages"
        ).fetchone()[0]
        total_links = self.conn.execute("SELECT COUNT(*) FROM links").fetchone()[0]
        crawl_status = self.get_crawl_meta("status") or "unknown"
        rows = [
            dict(row)
            for row in self.conn.execute(
                """
                SELECT url, final_url, depth, status, title, word_count, error
                FROM pages
                ORDER BY depth ASC, url ASC
                """
            ).fetchall()
        ]
        return {
            "total_pages": total_pages,
            "ok_pages": ok_pages,
            "error_pages": error_pages,
            "pending_pages": pending_count,
            "total_words": total_words,
            "total_links": total_links,
            "crawl_status": crawl_status,
            "pages": rows,
        }

    def export_jsonl(self, output_path: str | Path) -> int:
        """Export all crawled pages to a JSON Lines (.jsonl) file."""
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = self.conn.execute(
            """
            SELECT url, final_url, depth, status, title, word_count, text, error, fetched_at
            FROM pages
            ORDER BY depth ASC, url ASC
            """
        ).fetchall()
        with path.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(dict(row), ensure_ascii=False) + "\n")
        return len(rows)

    def close(self) -> None:
        self.conn.close()
