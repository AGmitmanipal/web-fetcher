"""Tests for JSONL persistence, append/overwrite policies, and reading."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from web_fetcher.models import Page, Status
from web_fetcher.output import JsonlWriter, read_pages


def test_jsonl_writer_create_and_read(tmp_path: Path) -> None:
    out_file = tmp_path / "pages.jsonl"
    p1 = Page(
        url="https://example.com/1",
        status=Status.OK,
        attempts=1,
        elapsed_ms=100,
        fetched_at=datetime.now(UTC),
        title="Page 1",
        text="Content 1",
        word_count=2,
    )
    p2 = Page(
        url="https://example.com/2",
        status=Status.NOT_HTML,
        attempts=1,
        elapsed_ms=50,
        fetched_at=datetime.now(UTC),
    )

    with JsonlWriter(out_file) as writer:
        writer.write(p1)
        writer.write(p2)

    loaded = read_pages(out_file)
    assert len(loaded) == 2
    assert loaded[0].url == p1.url
    assert loaded[0].status == Status.OK
    assert loaded[1].url == p2.url
    assert loaded[1].status == Status.NOT_HTML


def test_jsonl_writer_refuses_silent_overwrite(tmp_path: Path) -> None:
    out_file = tmp_path / "existing.jsonl"
    out_file.write_text('{"dummy": "data"}\n', encoding="utf-8")

    # Without overwrite or append, must raise FileExistsError
    with pytest.raises(FileExistsError, match="already exists"), JsonlWriter(out_file):
        pass


def test_jsonl_writer_explicit_overwrite(tmp_path: Path) -> None:
    out_file = tmp_path / "overwrite.jsonl"
    out_file.write_text('{"dummy": "data"}\n', encoding="utf-8")

    p = Page(
        url="https://example.com",
        status=Status.OK,
        attempts=1,
        elapsed_ms=10,
        fetched_at=datetime.now(UTC),
    )
    with JsonlWriter(out_file, overwrite=True) as writer:
        writer.write(p)

    loaded = read_pages(out_file)
    assert len(loaded) == 1
    assert loaded[0].url == "https://example.com"


def test_jsonl_writer_append_mode(tmp_path: Path) -> None:
    out_file = tmp_path / "append.jsonl"
    p1 = Page(
        url="https://example.com/1",
        status=Status.OK,
        attempts=1,
        elapsed_ms=10,
        fetched_at=datetime.now(UTC),
    )
    p2 = Page(
        url="https://example.com/2",
        status=Status.OK,
        attempts=1,
        elapsed_ms=10,
        fetched_at=datetime.now(UTC),
    )

    with JsonlWriter(out_file) as writer:
        writer.write(p1)

    with JsonlWriter(out_file, append=True) as writer:
        writer.write(p2)

    loaded = read_pages(out_file)
    assert len(loaded) == 2
    assert [p.url for p in loaded] == ["https://example.com/1", "https://example.com/2"]


def test_read_pages_invalid_json_raises(tmp_path: Path) -> None:
    corrupt_file = tmp_path / "corrupt.jsonl"
    p = Page(
        url="https://example.com",
        status=Status.OK,
        attempts=1,
        elapsed_ms=10,
        fetched_at=datetime.now(UTC),
    )
    corrupt_file.write_text(f"{p.model_dump_json()}\n{{bad json}}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Invalid Page data on line 2"):
        read_pages(corrupt_file)
