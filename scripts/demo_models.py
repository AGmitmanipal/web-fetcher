"""Demonstration script: Page model serialization and validation."""

from datetime import UTC, datetime

from pydantic import ValidationError

from web_fetcher.models import Page, Status

page = Page(
    url="https://en.wikipedia.org/wiki/Huffman_coding",
    status=Status.OK,
    attempts=1,
    elapsed_ms=212,
    fetched_at=datetime(2026, 11, 29, 9, 30, tzinfo=UTC),
    http_status=200,
    title="Huffman coding",
    text="Huffman coding is a method of lossless data compression.",
    word_count=9,
)

print(page.model_dump_json(indent=2))

bad: dict[str, object] = {
    "url": "https://x.com",
    "status": "okay",
    "attempts": "two",
    "elapsed_ms": 5,
    "fetched_at": "today",
}

try:
    Page.model_validate(bad)
except ValidationError as err:
    print(err)
