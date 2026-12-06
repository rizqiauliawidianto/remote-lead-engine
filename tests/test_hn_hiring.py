"""Offline unit tests for src/hn_hiring.py."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import common  # noqa: E402
import hn_hiring as cli  # noqa: E402


class TestHNHiringCLI(unittest.TestCase):
    def test_html_to_text_decodes_entities_and_paragraphs(self) -> None:
        raw = "Acme Labs | Design Engineer | REMOTE | $140k<p>We build &amp; ship &quot;fast&quot; interfaces."
        out = cli.html_to_text(raw)
        self.assertIn('We build & ship "fast" interfaces.', out)
        self.assertIn("\n\n", out)

    def test_parse_hn_header_extracts_standard_and_compound_fields(self) -> None:
        text = "Northstar Systems (https://northstar.example) | Senior Design Engineer | REMOTE (Full-time) | $160k\n\nBuilding accessible web tools."
        meta = cli.parse_hn_header(text)
        self.assertEqual(meta["company"], "Northstar Systems")
        self.assertIn("Senior Design Engineer", meta["title"])
        self.assertIn("REMOTE", meta["location"] or "")
        self.assertIn("Full-time", meta["employment_type"] or "")
        self.assertEqual(meta["salary"], "$160k")

    def test_parse_hn_header_roleless_fallback_does_not_use_remote_as_title(self) -> None:
        meta = cli.parse_hn_header("Northstar | REMOTE | $150k\n\nJoin our frontend team.")
        self.assertEqual(meta["company"], "Northstar")
        self.assertNotEqual(meta["title"], "REMOTE")
        self.assertEqual(meta["title"], "Northstar engineering role")

    def test_normalize_comment_filters_replies_bad_ids_and_omits_private_fields(self) -> None:
        reply = {"objectID": "999", "parent_id": 123, "comment_text": "Is this open to contractors?"}
        self.assertIsNone(cli.normalize_comment(reply, story_id=555))

        bad_parent = {"objectID": "999", "parent_id": "not-a-number", "comment_text": "A" * 80}
        self.assertIsNone(cli.normalize_comment(bad_parent, story_id=555))

        empty_id = {"objectID": "", "parent_id": 555, "comment_text": "A" * 80}
        self.assertIsNone(cli.normalize_comment(empty_id, story_id=555))

        top = {
            "objectID": "888",
            "parent_id": 555,
            "created_at": "2026-12-04T10:00:00Z",
            "comment_text": "BetaCorp | Frontend Systems Engineer | REMOTE Worldwide | Contract<p>Help us build fast developer workflows.",
        }
        norm = cli.normalize_comment(top, story_id=555)
        self.assertIsNotNone(norm)
        assert norm is not None
        self.assertNotIn("_body", norm)
        self.assertEqual(norm["company"], "BetaCorp")
        self.assertEqual(norm["posted_date"], "2026-12-04")
        self.assertEqual(norm["url"], "https://news.ycombinator.com/item?id=888")

    def test_extract_item_id_validation(self) -> None:
        self.assertEqual(cli.extract_item_id("12345678"), "12345678")
        self.assertEqual(cli.extract_item_id("https://news.ycombinator.com/item?id=12345678"), "12345678")
        with self.assertRaises(common.InvalidTargetError):
            cli.extract_item_id("foo_id=12345")
        with self.assertRaises(common.InvalidTargetError):
            cli.extract_item_id("https://evil.example/item?id=12345")

    def test_search_jobs_handles_limit_zero_null_hits_and_dedup(self) -> None:
        with mock.patch.object(cli, "fetch_json") as m_fetch:
            self.assertEqual(cli.search_jobs("design", True, 2, 0), [])
            m_fetch.assert_not_called()

        story_resp = {"hits": [{"objectID": "500", "title": "Ask HN: Who is hiring? (December 2026)"}]}
        null_comments = {"hits": None}
        with mock.patch.object(cli, "fetch_json", side_effect=[story_resp, null_comments]):
            self.assertEqual(cli.search_jobs("design", True, 1, 5), [])

    def test_fetch_detail_empty_body_and_cli_json_exit(self) -> None:
        with mock.patch.object(cli, "fetch_json", return_value={"id": 12345678, "text": ""}):
            with self.assertRaises(common.ListingNotFoundError):
                cli.fetch_detail("12345678")

        item = {
            "id": 12345678,
            "created_at": "2026-12-04T09:00:00Z",
            "text": "Northstar | Design Engineer | REMOTE<p>Build interactive developer tools.",
        }
        buf = io.StringIO()
        with mock.patch.object(cli, "fetch_json", return_value=item), contextlib.redirect_stdout(buf):
            code = cli.main(["detail", "12345678", "--format", "json"])
        self.assertEqual(code, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["id"], "12345678")
        self.assertIn("tags", parsed)
        self.assertIn("snippet", parsed)
        self.assertIn("description", parsed)


if __name__ == "__main__":
    unittest.main()
