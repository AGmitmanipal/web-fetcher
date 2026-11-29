"""Chapter 4: what a Page looks like as JSON, and what Pydantic does with bad data."""

from datetime import UTC, datetime

from pydantic import ValidationError

from ..src import Page, Status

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

bad = {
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