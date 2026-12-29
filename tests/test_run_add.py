"""Tests for the direct library-write run verbs (issue #186):
``cquarry run add`` (book files / one --empty record) and
``cquarry run maintain`` (vacuum/analyze/integrity).

The usage doors, the rails (backup required, closed-Calibre guard, the
one-batch rollback), the dry-run plan shapes, the ebook-meta seed
parser, and the maintain report all run against throwaway fixture
databases; the ebook-meta spawn is mocked OFF by default exactly like
test_run.py's harness (CI has no calibre; the seeding tests opt back in
with explicit patches). The live-seam drill for these verbs runs the
real calibre binaries over a scratch calibredb library (see the release
drill notes) -- this file covers what mocks and fixtures can.
"""

import io
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from _fixtures import SCHEMA as _BASE

from cquarry_cli.cli import main

# run add's INSERT path rides the same add_book hazards as phase 2's
# fixture (books_insert_trg needs title_sort()/uuid4(); the pages trigger
# mirrors every real library). No custom columns: run add stamps none.
_ADD_SCHEMA = (
    _BASE
    + """
CREATE TRIGGER books_insert_trg AFTER INSERT ON books
BEGIN
    UPDATE books SET sort = title_sort(NEW.title), uuid = uuid4()
    WHERE id = NEW.id;
END;
CREATE TRIGGER books_pages_link_create_trigger AFTER INSERT ON books FOR EACH ROW
BEGIN
    INSERT INTO books_pages_link(book) VALUES (NEW.id);
END;
"""
)


def _build_library(db_path: str) -> None:
    con = sqlite3.connect(db_path)
    con.executescript(_ADD_SCHEMA)
    con.commit()
    con.close()


class AddCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="cquarry_run_add_")
        self.library = os.path.join(self.temp_dir, "library")
        self.backup = os.path.join(self.temp_dir, "backup")
        self.downloads = os.path.join(self.temp_dir, "downloads")
        os.makedirs(self.library)
        os.makedirs(self.backup)
        os.makedirs(self.downloads)
        self.db_path = os.path.join(self.library, "metadata.db")
        _build_library(self.db_path)
        # The ebook-meta seam is OFF by default (see module docstring);
        # seeding tests patch it explicitly.
        which = mock.patch("shutil.which", return_value=None)
        which.start()
        self.addCleanup(which.stop)

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def _make_file(self, name: str, payload: bytes = b"EPUBDATA") -> str:
        path = os.path.join(self.downloads, name)
        with open(path, "wb") as f:
            f.write(payload)
        return path

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--db", self.db_path, "run", "add", *argv])
        return code, out.getvalue(), err.getvalue()

    def _count(self, table: str) -> int:
        con = sqlite3.connect(self.db_path)
        try:
            return con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        finally:
            con.close()


class TestRunAddUsage(AddCase):
    """Every refusal is exit 2 before the library opens, or the rails'
    own 2/1 at apply."""

    def test_no_targets(self):
        code, _out, err = self._run()
        self.assertEqual(code, 2)
        self.assertIn("needs book files", err)

    def test_files_and_empty_conflict(self):
        code, _out, err = self._run(
            "--empty", "--title", "T", "--authors", "A", "x.epub"
        )
        self.assertEqual(code, 2)
        self.assertIn("--empty", err)

    def test_empty_needs_title_and_authors(self):
        code, _out, err = self._run("--empty", "--title", "T")
        self.assertEqual(code, 2)
        self.assertIn("--empty requires --title and --authors", err)

    def test_overrides_are_single_file(self):
        f1 = self._make_file("a.epub")
        f2 = self._make_file("b.epub")
        code, _out, err = self._run(f1, f2, "--title", "T")
        self.assertEqual(code, 2)
        self.assertIn("ONE file's metadata", err)

    def test_series_index_needs_series(self):
        code, _out, err = self._run(
            "--empty", "--title", "T", "--authors", "A", "--series-index", "2"
        )
        self.assertEqual(code, 2)
        self.assertIn("--series-index needs --series", err)

    def test_series_index_refuses_non_finite(self):
        # #275: nan/inf are argparse refusals before any plan; bare NaN
        # JSON never leaves the CLI and the apply-side engine refusal is
        # never reached through this door. The equals form is what
        # reaches the type door for a negative infinity.
        with self.assertRaises(SystemExit) as ctx:
            self._run(
                "--empty",
                "--title",
                "T",
                "--authors",
                "A",
                "--series",
                "S",
                "--series-index",
                "nan",
            )
        self.assertEqual(ctx.exception.code, 2)
        with self.assertRaises(SystemExit) as ctx:
            self._run(
                "--empty",
                "--title",
                "T",
                "--authors",
                "A",
                "--series",
                "S",
                "--series-index=-inf",
            )
        self.assertEqual(ctx.exception.code, 2)

    def test_empty_refuses_automerge(self):
        code, _out, err = self._run(
            "--empty", "--title", "T", "--authors", "A", "--automerge", "ignore"
        )
        self.assertEqual(code, 2)
        self.assertIn("never matches", err)

    def test_cover_must_exist(self):
        code, _out, err = self._run(
            "--empty", "--title", "T", "--authors", "A", "--cover", "/no/such.png"
        )
        self.assertEqual(code, 2)
        self.assertIn("--cover", err)

    def test_blank_list_values_refused(self):
        code, _out, err = self._run(
            "--empty", "--title", "T", "--authors", "A", "--tags", " "
        )
        self.assertEqual(code, 2)
        self.assertIn("empty value is refused", err)

    def test_apply_requires_backup_dir(self):
        code, _out, err = self._run(
            "--empty", "--title", "T", "--authors", "A", "--apply"
        )
        self.assertEqual(code, 2)
        self.assertIn("--backup-dir", err)
        self.assertEqual(self._count("books"), 0)

    def test_apply_refuses_running_calibre(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=True):
            code, _out, err = self._run(
                "--empty",
                "--title",
                "T",
                "--authors",
                "A",
                "--apply",
                "--backup-dir",
                self.backup,
            )
        self.assertEqual(code, 1)
        self.assertIn("Calibre is running", err)
        self.assertEqual(self._count("books"), 0)


class TestRunAddDryRun(AddCase):
    def test_empty_plan_writes_nothing(self):
        code, out, _err = self._run(
            "--empty",
            "--title",
            "T",
            "--authors",
            "A;B",
            "--series",
            "S",
            "--series-index",
            "2",
        )
        self.assertEqual(code, 0)
        self.assertIn("run add plan", out)
        self.assertIn("'T' (A & B)", out)
        self.assertIn("-> A/T (1)", out)
        self.assertIn("series: S #2", out)
        self.assertIn("Dry run: nothing executed.", out)
        self.assertEqual(self._count("books"), 0)

    def test_the_plan_never_opens_the_live_database_for_writing(self):
        # Issue #501: Calibre may be open during a dry run.
        from cquarry.write import WritableCalibreDB

        occupied = os.path.join(self.library, "A", "T (1)")
        os.makedirs(occupied)
        opened = []
        real = WritableCalibreDB.__init__

        def init(wdb, db_path):
            opened.append(os.path.realpath(db_path))
            real(wdb, db_path)

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=True),
            mock.patch.object(WritableCalibreDB, "__init__", init),
        ):
            code, _out, err = self._run("--empty", "--title", "T", "--authors", "A")
        self.assertEqual(len(opened), 1)
        self.assertNotEqual(opened[0], os.path.realpath(self.db_path))
        # The plan still looks at the library's real folders.
        self.assertEqual(code, 1)
        self.assertIn("already occupied", err)

    def test_empty_plan_json_shape(self):
        code, out, _err = self._run(
            "--empty", "--title", "T", "--authors", "A", "--format", "json"
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertIn("plan", data)
        row = data["plan"][0]
        self.assertEqual(row["title"], "T")
        self.assertEqual(row["predicted_id"], 1)
        self.assertIn("path", row)

    def test_empty_plan_reports_the_engine_refusal_as_a_failed_row(self):
        with mock.patch(
            "cquarry.write.WritableCalibreDB.add_book",
            side_effect=ValueError("Book directory is already occupied: A/T (1)"),
        ):
            code, out, err = self._run(
                "--empty", "--title", "T", "--authors", "A", "--format", "json"
            )
        self.assertEqual(code, 1, err)
        row = json.loads(out)["plan"][0]
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["detail"], "Book directory is already occupied: A/T (1)")
        self.assertIn("(empty record)", err)
        self.assertEqual(self._count("books"), 0)

    def test_seeded_file_plans(self):
        path = self._make_file("book.epub")
        seed = (
            "Title : Seeded Book\n"
            "Author(s) : Seeded, One & Two, Author [One, Seeded & Author, Two]\n"
            "Tags : alpha, beta\n"
            "Languages : eng\n"
            "Published : 2020-05-01\n"
        )
        proc = subprocess.CompletedProcess(["ebook-meta"], 0, stdout=seed, stderr="")
        with (
            mock.patch("shutil.which", return_value="/usr/bin/ebook-meta"),
            mock.patch("cquarry_cli.run._run", return_value=proc),
        ):
            code, out, _err = self._run(path)
        self.assertEqual(code, 0)
        self.assertIn("'Seeded Book'", out)
        self.assertIn("tags: alpha, beta", out)
        self.assertEqual(self._count("books"), 0)

    def test_failed_row_does_not_shift_later_ids(self):
        # Issue #358: only a book that gets created takes the next id.
        from cquarry.write import WritableCalibreDB

        paths = [self._make_file(f"{n}.epub", n.encode()) for n in "abc"]
        seeds = [
            {"file": p, "title": f"T{i}", "authors": ["A"], "status": "planned"}
            for i, p in enumerate(paths)
        ]
        real = WritableCalibreDB.add_book

        def add_book(wdb, **kwargs):
            if kwargs["title"] == "T0":
                raise ValueError("already catalogued")
            return real(wdb, **kwargs)

        with (
            mock.patch("cquarry_cli.run_add._seed_row", side_effect=seeds),
            mock.patch.object(WritableCalibreDB, "add_book", add_book),
        ):
            code, out, _err = self._run(*paths, "--format", "json")
        self.assertEqual(code, 1)
        rows = json.loads(out)["plan"]
        self.assertEqual([r.get("predicted_id") for r in rows], [None, 1, 2])
        self.assertTrue(rows[1]["path"].endswith("(1)"))

    def test_overwrite_and_new_record_rows_are_planned(self):
        first = self._make_file("one.epub", b"one")
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, _out, err = self._run(
                first, "--title", "T", "--authors", "A",
                "--apply", "--backup-dir", self.backup,
            )  # fmt: skip
        self.assertEqual(code, 0, err)
        second = self._make_file("two.epub", b"two")
        named = (second, "--title", "T", "--authors", "A", "--automerge")
        code, out, err = self._run(*named, "overwrite", "--format", "json")
        self.assertEqual(code, 0, err)
        row = json.loads(out)["plan"][0]
        self.assertNotIn("predicted_id", row)
        self.assertEqual(
            [(f["format"], f["replaces"]) for f in row["format_plan"]],
            [("EPUB", True)],
        )
        code, out, err = self._run(*named, "new_record", "--format", "json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["plan"][0]["predicted_id"], 2)
        _code, out, _err = self._run(*named, "new_record")
        self.assertIn("would be added as a new book", out)

    def test_missing_file_fails_its_row(self):
        code, _out, err = self._run("/no/such/book.epub")
        self.assertEqual(code, 1)
        self.assertIn("no such file", err)

    def test_seedless_file_fails_with_the_escape_hatch(self):
        path = self._make_file("mystery.epub")
        code, _out, err = self._run(path)
        self.assertEqual(code, 1)
        self.assertIn("pass --title and --authors", err)

    def test_one_reader_serves_the_whole_pass(self):
        # 5.14.0 (#446): the library was opened again for every file.
        from cquarry.db import CalibreDB

        opened = []

        def reader(path):
            opened.append(CalibreDB(path))
            return opened[-1]

        seeded = {"title": "T", "authors": ["A"], "status": "planned"}
        files = [self._make_file(f"{n}.epub", bytes([n])) for n in range(4)]
        with (
            mock.patch("cquarry_cli.run_add.CalibreDB", side_effect=reader),
            mock.patch(
                "cquarry_cli.run_add._seed_row",
                side_effect=lambda path, *_: {**seeded, "file": path},
            ),
        ):
            for policy in ("ignore", "overwrite", "new_record", "add_missing"):
                with self.subTest(policy=policy):
                    opened.clear()
                    code, _out, err = self._run(*files, "--automerge", policy)
                    self.assertEqual(code, 0, err)
                    self.assertEqual(len(opened), 1)
            opened.clear()
            self._run(*files)
            self.assertEqual(opened, [])

    def test_automerge_ignore_reports_the_duplicate(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, _out, _err = self._run(
                "--empty",
                "--title",
                "T",
                "--authors",
                "A",
                "--apply",
                "--backup-dir",
                self.backup,
            )
        self.assertEqual(code, 0)
        path = self._make_file("book.epub")
        code, out, _err = self._run(
            path, "--title", "T", "--authors", "A", "--automerge", "ignore"
        )
        self.assertEqual(code, 0)
        self.assertIn("duplicate of book 1: would be ignored", out)


class TestRunAddApply(AddCase):
    def _apply(self, *argv):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            return self._run(*argv, "--apply", "--backup-dir", self.backup)

    def test_empty_record_applies_with_backup(self):
        code, out, _err = self._apply("--empty", "--title", "T", "--authors", "A;B")
        self.assertEqual(code, 0)
        self.assertIn("applied: book 1", out)
        self.assertIn("committed as one transaction", out)
        self.assertEqual(self._count("books"), 1)
        self.assertEqual(len(os.listdir(self.backup)), 1)
        con = sqlite3.connect(self.db_path)
        try:
            authors = [
                r[0]
                for r in con.execute("SELECT name FROM authors ORDER BY id").fetchall()
            ]
        finally:
            con.close()
        self.assertEqual(sorted(authors), ["A", "B"])

    def test_a_failed_copy_rolls_everything_back(self):
        path = self._make_file("book.epub")
        with mock.patch(
            "cquarry.write.WritableCalibreDB.add_book",
            side_effect=OSError(28, "No space left on device"),
        ):
            code, _out, err = self._apply(path, "--title", "T", "--authors", "A")
        self.assertEqual(code, 1)
        self.assertIn("No space left on device", err)
        self.assertIn("rolled back", err)
        self.assertEqual(self._count("books"), 0)

    def test_file_applies_format_and_directory(self):
        path = self._make_file("book.epub")
        code, out, _err = self._apply(path, "--title", "T", "--authors", "A")
        self.assertEqual(code, 0)
        self.assertIn("applied: book 1 'T' (A)", out)
        con = sqlite3.connect(self.db_path)
        try:
            fmts = [r[0] for r in con.execute("SELECT format FROM data").fetchall()]
            book_path = con.execute("SELECT path FROM books").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(fmts, ["EPUB"])
        # add_book writes the format as "Title - First Author.ext" (the
        # engine's naming), not the source file's name.
        landed = os.path.join(self.library, book_path, "T - A.epub")
        self.assertTrue(os.path.isfile(landed), landed)
        # Sources are copy-only.
        self.assertTrue(os.path.isfile(path))

    def test_one_failed_file_rolls_everything_back(self):
        good = self._make_file("good.epub")
        seed = "Title : Good Book\nAuthor(s) : A\n"
        proc = subprocess.CompletedProcess(["ebook-meta"], 0, stdout=seed, stderr="")
        with (
            mock.patch("shutil.which", return_value="/usr/bin/ebook-meta"),
            mock.patch("cquarry_cli.run._run", return_value=proc),
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
        ):
            # The second path does not exist: its plan row is failed, the
            # apply raises inside the batch, and the good row rolls back.
            code, _out, err = self._run(
                good, "/no/such/book.epub", "--apply", "--backup-dir", self.backup
            )
        self.assertEqual(code, 1)
        self.assertIn("rolled back", err)
        self.assertEqual(self._count("books"), 0)
        self.assertEqual(self._count("data"), 0)

    def test_automerge_ignore_skips_the_row(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, _out, _err = self._run(
                "--empty",
                "--title",
                "T",
                "--authors",
                "A",
                "--apply",
                "--backup-dir",
                self.backup,
            )
        self.assertEqual(code, 0)
        path = self._make_file("book.epub")
        code, out, _err = self._apply(
            path, "--title", "T", "--authors", "A", "--automerge", "ignore"
        )
        self.assertEqual(code, 0)
        self.assertIn("ignored: duplicate of book 1", out)
        self.assertIn("Applied 0, ignored 1", out)
        self.assertEqual(self._count("books"), 1)
        self.assertEqual(self._count("data"), 0)

    def test_automerge_overwrite_merges_formats_into_the_match(self):
        # Two content-different files with the SAME seed: the first
        # imports as book 1, the second matches it and --automerge
        # overwrite reuses that row for its format (the engine's
        # merge_into contract; no second book is created).
        self._make_file("one.epub", b"FIRST")
        self._make_file("two.epub", b"SECOND-DIFFERENT")
        seed = "Title : T\nAuthor(s) : A\n"
        proc = subprocess.CompletedProcess(["ebook-meta"], 0, stdout=seed, stderr="")
        with (
            mock.patch("shutil.which", return_value="/usr/bin/ebook-meta"),
            mock.patch("cquarry_cli.run._run", return_value=proc),
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
        ):
            code, out, _err = self._run(
                os.path.join(self.downloads, "one.epub"),
                os.path.join(self.downloads, "two.epub"),
                "--automerge",
                "overwrite",
                "--apply",
                "--backup-dir",
                self.backup,
            )
        self.assertEqual(code, 0)
        self.assertEqual(self._count("books"), 1)
        con = sqlite3.connect(self.db_path)
        try:
            fmts = con.execute("SELECT format FROM data ORDER BY id").fetchall()
            book_path = con.execute("SELECT path FROM books").fetchone()[0]
        finally:
            con.close()
        # overwrite REPLACES the existing format row in place: one EPUB
        # row whose bytes are the second file's.
        self.assertEqual([f[0] for f in fmts], ["EPUB"])
        landed = os.path.join(self.library, book_path, "T - A.epub")
        with open(landed, "rb") as f:
            self.assertEqual(f.read(), b"SECOND-DIFFERENT")
        self.assertIn("Applied 2, ignored 0", out)

    def test_apply_json_shape(self):
        code, out, _err = self._apply(
            "--empty", "--title", "T", "--authors", "A", "--format", "json"
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["applied"], 1)
        self.assertEqual(data["ignored"], 0)
        self.assertEqual(data["results"][0]["id"], 1)


class TestRunAddEmbedded(unittest.TestCase):
    """The ebook-meta seed parser's three calibre-display rules, mirrored
    from phase 1's _stamps_from_embedded contract."""

    def _seed(self, stdout="", stderr="", returncode=0, which="/usr/bin/ebook-meta"):
        # which=None simulates a missing ebook-meta: the shared parser
        # has no PATH gate (#327), so the spawn itself raises
        # FileNotFoundError, which the door maps to the disabled read.
        proc = subprocess.CompletedProcess(
            ["ebook-meta"], returncode, stdout=stdout, stderr=stderr
        )
        patches = [
            mock.patch(
                "cquarry_cli.run._run",
                side_effect=FileNotFoundError("ebook-meta") if which is None else None,
                return_value=proc if which is not None else None,
            ),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        from cquarry_cli.run_add import _read_embedded

        return _read_embedded("/fake/book.epub")

    def test_full_seed_with_author_bracket_cut(self):
        seed = self._seed(
            stdout=(
                "Title : The Book\n"
                "Author(s) : Kemp, Paul & S., Egremont, Carlton [Kemp, Paul & Egremont, Carlton S.]\n"
                "Publisher : Prismo\n"
                "Published : 2021-02-03\n"
                "Languages : eng, fra\n"
                "Tags : One, Two Three\n"
            )
        )
        self.assertEqual(seed["title"], "The Book")
        self.assertEqual(seed["authors"], ["Kemp, Paul", "S., Egremont, Carlton"])
        self.assertEqual(seed["publisher"], "Prismo")
        self.assertEqual(seed["pubdate"], "2021-02-03")
        self.assertEqual(seed["languages"], ["eng", "fra"])
        self.assertEqual(seed["tags"], ["One", "Two Three"])

    def test_unknown_placeholders_drop(self):
        seed = self._seed(stdout="Title : Unknown\nAuthor(s) : Unknown\n")
        self.assertEqual(seed, {})

    def test_stderr_traceback_disables_the_read(self):
        self.assertEqual(
            self._seed(
                stdout="Title : X\n", stderr="traceback (most recent call last)"
            ),
            {},
        )

    def test_failed_exit_disables_the_read(self):
        self.assertEqual(self._seed(returncode=1, stdout="Title : X\n"), {})

    def test_missing_ebook_meta_disables_the_read(self):
        self.assertEqual(self._seed(stdout="Title : X\n", which=None), {})

    def test_non_iso_pubdate_drops(self):
        seed = self._seed(stdout="Title : X\nAuthor(s) : A\nPublished : 1921\n")
        self.assertNotIn("pubdate", seed)


class TestRunMaintain(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="cquarry_maintain_")
        self.library = os.path.join(self.temp_dir, "library")
        self.backup = os.path.join(self.temp_dir, "backup")
        os.makedirs(self.library)
        os.makedirs(self.backup)
        self.db_path = os.path.join(self.library, "metadata.db")
        _build_library(self.db_path)

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--db", self.db_path, "run", "maintain", *argv])
        return code, out.getvalue(), err.getvalue()

    def test_dry_run_reports_and_writes_nothing(self):
        code, out, _err = self._run()
        self.assertEqual(code, 0)
        self.assertIn("integrity ok", out)
        self.assertIn("would run", out)
        self.assertIn("Dry run: nothing executed.", out)

    def test_dry_run_json_shape(self):
        code, out, _err = self._run("--format", "json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["db"]["integrity"], ["ok"])
        self.assertIsNone(data["fts"])
        self.assertTrue(data["plan"]["vacuum"])

    def test_apply_requires_backup_dir(self):
        code, _out, err = self._run("--apply")
        self.assertEqual(code, 2)
        self.assertIn("--backup-dir", err)

    def test_apply_refuses_running_calibre(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=True):
            code, _out, err = self._run("--apply", "--backup-dir", self.backup)
        self.assertEqual(code, 1)
        self.assertIn("Calibre is running", err)

    def test_apply_runs_vacuum_analyze_and_integrity(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, out, _err = self._run(
                "--apply", "--backup-dir", self.backup, "--integrity-check"
            )
        self.assertEqual(code, 0)
        self.assertIn("vacuumed", out)
        self.assertIn("analyzed", out)
        self.assertIn("database integrity: ok", out)
        self.assertEqual(len(os.listdir(self.backup)), 1)

    def test_apply_narrowed_to_nothing(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, out, _err = self._run(
                "--apply",
                "--backup-dir",
                self.backup,
                "--no-vacuum",
                "--no-analyze",
                "--no-fts",
                "--format",
                "json",
            )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertFalse(data["results"]["vacuumed"])
        self.assertFalse(data["results"]["analyzed"])

    # -- #270: the FTS selection rules the report, the backup, the pass --

    @staticmethod
    def _write_sidecar(library, valid=True):
        sidecar = os.path.join(library, "full-text-search.db")
        if valid:
            con = sqlite3.connect(sidecar)
            con.execute("CREATE TABLE x (v)")
            con.commit()
            con.close()
        else:
            with open(sidecar, "w", encoding="utf-8") as fh:
                fh.write("not a database")
        return sidecar

    def test_no_fts_dry_run_succeeds_with_an_unreadable_sidecar(self):
        sidecar = self._write_sidecar(self.library, valid=False)
        code, out, err = self._run("--no-fts")
        self.assertEqual(code, 0, err)
        self.assertIn("fts sidecar: excluded (--no-fts)", out)
        with open(sidecar, "rb") as fh:
            self.assertEqual(fh.read(), b"not a database")

    def test_no_fts_json_report_carries_no_sidecar(self):
        self._write_sidecar(self.library, valid=False)
        code, out, err = self._run("--no-fts", "--format", "json")
        self.assertEqual(code, 0, err)
        self.assertIsNone(json.loads(out)["fts"])

    def test_default_dry_run_reports_a_present_sidecar(self):
        self._write_sidecar(self.library)
        code, out, _err = self._run("--format", "json")
        self.assertEqual(code, 0)
        self.assertIsNotNone(json.loads(out)["fts"])

    def test_apply_snapshots_the_sidecar_before_the_vacuum(self):
        self._write_sidecar(self.library)
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, out, err = self._run("--apply", "--backup-dir", self.backup)
        self.assertEqual(code, 0, err)
        names = os.listdir(self.backup)
        self.assertEqual(len(names), 2)
        # Both snapshots open as SQLite databases (the metadata snapshot
        # and the sidecar snapshot rode the same pass).
        for name in names:
            con = sqlite3.connect(os.path.join(self.backup, name))
            con.execute("PRAGMA integrity_check").fetchone()
            con.close()

    def test_apply_analyze_arm_snapshots_the_sidecar_too(self):
        # The default-on ANALYZE writes sqlite_stat1 into the sidecar
        # through the engine's writable ATTACH (review finding on
        # #270): --no-vacuum alone still demands the sidecar snapshot.
        self._write_sidecar(self.library)
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, _out, err = self._run(
                "--apply", "--backup-dir", self.backup, "--no-vacuum"
            )
        self.assertEqual(code, 0, err)
        self.assertEqual(len(os.listdir(self.backup)), 2)

    def test_apply_with_neither_rewriting_arm_takes_no_sidecar_snapshot(self):
        self._write_sidecar(self.library)
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, _out, err = self._run(
                "--apply",
                "--backup-dir",
                self.backup,
                "--no-vacuum",
                "--no-analyze",
            )
        self.assertEqual(code, 0, err)
        self.assertEqual(len(os.listdir(self.backup)), 1)


class TestMaintainPunctuatedPaths(unittest.TestCase):
    """#266: the native dry runs open the intended database when the
    library path carries URI punctuation (a raw ``file:`` f-string reads
    ``#`` and ``%`` as URI syntax and lands on an empty database)."""

    def _build_in(self, dirname):
        temp_dir = tempfile.mkdtemp(prefix="cquarry_uri_")
        self.addCleanup(shutil.rmtree, temp_dir)
        library = os.path.join(temp_dir, dirname)
        os.makedirs(library)
        db_path = os.path.join(library, "metadata.db")
        _build_library(db_path)
        return db_path

    def _run_on(self, db_path, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--db", str(db_path), *argv])
        return code, out.getvalue(), err.getvalue()

    def test_maintain_reads_the_real_database_through_a_fragment(self):
        db_path = self._build_in("Shelf #2")
        code, out, err = self._run_on(db_path, "run", "maintain", "--format", "json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertGreater(data["db"]["page_count"], 0)

    def test_native_dry_runs_survive_a_percent_directory(self):
        db_path = self._build_in("100% Shelf")
        for argv in (
            ("run", "maintain", "--format", "json"),
            ("run", "annotations", "--reindex", "--format", "json"),
            ("run", "refresh-sizes", "--format", "json"),
        ):
            code, out, err = self._run_on(db_path, *argv)
            self.assertEqual(code, 0, f"{argv}: {err}")


class TestRunAddAddMissing(unittest.TestCase):
    """The add_missing duplicate policy (#276, the approved Option A): a
    matching book gains the incoming formats it lacks, a colliding format
    skips with its bytes preserved, and the skip check reads the LIVE
    formats so an earlier row's merge in the same pass is visible."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="cquarry_addmiss_")
        self.addCleanup(shutil.rmtree, self.temp_dir)
        self.library = os.path.join(self.temp_dir, "library")
        self.backup = os.path.join(self.temp_dir, "backup")
        os.makedirs(self.library)
        os.makedirs(self.backup)
        self.db_path = os.path.join(self.library, "metadata.db")
        self.downloads = os.path.join(self.temp_dir, "downloads")
        os.makedirs(self.downloads)
        _build_library(self.db_path)

    def _make_file(self, name, payload):
        path = os.path.join(self.downloads, name)
        with open(path, "wb") as f:
            f.write(payload)
        return path

    def _apply(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with (
            redirect_stdout(out),
            redirect_stderr(err),
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
        ):
            code = main(
                [
                    "--db",
                    self.db_path,
                    "run",
                    "add",
                    *argv,
                    "--apply",
                    "--backup-dir",
                    self.backup,
                ]
            )
        return code, out.getvalue(), err.getvalue()

    def _seed_book(self):
        first = self._make_file("book.epub", b"ORIGINAL")
        code, _out, err = self._apply(first, "--title", "T", "--authors", "A")
        assert code == 0, err
        con = sqlite3.connect(self.db_path)
        try:
            rel, name, fmt = con.execute(
                "SELECT b.path, d.name, d.format FROM books b "
                "JOIN data d ON d.book = b.id"
            ).fetchone()
        finally:
            con.close()
        return os.path.join(os.path.dirname(self.db_path), rel, f"{name}.{fmt.lower()}")

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--db", self.db_path, "run", "add", *argv])
        return code, out.getvalue(), err.getvalue()

    def test_add_missing_adds_the_missing_format(self):
        installed = self._seed_book()
        second = self._make_file("book.txt", b"TXTDATA")
        code, out, _err = self._apply(
            second,
            "--title",
            "T",
            "--authors",
            "A",
            "--automerge",
            "add_missing",
        )
        self.assertEqual(code, 0, out)
        self.assertIn("applied: book 1", out)
        self.assertIn("skipped 0", out)
        con = sqlite3.connect(self.db_path)
        try:
            fmts = sorted(r[0] for r in con.execute("SELECT format FROM data"))
            books = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(fmts, ["EPUB", "TXT"])
        self.assertEqual(books, 1)
        # The registered EPUB bytes are untouched.
        with open(installed, "rb") as f:
            self.assertEqual(f.read(), b"ORIGINAL")

    def test_add_missing_skips_a_colliding_format(self):
        self._seed_book()
        second = self._make_file("book.epub", b"REPLACEMENT")
        code, out, _err = self._apply(
            second,
            "--title",
            "T",
            "--authors",
            "A",
            "--automerge",
            "add_missing",
        )
        self.assertEqual(code, 0, out)
        self.assertIn("skipped:", out)
        self.assertIn("EPUB already registered on book 1", out)
        self.assertIn("skipped 1", out)
        con = sqlite3.connect(self.db_path)
        try:
            rel, name, fmt = con.execute(
                "SELECT b.path, d.name, d.format FROM books b "
                "JOIN data d ON d.book = b.id"
            ).fetchone()
            count = con.execute("SELECT COUNT(*) FROM data").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(count, 1)
        installed = os.path.join(
            os.path.dirname(self.db_path), rel, f"{name}.{fmt.lower()}"
        )
        with open(installed, "rb") as f:
            self.assertEqual(f.read(), b"ORIGINAL")

    def test_plan_projects_add_and_skip_per_row(self):
        self._seed_book()
        txt = self._make_file("book.txt", b"TXTDATA")
        code, out, _err = self._run(
            txt,
            "--title",
            "T",
            "--authors",
            "A",
            "--automerge",
            "add_missing",
            "--format",
            "json",
        )
        self.assertEqual(code, 0, out)
        row = json.loads(out)["plan"][0]
        self.assertEqual(row["duplicate_of"], 1)
        self.assertEqual(row["merge"], "add_missing")
        self.assertEqual(row["format_projection"], "add")
        code, out, _err = self._run(
            txt, "--title", "T", "--authors", "A", "--automerge", "add_missing"
        )
        self.assertIn("would add its TXT", out)
        epub = self._make_file("book.epub", b"REPLACEMENT")
        code, out, _err = self._run(
            epub, "--title", "T", "--authors", "A", "--automerge", "add_missing"
        )
        self.assertIn("would be skipped: EPUB already registered", out)

    def test_pass_skips_after_an_earlier_merge(self):
        self._seed_book()
        f1 = self._make_file("a.txt", b"ONE")
        f2 = self._make_file("b.txt", b"TWO")
        seed = subprocess.CompletedProcess(
            ["ebook-meta"], 0, stdout="Title : T\nAuthor(s) : A\n", stderr=""
        )
        out, err = io.StringIO(), io.StringIO()
        with (
            redirect_stdout(out),
            redirect_stderr(err),
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("shutil.which", return_value="/usr/bin/ebook-meta"),
            mock.patch("cquarry_cli.run._run", return_value=seed),
        ):
            code = main(
                [
                    "--db",
                    self.db_path,
                    "run",
                    "add",
                    f1,
                    f2,
                    "--automerge",
                    "add_missing",
                    "--apply",
                    "--backup-dir",
                    self.backup,
                ]
            )
        self.assertEqual(code, 0, err.getvalue())
        text = out.getvalue()
        self.assertIn("applied: book 1", text)
        self.assertIn("skipped:", text)
        self.assertIn("skipped 1", text)
        con = sqlite3.connect(self.db_path)
        try:
            txt_rows = con.execute(
                "SELECT COUNT(*) FROM data WHERE format = 'TXT'"
            ).fetchone()[0]
            books = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(txt_rows, 1)
        self.assertEqual(books, 1)


if __name__ == "__main__":
    unittest.main()
