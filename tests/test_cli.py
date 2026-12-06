"""Offline unit tests for src/cli.py unified concurrent aggregator."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import cli  # noqa: E402
import common  # noqa: E402


def _make_item(portal: str, item_id: str, company: str, title: str, date: str | None, url: str) -> dict[str, object]:
    return {
        "id": item_id,
        "title": title,
        "company": company,
        "location": "Remote",
        "url": url,
        "posted_date": date,
        "employment_type": "Full-time",
        "salary": None,
        "portal": portal,
        "tags": [portal],
        "snippet": "Build web tools.",
    }


class TestUnifiedAggregatorCLI(unittest.TestCase):
    def test_parse_portals_and_detect_portal(self) -> None:
        self.assertEqual(cli.parse_portals("hn,remotive,hn"), ["hn", "remotive"])
        self.assertEqual(cli.detect_portal("https://news.ycombinator.com/item?id=123"), "hn")
        self.assertEqual(cli.detect_portal("https://remotive.com/remote-jobs/dev/ui-123"), "remotive")
        self.assertEqual(cli.detect_portal("https://www.arbeitnow.com/jobs/companies/a/slug"), "arbeitnow")
        self.assertEqual(cli.detect_portal("123456"), "hn")
        with self.assertRaises(common.InvalidTargetError):
            cli.detect_portal("some-ambiguous-slug")

    def test_partial_failure_degrades_gracefully_and_deduplicates_sorted(self) -> None:
        hn_rows = [
            _make_item("hn-hiring", "10", "Northstar", "Design Engineer", "2026-12-05", "https://news.ycombinator.com/item?id=10"),
        ]
        arb_rows = [
            _make_item("arbeitnow", "dup", "Northstar", "Design Engineer", "2026-12-03", "https://arbeitnow.com/jobs/dup"),
            _make_item("arbeitnow", "20", "Kestrel", "UI Systems Engineer", "2026-12-06", "https://arbeitnow.com/jobs/20"),
        ]
        out = io.StringIO()
        err = io.StringIO()
        with (
            mock.patch.object(cli.hn_hiring, "search_jobs", return_value=hn_rows),
            mock.patch.object(cli.remotive, "search_jobs", side_effect=common.UpstreamAPIError("HTTP 503")),
            mock.patch.object(cli.arbeitnow, "search_jobs", return_value=arb_rows),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = cli.main(["search", "-q", "engineer", "--format", "json"])

        self.assertEqual(code, 0)
        self.assertIn("Warning [remotive]: HTTP 503", err.getvalue())
        data = json.loads(out.getvalue())
        self.assertEqual(len(data), 2)
        self.assertEqual(data[0]["company"], "Kestrel")
        self.assertEqual(data[1]["company"], "Northstar")

    def test_strict_mode_exits_nonzero_on_partial_failure(self) -> None:
        err = io.StringIO()
        with (
            mock.patch.object(cli.hn_hiring, "search_jobs", return_value=[]),
            mock.patch.object(cli.remotive, "search_jobs", side_effect=common.UpstreamAPIError("timeout")),
            contextlib.redirect_stderr(err),
        ):
            code = cli.main(["search", "--portals", "hn,remotive", "--strict"])
        self.assertEqual(code, 1)
        self.assertIn("Warning [remotive]", err.getvalue())

    def test_all_portals_failing_exits_nonzero(self) -> None:
        err = io.StringIO()
        with (
            mock.patch.object(cli.hn_hiring, "search_jobs", side_effect=common.UpstreamAPIError("down")),
            contextlib.redirect_stderr(err),
        ):
            code = cli.main(["search", "--portals", "hn"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
