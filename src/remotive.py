#!/usr/bin/env python3
"""Zero-dependency CLI for searching Remotive's public Remote Jobs JSON API."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import re
import sys
from typing import Any
import urllib.parse

try:
    from . import common
except ImportError:
    import common  # type: ignore[no-redef]

API_URL = "https://remotive.com/api/remote-jobs"
USER_AGENT = common.USER_AGENT
PORTAL = "remotive"


def fetch_json(url: str, timeout: int = common.DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Fetch JSON object from Remotive public API."""
    return common.fetch_json(url, timeout=timeout)


def html_to_text(raw_html: str) -> str:
    """Convert Remotive HTML descriptions into clean plain text."""
    return common.html_to_text(raw_html, paragraph_double_newline=False)


def normalize_job(job: dict[str, Any], include_body: bool = False) -> dict[str, Any]:
    """Normalize one Remotive API listing into the canonical schema."""
    pub = str(job.get("publication_date") or "")
    posted_date = pub[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", pub) else None
    plain = html_to_text(str(job.get("description") or ""))
    tags = common.normalize_tags(job.get("tags"))
    category = str(job.get("category") or "").strip()
    if category and category not in tags:
        tags = (category, *tags)

    listing = common.JobListing(
        id=str(job.get("id") or "").strip(),
        title=str(job.get("title") or "").strip(),
        company=(str(job.get("company_name") or "").strip() or None),
        location=(str(job.get("candidate_required_location") or "").strip() or "Remote"),
        url=str(job.get("url") or "").strip(),
        posted_date=posted_date,
        employment_type=(str(job.get("job_type") or "").strip() or None),
        salary=(str(job.get("salary") or "").strip() or None),
        portal=PORTAL,
        tags=tags,
        snippet=plain.replace("\n", " ")[:240],
        description=plain,
    )
    return listing.to_dict(include_description=include_body)


def within_days(posted_date: str | None, days: int, today: datetime | None = None) -> bool:
    """Return True when posted_date falls within the last `days` calendar days (UTC)."""
    if days <= 0 or not posted_date:
        return True
    try:
        dt = datetime.strptime(posted_date[:10], "%Y-%m-%d").date()
    except ValueError:
        return True
    now = (today or datetime.now(timezone.utc)).astimezone(timezone.utc).date()
    return dt >= now - timedelta(days=days)


def search_jobs(
    query: str,
    category: str,
    days: int,
    limit: int,
    *,
    timeout: int = common.DEFAULT_TIMEOUT,
) -> list[dict[str, Any]]:
    """Search active Remotive listings filtered by keyword, category, and recency."""
    if limit <= 0:
        return []
    params: dict[str, str] = {"limit": str(max(limit * 2, 30))}
    if query.strip():
        params["search"] = query.strip()
    if category.strip():
        params["category"] = category.strip()

    url = f"{API_URL}?{urllib.parse.urlencode(params)}"
    data = fetch_json(url, timeout=timeout)
    jobs = data.get("jobs")
    if not isinstance(jobs, list):
        return []

    results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw in jobs:
        if not isinstance(raw, dict):
            continue
        item = normalize_job(raw, include_body=False)
        if not item["title"] or not item["url"]:
            continue
        if item["id"] and item["id"] in seen_ids:
            continue
        if not within_days(item["posted_date"], days):
            continue
        if item["id"]:
            seen_ids.add(item["id"])
        results.append(item)
        if len(results) >= limit:
            break
    return results


def extract_id(target: str) -> str:
    """Extract numeric Remotive job ID from an ID string or Remotive listing URL."""
    t = target.strip()
    if re.fullmatch(r"\d+", t):
        return t
    parsed = urllib.parse.urlparse(t)
    path = parsed.path.rstrip("/") if parsed.scheme else t.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    m = re.search(r"-(\d+)$", path)
    if m:
        return m.group(1)
    raise common.InvalidTargetError(f"Could not extract Remotive job ID from: {target}")


def fetch_detail(target: str, *, timeout: int = common.DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Fetch full normalized detail for one active Remotive listing."""
    cleaned = target.strip()
    job_id: str | None = None
    try:
        job_id = extract_id(cleaned)
    except common.InvalidTargetError:
        parsed = urllib.parse.urlparse(cleaned)
        if parsed.scheme != "https" or "remotive.com" not in parsed.netloc.lower():
            raise

    data = fetch_json(API_URL, timeout=timeout)
    jobs = data.get("jobs")
    if not isinstance(jobs, list):
        raise common.ListingNotFoundError(f"Remotive listing '{cleaned}' not found in active listings")

    norm_target = cleaned.rstrip("/")
    for raw in jobs:
        if not isinstance(raw, dict):
            continue
        raw_id = str(raw.get("id") or "").strip()
        raw_url = str(raw.get("url") or "").strip().rstrip("/")
        if (job_id and raw_id == job_id) or (raw_url and raw_url == norm_target):
            return normalize_job(raw, include_body=True)
    raise common.ListingNotFoundError(f"Remotive listing '{job_id or cleaned}' not found in active listings")


def print_table(items: list[dict[str, Any]]) -> None:
    """Render Remotive listings as a fixed-width table."""
    common.print_table(items, empty_message="No matching Remotive remote jobs found.")


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for Remotive search."""
    parser = argparse.ArgumentParser(
        description="Search Remotive remote jobs public API.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_search = sub.add_parser(
        "search",
        help="Search Remotive remote jobs",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p_search.add_argument("-q", "--query", default="", help="Keyword query")
    p_search.add_argument("--category", default="", help="Remotive category slug")
    p_search.add_argument("--days", type=common.non_negative_int, default=30, help="Recency filter in days (0 to disable)")
    p_search.add_argument("-n", "--limit", type=common.positive_int, default=20, help="Maximum results")
    p_search.add_argument("--timeout", type=common.positive_int, default=common.DEFAULT_TIMEOUT, help="HTTP timeout in seconds")
    p_search.add_argument("--format", choices=("json", "table", "plain"), default="table", help="Output format")

    p_detail = sub.add_parser(
        "detail",
        help="Fetch full description for one Remotive listing",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p_detail.add_argument("target", help="Remotive job ID or listing URL")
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
            items = search_jobs(args.query, args.category, args.days, args.limit, timeout=args.timeout)
            if args.format == "json":
                print(json.dumps(items, ensure_ascii=False, indent=2))
            elif args.format == "table":
                print_table(items)
            else:
                common.print_plain(items, empty_message="No matching Remotive remote jobs found.")
        else:
            item = fetch_detail(args.target, timeout=args.timeout)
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
