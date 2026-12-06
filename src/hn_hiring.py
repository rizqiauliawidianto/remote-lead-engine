#!/usr/bin/env python3
"""Zero-dependency CLI for searching Hacker News 'Who is hiring?' threads via Algolia API."""

from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any
import urllib.parse

try:
    from . import common
except ImportError:
    import common  # type: ignore[no-redef]

API_BASE = "https://hn.algolia.com/api/v1"
USER_AGENT = common.USER_AGENT
PORTAL = "hn-hiring"

_SALARY_RE = re.compile(r"(\$|€|£|\busd\b|\beur\b|\b\d+k\b|\b/hr\b|\b/hour\b|\b/month\b)", re.IGNORECASE)
_EMP_RE = re.compile(r"\b(full[- ]?time|part[- ]?time|contract|freelance|intern|consultant)\b", re.IGNORECASE)
_LOC_RE = re.compile(
    r"\b(remote|onsite|on-site|hybrid|worldwide|global|us only|eu|uk|nyc|sf|san francisco|london|berlin|europe|anywhere)\b",
    re.IGNORECASE,
)


def fetch_json(url: str, timeout: int = common.DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Fetch JSON object from Algolia HN API."""
    return common.fetch_json(url, timeout=timeout)


def html_to_text(raw_html: str) -> str:
    """Convert HN comment HTML into clean paragraph-preserved plain text."""
    return common.html_to_text(raw_html, paragraph_double_newline=True)


def parse_hn_header(plain_text: str) -> dict[str, str | None]:
    """Parse standard HN pipe-separated header: Company | Role | Location | Type | Comp."""
    first_line = next((ln.strip() for ln in plain_text.splitlines() if ln.strip()), "")
    parts = [p.strip() for p in first_line.split("|") if p.strip()]

    company: str | None = None
    title: str = first_line[:120] or "HN Who is hiring posting"
    location: str | None = None
    employment_type: str | None = None
    salary: str | None = None

    if len(parts) >= 2:
        company = re.sub(r"[ \t]*\(https?://[^()\s]+\)", "", parts[0]).strip()[:100] or None
        remaining = parts[1:]
        role_candidates: list[str] = []
        for seg in remaining:
            if re.match(r"^https?://", seg, flags=re.IGNORECASE):
                continue
            has_salary = bool(_SALARY_RE.search(seg))
            has_emp = bool(_EMP_RE.search(seg))
            has_loc = bool(_LOC_RE.search(seg))

            if has_salary:
                salary = seg if not salary else f"{salary} | {seg}"
            if has_emp:
                employment_type = seg if not employment_type else f"{employment_type}, {seg}"
            if has_loc:
                location = seg if not location else f"{location}, {seg}"

            # Keep compound segments that also carry a role phrase (e.g. "Senior Engineer ($180k)")
            stripped = _SALARY_RE.sub("", _EMP_RE.sub("", _LOC_RE.sub("", seg)))
            stripped = re.sub(r"[\s(),/\-\u2013\u2014]+", " ", stripped).strip()
            if not (has_salary or has_emp or has_loc):
                role_candidates.append(seg)
            elif len(stripped) >= 4 and re.search(r"[A-Za-z]{3,}", stripped):
                role_candidates.append(stripped)

        if role_candidates:
            title = " - ".join(role_candidates)[:140]
        else:
            title = f"{company} engineering role" if company else "HN Who is hiring posting"

    if not location and re.search(r"\bremote\b", plain_text, flags=re.IGNORECASE):
        location = "Remote (mentioned in body)"
    if not employment_type:
        m_type = _EMP_RE.search(plain_text)
        if m_type:
            employment_type = m_type.group(1)

    return {
        "company": company,
        "title": title,
        "location": location,
        "employment_type": employment_type,
        "salary": salary,
    }


def is_remote_friendly(plain_text: str) -> bool:
    """Return True when a posting mentions remote or distributed work."""
    return bool(re.search(r"\b(remote|worldwide|anywhere|distributed|async)\b", plain_text, flags=re.IGNORECASE))


def get_latest_hiring_story_ids(
    months: int = 2,
    *,
    include_freelancer: bool = False,
    timeout: int = common.DEFAULT_TIMEOUT,
) -> list[tuple[int, str]]:
    """Return the latest monthly 'Who is hiring?' story IDs from @whoishiring."""
    months = max(1, min(months, 12))
    hits_per_page = min(100, max(15, months * 4))
    params = urllib.parse.urlencode({
        "tags": "story,author_whoishiring",
        "hitsPerPage": str(hits_per_page),
    })
    data = fetch_json(f"{API_BASE}/search_by_date?{params}", timeout=timeout)
    hits = data.get("hits")
    if not isinstance(hits, list):
        return []

    stories: list[tuple[int, str]] = []
    target_count = months * 2 if include_freelancer else months
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        title = str(hit.get("title") or "")
        low = title.lower()
        matches = "who is hiring" in low or (include_freelancer and "seeking freelancer" in low)
        if matches:
            try:
                stories.append((int(hit["objectID"]), title))
            except (KeyError, ValueError, TypeError):
                continue
        if len(stories) >= target_count:
            break
    return stories


def _normalize_comment_with_body(hit: dict[str, Any], story_id: int) -> tuple[common.JobListing, str] | None:
    if not isinstance(hit, dict):
        return None
    parent_id = hit.get("parent_id")
    if parent_id is not None and str(parent_id).strip() != str(story_id):
        return None

    item_id = str(hit.get("objectID") or hit.get("id") or "").strip()
    if not item_id.isdigit():
        return None

    raw_html = hit.get("comment_text") or hit.get("text") or ""
    plain = html_to_text(str(raw_html))
    if len(plain) < 40:
        return None

    meta = parse_hn_header(plain)
    created = str(hit.get("created_at") or "")
    posted_date = created[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", created) else None
    snippet = plain.replace("\n", " ")[:240]
    url = f"https://news.ycombinator.com/item?{urllib.parse.urlencode({'id': item_id})}"

    listing = common.JobListing(
        id=item_id,
        title=str(meta["title"] or "HN Who is hiring posting"),
        company=meta["company"],
        location=meta["location"],
        url=url,
        posted_date=posted_date,
        employment_type=meta["employment_type"],
        salary=meta["salary"],
        portal=PORTAL,
        tags=("hacker-news", "startup"),
        snippet=snippet,
        description=plain,
    )
    return listing, plain


def normalize_comment(hit: dict[str, Any], story_id: int) -> dict[str, Any] | None:
    """Normalize one top-level HN hiring comment into the canonical listing schema."""
    parsed = _normalize_comment_with_body(hit, story_id)
    if not parsed:
        return None
    listing, _plain = parsed
    return listing.to_dict(include_description=False)


def search_jobs(
    query: str,
    remote_only: bool,
    months: int,
    limit: int,
    *,
    timeout: int = common.DEFAULT_TIMEOUT,
) -> list[dict[str, Any]]:
    """Search recent HN 'Who is hiring?' stories for matching top-level postings."""
    if limit <= 0:
        return []
    stories = get_latest_hiring_story_ids(months=months, timeout=timeout)
    if not stories:
        return []

    results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    per_story = min(100, max(limit * 3, 40))

    for story_id, _story_title in stories:
        params: dict[str, str] = {
            "tags": f"comment,story_{story_id}",
            "hitsPerPage": str(per_story),
        }
        if query.strip():
            params["query"] = query.strip()
        url = f"{API_BASE}/search_by_date?{urllib.parse.urlencode(params)}"
        data = fetch_json(url, timeout=timeout)
        hits = data.get("hits")
        if not isinstance(hits, list):
            continue
        for hit in hits:
            parsed = _normalize_comment_with_body(hit, story_id)
            if not parsed:
                continue
            listing, plain = parsed
            if listing.id in seen_ids:
                continue
            if remote_only and not is_remote_friendly(plain):
                continue
            seen_ids.add(listing.id)
            results.append(listing.to_dict(include_description=False))
            if len(results) >= limit:
                return results
    return results


def extract_item_id(target: str) -> str:
    """Extract a numeric HN item ID from a raw ID or Hacker News item URL."""
    cleaned = target.strip()
    if re.fullmatch(r"\d+", cleaned):
        return cleaned
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme in ("http", "https"):
        host = parsed.netloc.lower()
        if host not in ("news.ycombinator.com", "hn.algolia.com"):
            raise common.InvalidTargetError(f"Unsupported HN host in URL: {target}")
        qs = urllib.parse.parse_qs(parsed.query)
        vals = qs.get("id") or []
        if vals and vals[0].isdigit():
            return vals[0]
    m = re.search(r"(?:^|[?&])id=(\d+)(?:&|#|$)", cleaned)
    if m:
        return m.group(1)
    raise common.InvalidTargetError(f"Expected HN numeric item ID or item URL, got: {target}")


def fetch_detail(target: str, *, timeout: int = common.DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Fetch full normalized detail for one HN hiring item."""
    item_id = extract_item_id(target)
    data = fetch_json(f"{API_BASE}/items/{item_id}", timeout=timeout)
    raw_text = data.get("text")
    plain = html_to_text(str(raw_text or ""))
    if not plain:
        raise common.ListingNotFoundError(f"HN item {item_id} has no readable body text")

    meta = parse_hn_header(plain)
    created = str(data.get("created_at") or "")
    posted_date = created[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", created) else None
    url = f"https://news.ycombinator.com/item?{urllib.parse.urlencode({'id': item_id})}"

    listing = common.JobListing(
        id=item_id,
        title=str(meta["title"] or "HN Who is hiring posting"),
        company=meta["company"],
        location=meta["location"],
        url=url,
        posted_date=posted_date,
        employment_type=meta["employment_type"],
        salary=meta["salary"],
        portal=PORTAL,
        tags=("hacker-news", "startup"),
        snippet=plain.replace("\n", " ")[:240],
        description=plain,
    )
    return listing.to_dict(include_description=True)


def print_table(items: list[dict[str, Any]]) -> None:
    """Render HN listings as a fixed-width table."""
    common.print_table(items, empty_message="No matching HN hiring postings found.")


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for HN Hiring search."""
    parser = argparse.ArgumentParser(
        description="Search Hacker News 'Who is hiring?' threads via Algolia API.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_search = sub.add_parser(
        "search",
        help="Search latest HN Who is hiring threads",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p_search.add_argument("-q", "--query", default="", help="Keyword query")
    p_search.add_argument("--remote", action="store_true", help="Filter for remote-friendly postings")
    p_search.add_argument("--months", type=common.positive_int, default=2, help="Number of recent monthly threads")
    p_search.add_argument("-n", "--limit", type=common.positive_int, default=20, help="Maximum results")
    p_search.add_argument("--timeout", type=common.positive_int, default=common.DEFAULT_TIMEOUT, help="HTTP timeout in seconds")
    p_search.add_argument("--format", choices=("json", "table", "plain"), default="table", help="Output format")

    p_detail = sub.add_parser(
        "detail",
        help="Fetch full text of one HN posting",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p_detail.add_argument("target", help="HN numeric item ID or item URL")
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
            items = search_jobs(args.query, args.remote, args.months, args.limit, timeout=args.timeout)
            if args.format == "json":
                print(json.dumps(items, ensure_ascii=False, indent=2))
            elif args.format == "table":
                print_table(items)
            else:
                common.print_plain(items, empty_message="No matching HN hiring postings found.")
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
