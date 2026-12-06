#!/usr/bin/env python3
"""Zero-dependency CLI for searching Arbeitnow's public Job Board JSON API."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import sys
from typing import Any
import urllib.parse

try:
    from . import common
except ImportError:
    import common  # type: ignore[no-redef]

API_URL = "https://www.arbeitnow.com/api/job-board-api"
USER_AGENT = common.USER_AGENT
PORTAL = "arbeitnow"
MAX_PAGES = 20


def fetch_json(url: str, timeout: int = common.DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Fetch JSON object from Arbeitnow public API."""
    return common.fetch_json(url, timeout=timeout)


def html_to_text(raw_html: str) -> str:
    """Convert Arbeitnow HTML descriptions into clean plain text."""
    return common.html_to_text(raw_html, paragraph_double_newline=False)


def epoch_to_iso(ts: Any) -> str | None:
    """Convert a positive Unix epoch timestamp into YYYY-MM-DD (UTC)."""
    if isinstance(ts, bool):
        return None
    try:
        val = int(ts)
        if val <= 0:
            return None
        return datetime.fromtimestamp(val, tz=timezone.utc).strftime("%Y-%m-%d")
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def normalize_job(
    job: dict[str, Any],
    include_body: bool = False,
    *,
    plain_description: str | None = None,
) -> dict[str, Any]:
    """Normalize one Arbeitnow job payload into the canonical schema."""
    plain = plain_description if plain_description is not None else html_to_text(str(job.get("description") or ""))
    remote = bool(job.get("remote"))
    loc = str(job.get("location") or "").strip()
    if remote and loc and "remote" not in loc.lower():
        location: str | None = f"Remote ({loc})"
    elif remote:
        location = "Remote"
    else:
        location = loc or None

    raw_types = job.get("job_types")
    if isinstance(raw_types, (list, tuple)):
        emp_type = ", ".join(str(x).strip() for x in raw_types if x and str(x).strip()) or None
    elif isinstance(raw_types, str) and raw_types.strip():
        emp_type = raw_types.strip()
    else:
        emp_type = None

    listing = common.JobListing(
        id=str(job.get("slug") or "").strip(),
        title=str(job.get("title") or "").strip(),
        company=(str(job.get("company_name") or "").strip() or None),
        location=location,
        url=str(job.get("url") or "").strip(),
        posted_date=epoch_to_iso(job.get("created_at")),
        employment_type=emp_type,
        salary=None,
        portal=PORTAL,
        tags=common.normalize_tags(job.get("tags")),
        snippet=plain.replace("\n", " ")[:240],
        description=plain,
    )
    return listing.to_dict(include_description=include_body)


def matches_query(job: dict[str, Any], query: str, *, plain_description: str | None = None) -> bool:
    """Return True when every whitespace-delimited query term matches job fields."""
    terms = [t.lower() for t in query.strip().split() if t.strip()]
    if not terms:
        return True
    desc = plain_description if plain_description is not None else html_to_text(str(job.get("description") or ""))
    tags = " ".join(common.normalize_tags(job.get("tags")))
    haystack = " ".join([
        str(job.get("title") or ""),
        str(job.get("company_name") or ""),
        tags,
        desc,
    ]).lower()
    return all(term in haystack for term in terms)


def search_jobs(
    query: str,
    remote_only: bool,
    pages: int,
    limit: int,
    *,
    timeout: int = common.DEFAULT_TIMEOUT,
) -> list[dict[str, Any]]:
    """Search paginated Arbeitnow listings with remote-first and multi-term filtering."""
    if limit <= 0:
        return []
    capped_pages = min(max(1, pages), MAX_PAGES)
    results: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()

    for page in range(1, capped_pages + 1):
        url = f"{API_URL}?{urllib.parse.urlencode({'page': page})}"
        data = fetch_json(url, timeout=timeout)
        rows = data.get("data")
        if not isinstance(rows, list) or not rows:
            break
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            slug = str(raw.get("slug") or "").strip()
            if not slug or slug in seen_slugs:
                continue
            if remote_only and not raw.get("remote"):
                continue
            plain = html_to_text(str(raw.get("description") or ""))
            if not matches_query(raw, query, plain_description=plain):
                continue
            item = normalize_job(raw, include_body=False, plain_description=plain)
            if not item["title"] or not item["url"]:
                continue
            seen_slugs.add(slug)
            results.append(item)
            if len(results) >= limit:
                return results
    return results


def extract_slug(target: str) -> str:
    """Extract an Arbeitnow slug from a slug string or job URL (stripping query/fragment)."""
    t = target.strip()
    if not t:
        raise common.InvalidTargetError("Arbeitnow job slug or URL cannot be empty")
    parsed = urllib.parse.urlparse(t)
    path = parsed.path if parsed.scheme else t.split("?", 1)[0].split("#", 1)[0]
    cleaned = path.strip().rstrip("/")
    if not cleaned:
        raise common.InvalidTargetError(f"Could not extract Arbeitnow slug from: {target}")
    return cleaned.rsplit("/", 1)[-1]


def fetch_detail(
    target: str,
    pages: int = 5,
    *,
    timeout: int = common.DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Fetch full normalized detail for one Arbeitnow listing across recent API pages."""
    slug = extract_slug(target)
    capped_pages = min(max(1, pages), MAX_PAGES)
    norm_target = target.strip().rstrip("/")
    for page in range(1, capped_pages + 1):
        url = f"{API_URL}?{urllib.parse.urlencode({'page': page})}"
        data = fetch_json(url, timeout=timeout)
        rows = data.get("data")
        if not isinstance(rows, list) or not rows:
            break
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            if str(raw.get("slug") or "").strip() == slug or str(raw.get("url") or "").strip().rstrip("/") == norm_target:
                return normalize_job(raw, include_body=True)
    raise common.ListingNotFoundError(f"Arbeitnow job slug '{slug}' not found in recent pages")


def print_table(items: list[dict[str, Any]], *, remote_only: bool = True) -> None:
    """Render Arbeitnow listings as a fixed-width table."""
    empty = "No matching Arbeitnow remote jobs found." if remote_only else "No matching Arbeitnow jobs found."
    common.print_table(items, empty_message=empty)


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for Arbeitnow search."""
    parser = argparse.ArgumentParser(
        description="Search Arbeitnow public Job Board JSON API.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_search = sub.add_parser(
        "search",
        help="Search Arbeitnow job listings",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p_search.add_argument("-q", "--query", default="", help="Keyword query")
    p_search.add_argument("--all-locations", action="store_true", help="Include non-remote listings")
    p_search.add_argument("--pages", type=common.positive_int, default=3, help="Number of API pages to scan (max 20)")
    p_search.add_argument("-n", "--limit", type=common.positive_int, default=20, help="Maximum results")
    p_search.add_argument("--timeout", type=common.positive_int, default=common.DEFAULT_TIMEOUT, help="HTTP timeout in seconds")
    p_search.add_argument("--format", choices=("json", "table", "plain"), default="table", help="Output format")

    p_detail = sub.add_parser(
        "detail",
        help="Fetch full description for one Arbeitnow job",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p_detail.add_argument("target", help="Job slug or Arbeitnow URL")
    p_detail.add_argument("--pages", type=common.positive_int, default=5, help="Max API pages to scan (max 20)")
    p_detail.add_argument("--timeout", type=common.positive_int, default=common.DEFAULT_TIMEOUT, help="HTTP timeout in seconds")
    p_detail.add_argument("--format", choices=("json", "plain"), default="plain", help="Output format")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint returning process exit status."""
    common.setup_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.cmd == "search":
            remote_only = not args.all_locations
            items = search_jobs(args.query, remote_only, args.pages, args.limit, timeout=args.timeout)
            empty = "No matching Arbeitnow remote jobs found." if remote_only else "No matching Arbeitnow jobs found."
            if args.format == "json":
                print(json.dumps(items, ensure_ascii=False, indent=2))
            elif args.format == "table":
                print_table(items, remote_only=remote_only)
            else:
                common.print_plain(items, empty_message=empty)
        else:
            item = fetch_detail(args.target, pages=args.pages, timeout=args.timeout)
            if args.format == "json":
                print(json.dumps(item, ensure_ascii=False, indent=2))
            else:
                common.print_detail_plain(item)
        return 0
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except (common.PortalError, common.InvalidTargetError, common.ListingNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
