#!/usr/bin/env python3
"""Unified concurrent CLI aggregating Hacker News Hiring, Remotive, and Arbeitnow."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import sys
from typing import Any
import urllib.parse

try:
    from . import arbeitnow, common, hn_hiring, remotive
except ImportError:
    import arbeitnow  # type: ignore[no-redef]
    import common  # type: ignore[no-redef]
    import hn_hiring  # type: ignore[no-redef]
    import remotive  # type: ignore[no-redef]

VALID_PORTALS = ("hn", "remotive", "arbeitnow")


def parse_portals(raw: str) -> list[str]:
    """Parse and validate a comma-separated list of portal keys."""
    names = [p.strip().lower() for p in raw.split(",") if p.strip()]
    if not names:
        raise argparse.ArgumentTypeError("at least one portal must be specified")
    invalid = [p for p in names if p not in VALID_PORTALS]
    if invalid:
        raise argparse.ArgumentTypeError(
            f"unknown portal(s): {', '.join(invalid)} (choose from {', '.join(VALID_PORTALS)})"
        )
    return list(dict.fromkeys(names))


def _dedupe_and_sort(items: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    seen_urls: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()
    deduped: list[dict[str, Any]] = []

    for item in items:
        url_key = str(item.get("url") or "").strip().rstrip("/").lower()
        comp_key = str(item.get("company") or "").strip().lower()
        title_key = str(item.get("title") or "").strip().lower()
        pair = (comp_key, title_key) if comp_key and title_key else None

        if url_key and url_key in seen_urls:
            continue
        if pair and pair in seen_pairs:
            continue
        if url_key:
            seen_urls.add(url_key)
        if pair:
            seen_pairs.add(pair)
        deduped.append(item)

    deduped.sort(
        key=lambda x: (
            x.get("posted_date") is not None,
            str(x.get("posted_date") or ""),
            str(x.get("portal") or ""),
            str(x.get("id") or ""),
        ),
        reverse=True,
    )
    return deduped[:limit]


def aggregate_search(
    *,
    query: str,
    portals: list[str],
    remote_only: bool = True,
    months: int = 2,
    days: int = 30,
    pages: int = 3,
    limit: int = 20,
    timeout: int = common.DEFAULT_TIMEOUT,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Query selected portals concurrently and return (merged_listings, errors_by_portal)."""
    if limit <= 0 or not portals:
        return [], {}

    def _run_portal(name: str) -> list[dict[str, Any]]:
        if name == "hn":
            return hn_hiring.search_jobs(query, remote_only, months, limit, timeout=timeout)
        if name == "remotive":
            return remotive.search_jobs(query, "", days, limit, timeout=timeout)
        if name == "arbeitnow":
            return arbeitnow.search_jobs(query, remote_only, pages, limit, timeout=timeout)
        raise ValueError(f"Unsupported portal: {name}")

    collected: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=min(len(portals), 3)) as pool:
        future_map = {pool.submit(_run_portal, name): name for name in portals}
        for fut in as_completed(future_map):
            portal_name = future_map[fut]
            try:
                collected.extend(fut.result())
            except (common.PortalError, common.InvalidTargetError, common.ListingNotFoundError) as exc:
                errors[portal_name] = str(exc)

    return _dedupe_and_sort(collected, limit=limit), errors


def detect_portal(target: str) -> str:
    """Infer portal key from a listing URL or numeric HN ID."""
    cleaned = target.strip()
    parsed = urllib.parse.urlparse(cleaned)
    host = parsed.netloc.lower()
    if "ycombinator.com" in host or "algolia.com" in host:
        return "hn"
    if "remotive.com" in host:
        return "remotive"
    if "arbeitnow.com" in host:
        return "arbeitnow"
    if cleaned.isdigit():
        return "hn"
    raise common.InvalidTargetError(
        f"Cannot auto-detect portal for {target!r}; pass --portal hn|remotive|arbeitnow"
    )


def fetch_detail(
    target: str,
    portal: str = "auto",
    *,
    pages: int = 5,
    timeout: int = common.DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Fetch full normalized detail for one listing from the target or detected portal."""
    resolved = detect_portal(target) if portal == "auto" else portal
    if resolved == "hn":
        return hn_hiring.fetch_detail(target, timeout=timeout)
    if resolved == "remotive":
        return remotive.fetch_detail(target, timeout=timeout)
    if resolved == "arbeitnow":
        return arbeitnow.fetch_detail(target, pages=pages, timeout=timeout)
    raise common.InvalidTargetError(f"Unknown portal: {resolved}")


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for the unified aggregator."""
    parser = argparse.ArgumentParser(
        description="Aggregate remote engineering listings concurrently across HN Hiring, Remotive, and Arbeitnow.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_search = sub.add_parser(
        "search",
        help="Search and deduplicate listings across selected portals",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p_search.add_argument("-q", "--query", default="", help="Keyword query")
    p_search.add_argument(
        "--portals",
        type=parse_portals,
        default=list(VALID_PORTALS),
        help="Comma-separated portals: hn,remotive,arbeitnow",
    )
    p_search.add_argument("--all-locations", action="store_true", help="Include non-remote listings on HN and Arbeitnow")
    p_search.add_argument("--months", type=common.positive_int, default=2, help="Recent HN monthly threads")
    p_search.add_argument("--days", type=common.non_negative_int, default=30, help="Remotive recency window in days (0 disables)")
    p_search.add_argument("--pages", type=common.positive_int, default=3, help="Arbeitnow API pages to scan")
    p_search.add_argument("-n", "--limit", type=common.positive_int, default=20, help="Max merged results")
    p_search.add_argument("--timeout", type=common.positive_int, default=common.DEFAULT_TIMEOUT, help="HTTP timeout in seconds")
    p_search.add_argument("--strict", action="store_true", help="Exit non-zero if any requested portal fails")
    p_search.add_argument("--format", choices=("json", "table", "plain"), default="table", help="Output format")

    p_detail = sub.add_parser(
        "detail",
        help="Fetch full plain-text or JSON detail for a single listing",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p_detail.add_argument("target", help="Listing URL, HN item ID, Remotive ID, or Arbeitnow slug")
    p_detail.add_argument("--portal", choices=("auto", *VALID_PORTALS), default="auto", help="Portal override")
    p_detail.add_argument("--pages", type=common.positive_int, default=5, help="Arbeitnow scan depth")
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
            items, errors = aggregate_search(
                query=args.query,
                portals=args.portals,
                remote_only=not args.all_locations,
                months=args.months,
                days=args.days,
                pages=args.pages,
                limit=args.limit,
                timeout=args.timeout,
            )
            for portal_name, msg in sorted(errors.items()):
                print(f"Warning [{portal_name}]: {msg}", file=sys.stderr)
            if errors and (args.strict or len(errors) == len(args.portals)):
                return 1
            if args.format == "json":
                print(json.dumps(items, ensure_ascii=False, indent=2))
            elif args.format == "table":
                common.print_table(items)
            else:
                common.print_plain(items)
        else:
            item = fetch_detail(args.target, portal=args.portal, pages=args.pages, timeout=args.timeout)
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
