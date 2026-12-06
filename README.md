# Remote Lead Engine

[![CI](https://github.com/rizqiauliawidianto/remote-lead-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/rizqiauliawidianto/remote-lead-engine/actions/workflows/ci.yml)

Zero-dependency Python 3 CLI aggregating remote engineering and contract listings concurrently from three official public JSON APIs:

- **Unified aggregator (`src/cli.py`)**: Queries selected portals in parallel via `concurrent.futures.ThreadPoolExecutor`, deduplicates across sources by URL and `(company, title)`, sorts newest-first, and degrades gracefully on partial upstream failures.
- **Hacker News Hiring (`src/hn_hiring.py`)**: Queries monthly *"Ask HN: Who is hiring?"* threads via the Algolia HN Search API, parsing pipe-separated headers (`Company | Role | Location | Type | Comp`) and filtering top-level posts.
- **Remotive (`src/remotive.py`)**: Queries Remotive's public remote jobs API with category and UTC calendar-day recency filters.
- **Arbeitnow (`src/arbeitnow.py`)**: Queries Arbeitnow's paginated job board API with multi-term matching and remote-first filtering.

Built entirely on Python 3.10+ stdlib (`urllib`, `json`, `html.parser`, `argparse`, `concurrent.futures`, `unittest`) with linear-time HTML stripping, HTTPS-only response-capped fetches, terminal escape sanitization, and UTF-8 safe output on Windows, macOS, and Linux.

## Quick start

Requires Python 3.10+. Zero `pip install` steps and zero API keys required.

```bash
# Search all three portals concurrently with cross-portal deduplication
python src/cli.py search -q "design engineer" --limit 15 --format table

# Emit normalized JSON across selected portals
python src/cli.py search -q "frontend" --portals hn,remotive --days 21 --limit 15 --format json

# Run individual portal CLIs directly
python src/hn_hiring.py search -q "typescript" --remote --months 2 --limit 10 --format table
python src/remotive.py search -q "css" --days 14 --limit 10 --format json
python src/arbeitnow.py search -q "python" --pages 3 --limit 10 --format table

# Fetch full plain-text description (portal auto-detected from URL or HN ID)
python src/cli.py detail https://news.ycombinator.com/item?id=12345678 --format plain
```

### Sample table output

```text
PORTAL     | DATE       | COMPANY                | TITLE                                  | LOCATION
------------------------------------------------------------------------------------------------------------------
hn-hiring  | 2026-12-06 | Akademeia Technologies | Senior Full-Stack Engineer (React, Typ | Remote (Americas or Eu
arbeitnow  | 2026-12-06 | Leafworks GmbH         | IT-Consultant (m/w/d)                  | Remote (Berlin)
hn-hiring  | 2026-12-04 | CORTEX                 | Staff Engineer, Software Engineer, Pro | REMOTE (UK)
hn-hiring  | 2026-12-04 | Fortech Engineering    | Full-Stack Software Developer - Waterl | REMOTE (Canada)
```

## Architecture & output contract

- `src/common.py` defines the frozen `JobListing` dataclass, typed error hierarchy (`UpstreamAPIError`, `InvalidTargetError`, `ListingNotFoundError`), linear-time `HTMLParser` text extractor, HTTPS-enforced `fetch_json` (10 MiB safety ceiling), and sanitized table/plain formatters.
- Every `search` command emits the exact 11-key JSON schema: `id`, `title`, `company`, `location`, `url`, `posted_date`, `employment_type`, `salary`, `portal`, `tags`, `snippet`.
- Every `detail` command emits the same 11 keys plus `description`.

## Running offline tests

All 28 unit tests run completely offline (mocking HTTP responses, error paths, malformed payloads, parser edge cases, and concurrent partial failures):

```bash
python -W error::SyntaxWarning -m compileall -q -f src tests
python -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
