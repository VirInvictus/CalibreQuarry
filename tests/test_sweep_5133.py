"""Issue pins for 5.13.3: reports say what they checked and found, and a
refused command leaves its output file alone (#430, #431, #437, #440)."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _fixtures import build_library

from cquarry_cli.cli import main


class _Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = self.root / "Library"
        self.library.mkdir()
        self.db = self.library / "metadata.db"
        build_library(
            self.db,
            [
                {
                    "book_id": n,
                    "title": title,
                    "authors": ("Ann Leckie",),
                    "tags": (tag,),
                    "series": "Ring",
                    "series_index": float(index),
                }
                for n, title, tag, index in (
                    (1, "First", "Fiction/SciFi", 1),
                    (2, "Third", "Fiction/Fantasy", 3),
                )
            ],
        )

    def set_prefs(self, **prefs):
        with contextlib.closing(sqlite3.connect(self.db)) as con, con:
            for key, value in prefs.items():
                con.execute("DELETE FROM preferences WHERE key = ?", (key,))
                con.execute(
                    "INSERT INTO preferences (key, val) VALUES (?, ?)",
                    (key, json.dumps(value)),
                )

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(["--db", str(self.library), *map(str, argv)])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()


class TestVirtualLibraryOutput(_Case):
    """#430"""

    def setUp(self):
        super().setUp()
        self.set_prefs(
            virtual_libraries={"Shelf": "title:First", "All": "true", "Bad": "vl:Gone"}
        )

    def test_a_refused_report_leaves_the_old_file_alone(self):
        for argv, code in (
            (("--vl-compare", "Shelf", "shelf"), 2),
            (("--vl-compare", "Shelf", "Bad"), 1),
            (("--vl-report", "--vl-group", "Shelf"), 1),
        ):
            with self.subTest(argv=argv):
                old = self.root / "old.txt"
                old.write_text("keep me")
                new = self.root / "folder" / "new.txt"
                self.assertEqual(self.cli(*argv, "--output", old)[0], code)
                self.assertEqual(old.read_text(), "keep me")
                self.assertEqual(self.cli(*argv, "--output", new)[0], code)
                self.assertFalse(new.parent.exists())

    def test_a_partial_report_is_still_written(self):
        path = self.root / "folder" / "report.txt"
        self.assertEqual(self.cli("--vl-report", "--output", path)[0], 1)
        self.assertIn("Bad", path.read_text())
        code, _, _ = self.cli("--vl-report", "--output", self.db)
        self.assertEqual(code, 2)


class TestAuditSubsets(_Case):
    """#431"""

    def test_a_skipped_check_is_not_reported_as_clean(self):
        (self.library / "stray.txt").write_text("x")
        report = self.root / "audit.csv"
        code, out, _ = self.cli("--audit", "--check", "books", "--output", report)
        self.assertEqual(code, 0)
        self.assertIn("Audited 2 books.", out)
        self.assertNotIn("series", out)
        self.assertNotIn("no discrepancies", out)
        self.assertIn("Filesystem tree: not checked", out)
        _, out, _ = self.cli("--audit", "--output", report)
        self.assertIn("Audited 2 books, 1 series.", out)
        self.assertIn("Series with gaps: 1", out)
        self.assertIn("extra_library_file: 1", out)
        _, out, _ = self.cli("--audit", "--check", "series_gap", "--output", report)
        self.assertIn("Audited 2 books, 1 series.", out)


class TestStatsTaxonomy(_Case):
    """#437"""

    def taxonomy(self):
        return json.loads(self.cli("--stats", "--format", "json")[1])["tag_taxonomy"]

    def test_the_library_separator_is_used(self):
        self.assertEqual(self.taxonomy(), {"Fiction/SciFi": 1, "Fiction/Fantasy": 1})
        self.set_prefs(
            categories_using_hierarchy=["tags"],
            categories_hierarchy_separators={"tags": "/"},
        )
        self.assertEqual(self.taxonomy(), {"Fiction": 2})
        self.assertIn("Fiction", self.cli("--stats")[1])


class TestRefusedArguments(_Case):
    """#440"""

    def test_outdir_belongs_to_the_directory_modes(self):
        with contextlib.chdir(self.root):
            for argv in (("--export",), ("--stats",), ("--search", "true")):
                with self.subTest(argv=argv):
                    code, _, err = self.cli(*argv, "--outdir", self.root / "x")
                    self.assertEqual(code, 2)
                    self.assertIn("--outdir is a modifier of --all-wings", err)
            self.assertEqual([p.name for p in self.root.iterdir()], ["Library"])
        self.set_prefs(saved_searches={"s": "true"}, virtual_libraries={"v": "true"})
        for mode in ("--all-wings", "--all-saved-searches", "--exportlt"):
            out = self.root / mode.strip("-")
            code, _, err = self.cli(mode, "--outdir", out)
            self.assertEqual(code, 0, err)
            self.assertTrue(list(out.iterdir()))

    def test_blank_tags_are_refused_before_the_library_opens(self):
        with mock.patch("cquarry_cli.writeops.run_write_batch") as write:
            for flag in ("--add-tag", "--remove-tag"):
                for blank in ("", "   "):
                    with self.subTest(flag=flag, blank=blank):
                        code, _, err = self.cli(flag, "1", blank)
                        self.assertEqual(code, 2)
                        self.assertIn(f"{flag}: a blank tag is refused", err)
        write.assert_not_called()

    def test_a_blank_export_target_is_refused(self):
        with contextlib.chdir(self.root):
            for blank in ("", "   "):
                code, out, err = self.cli(
                    "run", "edit", "--ids", "1", "--export", blank
                )
                self.assertEqual((code, out), (2, ""))
                self.assertIn("--export is blank", err)
            self.assertEqual([p.name for p in self.root.iterdir()], ["Library"])
            code, out, _ = self.cli("run", "edit", "--ids", "1", "--export", "-")
            self.assertEqual((code, json.loads(out)["books"][0]["id"]), (0, 1))

    def test_help_before_and_after_the_verb(self):
        expected = self.cli("run", "phase1", "--help")
        self.assertIn("phase1", expected[1])
        for argv in (
            ("run", "-h", "phase1", "--help"),
            ("run", "--help", "phase1", "-h"),
            ("run", "phase1", "-h", "--help"),
        ):
            self.assertEqual(self.cli(*argv), expected)
        self.assertEqual(self.cli("run", "-h", "--help"), self.cli("run", "--help"))


if __name__ == "__main__":
    unittest.main()
