"""Shared zero-dependency primitives for Remote Lead Engine portal CLIs."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from html.parser import HTMLParser
import json
import re
import sys
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "Remote-Lead-Engine/1.0"
MAX_RESPONSE_BYTES = 10 * 1024 * 1024  # 10 MiB safety ceiling
DEFAULT_TIMEOUT = 15

_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


class PortalError(Exception):
    """Base error for portal operations."""


class UpstreamAPIError(PortalError):
    """Raised when an upstream HTTP/JSON API request fails or returns invalid data."""


class InvalidTargetError(ValueError):
    """Raised when a user-supplied listing ID, slug, or URL cannot be parsed."""


class ListingNotFoundError(LookupError):
    """Raised when a requested listing does not exist in active upstream data."""


@dataclass(frozen=True)
class JobListing:
    """Canonical normalized job listing emitted uniformly across all portals."""

    id: str
    title: str
    company: str | None
    location: str | None
    url: str
    posted_date: str | None
    employment_type: str | None
    salary: str | None
    portal: str
    tags: tuple[str, ...]
    snippet: str
    description: str | None = None

    def to_dict(self, include_description: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "title": self.title,
            "company": self.company,
            "location": self.location,
            "url": self.url,
            "posted_date": self.posted_date,
            "employment_type": self.employment_type,
            "salary": self.salary,
            "portal": self.portal,
            "tags": list(self.tags),
            "snippet": self.snippet,
        }
        if include_description:
            out["description"] = self.description or ""
        return out


class _LinearTextExtractor(HTMLParser):
    """O(N) HTML-to-text parser that skips script/style blocks safely."""

    _SKIP_TAGS = frozenset({"script", "style"})
    _BLOCK_TAGS = frozenset({"div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "section", "article"})

    def __init__(self, paragraph_double_newline: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []
        self._p_sep = "\n\n" if paragraph_double_newline else "\n"

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "p":
            self._parts.append(self._p_sep)
        elif t in self._BLOCK_TAGS or t == "br":
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._parts.append(data)

    def get_text(self) -> str:
        return "".join(self._parts)


def setup_utf8() -> None:
    """Reconfigure stdout/stderr to UTF-8 safely across Windows, macOS, and Linux."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError, AttributeError):
                pass


def html_to_text(raw_html: str, *, paragraph_double_newline: bool = False) -> str:
    """Convert untrusted HTML fragments to clean plain text in guaranteed linear time."""
    if not raw_html:
        return ""
    parser = _LinearTextExtractor(paragraph_double_newline=paragraph_double_newline)
    parser.feed(str(raw_html))
    parser.close()
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in parser.get_text().splitlines()]
    cleaned = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def fetch_json(url: str, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Fetch and parse a JSON object over HTTPS with response-size and schema guards."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise UpstreamAPIError(f"Refusing non-HTTPS URL: {url!r}")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise UpstreamAPIError(f"HTTP {exc.code} from {parsed.netloc}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise UpstreamAPIError(f"Network error contacting {parsed.netloc}: {exc.reason}") from exc
    except (TimeoutError, OSError) as exc:
        raise UpstreamAPIError(f"Request timed out or failed for {parsed.netloc}: {exc}") from exc

    if len(raw) > MAX_RESPONSE_BYTES:
        raise UpstreamAPIError(f"Response from {parsed.netloc} exceeded {MAX_RESPONSE_BYTES} byte limit")
    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise UpstreamAPIError(f"Invalid JSON payload from {parsed.netloc}: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise UpstreamAPIError(f"Expected JSON object from {parsed.netloc}, got {type(payload).__name__}")
    return payload


def normalize_tags(raw: Any) -> tuple[str, ...]:
    """Coerce upstream tag fields safely into a deduplicated tuple of non-empty strings."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        return tuple(dict.fromkeys(parts))
    if isinstance(raw, (list, tuple, set)):
        cleaned = [str(item).strip() for item in raw if item is not None and str(item).strip()]
        return tuple(dict.fromkeys(cleaned))
    return ()


def sanitize_terminal(value: Any, *, single_line: bool = False) -> str:
    """Strip ANSI escape sequences and control characters before terminal output."""
    text = _CTRL_RE.sub("", _ANSI_RE.sub("", str(value or "")))
    if single_line:
        text = re.sub(r"[\r\n]+", " ", text)
    return text


def positive_int(value: str) -> int:
    """Argparse type validator requiring an integer >= 1."""
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected integer, got {value!r}") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {parsed}")
    return parsed


def non_negative_int(value: str) -> int:
    """Argparse type validator requiring an integer >= 0."""
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected integer, got {value!r}") from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError(f"must be >= 0, got {parsed}")
    return parsed


def print_table(items: list[dict[str, Any]], empty_message: str = "No matching listings found.") -> None:
    """Render normalized job listings as a uniform fixed-width ASCII table."""
    if not items:
        print(empty_message)
        return
    print(f"{'PORTAL':<10} | {'DATE':<10} | {'COMPANY':<22} | {'TITLE':<38} | {'LOCATION':<22}")
    print("-" * 114)
    for it in items:
        portal = sanitize_terminal(it.get("portal"), single_line=True)[:10]
        dt = sanitize_terminal(it.get("posted_date"), single_line=True)[:10]
        comp = sanitize_terminal(it.get("company") or "Unknown", single_line=True)[:22]
        title = sanitize_terminal(it.get("title"), single_line=True)[:38]
        loc = sanitize_terminal(it.get("location") or "N/A", single_line=True)[:22]
        print(f"{portal:<10} | {dt:<10} | {comp:<22} | {title:<38} | {loc:<22}")


def print_plain(items: list[dict[str, Any]], empty_message: str = "No matching listings found.") -> None:
    """Render normalized job listings as compact plain-text entries."""
    if not items:
        print(empty_message)
        return
    for it in items:
        cid = sanitize_terminal(it.get("id"), single_line=True)
        comp = sanitize_terminal(it.get("company") or "Unknown", single_line=True)
        title = sanitize_terminal(it.get("title"), single_line=True)
        loc = sanitize_terminal(it.get("location") or "N/A", single_line=True)
        url = sanitize_terminal(it.get("url"), single_line=True)
        dt = sanitize_terminal(it.get("posted_date") or "unknown", single_line=True)
        emp = sanitize_terminal(it.get("employment_type") or "N/A", single_line=True)
        sal = sanitize_terminal(it.get("salary") or "N/A", single_line=True)
        snip = sanitize_terminal(it.get("snippet"), single_line=True)
        print(f"[{cid}] {comp} - {title} ({loc})")
        print(f"  URL: {url} | Date: {dt} | Type: {emp} | Salary: {sal}")
        print(f"  {snip}\n")


def print_detail_plain(item: dict[str, Any]) -> None:
    """Render one full normalized detail listing safely to stdout."""
    print(f"Portal: {sanitize_terminal(item.get('portal'), single_line=True)}")
    print(f"Company: {sanitize_terminal(item.get('company') or 'Unknown', single_line=True)}")
    print(f"Role: {sanitize_terminal(item.get('title'), single_line=True)}")
    print(f"Location: {sanitize_terminal(item.get('location') or 'Unknown', single_line=True)}")
    print(f"Type: {sanitize_terminal(item.get('employment_type') or 'Unknown', single_line=True)}")
    print(f"Salary: {sanitize_terminal(item.get('salary') or 'Not stated', single_line=True)}")
    print(f"Posted: {sanitize_terminal(item.get('posted_date') or 'Unknown', single_line=True)}")
    print(f"URL: {sanitize_terminal(item.get('url'), single_line=True)}")
    print("\n--- Description ---\n")
    print(sanitize_terminal(item.get("description") or ""))
