# Web Fetcher

A robust, polite, asynchronous command-line web fetcher and HTML text cleaner built with Python, `asyncio`, `HTTPX`, and Pydantic.

Web Fetcher concurrently collects user-provided webpage URLs (e.g. Information Theory and Coding study material), enforces per-host rate limits, obeys RFC 9309 `robots.txt` policies, tracks redirects, applies smart retries with exponential backoff and `Retry-After` headers, extracts clean document titles and body text, and streams results incrementally to JSON Lines (JSONL).

---

## Table of Contents

- [Features](#features)
- [Architecture & Data Flow](#architecture--data-flow)
- [Package Naming & Design Decisions](#package-naming--design-decisions)
- [Installation & Setup](#installation--setup)
  - [Prerequisites](#prerequisites)
  - [Windows PowerShell Setup](#windows-powershell-setup)
  - [Linux / macOS Setup](#linux--macos-setup)
- [CLI Commands & Usage](#cli-commands--usage)
  - [`fetch` Command](#fetch-command)
  - [`stats` Command](#stats-command)
- [Configuration Reference](#configuration-reference)
- [Core Operational Policies](#core-operational-policies)
  - [Concurrency & Bounded Queue](#concurrency--bounded-queue)
  - [Per-Host Rate Limiting & Anti-Bunching](#per-host-rate-limiting--anti-bunching)
  - [robots.txt (RFC 9309)](#robotstxt-rfc-9309)
  - [Redirect Handling](#redirect-handling)
  - [Retries, Backoff, and Retry-After](#retries-backoff-and-retry-after)
  - [Explicit Overwrite & Append Policies](#explicit-overwrite--append-policies)
- [Content Extraction & Limitations](#content-extraction--limitations)
- [Security & Production Review (SSRF)](#security--production-review-ssrf)
- [Automated Tests & Quality Checks](#automated-tests--quality-checks)
- [CI/CD (GitHub Actions)](#cicd-github-actions)
- [Troubleshooting](#troubleshooting)

---

## Features

- **Asynchronous HTTP Client**: Non-blocking network I/O powered by `httpx.AsyncClient` with HTTP connection pooling.
- **Bounded Concurrency & Worker Queue**: Constant memory footprint ($O(C)$ where $C$ is concurrency limit), avoiding unbounded task creation for large URL lists.
- **Per-Host Rate Limiting**: Independent locks per domain to prevent server hammering without holding up unrelated domains.
- **Anti-Bunching Coordination**: Rate limit timing reservations are coordinated with concurrency slots so queued requests never burst simultaneously into the same host.
- **RFC 9309 robots.txt Parser**: Caches origin rules, respects disallows, allows on 4xx, treats 5xx/network errors as disallowed, and rate-limits `robots.txt` queries.
- **Cross-Host Redirect Management**: Inspects each redirect hop, applying destination host rate limits, robots checks, and loop detection.
- **Smart Retries & Exponential Backoff**: Transient errors (408, 429, 500, 502, 503, 504, connect/read timeouts) retry with exponential backoff and full random jitter.
- **RFC 9110 Retry-After Handling**: Parses both decimal seconds (`120`) and HTTP-date formats (`Wed, 21 Oct 2015 07:28:00 GMT`). Aborts gracefully if the server requests a delay longer than policy allows instead of hammering early.
- **Clean Content Extraction**: Strips noise (`<script>`, `<style>`, `<nav>`, ads, sidebars), isolates semantic content (`<main>`, `<article>`), and normalizes whitespace.
- **Memory Protection**: Maximum response size guards (`max_response_bytes`) protect against oversized pages, large binary downloads, and zip bombs.
- **Incremental JSONL Storage**: Flushes per record so that interrupted runs retain all processed data. Enforces safe overwrite/append policies.
- **Structured JSON Logging**: Machine-readable JSON logs to `stderr`, leaving `stdout` and output files clean. Automatically masks sensitive URL query parameters.

---

## Architecture & Data Flow

```mermaid
flowchart TD
    CLI["CLI (`fetcher fetch`)"] --> Producer["Bounded Producer Queue"]
    Producer --> Workers["Worker Pool (Concurrency = C)"]

    subgraph Worker Pipeline
        Workers --> SchemeCheck{"Valid Scheme & Not SSRF?"}
        SchemeCheck -- No --> InvURL["Status: INVALID_URL / BLOCKED"]
        SchemeCheck -- Yes --> RobotsCheck{"robots.txt Allowed?"}
        RobotsCheck -- Blocked --> BlockedStatus["Status: BLOCKED"]
        RobotsCheck -- Allowed --> Sem["Acquire Semaphore Slot"]
        Sem --> RateLimit["Per-Host Rate Limiter (wait 1/RPS)"]
        RateLimit --> HTTP["HTTP GET (follow_redirects=False)"]
        HTTP --> Redirect{"3xx Redirect?"}
        Redirect -- Yes --> DestCheck["Check Dest Host Robots & Rate Limit"]
        DestCheck --> HTTP
        Redirect -- No --> RetryCheck{"Transient Failure (429/5xx/Timeout)?"}
        RetryCheck -- Yes --> Backoff["Exponential Backoff / Retry-After"]
        Backoff --> HTTP
        RetryCheck -- No --> Extract["Extract Title & Clean Text"]
    end

    Extract --> Writer["JsonlWriter (Incremental Flush)"]
    InvURL --> Writer
    BlockedStatus --> Writer
    Writer --> JSONL[("pages.jsonl")]
```

---

## Package Naming & Design Decisions

### The Package Conflict Trade-off
On PyPI and in public Python ecosystems, `fetcher` is a pre-existing package name. When an internal Python module or folder inside `src` is named `fetcher`, three distinct problems arise:
1. Clashing imports if third-party libraries or namespace packages with `fetcher` are installed.
2. Packaging ambiguity in wheels and editable installs where the distribution name is `web-fetcher` but the import package was `fetcher`.
3. Namespace pollution.

**Decision & Resolution:**
- The canonical internal package is named **`web_fetcher`** (matching `web-fetcher` on PyPI/wheel metadata).
- All source files, tests, and scripts import directly from `web_fetcher`.
- The command-line executable name remains **`fetcher`** via `[project.scripts] fetcher = "web_fetcher.cli:app"`.

---

## Installation & Setup

### Prerequisites
- Python **3.12** or **3.13**
- Git

### Windows PowerShell Setup

Open Windows PowerShell (Run as Administrator or regular user) and navigate to the project root:

```powershell
# 1. Clone repository (if not already cloned)
git clone https://github.com/AGmitmanipal/web-fetcher.git
cd web-fetcher

# 2. Create virtual environment
python -m venv .venv

# 3. Allow script execution in current PowerShell session (if execution policy restricted)
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process

# 4. Activate virtual environment
.\.venv\Scripts\Activate.ps1

# 5. Upgrade pip
python -m pip install --upgrade pip

# 6. Install production and development dependencies in editable mode
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pip install -e .

# 7. Verify CLI installation
fetcher --help
```

### Linux / macOS Setup

```bash
# 1. Create and activate virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Upgrade pip and install
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pip install -e .

# 3. Verify
fetcher --help
```

---

## CLI Commands & Usage

### `fetch` Command

Fetches every URL listed in a text file and writes structured `Page` records incrementally to a JSONL destination.

```powershell
# Basic usage with default settings
fetcher fetch data/demo_urls.txt --out pages.jsonl --overwrite

# Polite crawling with 2 requests per second per host, concurrency 5, 2 retries
fetcher fetch data/demo_urls.txt -o study_material.jsonl --concurrency 5 --rps 2.0 --retries 2 --overwrite

# Append results to existing JSONL file
fetcher fetch new_urls.txt -o study_material.jsonl --append

# Custom User-Agent and debug logging
fetcher fetch data/demo_urls.txt -o pages.jsonl --overwrite --user-agent "MyStudyBot/1.0 (+http://example.org)" --log-level debug
```

#### Input File Format
One URL per line. Blank lines and lines starting with `#` are automatically ignored. Duplicates are removed while preserving first-seen order.

```text
# Information Theory & Coding Material
https://en.wikipedia.org/wiki/Information_theory
https://en.wikipedia.org/wiki/Huffman_coding
https://en.wikipedia.org/wiki/Channel_capacity
```

### `stats` Command

Analyzes and displays a rich summary of an existing JSONL output file:

```powershell
fetcher stats pages.jsonl
```

Example output:
```text
                       Summary of pages.jsonl (12 pages)
┌────────────────────┬───────┬──────────────┬─────────────┬────────────────────┐
│ status             │ count │ avg attempts │ total words │ avg duration (ms)  │
├────────────────────┼───────┼──────────────┼─────────────┼────────────────────┤
│ ok                 │    11 │         1.00 │      28,450 │                310 │
│ blocked_by_robots  │     1 │         0.00 │           0 │                 45 │
└────────────────────┴───────┴──────────────┴─────────────┴────────────────────┘

Slowest requests:
     640 ms  tries=1  status=ok              https://en.wikipedia.org/wiki/Channel_capacity
     520 ms  tries=1  status=ok              https://en.wikipedia.org/wiki/Information_theory
     410 ms  tries=1  status=ok              https://en.wikipedia.org/wiki/Huffman_coding
```

---

## Configuration Reference

| Option | CLI Flag | Env Var | Type | Default | Description |
|---|---|---|---|---|---|
| Concurrency | `--concurrency` | `FETCHER_CONCURRENCY` | `int` (>= 1) | `10` | Max simultaneous in-flight HTTP requests across all domains. |
| Rate Limit | `--rps` | — | `float` (>= 0.0) | `10.0` | Max requests per second to any single host. `0.0` disables rate limiting. |
| Timeout | `--timeout` | — | `float` (> 0) | `10.0` | Per-request timeout in seconds (connect, read, write). |
| Retries | `--retries` | — | `int` (>= 0) | `3` | Number of retry attempts after the initial request (total attempts = retries + 1). |
| Backoff Base | — | — | `float` (> 0) | `0.5` | Initial exponential backoff delay in seconds. |
| Backoff Cap | — | — | `float` (>= Base) | `8.0` | Maximum backoff delay ceiling in seconds. |
| Max Retry-After | — | — | `float` (>= 0) | `60.0` | Threshold for server `Retry-After`. If server demands longer, retrying aborts. |
| Max Redirects | — | — | `int` (>= 0) | `10` | Maximum redirect hops followed before marking as redirect loop. |
| Max Response Bytes | `--max-bytes` | — | `int` (>= 1024) | `10485760` (10 MB) | Maximum downloadable response body size to protect against memory exhaustion. |
| Clean Workers | `--workers` | — | `int` (>= 0) | `0` | Processes for HTML cleaning (`0` uses thread pool; `>0` uses ProcessPoolExecutor). |
| Respect Robots | `--robots` / `--no-robots` | — | `bool` | `True` | Obey RFC 9309 robots.txt rules per origin. |
| User Agent | `--user-agent` | `FETCHER_USER_AGENT` | `str` | `AnayBot/0.1...` | Identifiable crawler User-Agent header. |
| Allow Private IPs | `--allow-private-ips` | — | `bool` | `False` | SSRF protection: blocks loopback (`127.0.0.1`, `localhost`) and private subnets. |
| Log Level | `--log-level` | `FETCHER_LOG_LEVEL` | `str` | `info` | Logging verbosity (`debug`, `info`, `warning`, `error`). |

---

## Core Operational Policies

### Concurrency & Bounded Queue
Rather than instantiating an unbound list of tasks (`asyncio.create_task` for 50,000 URLs), `web_fetcher` uses a bounded worker queue:
- Fixed pool of $C = \min(\text{concurrency}, N)$ worker tasks.
- Bounded input queue (`maxsize = concurrency * 2`) fed by a producer task.
- Results yielded as each worker completes.
- Clean shutdown: if cancelled, workers and producers are cleanly awaited with early cancellation.

### Per-Host Rate Limiting & Anti-Bunching
- **The Problem**: In naive architectures, if rate-limit delays occur *before* entering a concurrency semaphore, tasks finish sleeping and then queue up on the semaphore. When the semaphore releases, they burst into the destination server all at once.
- **The Solution**: Rate limit timing reservations are coordinated right at the point of request dispatch. Each host maintains an independent `asyncio.Lock` and record of `last_scheduled`. Requests to domain $A$ are spaced by at least $1 / \text{rps}$ seconds without delaying domain $B$.

### robots.txt (RFC 9309)
- **Caching**: Rules are fetched once per origin (`scheme://netloc`) and cached in-memory.
- **2xx Success**: Evaluates `can_fetch(user_agent, url)`.
- **4xx Client Error (e.g. 404)**: Per RFC 9309 §2.3.1.4, access is considered allowed.
- **5xx Server Error**: Per RFC 9309 §2.3.1.5, access is considered disallowed.
- **Network / Connect Error**: Server unreachable; access is considered disallowed.
- **Redirects**: Follows robots.txt redirects up to 5 hops per RFC 9309 §2.3.1.2.
- **Rate-Limited**: `robots.txt` HTTP requests themselves respect the domain's rate limiter.

### Redirect Handling
- Redirects are managed step-by-step (up to `--max-redirects`, default 10).
- If a redirect transitions to a **new host**:
  1. The new host's `robots.txt` is evaluated. If disallowed, fetching stops and marks `Status.BLOCKED`.
  2. The new host's rate limit is enforced.
  3. Private IP / SSRF validation is applied to the new host.
- Records `final_url` and total `redirect_count`.

### Retries, Backoff, and Retry-After
- **Retryable HTTP Statuses**: 408 (Request Timeout), 429 (Too Many Requests), 500, 502, 503, 504.
- **Permanent Statuses (Not Retried)**: 400, 401, 403, 404, 405, 501, 505.
- **Retryable Network Errors**: `httpx.TimeoutException`, `httpx.NetworkError`, `httpx.RemoteProtocolError`.
- **Full Jitter Algorithm**: $\text{delay} = \text{rand}() \times \min(\text{cap}, \text{base} \times 2^{\text{attempt}-1})$.
- **Retry-After Parsing**:
  - Seconds format (`"120"`).
  - RFC 9110 HTTP-date (`"Sun, 29 Nov 2026 12:00:30 GMT"`).
  - **Server Politeness Rule**: If the server demands `Retry-After: 300` and `max_retry_after_s` is `60`, the crawler **never retries earlier than requested**. Instead, it stops retrying and marks `Status.RETRY_LIMIT`.

### Explicit Overwrite & Append Policies
`web_fetcher` will never silently destroy existing data.
- If the output file already exists, `fetch` halts with an error unless `--overwrite` or `--append` is explicitly supplied.

---

## Content Extraction & Limitations

### Extraction Algorithm
1. Parse HTML via BeautifulSoup `html.parser`.
2. Extract document `<title>`.
3. Decompose noise tags: `script`, `style`, `noscript`, `nav`, `header`, `footer`, `aside`, `form`, `svg`, `button`, `iframe`, `canvas`.
4. Decompose noise classes: `sidebar`, `sphinxsidebar`, `headerlink`, `cookie-banner`, `menu`, `nav`.
5. Select semantic content root: `<main>`, `[role=main]`, `<article>`, `#content`, `.content`, or `<body>`.
6. Collapse redundant whitespace and clean line breaks.

### Known Limitations
- **JavaScript Rendering (SPAs)**: The fetcher retrieves static HTML over HTTP. Pages built with dynamic client-side rendering (React, Vue, Angular) will only yield placeholder HTML or noscript tags.
- **PDF & Binary Files**: Non-HTML responses (`application/pdf`, images) are filtered and flagged with `Status.NOT_HTML`.
- **Mathematical Formulas**: Mathematical content formatted via KaTeX SVG is stripped by SVG noise filters. MathML or LaTeX scripts are not compiled into symbolic formulas.
- **Heuristics**: Web page structures vary widely; extracted text is an automated extraction, not guaranteed to be 100% complete or clean.

---

## Security & Production Review (SSRF)

- **Intended Scope**: Local CLI data collection tool operated by a user on trusted URL lists.
- **Untrusted Input & SSRF Protection**: If used in a web service or backend where untrusted users submit URLs, an attacker could trigger requests to internal services (e.g. `http://169.254.169.254/latest/meta-data/` or `http://127.0.0.1:8000/admin`).
- By default, `--no-allow-private-ips` blocks connections to loopback (`127.0.0.1`, `localhost`, `::1`) and private IPv4/IPv6 addresses (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, link-local).
- For complete production security in web service environments, DNS rebinding mitigations and egress firewalls should be implemented at the network level.

---

## Automated Tests & Quality Checks

Run the automated test suite locally:

```powershell
# Run all 53 automated unit and integration tests
python -m pytest

# Run with verbose output
python -m pytest -v

# Run linter and formatting checks
python -m ruff check
python -m ruff format --check

# Run static type checking (strict mode)
python -m mypy
```

### Test Coverage Highlights
- **HTML Extraction**: Normal HTML, missing titles, empty bodies, noise removal.
- **Status Classification**: Retryable vs non-retryable statuses and exceptions.
- **Deterministic Rate Limiting**: Verifies $1 / \text{rps}$ timing without real-time delays.
- **robots.txt**: 200 parsing, 404 allow, 500 disallow, network error disallow, redirects, origin cache.
- **Redirects**: Destination robots.txt evaluation, destination rate limiting, loop detection.
- **Retry-After**: Integer seconds, HTTP-date parsing, aborting on excessive delays.
- **Output Safety**: Overwrite refusal, append mode, line-numbered JSON validation errors.
- **CLI Commands**: CLI invocation, help flags, argument validation, and error reporting.

---

## CI/CD (GitHub Actions)

Continuous Integration is configured via `.github/workflows/ci.yml`. On every push and pull request to `main`, the test matrix runs on:
- **Operating Systems**: Ubuntu (`ubuntu-latest`) and Windows (`windows-latest`)
- **Python Versions**: `3.12` and `3.13`
- **Validation Steps**: `ruff check`, `ruff format --check`, `mypy`, `pytest`

---

## Troubleshooting

### PowerShell Execution Policy Error
If PowerShell prevents virtual environment activation (`Activate.ps1 cannot be loaded because running scripts is disabled`):
```powershell
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process
.\.venv\Scripts\Activate.ps1
```

### ModuleNotFoundError: No module named 'web_fetcher'
Install the project in editable mode:
```powershell
python -m pip install -e .
```

### FileExistsError on JSONL Output
By design, the fetcher will not silently overwrite an existing file:
```powershell
# Pass --overwrite to replace the file:
fetcher fetch data/demo_urls.txt --out pages.jsonl --overwrite

# Or pass --append to add records:
fetcher fetch data/demo_urls.txt --out pages.jsonl --append
```
