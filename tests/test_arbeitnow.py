"""Offline unit tests for src/arbeitnow.py."""

from __future__ import annotations

import contextlib
import io
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import arbeitnow as cli  # noqa: E402
import common  # noqa: E402


class TestArbeitnowCLI(unittest.TestCase):
    def test_normalize_job_and_epoch_edge_cases(self) -> None:
        raw = {
            "slug": "platform-tooling-engineer-acme-123",
            "company_name": "Acme Ops",
            "title": "Platform Tooling Engineer",
            "description": "<p>Automate internal workflows &amp; dashboards.</p>",
            "remote": True,
            "url": "https://www.arbeitnow.com/jobs/companies/acme/platform-tooling-engineer-acme-123",
            "tags": ["Python", "Automation"],
            "job_types": ["contract"],
            "location": "Berlin",
            "created_at": 1764806400,
        }
        item = cli.normalize_job(raw, include_body=True)
        self.assertEqual(item["id"], "platform-tooling-engineer-acme-123")
        self.assertEqual(item["posted_date"], "2025-12-04")
        self.assertEqual(item["location"], "Remote (Berlin)")
        self.assertEqual(item["employment_type"], "contract")
        self.assertNotIn("remote", item)
        self.assertIn("Automate internal workflows & dashboards.", item["description"])

        self.assertIsNone(cli.epoch_to_iso(True))
        self.assertIsNone(cli.epoch_to_iso(10**20))
        self.assertIsNone(cli.epoch_to_iso(-5))

    def test_matches_query_and_string_tags(self) -> None:
        raw = {
            "title": "Frontend Systems Engineer",
            "company_name": "Northstar",
            "tags": "Python, CSS",
            "description": "Build accessible web tools",
        }
        self.assertTrue(cli.matches_query(raw, "frontend python"))
        self.assertFalse(cli.matches_query(raw, "frontend rust"))

    def test_extract_slug_strips_query_and_rejects_empty(self) -> None:
        self.assertEqual(
            cli.extract_slug("https://www.arbeitnow.com/jobs/companies/acme/platform-engineer-123/?utm_source=feed#apply"),
            "platform-engineer-123",
        )
        with self.assertRaises(common.InvalidTargetError):
            cli.extract_slug("   ")

    def test_search_jobs_stops_early_and_respects_limit_zero(self) -> None:
        with mock.patch.object(cli, "fetch_json") as m_fetch:
            self.assertEqual(cli.search_jobs("python", True, 3, 0), [])
            m_fetch.assert_not_called()

        page1 = {
            "data": [
                {
                    "slug": "job-1",
                    "company_name": "Studio",
                    "title": "Python Engineer",
                    "description": "<p>Write stdlib tools.</p>",
                    "remote": True,
                    "url": "https://www.arbeitnow.com/jobs/job-1",
                    "tags": ["Python"],
                    "created_at": 1764806400,
                },
                {
                    "slug": "job-2",
                    "company_name": "Studio",
                    "title": "Python Systems",
                    "description": "<p>Write CLI tools.</p>",
                    "remote": True,
                    "url": "https://www.arbeitnow.com/jobs/job-2",
                    "tags": ["Python"],
                    "created_at": 1764806400,
                },
            ]
        }
        with mock.patch.object(cli, "fetch_json", return_value=page1) as m_fetch:
            found = cli.search_jobs("python", True, 5, 1)
            self.assertEqual(len(found), 1)
            self.assertEqual(m_fetch.call_count, 1)

    def test_all_locations_empty_message(self) -> None:
        buf = io.StringIO()
        with mock.patch.object(cli, "fetch_json", return_value={"data": []}), contextlib.redirect_stdout(buf):
            code = cli.main(["search", "--all-locations", "--format", "table"])
        self.assertEqual(code, 0)
        self.assertEqual(buf.getvalue().strip(), "No matching Arbeitnow jobs found.")


if __name__ == "__main__":
    unittest.main()
