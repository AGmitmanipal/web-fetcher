"""Command-line interface: `fetcher fetch urls.txt` and `fetcher stats pages.jsonl`."""

import asyncio
import time
from collections import Counter
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TimeElapsedColumn
from rich.table import Table

from web_fetcher.config import DEFAULT_MAX_RESPONSE_BYTES, DEFAULT_USER_AGENT, FetchConfig
from web_fetcher.fetch import Fetcher
from web_fetcher.log import log_info, setup_logging
from web_fetcher.models import Status
from web_fetcher.output import JsonlWriter, read_pages

app = typer.Typer(
    add_completion=False,
    help="Fetch many web pages concurrently, politely, and save clean JSONL.",
)
console = Console(stderr=True)


def read_urls(path: Path) -> list[str]:
    """Read URLs from file: skip blank lines and comments (#), deduplicate preserving order."""
    try:
        content = path.read_text(encoding="utf-8")
    except Exception as err:
        console.print(f"[bold red]Error reading '{path}':[/] {err}")
        raise typer.Exit(code=1) from err

    lines = (line.strip() for line in content.splitlines())
    urls = [line for line in lines if line and not line.startswith("#")]
    # Deduplicate while preserving original order
    return list(dict.fromkeys(urls))


async def run_fetch(
    urls: list[str],
    out: Path,
    config: FetchConfig,
    overwrite: bool,
    append: bool,
) -> Counter[Status]:
    """Execute concurrent fetch pipeline with progress bar and incremental JSONL persistence."""
    counts: Counter[Status] = Counter()
    columns = ("{task.description}", BarColumn(), MofNCompleteColumn(), TimeElapsedColumn())

    with (
        Progress(*columns, console=console) as progress,
        JsonlWriter(out, overwrite=overwrite, append=append) as writer,
    ):
        task = progress.add_task("fetching", total=len(urls))
        async with Fetcher(config) as fetcher:
            async for page in fetcher.fetch_many(urls):
                writer.write(page)
                counts[page.status] += 1
                progress.advance(task)
    return counts


@app.command()
def fetch(
    urls_file: Annotated[
        Path,
        typer.Argument(
            exists=True,
            dir_okay=False,
            readable=True,
            help="Path to text file containing one URL per line",
        ),
    ],
    out: Annotated[
        Path,
        typer.Option("--out", "-o", help="Destination path for JSONL output"),
    ] = Path("pages.jsonl"),
    overwrite: Annotated[
        bool,
        typer.Option("--overwrite", help="Overwrite output file if it already exists"),
    ] = False,
    append: Annotated[
        bool,
        typer.Option("--append", help="Append results to output file if it exists"),
    ] = False,
    concurrency: Annotated[
        int,
        typer.Option(min=1, envvar="FETCHER_CONCURRENCY", help="Max concurrent requests"),
    ] = 10,
    rps: Annotated[
        float,
        typer.Option(min=0.0, help="Max requests per second per host (0 = no rate limit)"),
    ] = 10.0,
    timeout: Annotated[
        float,
        typer.Option(min=0.1, help="Request timeout in seconds (connect/read/write)"),
    ] = 10.0,
    retries: Annotated[
        int,
        typer.Option(min=0, help="Maximum retries after first failure"),
    ] = 3,
    workers: Annotated[
        int,
        typer.Option(min=0, help="Processes for HTML text cleaning (0 uses thread pool)"),
    ] = 0,
    robots: Annotated[
        bool,
        typer.Option(help="Whether to check and obey robots.txt rules"),
    ] = True,
    user_agent: Annotated[
        str,
        typer.Option(envvar="FETCHER_USER_AGENT", help="User-Agent string"),
    ] = DEFAULT_USER_AGENT,
    max_bytes: Annotated[
        int,
        typer.Option(min=1024, help="Maximum response bytes downloaded per page"),
    ] = DEFAULT_MAX_RESPONSE_BYTES,
    allow_private_ips: Annotated[
        bool,
        typer.Option(help="Allow requests to private/loopback IP addresses (disabled by default)"),
    ] = False,
    log_level: Annotated[
        str,
        typer.Option(envvar="FETCHER_LOG_LEVEL", help="Log level (debug, info, warning, error)"),
    ] = "info",
) -> None:
    """Fetch every URL in URLS_FILE and write structured Page records to OUT."""
    setup_logging(console, log_level)

    # Check output file overwrite policy before doing any network work
    if out.exists() and not overwrite and not append:
        console.print(
            f"[bold red]Error:[/] Output file '{out}' already exists.\n"
            "Specify [bold cyan]--overwrite[/] to replace it, "
            "or [bold cyan]--append[/] to add records."
        )
        raise typer.Exit(code=1)

    urls = read_urls(urls_file)
    if not urls:
        console.print(f"[yellow]Warning:[/] No URLs found in '{urls_file}'.")
        raise typer.Exit(code=0)

    try:
        config = FetchConfig(
            concurrency=concurrency,
            per_host_rps=rps,
            timeout_s=timeout,
            max_attempts=retries + 1,
            clean_workers=workers,
            respect_robots=robots,
            user_agent=user_agent,
            max_response_bytes=max_bytes,
            allow_private_ips=allow_private_ips,
        )
    except ValueError as err:
        console.print(f"[bold red]Configuration error:[/] {err}")
        raise typer.Exit(code=2) from err

    log_info("start", urls=len(urls), concurrency=concurrency, rps=rps)
    started = time.perf_counter()

    try:
        counts = asyncio.run(run_fetch(urls, out, config, overwrite=overwrite, append=append))
    except KeyboardInterrupt:
        console.print("\n[yellow]Fetch interrupted by user. Partial results saved.[/]")
        raise typer.Exit(code=130) from None

    seconds = max(0.001, time.perf_counter() - started)
    summary = {
        "seconds": round(seconds, 2),
        "pages_per_s": round(len(urls) / seconds, 1),
    }
    log_info("done", **summary, **{status.value: n for status, n in counts.items()})
    typer.echo(f"Successfully processed {sum(counts.values())} URLs -> {out}")


@app.command()
def stats(
    pages_file: Annotated[
        Path,
        typer.Argument(exists=True, dir_okay=False, readable=True, help="Path to JSONL pages file"),
    ],
) -> None:
    """Summarise a JSONL file: statuses, average attempts, word counts, and slowest pages."""
    try:
        pages = read_pages(pages_file)
    except Exception as err:
        console.print(f"[bold red]Error reading '{pages_file}':[/] {err}")
        raise typer.Exit(code=1) from err

    if not pages:
        console.print(f"[yellow]'{pages_file}' contains no records.[/]")
        return

    table = Table(title=f"Summary of {pages_file} ({len(pages)} pages)")
    for col in ("status", "count", "avg attempts", "total words", "avg duration (ms)"):
        table.add_column(col, justify="left" if col == "status" else "right")

    for status, count in Counter(p.status for p in pages).most_common():
        group = [p for p in pages if p.status == status]
        avg_attempts = sum(p.attempts for p in group) / count
        total_words = sum(p.word_count for p in group)
        avg_elapsed = sum(p.elapsed_ms for p in group) / count
        table.add_row(
            status.value,
            str(count),
            f"{avg_attempts:.2f}",
            f"{total_words:,}",
            f"{avg_elapsed:.0f}",
        )

    Console().print(table)

    # Display 3 slowest pages
    slowest = sorted(pages, key=lambda p: p.elapsed_ms, reverse=True)[:3]
    if slowest:
        typer.echo("\nSlowest requests:")
        for p in slowest:
            typer.echo(
                f"  {p.elapsed_ms:>6} ms  tries={p.attempts}  status={p.status.value:<14}  {p.url}"
            )
