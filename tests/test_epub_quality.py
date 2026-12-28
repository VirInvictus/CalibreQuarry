"""The EPUB technical-quality report (#374 core): cache keying by
content digest, the bindery bridge's explicit unavailability, and the
worst-first ordering. Bindery itself is stubbed at subprocess level."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry_cli.modes.epub_quality import (
    CACHE_SCHEMA_VERSION,
    _bindery_quality,
    _cache_lookup,
    _cache_store,
)


class TestCacheKeying(unittest.TestCase):
    def test_store_and_lookup_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            report = {"grade": "B", "score": 82.0, "rubric_version": 1}
            _cache_store(cache, "a" * 64, report)
            hit = _cache_lookup(cache, "a" * 64, None)
            self.assertIsNotNone(hit)
            self.assertEqual(hit["grade"], "B")

    def test_different_digest_misses(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            _cache_store(cache, "a" * 64, {"grade": "B"})
            self.assertIsNone(_cache_lookup(cache, "b" * 64, None))

    def test_rubric_version_bump_invalidates(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            _cache_store(cache, "a" * 64, {"grade": "B", "rubric_version": 1})
            self.assertIsNone(_cache_lookup(cache, "a" * 64, 2))
            self.assertIsNotNone(_cache_lookup(cache, "a" * 64, 1))

    def test_corrupt_cache_entry_misses(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            cache.mkdir(parents=True, exist_ok=True)
            (cache / ("c" * 64 + ".json")).write_text("not json", encoding="utf-8")
            self.assertIsNone(_cache_lookup(cache, "c" * 64, None))

    def test_foreign_schema_version_misses(self):
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            entry = {"cache_schema_version": 999, "content_sha256": "d" * 64}
            cache.mkdir(parents=True, exist_ok=True)
            (cache / ("d" * 64 + ".json")).write_text(
                json.dumps(entry), encoding="utf-8"
            )
            self.assertIsNone(_cache_lookup(cache, "d" * 64, None))

    def test_schema_version_is_current(self):
        self.assertEqual(CACHE_SCHEMA_VERSION, 1)


class TestBinderyBridge(unittest.TestCase):
    def test_missing_binary_is_explicit_unavailable(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as td2:
            epub = Path(td) / "a.epub"
            epub.write_bytes(b"x")
            report, reason = _bindery_quality(epub, "bindery-not-on-path-xyz")
        self.assertIsNone(report)
        self.assertTrue(reason and "unavailable" in reason)

    def test_timeout_is_explicit_unavailable(self):
        with tempfile.TemporaryDirectory() as td:
            epub = Path(td) / "a.epub"
            epub.write_bytes(b"x")
            with mock.patch.object(
                subprocess,
                "run",
                side_effect=subprocess.TimeoutExpired(cmd="bindery", timeout=1),
            ):
                report, reason = _bindery_quality(epub, "bindery")
        self.assertIsNone(report)
        self.assertTrue("unavailable" in reason)

    def test_valid_report_passes_through(self):
        with tempfile.TemporaryDirectory() as td:
            epub = Path(td) / "a.epub"
            epub.write_bytes(b"x")
            out_file = Path(td) / "quality.json"
            out_file.write_text(
                json.dumps({"grade": {"grade": "A", "score": 95.0}}), encoding="utf-8"
            )

            def fake_run(cmd, **kwargs):
                Path(cmd[cmd.index("--json") + 1]).write_text(
                    json.dumps({"grade": {"grade": "A", "score": 95.0}}),
                    encoding="utf-8",
                )
                return subprocess.CompletedProcess(cmd, 0)

            with mock.patch.object(subprocess, "run", side_effect=fake_run):
                report, reason = _bindery_quality(epub, "bindery")
        self.assertIsNone(reason)
        self.assertEqual(report["grade"], "A")


if __name__ == "__main__":
    unittest.main()
