"""Offline unit tests for src/common.py."""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import sys
import unittest
from unittest import mock
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import common  # noqa: E402


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._buf = io.BytesIO(body)

    def read(self, amt: int = -1) -> bytes:
        return self._buf.read(amt)

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


class TestCommonPrimitives(unittest.TestCase):
    def test_html_to_text_strips_scripts_styles_and_decodes_entities(self) -> None:
        raw = "<style>.x{color:red}</style><script>alert(1)</script><p>Build &amp; ship &#8217;fast&#x27; UI.<br>Line two</p>"
        out = common.html_to_text(raw, paragraph_double_newline=True)
        self.assertNotIn("alert", out)
        self.assertNotIn("color:red", out)
        self.assertIn("Build & ship \u2019fast' UI.", out)
        self.assertIn("Line two", out)

    def test_html_to_text_linear_on_unclosed_tags(self) -> None:
        malformed = "<script>" * 5000 + "hello"
        self.assertEqual(common.html_to_text(malformed), "")
        plain_unclosed = "<p " * 4000 + "ok"
        self.assertIsInstance(common.html_to_text(plain_unclosed), str)

    def test_fetch_json_rejects_non_https_and_non_dict(self) -> None:
        with self.assertRaises(common.UpstreamAPIError):
            common.fetch_json("http://example.com/api")
        with self.assertRaises(common.UpstreamAPIError):
            common.fetch_json("file:///etc/passwd")

        with mock.patch("urllib.request.urlopen", return_value=_FakeResponse(b"[1, 2, 3]")):
            with self.assertRaises(common.UpstreamAPIError):
                common.fetch_json("https://example.com/list")

    def test_fetch_json_wraps_http_network_timeout_and_json_errors(self) -> None:
        err = urllib.error.HTTPError("https://example.com/api", 503, "Unavailable", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(common.UpstreamAPIError):
                common.fetch_json("https://example.com/api")

        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            with self.assertRaises(common.UpstreamAPIError):
                common.fetch_json("https://example.com/api")

        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            with self.assertRaises(common.UpstreamAPIError):
                common.fetch_json("https://example.com/api")

        with mock.patch("urllib.request.urlopen", return_value=_FakeResponse(b"{bad json")):
            with self.assertRaises(common.UpstreamAPIError):
                common.fetch_json("https://example.com/api")

    def test_fetch_json_enforces_response_size_cap(self) -> None:
        oversized = b" " * (common.MAX_RESPONSE_BYTES + 8)
        with mock.patch("urllib.request.urlopen", return_value=_FakeResponse(oversized)):
            with self.assertRaises(common.UpstreamAPIError):
                common.fetch_json("https://example.com/huge")

    def test_job_listing_schema_and_tags_normalization(self) -> None:
        self.assertEqual(common.normalize_tags("python, css, python"), ("python", "css"))
        self.assertEqual(common.normalize_tags(["python", None, "", "python"]), ("python",))
        self.assertEqual(common.normalize_tags(None), ())

        listing = common.JobListing(
            id="1",
            title="Design Engineer",
            company="Northstar",
            location="Remote",
            url="https://example.com/1",
            posted_date="2026-12-04",
            employment_type="Full-time",
            salary="$140k",
            portal="hn-hiring",
            tags=("design",),
            snippet="Build web products.",
            description="Full description.",
        )
        expected_keys = {
            "id", "title", "company", "location", "url", "posted_date",
            "employment_type", "salary", "portal", "tags", "snippet",
        }
        self.assertEqual(set(listing.to_dict().keys()), expected_keys)
        self.assertEqual(set(listing.to_dict(include_description=True).keys()), expected_keys | {"description"})

    def test_sanitize_terminal_and_arg_validators(self) -> None:
        dirty = "\x1b[31mRed\x1b[0m\nLine\x07"
        self.assertEqual(common.sanitize_terminal(dirty, single_line=True), "Red Line")
        self.assertEqual(common.positive_int("5"), 5)
        self.assertEqual(common.non_negative_int("0"), 0)
        with self.assertRaises(argparse.ArgumentTypeError):
            common.positive_int("0")
        with self.assertRaises(argparse.ArgumentTypeError):
            common.non_negative_int("-1")


if __name__ == "__main__":
    unittest.main()
