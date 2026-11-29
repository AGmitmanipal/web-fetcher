"""Tests for CLI fetch and stats commands using Typer CliRunner."""

from datetime import UTC, datetime
from pathlib import Path

from typer.testing import CliRunner

from web_fetcher.cli import app
from web_fetcher.models import Page, Status
from web_fetcher.output import JsonlWriter

runner = CliRunner()


def test_cli_help() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Fetch many web pages concurrently" in result.output
    assert "fetch" in result.output
    assert "stats" in result.output


def test_cli_fetch_urls_file_not_found() -> None:
    result = runner.invoke(app, ["fetch", "nonexistent_urls.txt"])
    assert result.exit_code != 0


def test_cli_fetch_refuses_overwrite(tmp_path: Path) -> None:
    urls_file = tmp_path / "urls.txt"
    urls_file.write_text("https://example.com\n", encoding="utf-8")
    out_file = tmp_path / "out.jsonl"
    out_file.write_text("{}\n", encoding="utf-8")

    result = runner.invoke(app, ["fetch", str(urls_file), "--out", str(out_file)])
    assert result.exit_code == 1
    assert "already exists" in result.output


def test_cli_stats_command(tmp_path: Path) -> None:
    pages_file = tmp_path / "pages.jsonl"
    p1 = Page(
        url="https://example.com/1",
        status=Status.OK,
        attempts=1,
        elapsed_ms=120,
        word_count=50,
        fetched_at=datetime.now(UTC),
    )
    p2 = Page(
        url="https://example.com/2",
        status=Status.HTTP_ERROR,
        attempts=2,
        elapsed_ms=250,
        http_status=404,
        fetched_at=datetime.now(UTC),
    )
    with JsonlWriter(pages_file) as writer:
        writer.write(p1)
        writer.write(p2)

    result = runner.invoke(app, ["stats", str(pages_file)])
    assert result.exit_code == 0
    assert "Summary of" in result.output
    assert "ok" in result.output
    assert "http_error" in result.output
    assert "Slowest requests" in result.output
