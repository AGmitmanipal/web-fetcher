"""JSONL output formatting, incremental persistence, and reading."""

from pathlib import Path
from types import TracebackType
from typing import Any, Self

from pydantic import ValidationError

from web_fetcher.models import Page


class JsonlWriter:
    """Incrementally writes Page objects to a JSON Lines (JSONL) file.

    Guarantees that if the process is interrupted, every page processed up to that
    point remains valid, intact JSONL. Enforces an explicit overwrite/append policy
    so user data is never destroyed silently.
    """

    def __init__(self, path: Path, overwrite: bool = False, append: bool = False) -> None:
        self.path = path
        self.overwrite = overwrite
        self.append = append
        self._file: Any = None

    def __enter__(self) -> Self:
        if self.path.exists():
            if not self.overwrite and not self.append:
                raise FileExistsError(
                    f"Destination file '{self.path}' already exists. "
                    "Use --overwrite to replace it, or --append to add new records."
                )
            mode = "a" if self.append else "w"
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            mode = "w"

        self._file = self.path.open(mode, encoding="utf-8")
        return self

    def write(self, page: Page) -> None:
        """Serialize a Page to JSON and flush immediately."""
        if self._file is None:
            raise RuntimeError("JsonlWriter must be used inside a 'with' context block.")
        self._file.write(page.model_dump_json() + "\n")
        self._file.flush()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None


def read_pages(path: Path) -> list[Page]:
    """Parse and validate Page objects from a JSONL file."""
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")

    pages: list[Page] = []
    with path.open(encoding="utf-8") as f:
        for line_no, raw_line in enumerate(f, start=1):
            line = raw_line.strip()
            if not line:
                continue
            try:
                pages.append(Page.model_validate_json(line))
            except ValidationError as err:
                raise ValueError(f"Invalid Page data on line {line_no} in '{path}': {err}") from err
    return pages
