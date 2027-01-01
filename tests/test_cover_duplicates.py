"""``run cover-duplicates``: books that share one cover image (#564)."""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry_cli import coverdupes
from cquarry_cli.cli import main

from _fixtures import build_library

#: id, title, authors, cover bytes (None: the file is missing)
BOOKS = [
    (1, "Orbital", ("Samantha Harvey",), b"orbital"),
    (2, "Tasting Rome", ("Katie Parla",), b"orbital"),
    (3, "Capital: Volume I", ("Karl Marx",), b"capital"),
    (4, "Capital: A Critique of Political Economy", ("Karl Marx",), b"capital"),
    (5, "Poems", ("A. Poet",), b"poems"),
    (6, "Poems", ("Someone Else",), b"poems"),
    (7, "Alone", ("B. Author",), b"a size of its own"),
    (8, "Same Size", ("C. Author",), b"ORBITAL"),
    (9, "Gone", ("D. Author",), None),
    (10, "Saga: Book 1", ("E. Author",), b"saga"),
    (11, "Saga: Book 2", ("E. Author",), b"saga"),
]


class TestCoverDuplicates(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cquarry_cdup_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.db_path = self.tmp / "metadata.db"
        specs = []
        for bid, title, authors, cover in BOOKS:
            path = f"A/B ({bid})"
            (self.tmp / path).mkdir(parents=True)
            if cover is not None:
                (self.tmp / path / "cover.jpg").write_bytes(cover)
            specs.append(
                {
                    "book_id": bid,
                    "title": title,
                    "authors": authors,
                    "path": path,
                    "has_cover": 1,
                }
            )
        build_library(self.db_path, specs)

    def run_cli(self, *argv, code=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = main(["run", "cover-duplicates", "--db", str(self.db_path), *argv])
        self.assertEqual(rc, code, out.getvalue() + err.getvalue())
        return out.getvalue(), err.getvalue()

    def report(self, *argv, code=0):
        return json.loads(self.run_cli("--format", "json", *argv, code=code)[0])

    def groups(self, report):
        return [
            (c["verdict"], [b["id"] for b in c["books"]]) for c in report["clusters"]
        ]

    def test_shared_covers_are_grouped_and_judged(self):
        report = self.report()
        self.assertEqual(
            self.groups(report),
            [
                ("needs-eyes", [1, 2]),
                ("needs-eyes", [5, 6]),
                ("needs-eyes", [10, 11]),
                ("same-work", [3, 4]),
            ],
        )
        self.assertEqual(report["covers"], 10)
        self.assertEqual(report["missing"], [9])
        self.assertEqual(report["unreadable"], [])
        self.assertEqual(
            report["clusters"][0]["books"][0],
            {"id": 1, "title": "Orbital", "authors": ["Samantha Harvey"]},
        )

    def test_a_selection_is_compared_with_the_whole_library(self):
        self.assertEqual(
            self.groups(self.report("--ids", "2,7")), [("needs-eyes", [1, 2])]
        )
        self.assertEqual(
            self.groups(self.report("--search", 'title:"Poems"')),
            [("needs-eyes", [5, 6])],
        )
        self.assertEqual(self.groups(self.report("--search", 'title:"Alone"')), [])

    def test_a_cover_with_its_own_size_is_not_read(self):
        with mock.patch.object(
            coverdupes, "sha256_file", wraps=coverdupes.sha256_file
        ) as hashed:
            self.report()
        read = {os.path.basename(os.path.dirname(c.args[0])) for c in hashed.mock_calls}
        self.assertNotIn("B (7)", read)
        self.assertIn("B (8)", read)

    def test_an_unreadable_cover_fails_the_check(self):
        def refuse(path):
            if "(2)" in str(path):
                raise PermissionError(13, "Permission denied", str(path))
            return "0" * 64

        with mock.patch.object(coverdupes, "sha256_file", side_effect=refuse):
            report = self.report(code=1)
            _, err = self.run_cli(code=1)
        self.assertEqual([row["id"] for row in report["unreadable"]], [2])
        self.assertIn("can't read the cover of #2", err)

    def test_text_and_quiet(self):
        loud, _ = self.run_cli()
        quiet, _ = self.run_cli("--quiet")
        self.assertIn("  #1  Orbital (Samantha Harvey)\n", quiet)
        self.assertTrue(loud.startswith(quiet))
        self.assertIn("10 cover(s) compared: 4 shared", loud)
        self.assertNotIn("compared", quiet)

    def test_bad_selectors_are_usage_errors(self):
        for argv in (
            ("--ids", "99"),
            ("--ids", "x"),
            ("--ids", ""),
            ("--search", " "),
            ("--search", "title:("),
            ("--ids", "1", "--search", "title:x"),
        ):
            with self.subTest(argv=argv):
                _, err = self.run_cli(*argv, code=2)
                self.assertIn("ERROR: run cover-duplicates: ", err)

    def test_nothing_in_the_library_changes(self):
        def snapshot():
            return {
                p: (p.stat().st_mtime_ns, p.read_bytes())
                for p in sorted(self.tmp.rglob("*"))
                if p.is_file()
            }

        before = snapshot()
        self.run_cli()
        self.assertEqual(snapshot(), before)


if __name__ == "__main__":
    unittest.main()
