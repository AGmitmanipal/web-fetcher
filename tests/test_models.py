"""Tests for Page model serialization and Status enum."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from web_fetcher.models import Page, Status


def test_page_valid_serialization() -> None:
    now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)
    page = Page(
        url="https://example.com/test",
        status=Status.OK,
        attempts=1,
        elapsed_ms=150,
        http_status=200,
        final_url="https://example.com/test",
        title="Example Domain",
        text="This domain is for use in illustrative examples.",
        word_count=8,
        fetched_at=now,
    )
    json_data = page.model_dump_json()
    loaded = Page.model_validate_json(json_data)
    assert loaded == page
    assert loaded.status == Status.OK
    assert loaded.word_count == 8


def test_page_validation_errors() -> None:
    bad_data = {
        "url": "https://example.com",
        "status": "invalid_status",
        "attempts": -1,
        "elapsed_ms": 10,
        "fetched_at": datetime.now(UTC),
    }
    with pytest.raises(ValidationError):
        Page.model_validate(bad_data)
