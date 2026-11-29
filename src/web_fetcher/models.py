"""Data models for fetched pages and statuses."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class Status(StrEnum):
    OK = "ok"
    HTTP_ERROR = "http_error"
    NETWORK_ERROR = "network_error"
    BLOCKED = "blocked_by_robots"
    NOT_HTML = "not_html"
    TOO_LARGE = "too_large"
    INVALID_URL = "invalid_url"
    REDIRECT_LOOP = "redirect_loop"
    RETRY_LIMIT = "retry_limit_exceeded"


class Page(BaseModel):
    url: str
    status: Status
    attempts: int = Field(ge=0, description="Total HTTP attempts made")
    elapsed_ms: int = Field(ge=0, description="Elapsed time in milliseconds from request start")
    http_status: int | None = Field(default=None, description="Final HTTP status code, if received")
    final_url: str | None = Field(default=None, description="Final URL after any redirects")
    title: str | None = Field(default=None, description="Extracted HTML document title")
    text: str | None = Field(default=None, description="Extracted readable text content")
    word_count: int = Field(default=0, ge=0, description="Word count of extracted text")
    error: str | None = Field(default=None, description="Error message or exception description")
    fetched_at: datetime = Field(description="UTC timestamp when the fetch completed")
    content_type: str | None = Field(default=None, description="Content-Type response header")
    redirect_count: int = Field(default=0, ge=0, description="Number of redirect hops followed")
