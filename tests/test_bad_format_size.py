"""A damaged database can hold text in a format's stored size (#572)."""

import contextlib
import io
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from cquarry_cli.cli import main

from _fixtures import build_library


class TestTextInTheStoredSize(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cquarry_size_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.db_path = self.tmp / "metadata.db"
        build_library(self.db_path, [{"book_id": 1, "title": "T", "path": "A/T (1)"}])
        with contextlib.closing(sqlite3.connect(self.db_path)) as con, con:
            con.executemany(
                "INSERT INTO data (book, format, uncompressed_size, name) "
                "VALUES (1, ?, ?, 't')",
                [("EPUB", "junk"), ("PDF", 5)],
            )

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([*argv, "--db", str(self.db_path)])
        self.assertEqual(code, 0, err.getvalue())
        return out.getvalue()

    def test_book_detail_shows_an_unknown_size(self):
        out = self.run_cli("--book", "1")
        self.assertIn("t.epub (?)", out)
        self.assertIn("t.pdf (5 B)", out)

    def test_restricted_format_stats_count_it_as_zero(self):
        args = ("--format-stats", "--format", "json")
        scoped = json.loads(self.run_cli(*args, "--restrict", "title:T"))
        self.assertEqual(scoped, json.loads(self.run_cli(*args)))

    def test_convert_picks_the_largest_known_size(self):
        out = self.run_cli(
            "run", "convert", "--ids", "1", "--to", "MOBI", "--format", "json"
        )
        self.assertEqual(json.loads(out)["plan"][0]["source"], "PDF")


if __name__ == "__main__":
    unittest.main()
