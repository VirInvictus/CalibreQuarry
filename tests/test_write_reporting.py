"""Tests for the batch write summary's honest reporting (cquarry's changed
returns threaded through the action builders).

run_write_batch used to print "ok: <verb>" unconditionally, so a verb that
found the row already in the wanted state was indistinguishable from one
that wrote. The summary now lists per-verb status (applied / already-so)
plus counts, while single-verb runs keep their exact historical output.
"""

import io
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from cquarry_cli.cli import main

from _fixtures import SCHEMA as _SCHEMA


class _TempDBCase(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch("cquarry_cli.guards.calibre_running", return_value=False)
        )
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="cquarry_report_")
        os.close(fd)
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        con.executemany(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    1,
                    "Old Title",
                    "Old Title",
                    "Author A",
                    "2020-01-01",
                    "2020-01-01",
                    1,
                    "2020-01-01 00:00:00",
                    1.0,
                    "p1",
                    "u1",
                ),
                (
                    2,
                    "Other",
                    "Other",
                    "Author A",
                    "2020-01-02",
                    "2020-01-02",
                    0,
                    "2020-01-02 00:00:00",
                    1.0,
                    "p2",
                    "u2",
                ),
            ],
        )
        con.commit()
        con.close()

    def tearDown(self):
        os.remove(self.db_path)


class TestBatchSummaryStatuses(_TempDBCase):
    """Several verbs in one invocation report applied vs already-so."""

    def test_mixed_applied_and_already_so(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--add-tag",
                    "1",
                    "Curated",
                    "--add-tag",
                    "1",
                    "Curated",
                    "--remove-tag",
                    "1",
                    "Ghost",
                    "--remove-tag",
                    "1",
                    "Ghost",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("applied: add tag 'Curated' to book 1", text)
        self.assertIn("already-so: add tag 'Curated' to book 1", text)
        self.assertEqual(text.count("already-so: remove tag 'Ghost' from book 1"), 2)
        self.assertIn("Committed as one transaction: 1 applied, 3 already-so", text)
        con = sqlite3.connect(self.db_path)
        try:
            tags = [
                r[0]
                for r in con.execute(
                    "SELECT t.name FROM books_tags_link l JOIN tags t "
                    "ON t.id=l.tag WHERE l.book=1"
                )
            ]
        finally:
            con.close()
        self.assertEqual(tags, ["Curated"])

    def test_all_already_so_still_exits_zero(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--remove-tag",
                    "1",
                    "Ghost",
                    "--remove-tag",
                    "2",
                    "Ghost",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        self.assertIn(
            "Committed as one transaction: 0 applied, 2 already-so",
            out.getvalue(),
        )

    def test_quiet_flag_suppresses_the_summary(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--add-tag",
                    "1",
                    "Curated",
                    "--add-tag",
                    "1",
                    "Curated",
                    "--quiet",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        self.assertEqual(out.getvalue(), "")


class TestSingleVerbOutputUnchanged(_TempDBCase):
    """One verb per invocation keeps its historical message shape: no
    status lines, and a repeated single verb still reports the same way."""

    def test_single_set_title_has_no_status_lines(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--set-title", "1", "New Title", "--db", self.db_path])
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("Renamed book 1 to 'New Title'", text)
        self.assertNotIn("applied:", text)
        self.assertNotIn("already-so:", text)

    def test_single_repeated_add_tag_reports_already_present(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--add-tag", "1", "Curated", "--db", self.db_path])
        self.assertEqual(rc, 0)
        out2, err2 = io.StringIO(), io.StringIO()
        with redirect_stdout(out2), redirect_stderr(err2):
            rc = main(["--add-tag", "1", "Curated", "--db", self.db_path])
        self.assertEqual(rc, 0)
        self.assertIn("(1 already present)", out2.getvalue())
        self.assertNotIn("already-so:", out2.getvalue())


class TestBatchRollbackUnchanged(_TempDBCase):
    """The all-or-nothing failure contract is untouched by the status
    threading: any failure rolls the whole pass back with the same
    message, whatever the would-be statuses were."""

    def test_failure_after_an_applied_verb_rolls_back(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                [
                    "--add-tag",
                    "1",
                    "Curated",
                    "--set-pubdate",
                    "99",
                    "2001-02-03",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 1)
        self.assertIn("rolled back", err_cap.getvalue())
        con = sqlite3.connect(self.db_path)
        try:
            tags = con.execute(
                "SELECT COUNT(*) FROM books_tags_link WHERE book=1"
            ).fetchone()[0]
            dirtied = con.execute("SELECT COUNT(*) FROM metadata_dirtied").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(tags, 0)
        self.assertEqual(dirtied, 0)


if __name__ == "__main__":
    unittest.main()
