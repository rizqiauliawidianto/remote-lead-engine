"""Offline unit tests for src/remotive.py."""

from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import common  # noqa: E402
import remotive as cli  # noqa: E402


class TestRemotiveCLI(unittest.TestCase):
    def test_normalize_job_canonical_schema(self) -> None:
        raw = {
            "id": 12345,
            "url": "https://remotive.com/remote-jobs/software-dev/design-engineer-12345",
            "title": "Design Engineer",
            "company_name": "FlowLabs",
            "category": "Software Development",
            "tags": ["css", "accessibility"],
            "job_type": "contract",
            "publication_date": "2026-12-03T12:00:00",
            "candidate_required_location": "Worldwide",
            "salary": "$70/hr",
            "description": "<p>Build internal <b>web interfaces</b> &amp; dashboards.</p>",
        }
        item = cli.normalize_job(raw, include_body=True)
        self.assertEqual(item["id"], "12345")
        self.assertEqual(item["company"], "FlowLabs")
        self.assertEqual(item["posted_date"], "2026-12-03")
        self.assertEqual(item["employment_type"], "contract")
        self.assertNotIn("category", item)
        self.assertIn("Software Development", item["tags"])
        self.assertIn("Build internal web interfaces & dashboards.", item["description"])

    def test_extract_id_ignores_earlier_path_digits(self) -> None:
        self.assertEqual(cli.extract_id("12345"), "12345")
        self.assertEqual(
            cli.extract_id("https://remotive.com/remote-jobs/dev-2026/frontend-engineer-99999?utm=feed#top"),
            "99999",
        )
        with self.assertRaises(common.InvalidTargetError):
            cli.extract_id("https://remotive.com/remote-jobs/no-id-here")

    def test_within_days_uses_calendar_dates(self) -> None:
        now = datetime(2026, 12, 5, 18, 30, tzinfo=timezone.utc)
        self.assertTrue(cli.within_days("2026-12-04", 1, today=now))
        self.assertTrue(cli.within_days("2026-12-01", 14, today=now))
        self.assertFalse(cli.within_days("2026-10-01", 14, today=now))

    def test_search_jobs_limit_zero_and_null_jobs(self) -> None:
        with mock.patch.object(cli, "fetch_json") as m_fetch:
            self.assertEqual(cli.search_jobs("css", "", 14, 0), [])
            m_fetch.assert_not_called()

        with mock.patch.object(cli, "fetch_json", return_value={"jobs": None}):
            self.assertEqual(cli.search_jobs("css", "", 14, 5), [])

    def test_fetch_detail_and_cli_error_exit(self) -> None:
        payload = {
            "jobs": [
                {
                    "id": 42,
                    "url": "https://remotive.com/remote-jobs/software-dev/ui-engineer-42",
                    "title": "UI Engineer",
                    "company_name": "Studio",
                    "publication_date": "2026-12-04T08:00:00",
                    "description": "<p>Ship crisp motion.</p>",
                }
            ]
        }
        buf = io.StringIO()
        with mock.patch.object(cli, "fetch_json", return_value=payload), contextlib.redirect_stdout(buf):
            code = cli.main(["detail", "42", "--format", "json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buf.getvalue())["title"], "UI Engineer")

        err_buf = io.StringIO()
        with mock.patch.object(cli, "fetch_json", return_value=payload), contextlib.redirect_stderr(err_buf):
            code = cli.main(["detail", "9999"])
        self.assertEqual(code, 1)
        self.assertIn("not found", err_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
