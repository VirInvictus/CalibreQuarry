"""Tests for the Phase 19 C integration verbs (run convert/polish/cover/
export/merge/flush/backfill).

The fixture library holds real (tiny) book files so the merge drill
actually moves bytes and the polish post-verify sees sizes. External
programs are mocked (the house convention: the suite never needs the
real converters), but cquarry's WritableCalibreDB runs for real against
the temp database, so registration, trash, and cover removal are
proved, not mocked.
"""

import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cquarry.db import CalibreDB

from cquarry_cli import content_proof, integrate
from cquarry_cli.cli import main
from cquarry_cli.epubdates import EpubNormalization

from _fixtures import SCHEMA as _SCHEMA

_BOOKS = [
    (1, "Keeper Book", "Auth A/Keeper Book (1)"),
    (2, "Duplicate Book", "Auth A/Duplicate Book (2)"),
    (3, "Polish Me", "Auth B/Polish Me (3)"),
]


def _build(tmpdir: Path) -> Path:
    db_path = tmpdir / "metadata.db"
    con = sqlite3.connect(db_path)
    con.executescript(_SCHEMA)
    for bid, title, rel in _BOOKS:
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES "
            f"({bid},'{title}','{title}','S','2024-01-01','2024-01-01',0,"
            f"'2024-01-02 00:00:00',1.0,'{rel}','uuid-{bid}')"
        )
        con.execute("INSERT OR IGNORE INTO authors (id,name,sort) VALUES (1,'A','S')")
        con.execute(f"INSERT INTO books_authors_link (book,author) VALUES ({bid},1)")
    # Book 1: EPUB; book 2 (the duplicate): PDF + EPUB; book 3: EPUB.
    for bid, fmts in ((1, ["EPUB"]), (2, ["PDF", "EPUB"]), (3, ["EPUB"])):
        for n, fmt in enumerate(fmts):
            con.execute(
                "INSERT INTO data (book,format,name,uncompressed_size) VALUES "
                f"({bid},'{fmt}','Book{bid}',{2048 * (n + 1)})"
            )
    con.commit()
    con.close()
    paths_by_id = {book_id: rel for book_id, _title, rel in _BOOKS}
    for bid, fmts in ((1, ["EPUB"]), (2, ["PDF", "EPUB"]), (3, ["EPUB"])):
        d = tmpdir / paths_by_id[bid]
        d.mkdir(parents=True, exist_ok=True)
        for fmt in fmts:
            (d / f"Book{bid}.{fmt.lower()}").write_bytes(b"book bytes " * 10)
    return db_path


def _fixture_converters(test):
    real_which = shutil.which

    def which(name, *args, **kwargs):
        if name in ("ebook-convert", "ebook-polish"):
            return f"/fixture/{name}"
        return real_which(name, *args, **kwargs)

    test.enterContext(mock.patch("shutil.which", side_effect=which))


class _IntegrateCase(unittest.TestCase):
    def setUp(self):
        _fixture_converters(self)
        self.tmpdir = Path(tempfile.mkdtemp(prefix="cquarry_int_"))
        self.addCleanup(_rm, self.tmpdir)
        self.db_path = _build(self.tmpdir)
        self.backups = Path(tempfile.mkdtemp(prefix="cquarry_int_bak_"))
        self.addCleanup(_rm, self.backups)
        # Everything runs closed-Calibre: the pgrep guard must say so.
        pg = mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        pg.start()
        self.addCleanup(pg.stop)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err):
            with contextlib.redirect_stdout(out):
                code = main(list(argv))
        return code, out.getvalue(), err.getvalue()


def _rm(path):
    import shutil

    shutil.rmtree(path, ignore_errors=True)


class TestConvertVerb(_IntegrateCase):
    def test_missing_binary_is_refused_before_backup_or_write(self):
        common = [
            "--db",
            str(self.db_path),
            "--apply",
            "--backup-dir",
            str(self.backups),
        ]
        for args, tool in (
            (
                ["convert", "--to", "PDF", "--ids", "1", "--save-original"],
                "ebook-convert",
            ),
            (
                ["polish", "--ids", "1", "--polish-ops", "smarten", "--save-original"],
                "ebook-polish",
            ),
            (["backfill", "--ids", "1", "--fields", "authors"], "fetch-ebook-metadata"),
        ):
            with (
                self.subTest(args=args),
                mock.patch("shutil.which", return_value=None),
                mock.patch("cquarry_cli.guards.make_backup") as backup,
                mock.patch("subprocess.run") as spawn,
            ):
                code, _, err = self.run_cli("run", *args, *common)
                self.assertEqual(code, 2, err)
                self.assertIn(f"{tool} is not on PATH", err)
                backup.assert_not_called()
                spawn.assert_not_called()

    def test_empty_queue_respects_json(self):
        for verb in ("flush", "backup-metadata"):
            rc, out, err = self.run_cli(
                "run", verb, "--format", "json", "--db", str(self.db_path)
            )
            self.assertEqual(rc, 0, err)
            self.assertIn("plan", json.loads(out))

    def test_polish_missing_original_is_a_successful_skip(self):
        code, out, err = self.run_cli(
            "run",
            "polish",
            "--restore-original",
            "--ids",
            "1",
            "--apply",
            "--backup-dir",
            str(self.backups),
            "--format",
            "json",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["results"][0]["result"], "skipped")

    def test_external_timeout_reports_a_runtime_failure(self):
        cases = (
            ("customize", "--list-plugins"),
            ("catalog-epub", "--dest", str(self.backups / "test.epub"), "--apply"),
        )
        for args in cases:
            with (
                self.subTest(args=args),
                mock.patch("shutil.which", return_value="/fixture/tool"),
                mock.patch(
                    "subprocess.run",
                    side_effect=subprocess.TimeoutExpired(["fixture-tool"], 2),
                ),
            ):
                code, _, err = self.run_cli("run", *args, "--db", str(self.db_path))
                self.assertEqual(code, 1, err)
                self.assertIn("fixture-tool timed out", err)

    def test_dry_run_executes_nothing(self):
        code, out, _ = self.run_cli(
            "run",
            "convert",
            "--to",
            "EPUB",
            "--ids",
            "1",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 0)
        self.assertIn("convert plan", out)
        self.assertIn("Dry run", out)

    def test_missing_to_refused(self):
        code, _, err = self.run_cli(
            "run", "convert", "--ids", "1", "--db", str(self.db_path)
        )
        self.assertEqual(code, 2)
        self.assertIn("--to FORMAT", err)

    def test_invalid_destination_format_is_refused_before_conversion(self):
        for fmt in ("two words", "pdf/", r"pdf\\", "..", "epub\x00"):
            for apply in ((), ("--apply", "--backup-dir", str(self.backups))):
                with (
                    self.subTest(fmt=fmt, apply=bool(apply)),
                    mock.patch("subprocess.run") as spawn,
                ):
                    code, out, err = self.run_cli(
                        "run",
                        "convert",
                        "--to",
                        fmt,
                        "--ids",
                        "1",
                        "--db",
                        str(self.db_path),
                        *apply,
                    )
                    self.assertEqual(code, 2, err)
                    self.assertEqual(out, "")
                    self.assertIn("invalid --to format", err)
                    self.assertFalse(any(self.backups.iterdir()))
                    spawn.assert_not_called()

    def test_unknown_id_refused_before_anything_opens(self):
        code, _, err = self.run_cli(
            "run",
            "convert",
            "--to",
            "EPUB",
            "--ids",
            "999",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("unknown book id 999", err)

    def test_apply_converts_and_registers(self):
        def fake_ebook_convert(cmd, capture_output, text, timeout, **kwargs):
            dst = Path(cmd[2])
            dst.write_bytes(b"converted bytes" * 10)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch("subprocess.run", side_effect=fake_ebook_convert):
            code, out, _ = self.run_cli(
                "run",
                "convert",
                "--to",
                "AZW3",
                "--ids",
                "1",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        self.assertIn("Applied 1", out)
        with CalibreDB(str(self.db_path)) as db:
            formats = db.get_formats(1)
        self.assertIn("AZW3", formats)
        # A timestamped backup exists outside the library.
        self.assertTrue(any(self.backups.glob("metadata-*.db")))

    def test_apply_demands_backup_dir(self):
        code, _, err = self.run_cli(
            "run",
            "convert",
            "--to",
            "AZW3",
            "--ids",
            "1",
            "--apply",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("--backup-dir", err)

    def test_backup_dir_inside_library_refused(self):
        code, _, err = self.run_cli(
            "run",
            "convert",
            "--to",
            "AZW3",
            "--ids",
            "1",
            "--apply",
            "--backup-dir",
            str(self.tmpdir / "sub"),
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("OUTSIDE the library", err)

    def test_apply_to_an_existing_target_skips_at_plan_time(self):
        # 3.41.0: the old cut planned the conversion anyway, so --apply
        # OVERWROTE the EPUB the book already has and then died on the
        # add_format registration. The plan skips the book, apply never
        # invokes ebook-convert, and the file is untouched.
        epub = self.tmpdir / "Auth A" / "Keeper Book (1)" / "Book1.epub"
        before = epub.read_bytes()
        code, out, _ = self.run_cli(
            "run",
            "convert",
            "--to",
            "EPUB",
            "--ids",
            "1",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 0)
        self.assertIn("already has EPUB", out)

        calls = []

        def fake_ebook_convert(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("subprocess.run", side_effect=fake_ebook_convert),
        ):
            code, out, _ = self.run_cli(
                "run",
                "convert",
                "--to",
                "EPUB",
                "--ids",
                "1",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        self.assertEqual(calls, [], "ebook-convert must not run for a skip")
        self.assertIn("Applied 0", out)
        self.assertEqual(epub.read_bytes(), before)

    def test_registration_failure_is_a_report_row_not_a_traceback(self):
        def fake_ebook_convert(cmd, **kw):
            Path(cmd[2]).write_bytes(b"converted bytes" * 10)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("subprocess.run", side_effect=fake_ebook_convert),
            mock.patch(
                "cquarry_cli.integrate.WritableCalibreDB",
                side_effect=RuntimeError("database is locked"),
            ),
        ):
            code, out, err = self.run_cli(
                "run",
                "convert",
                "--to",
                "AZW3",
                "--ids",
                "1",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1)
        self.assertIn("registration failed", out)
        self.assertNotIn("Traceback", err)


class TestMergeMissing(_IntegrateCase):
    """#511: --merge-missing fills what the keeper lacks, and nothing else."""

    JPEG = b"\xff\xd8\xff\xe0" + b"cover bytes" * 4

    def setUp(self):
        super().setUp()
        from cquarry.write import WritableCalibreDB

        with WritableCalibreDB(str(self.db_path)) as wdb:
            for label, kind in (
                ("reading_status", "text"),
                ("date_read", "datetime"),
                ("shelf", "text"),
            ):
                wdb.create_custom_column(
                    label, label.title(), kind, is_multiple=False, editable=True
                )
            wdb.set_publisher(1, "Keeper Press")
            wdb.set_pubdate(1, None)
            wdb.set_tags(1, ["Fiction", "Mine"])
            wdb.set_identifier(1, "isbn", "111")
            wdb.set_publisher(2, "Other Press")
            wdb.set_pubdate(2, "1969-03-01")
            wdb.set_series(2, "Hainish Cycle", 4)
            wdb.set_languages(2, ["eng"])
            wdb.set_comments(2, "<p>About it</p>")
            wdb.set_tags(2, ["fiction", "Classic"])
            wdb.set_identifiers(2, {"isbn": "222", "goodreads": "5"})
            wdb.set_rating(2, 4)
            wdb.set_custom_column(2, "reading_status", "Read")
            wdb.set_custom_column(2, "date_read", "2026-01-01")
            wdb.set_custom_column(2, "shelf", "Attic")
            wdb.set_cover(2, self.JPEG)

    def merge(self, *extra):
        return self.run_cli(
            "run", "merge", "--keeper", "1", "--duplicate", "2",
            "--db", str(self.db_path), *extra,
        )  # fmt: skip

    def apply(self, *extra):
        return self.merge(*extra, "--apply", "--backup-dir", str(self.backups))

    def test_the_plan_lists_every_copy_and_every_difference(self):
        before = self.db_path.read_bytes()
        code, out, err = self.merge("--merge-missing", "--format", "json")
        self.assertEqual(code, 0, err)
        metadata = json.loads(out)["plan"][0]["metadata"]
        self.assertEqual(
            sorted(metadata["fill"]), ["comments", "languages", "pubdate", "series"]
        )
        self.assertEqual(
            metadata["fill"]["series"], {"name": "Hainish Cycle", "index": 4.0}
        )
        self.assertEqual(metadata["tags"], ["Classic"])
        self.assertEqual(metadata["identifiers"], {"goodreads": "5"})
        self.assertTrue(metadata["cover"].endswith("cover.jpg"))
        self.assertEqual(
            [(c["field"], c["keeper"], c["duplicate"]) for c in metadata["conflicts"]],
            [
                ("publisher", "Keeper Press", "Other Press"),
                ("identifier isbn", "111", "222"),
            ],
        )
        self.assertEqual(
            sorted(metadata["not_copied"]),
            ["#date_read", "#reading_status", "#shelf", "rating"],
        )
        code, out, _err = self.merge("--merge-missing")
        self.assertIn("set series: Hainish Cycle #4", out)
        self.assertIn(
            "keep publisher: Keeper Press (the duplicate has Other Press)", out
        )
        self.assertIn("not copied: rating, #reading_status, #date_read, #shelf", out)
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_apply_copies_what_was_missing_and_keeps_the_rest(self):
        code, out, err = self.apply("--merge-missing")
        self.assertEqual(code, 0, out + err)
        with CalibreDB(str(self.db_path)) as db:
            book = db.get_book(1, include_comments=True)
            self.assertNotIn(2, db.all_ids())
            self.assertEqual(book["publisher"], "Keeper Press")
            self.assertEqual(book["pubdate"][:10], "1969-03-01")
            self.assertEqual(
                (book["series"], book["series_index"]), ("Hainish Cycle", 4)
            )
            self.assertEqual(book["languages"], ["eng"])
            self.assertEqual(book["comments"], "<p>About it</p>")
            self.assertEqual(
                sorted(tag.casefold() for tag in book["tags"]),
                ["classic", "fiction", "mine"],
            )
            self.assertEqual(book["identifiers"], {"isbn": "111", "goodreads": "5"})
            self.assertEqual(db.get_cover_bytes(1), self.JPEG)
            self.assertIsNone(book["rating"])
            for column in ("#reading_status", "#date_read", "#shelf"):
                self.assertNotIn(1, db.load_custom_column(column))
            self.assertIn("PDF", db.get_formats(1))

    def test_without_the_flag_the_metadata_is_not_mentioned_or_copied(self):
        code, out, _err = self.merge("--format", "json")
        self.assertEqual(code, 0)
        self.assertEqual(
            sorted(json.loads(out)["plan"][0]),
            [
                "action",
                "annotations",
                "book",
                "duplicate",
                "files",
                "lost",
                "moves",
                "problems",
            ],
        )
        self.assertEqual(self.apply()[0], 0)
        with CalibreDB(str(self.db_path)) as db:
            self.assertNotIn("Classic", db.get_book(1)["tags"])
            self.assertIsNone(db.get_book(1)["series"])

    def test_a_refused_value_keeps_both_books_as_they_were(self):
        with mock.patch(
            "cquarry.write.WritableCalibreDB.set_languages",
            side_effect=ValueError("no such language"),
        ):
            code, out, _err = self.apply("--merge-missing")
        self.assertEqual(code, 1)
        self.assertIn("metadata: no such language", out)
        with CalibreDB(str(self.db_path)) as db:
            self.assertEqual(db.all_ids(), {1, 2, 3})
            self.assertIsNone(db.get_book(1)["series"])
            self.assertEqual(sorted(db.get_formats(1)), ["EPUB"])
            self.assertIsNone(db.get_cover_path(1))
        self.assertEqual(
            sorted(p.name for p in (self.tmpdir / "Auth A/Keeper Book (1)").iterdir()),
            ["Book1.epub"],
        )

    def test_an_unusable_cover_is_named_and_left(self):
        (self.tmpdir / "Auth A/Duplicate Book (2)/cover.jpg").write_bytes(b"not one")
        code, out, _err = self.merge("--merge-missing")
        self.assertEqual(code, 0)
        self.assertIn("cover (its file is missing or not an image)", out)
        self.assertEqual(self.apply("--merge-missing")[0], 0)
        with CalibreDB(str(self.db_path)) as db:
            self.assertEqual(db.get_book(1)["has_cover"], 0)
            self.assertIsNone(db.get_cover_path(1))

    def test_apply_reports_the_merge_as_json(self):
        code, out, err = self.apply("--merge-missing", "--format", "json")
        self.assertEqual((code, err), (0, ""))
        report = json.loads(out)
        self.assertEqual((report["applied"], report["failed"]), (1, 0))
        (row,) = report["results"]
        self.assertEqual((row["book"], row["duplicate"]), (1, 2))
        self.assertEqual(row["result"], "applied")
        self.assertEqual([m["result"] for m in row["results"]], ["applied"])
        self.assertEqual(row["metadata"]["tags"], ["Classic"])

    def test_a_rolled_back_merge_is_reported_as_json(self):
        with mock.patch(
            "cquarry.write.WritableCalibreDB.set_languages",
            side_effect=ValueError("no such language"),
        ):
            code, out, _err = self.apply("--merge-missing", "--format", "json")
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual((report["applied"], report["failed"]), (0, 1))
        (row,) = report["results"]
        self.assertEqual(
            (row["result"], row["detail"]), ("failed", "metadata: no such language")
        )
        self.assertEqual([m["result"] for m in row["results"]], ["rolled_back"])
        with CalibreDB(str(self.db_path)) as db:
            self.assertEqual(db.all_ids(), {1, 2, 3})


class TestMergeVerb(_IntegrateCase):
    def test_dry_run_shows_the_moves(self):
        code, out, _ = self.run_cli(
            "run",
            "merge",
            "--keeper",
            "1",
            "--duplicate",
            "2",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 0)
        self.assertIn("merge plan", out)
        self.assertIn("PDF", out)

    def test_same_book_refused(self):
        code, _, err = self.run_cli(
            "run",
            "merge",
            "--keeper",
            "1",
            "--duplicate",
            "1",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("same book", err)

    def test_apply_moves_formats_and_trashes_duplicate(self):
        code, out, _ = self.run_cli(
            "run",
            "merge",
            "--keeper",
            "1",
            "--duplicate",
            "2",
            "--apply",
            "--backup-dir",
            str(self.backups),
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 0, out)
        with CalibreDB(str(self.db_path)) as db:
            keeper_fmts = db.get_formats(1)
            self.assertIn("PDF", keeper_fmts)
            self.assertNotIn(2, db.all_ids())
        # list_trash lives on the writable class (cquarry 1.20's trash).
        from cquarry.write import WritableCalibreDB

        with WritableCalibreDB(str(self.db_path)) as wdb:
            trash = wdb.list_trash()
        # The duplicate's PDF bytes now live in the keeper's directory.
        self.assertTrue(
            any(
                p.name.endswith(".pdf")
                for p in (self.tmpdir / "Auth A" / "Keeper Book (1)").iterdir()
            )
        )
        self.assertTrue(trash)

    def test_missing_source_keeps_the_duplicate_whole(self):
        # #85: a failed format move must not trash the duplicate or hide
        # partial registrations behind a "failed" report. The old shape
        # ran remove_book unconditionally and committed the batch.
        (self.tmpdir / "Auth A" / "Duplicate Book (2)" / "Book2.pdf").unlink()
        code, out, _ = self.run_cli(
            "run",
            "merge",
            "--keeper",
            "1",
            "--duplicate",
            "2",
            "--apply",
            "--backup-dir",
            str(self.backups),
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 1)
        with CalibreDB(str(self.db_path)) as db:
            self.assertIn(2, db.all_ids())
            self.assertEqual(sorted(db.get_formats(1)), ["EPUB"])
            self.assertEqual(sorted(db.get_formats(2)), ["EPUB", "PDF"])
        keeper_dir = self.tmpdir / "Auth A" / "Keeper Book (1)"
        self.assertEqual([p.name for p in keeper_dir.iterdir()], ["Book1.epub"])
        # The duplicate's own directory keeps its surviving file; nothing
        # moved to trash.
        dup_dir = self.tmpdir / "Auth A" / "Duplicate Book (2)"
        self.assertEqual(sorted(p.name for p in dup_dir.iterdir()), ["Book2.epub"])
        from cquarry.write import WritableCalibreDB

        with WritableCalibreDB(str(self.db_path)) as wdb:
            self.assertEqual(wdb.list_trash(), [])

    def test_later_move_failure_cleans_the_earlier_copy(self):
        # Two moves; the second's file is missing: the first format's
        # copied bytes must not orphan in the keeper directory.
        dup_dir = self.tmpdir / "Auth A" / "Duplicate Book (2)"
        con = sqlite3.connect(self.db_path)
        con.execute(
            "INSERT INTO data (book,format,name,uncompressed_size) VALUES "
            "(2,'DOCX','Book2',6144)"
        )
        con.commit()
        con.close()
        (dup_dir / "Book2.docx").write_bytes(b"docx bytes " * 10)
        (dup_dir / "Book2.pdf").unlink()
        code, out, _ = self.run_cli(
            "run",
            "merge",
            "--keeper",
            "1",
            "--duplicate",
            "2",
            "--apply",
            "--backup-dir",
            str(self.backups),
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 1)
        keeper_dir = self.tmpdir / "Auth A" / "Keeper Book (1)"
        self.assertEqual([p.name for p in keeper_dir.iterdir()], ["Book1.epub"])
        with CalibreDB(str(self.db_path)) as db:
            self.assertIn(2, db.all_ids())
            self.assertEqual(sorted(db.get_formats(1)), ["EPUB"])

    @unittest.skipIf(os.geteuid() == 0, "root ignores folder permissions")
    def test_a_copy_that_fails_leaves_both_books_alone(self):
        keeper_dir = self.tmpdir / "Auth A" / "Keeper Book (1)"
        keeper_dir.chmod(0o500)
        self.addCleanup(keeper_dir.chmod, 0o700)
        code, out, err = self.merge_apply()
        keeper_dir.chmod(0o700)
        self.assertEqual(code, 1, out + err)
        self.assertNotIn("Traceback", err)
        self.assertEqual([p.name for p in keeper_dir.iterdir()], ["Book1.epub"])
        with CalibreDB(str(self.db_path)) as db:
            self.assertIn(2, db.all_ids())
            self.assertEqual(sorted(db.get_formats(1)), ["EPUB"])

    def merge_cli(self, *extra):
        return self.run_cli(
            "run", "merge", "--keeper", "1", "--duplicate", "2",
            "--db", str(self.db_path), *extra,
        )  # fmt: skip

    def merge_apply(self, *extra):
        return self.merge_cli(*extra, "--apply", "--backup-dir", str(self.backups))

    def test_merge_leaves_other_files_in_the_keeper_folder_alone(self):
        keeper_dir = self.tmpdir / "Auth A" / "Keeper Book (1)"
        (keeper_dir / "Book2.pdf").write_bytes(b"stale keeper bytes")
        code, out, _ = self.merge_apply()
        self.assertEqual(code, 0, out)
        self.assertEqual((keeper_dir / "Book2.pdf").read_bytes(), b"stale keeper bytes")
        with CalibreDB(str(self.db_path)) as db:
            added = Path(db.get_formats(1)["PDF"]["path"])
        # Named like the keeper's other formats, with the duplicate's bytes.
        self.assertEqual(added.name, "Book1.pdf")
        self.assertEqual(added.read_bytes(), b"book bytes " * 10)

    def _mark(self, book, uuid, *, kind="highlight", user="viewer"):
        mark = {"type": kind, "timestamp": "2026-01-01T00:00:00.000Z"} | (
            {"uuid": uuid, "highlighted_text": "hi"}
            if kind == "highlight"
            else {"title": uuid, "pos_type": "epubcfi", "pos": "/2"}
        )
        with contextlib.closing(sqlite3.connect(self.db_path)) as con, con:
            con.execute(
                "INSERT INTO annotations (book,format,user_type,user,timestamp,"
                "annot_id,annot_type,annot_data,searchable_text) "
                "VALUES (?,'EPUB','local',?,1767225600.0,?,?,?,'hi')",
                (book, user, uuid, kind, json.dumps(mark)),
            )

    def _marks(self):
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            return con.execute(
                "SELECT book, annot_id FROM annotations ORDER BY annot_id"
            ).fetchall()

    def test_highlights_and_extra_files_come_along(self):
        self._mark(2, "one")
        self._mark(2, "Chapter 3", kind="bookmark")
        notes = self.tmpdir / "Auth A/Duplicate Book (2)/data/notes.txt"
        notes.parent.mkdir()
        notes.write_text("mine")
        before = self.db_path.read_bytes()
        code, out, err = self.merge_cli()
        self.assertEqual(code, 0, err)
        self.assertIn("copy data/notes.txt", out)
        self.assertIn("copy 2 highlight(s) and bookmark(s)", out)
        self.assertEqual(self.db_path.read_bytes(), before)
        self.assertEqual(self.merge_apply()[0], 0)
        self.assertEqual(self._marks(), [(1, "Chapter 3"), (1, "one")])
        kept = self.tmpdir / "Auth A/Keeper Book (1)/data/notes.txt"
        self.assertEqual(kept.read_text(), "mine")

    def test_an_extra_file_with_a_taken_name_is_kept_beside_the_other(self):
        for folder in ("Keeper Book (1)", "Duplicate Book (2)"):
            (self.tmpdir / "Auth A" / folder / "data").mkdir()
            (self.tmpdir / "Auth A" / folder / "data/notes.txt").write_text(folder)
        code, out, _err = self.merge_cli()
        self.assertEqual(code, 0)
        self.assertIn("copy data/notes.txt as data/merge conflict/notes.txt", out)
        self.assertEqual(self.merge_apply()[0], 0)
        data = self.tmpdir / "Auth A/Keeper Book (1)/data"
        self.assertEqual((data / "notes.txt").read_text(), "Keeper Book (1)")
        self.assertEqual(
            (data / "merge conflict/notes.txt").read_text(), "Duplicate Book (2)"
        )

    def _another_edition(self):
        (self.tmpdir / "Auth A/Duplicate Book (2)/Book2.epub").write_bytes(b"other")
        self._mark(2, "one")
        self._mark(2, "two", user="someone else")

    def test_highlights_from_another_file_stop_the_merge(self):
        self._another_edition()
        line = "EPUB: 2 highlight(s), and the keeper's file is a different one"
        code, out, _err = self.merge_cli()
        self.assertEqual(code, 1)
        self.assertEqual(out.count(f"can't merge: {line}"), 1)
        self.assertIn("--drop-uncarried", out)
        self.assertNotIn("Pass --apply", out)
        code, out, err = self.merge_cli("--quiet")
        self.assertEqual((code, out), (1, ""))
        self.assertIn(line, err)
        code, out, _err = self.merge_cli("--format", "json")
        self.assertEqual(code, 1)
        self.assertEqual(
            {row["reason"] for row in json.loads(out)["plan"][0]["problems"]},
            {"file_differs"},
        )
        code, out, _err = self.merge_apply()
        self.assertEqual(code, 1)
        self.assertIn(line, out)
        self.assertEqual(self._marks(), [(2, "one"), (2, "two")])
        # Refused before the backup, like every other bad plan.
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_drop_uncarried_accepts_the_loss(self):
        self._another_edition()
        code, out, _err = self.merge_cli("--drop-uncarried")
        self.assertEqual(code, 0)
        self.assertIn("lost: EPUB: 2 highlight(s)", out)
        self.assertEqual(self.merge_apply("--drop-uncarried")[0], 0)
        self.assertEqual(self._marks(), [])
        with CalibreDB(str(self.db_path)) as db:
            self.assertNotIn(2, db.all_ids())

    def test_drop_uncarried_never_gives_up_a_format(self):
        (self.tmpdir / "Auth A/Duplicate Book (2)/Book2.pdf").unlink()
        code, out, _err = self.merge_apply("--drop-uncarried")
        self.assertEqual(code, 1)
        self.assertIn("PDF: source file missing", out)
        self.assertNotIn("--drop-uncarried", out)
        with CalibreDB(str(self.db_path)) as db:
            self.assertIn(2, db.all_ids())

    def test_a_folder_another_book_uses_stops_the_merge(self):
        # #585: cquarry 3.21.0 moved the other book's files to the trash.
        line = "folder: it is shared with book(s) "
        for other in (3, 1):
            with contextlib.closing(sqlite3.connect(self.db_path)) as con, con:
                con.executemany("UPDATE books SET path=? WHERE id=?", [
                    (rel, book) for book, _title, rel in _BOOKS
                ])  # fmt: skip
                con.execute("UPDATE books SET path=? WHERE id=?", (_BOOKS[1][2], other))
            before = self._library_files()
            for extra in ((), ("--drop-uncarried",)):
                with self.subTest(other=other, extra=extra):
                    code, out, _err = self.merge_cli(*extra)
                    self.assertEqual(code, 1)
                    self.assertIn(f"can't merge: {line}[{other}]", out)
                    self.assertNotIn("source file", out)
                    self.assertNotIn("--drop-uncarried", out)
                    code, out, _err = self.merge_cli(*extra, "--format", "json")
                    self.assertEqual(code, 1)
                    (problem,) = json.loads(out)["plan"][0]["problems"]
                    self.assertEqual((problem["book"], problem["kind"]), (2, "book"))
                    code, out, _err = self.merge_apply(*extra)
                    self.assertEqual(code, 1)
                    self.assertIn(f"failed {line}[{other}]", out)
                    self.assertEqual(self._library_files(), before)
                    self.assertEqual(list(self.backups.iterdir()), [])

    def _library_files(self):
        return {
            path.relative_to(self.tmpdir): path.read_bytes()
            for path in self.tmpdir.rglob("*")
            if path.is_file()
        }

    def test_a_trash_move_that_fails_after_the_commit_is_not_called_rolled_back(self):
        with mock.patch(
            "cquarry.write.WritableCalibreDB._remove_book_dir",
            side_effect=OSError("disk trouble"),
        ):
            code, out, err = self.merge_apply("--format", "json")
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)
        (row,) = json.loads(out)["results"]
        self.assertEqual(row["result"], "incomplete")
        self.assertIn("run recover", row["detail"])
        self.assertEqual([m["result"] for m in row["results"]], ["applied"])
        with CalibreDB(str(self.db_path)) as db:
            self.assertEqual(db.all_ids(), {1, 3})
            self.assertTrue(Path(db.get_formats(1)["PDF"]["path"]).is_file())

    def test_an_unsafe_keeper_path_is_refused_at_plan_time(self):
        # #530: books.path "" joins to the library ROOT itself, so the old
        # apply made no directory and dropped the duplicate's format files
        # there. The plan refuses instead.
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            con.execute("UPDATE books SET path='' WHERE id=1")
            con.commit()
        code, _, err = self.run_cli(
            "run",
            "merge",
            "--keeper",
            "1",
            "--duplicate",
            "2",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("unsafe catalogued path", err)

    def test_an_occupied_trash_destination_fails_cleanly_and_reports_rolled_back(self):
        from cquarry.write import WritableCalibreDB

        keeper_dir = self.tmpdir / "Auth A" / "Keeper Book (1)"
        with mock.patch.object(
            WritableCalibreDB,
            "remove_book",
            side_effect=OSError("destination occupied"),
        ):
            code, out, err = self.run_cli(
                "run",
                "merge",
                "--keeper",
                "1",
                "--duplicate",
                "2",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--format",
                "json",
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)
        plan = json.loads(out)["results"][0]
        self.assertEqual(plan["result"], "failed")
        self.assertEqual(plan["detail"], "destination occupied")
        self.assertEqual([r["result"] for r in plan["results"]], ["rolled_back"])
        # The rollback is real: the duplicate keeps its row and its
        # files, and no copy is left behind in the keeper directory.
        self.assertEqual([p.name for p in keeper_dir.iterdir()], ["Book1.epub"])
        with CalibreDB(str(self.db_path)) as db:
            self.assertIn(2, db.all_ids())
            self.assertEqual(sorted(db.get_formats(1)), ["EPUB"])

    def test_a_series_without_an_index_renders_the_name_alone(self):
        # #530: report._shown crashed with a TypeError on a None index
        # (the auditor's repro; a value like this arrives from a legacy
        # or damaged catalogue). The schema's NOT NULL keeps it out of a
        # live library, but the renderer stays total.
        from cquarry_cli.integrate_verbs.report import _shown

        self.assertEqual(_shown("series", {"name": "Dune", "index": None}), "Dune")
        self.assertEqual(_shown("series", {"name": "Dune", "index": 4.0}), "Dune #4")


class TestPolishCoverFlush(unittest.TestCase):
    def setUp(self):
        _fixture_converters(self)
        self.tmpdir = Path(tempfile.mkdtemp(prefix="cquarry_int2_"))
        self.addCleanup(_rm, self.tmpdir)
        self.db_path = _build(self.tmpdir)
        self.backups = Path(tempfile.mkdtemp(prefix="cquarry_int2_bak_"))
        self.addCleanup(_rm, self.backups)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err):
            with contextlib.redirect_stdout(out):
                code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_unknown_polish_op_refused(self):
        code, _, err = self.run_cli(
            "run",
            "polish",
            "--polish-ops",
            "voodoo",
            "--ids",
            "3",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("unknown polish op", err)

    def test_polish_plan_and_apply(self):
        code, out, _ = self.run_cli(
            "run",
            "polish",
            "--polish-ops",
            "smarten",
            "--ids",
            "3",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 0)
        self.assertIn("polish plan", out)
        epub = self.tmpdir / "Auth B" / "Polish Me (3)" / "Book3.epub"

        def fake_polish(cmd, capture_output, text, timeout, **kwargs):
            # The #86 seam: the polisher writes its OUTPUT argument (a
            # sibling temp file run_polish replaces into place), never
            # the library file itself.
            Path(cmd[-1]).write_bytes(b"polished " * 20)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("subprocess.run", side_effect=fake_polish),
        ):
            code, out, _ = self.run_cli(
                "run",
                "polish",
                "--polish-ops",
                "smarten",
                "--ids",
                "3",
                "--apply",
                "--backup-dir",
                str(self.tmpdir / ".." / "cquarry_int2_bak"),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        with CalibreDB(str(self.db_path)) as db:
            self.assertEqual(
                db.get_formats(3)["EPUB"]["size_bytes"], epub.stat().st_size
            )

    def test_polish_writes_a_temp_file_and_replaces_atomically(self):
        # #86: ebook-polish never receives the live library EPUB as its
        # own output; the polish lands in a sibling temp file that
        # replaces the original only after a clean exit.
        epub = self.tmpdir / "Auth B" / "Polish Me (3)" / "Book3.epub"
        seen = {}

        def fake_polish(cmd, capture_output, text, timeout, **kwargs):
            seen["cmd"] = list(cmd)
            Path(cmd[-1]).write_bytes(b"polished " * 20)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("subprocess.run", side_effect=fake_polish),
        ):
            code, out, _ = self.run_cli(
                "run",
                "polish",
                "--polish-ops",
                "smarten",
                "--ids",
                "3",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        src_arg, dst_arg = seen["cmd"][-2], seen["cmd"][-1]
        self.assertEqual(src_arg, str(epub))
        self.assertNotEqual(dst_arg, str(epub))
        self.assertFalse(Path(dst_arg).exists())
        self.assertEqual(epub.read_bytes(), b"polished " * 20)
        with CalibreDB(str(self.db_path)) as db:
            self.assertEqual(
                db.get_formats(3)["EPUB"]["size_bytes"], epub.stat().st_size
            )

    def test_locked_polish_keeps_original_and_cleans_staging(self):
        epub = self.tmpdir / "Auth B" / "Polish Me (3)" / "Book3.epub"
        original = epub.read_bytes()

        def fake_polish(cmd, **kwargs):
            Path(cmd[-1]).write_bytes(b"new bytes")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with (
            mock.patch.object(integrate.guards, "calibre_running", return_value=False),
            mock.patch("subprocess.run", side_effect=fake_polish),
            mock.patch.object(
                integrate,
                "WritableCalibreDB",
                side_effect=sqlite3.OperationalError("database is locked"),
            ),
        ):
            code, _, err = self.run_cli(
                "run",
                "polish",
                "--polish-ops",
                "smarten",
                "--ids",
                "3",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1)
        self.assertIn("could not acquire the database write lock", err)
        self.assertEqual(epub.read_bytes(), original)
        self.assertFalse(Path(str(epub) + ".cquarry-polish.tmp").exists())

    def test_polish_failure_leaves_the_source_untouched(self):
        epub = self.tmpdir / "Auth B" / "Polish Me (3)" / "Book3.epub"
        original = epub.read_bytes()

        def failing_polish(cmd, capture_output, text, timeout, **kwargs):
            Path(cmd[-1]).write_bytes(b"half-written junk")  # the partial tmp
            return mock.Mock(returncode=1, stdout="", stderr="polish exploded")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("subprocess.run", side_effect=failing_polish),
        ):
            code, out, _ = self.run_cli(
                "run",
                "polish",
                "--polish-ops",
                "smarten",
                "--ids",
                "3",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1)
        self.assertEqual(epub.read_bytes(), original)
        self.assertFalse(Path(str(epub) + ".cquarry-polish.tmp").exists())

    def test_polish_timeout_is_a_failed_row_not_a_traceback(self):
        epub = self.tmpdir / "Auth B" / "Polish Me (3)" / "Book3.epub"
        original = epub.read_bytes()
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd="ebook-polish", timeout=1800),
            ),
        ):
            code, out, _ = self.run_cli(
                "run",
                "polish",
                "--polish-ops",
                "smarten",
                "--ids",
                "3",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1)
        self.assertIn("failed", out)
        self.assertEqual(epub.read_bytes(), original)

    def test_convert_timeout_is_a_failed_row_not_a_traceback(self):
        # #86's convert half: a TimeoutExpired must fail the row and
        # leave no partial output file behind.
        def timeout_convert(cmd, capture_output, text, timeout, **kwargs):
            Path(cmd[-1]).write_bytes(b"partial conversion junk")
            raise subprocess.TimeoutExpired(cmd="ebook-convert", timeout=1800)

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("subprocess.run", side_effect=timeout_convert),
        ):
            code, out, _ = self.run_cli(
                "run",
                "convert",
                "--to",
                "AZW3",
                "--ids",
                "1",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1)
        self.assertIn("failed", out)
        with CalibreDB(str(self.db_path)) as db:
            self.assertNotIn("AZW3", db.get_formats(1))

    def test_convert_failure_spares_a_prior_runs_output(self):
        # A dst that pre-dates the invocation (the registration-failure
        # path's "file is there for a re-run" shape) survives a failed
        # retry; only this run's partial is removable.
        prior = self.tmpdir / "Auth B" / "Polish Me (3)" / "Book3.AZW3"
        prior.write_bytes(b"prior run's good output")

        def failing_convert(cmd, capture_output, text, timeout, **kwargs):
            return mock.Mock(returncode=1, stdout="", stderr="convert exploded")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("subprocess.run", side_effect=failing_convert),
        ):
            code, out, _ = self.run_cli(
                "run",
                "convert",
                "--to",
                "AZW3",
                "--ids",
                "3",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1)
        self.assertEqual(prior.read_bytes(), b"prior run's good output")

    def test_cover_set_and_remove(self):
        cover = self.tmpdir / "newcover.jpg"
        cover.write_bytes(b"\xff\xd8fakejpeg")
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, out, _ = self.run_cli(
                "run",
                "cover",
                "--cover",
                str(cover),
                "--ids",
                "1",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        with CalibreDB(str(self.db_path)) as db:
            self.assertTrue(db.get_book(1)["has_cover"])

    def test_flush_empty_queue(self):
        code, out, _ = self.run_cli("run", "flush", "--db", str(self.db_path))
        self.assertEqual(code, 0)
        self.assertIn("queue is empty", out)


class TestCalibredbSeams(unittest.TestCase):
    """3.39.1 regression: --library takes the library DIRECTORY (not the
    .db path) and export's skip-OPF flag is --dont-write-opf. Both were
    caught by the live facility drills, not by mocked tests."""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp(prefix="cquarry_int3_"))
        self.addCleanup(_rm, self.tmpdir)
        self.db_path = _build(self.tmpdir)
        self.enterContext(
            mock.patch.object(integrate, "inspect_metadata_edit", return_value=None)
        )
        # These fixtures use fake EPUB bytes. The normalization seam is
        # exercised with real archives in test_reconcile.py.
        self.enterContext(
            mock.patch.object(
                integrate,
                "normalize_epub",
                return_value=EpubNormalization(True, True, True),
            )
        )

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err):
            with contextlib.redirect_stdout(out):
                code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_flush_passes_directory_and_id_list(self):
        import sqlite3 as s3

        con = s3.connect(self.db_path)
        con.execute(
            "CREATE TABLE IF NOT EXISTS metadata_dirtied (book INT, "
            "seq INTEGER PRIMARY KEY AUTOINCREMENT, format TEXT, "
            "timestamp TIMESTAMP)"
        )
        con.execute("INSERT INTO metadata_dirtied (book) VALUES (1)")
        con.commit()
        con.close()
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
            mock.patch.object(integrate, "inspect_metadata_edit", return_value=None),
            mock.patch.object(
                integrate,
                "normalize_epub",
                return_value=EpubNormalization(True, True, True),
            ),
            mock.patch.object(integrate, "_flush_read_back", return_value=[]),
        ):
            code, out, _ = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--backup-dir",
                self.enterContext(tempfile.TemporaryDirectory()),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        self.assertIn("--library", calls[-1])
        # calibredb edits copies in a stand-in library, never this one.
        library = Path(calls[-1][calls[-1].index("--library") + 1])
        self.assertFalse(library.is_relative_to(self.tmpdir))
        self.assertIn("1", calls[-1])

    def test_export_flag_is_dont_write_opf(self):
        output = self.enterContext(tempfile.TemporaryDirectory())

        def fake_run(cmd, **kw):
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch("subprocess.run", side_effect=fake_run) as mp,
        ):
            code, out, _ = self.run_cli(
                "run",
                "export",
                "--dest",
                output,
                "--ids",
                "1",
                "--update-metadata",
                "--apply",
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        cmd = mp.call_args[0][0]
        self.assertIn("--dont-write-opf", cmd)
        self.assertNotIn("--dont-save-opf", cmd)
        self.assertEqual(Path(cmd[cmd.index("--library") + 1]), self.tmpdir)


class TestMatrixCFixes(unittest.TestCase):
    """3.39.2 regression set from the functional-pass matrix: the
    backfill apply path, the exactly-one target rule, clean parse
    errors, and the report flags in subcommand position."""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp(prefix="cquarry_mc_"))
        self.addCleanup(_rm, self.tmpdir)
        self.db_path = _build(self.tmpdir)
        self.backups = Path(tempfile.mkdtemp(prefix="cquarry_mc_bak_"))
        self.addCleanup(_rm, self.backups)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err):
            with contextlib.redirect_stdout(out):
                code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_search_and_ids_are_exclusive(self):
        code, _, err = self.run_cli(
            "run",
            "convert",
            "--to",
            "EPUB",
            "--search",
            "formats:EPUB",
            "--ids",
            "1",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("exclusive", err)

    def test_bad_search_expression_is_a_clean_error(self):
        code, _, err = self.run_cli(
            "run",
            "convert",
            "--to",
            "EPUB",
            "--search",
            "(((",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("could not parse", err)
        self.assertNotIn("Traceback", err)

    def test_comments_field_refused(self):
        code, _, err = self.run_cli(
            "run",
            "backfill",
            "--fields",
            "comments",
            "--ids",
            "1",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("unknown field", err)

    def test_backfill_apply_requires_backup_dir(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, _, err = self.run_cli(
                "run",
                "backfill",
                "--fields",
                "title",
                "--ids",
                "1",
                "--apply",
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 2)
        self.assertIn("--backup-dir", err)

    def test_backfill_apply_end_to_end(self):
        # A fake metadata source that actually writes the OPF its --opf
        # argument names (the 3.39.0 cut orphaned that argument and every
        # book failed).
        opf_text = (
            '<?xml version="1.0"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<metadata><dc:title>Backfilled Title</dc:title>"
            "<dc:publisher>Real Press</dc:publisher></metadata></package>"
        )

        def fake_fetch(cmd, capture_output, text, timeout, **kwargs):
            # The tool prints the OPF to stdout under `-o` (the 3.39.2
            # cut passed --opf <file>, which fetch-ebook-metadata does
            # not even know); the verb stages stdout to a temp file.
            assert "-o" in cmd
            return mock.Mock(returncode=0, stdout=opf_text, stderr="")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/fetch"
            ),
            mock.patch("subprocess.run", side_effect=fake_fetch),
        ):
            code, out, _ = self.run_cli(
                "run",
                "backfill",
                "--fields",
                "title,publisher",
                "--ids",
                "1",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        self.assertIn("Applied 1", out)
        # The fetched OPF's --opf argument carried the temp path, and the
        # title actually landed through cquarry's write module.
        with CalibreDB(str(self.db_path)) as db:
            self.assertEqual(db.get_book(1)["title"], "Backfilled Title")

    def test_plan_lines_carry_no_trailing_space(self):
        # The Matrix 3 cosmetic: detail-less plan lines (backfill, polish,
        # cover) ended with a trailing space after the action.
        import contextlib as cl

        buf = io.StringIO()
        with cl.redirect_stdout(buf), cl.redirect_stderr(io.StringIO()):
            rc = main(
                [
                    "run",
                    "backfill",
                    "--fields",
                    "title",
                    "--ids",
                    "1",
                    "--db",
                    str(self.db_path),
                ]
            )
        self.assertEqual(rc, 0)
        for line in buf.getvalue().splitlines():
            self.assertFalse(line != line.rstrip(), repr(line))

    def test_format_json_after_run(self):
        code, out, _ = self.run_cli(
            "run",
            "convert",
            "--to",
            "AZW3",
            "--ids",
            "1",
            "--format",
            "json",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["plan"][0]["action"], "convert")


class TestCalibreGuard(unittest.TestCase):
    """3.41.0: the pgrep guard is fail-closed. A timeout (or a pgrep
    that cannot run) used to answer "not running" and --apply proceeded
    against a live Calibre; run.py's guard has always assumed-running."""

    def test_timeout_assumes_running(self):
        import subprocess as sp

        with mock.patch(
            "subprocess.run",
            side_effect=sp.TimeoutExpired(cmd="pgrep", timeout=10),
        ):
            self.assertTrue(integrate.guards.calibre_running())

    def test_pgrep_unavailable_assumes_running(self):
        with mock.patch("subprocess.run", side_effect=OSError("no pgrep")):
            self.assertTrue(integrate.guards.calibre_running())

    def test_preflight_names_probe_failure_and_fails_closed(self):
        from cquarry_cli.guards import preflight_write_rails

        for options, detail in (
            ({"side_effect": FileNotFoundError("fixture")}, "pgrep"),
            ({"side_effect": subprocess.TimeoutExpired("pgrep", 3)}, "timed out"),
            ({"return_value": subprocess.CompletedProcess([], 2)}, "exited 2"),
        ):
            with (
                mock.patch("subprocess.run", **options),
                contextlib.redirect_stderr(io.StringIO()) as err,
            ):
                self.assertEqual(preflight_write_rails(None)[0], 1)
            self.assertIn(detail, err.getvalue())
            self.assertNotIn("Calibre is running", err.getvalue())

    def test_a_clean_answer_passes_through(self):
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=1)):
            self.assertFalse(integrate.guards.calibre_running())
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)):
            self.assertTrue(integrate.guards.calibre_running())


class TestDispatchDiscipline(_IntegrateCase):
    """3.43.0: usage guards run BEFORE the library resolves (dispatch_run's
    rule), and the Calibre-running refusal is lock-class exit 1 everywhere
    (the five run/integrate doors used to exit 2 while setwrite exited 1)."""

    def test_missing_target_is_usage_even_when_the_library_is_missing(self):
        code, _, err = self.run_cli(
            "run",
            "convert",
            "--to",
            "EPUB",
            "--db",
            str(self.tmpdir / "nope" / "metadata.db"),
        )
        self.assertEqual(code, 2)
        self.assertIn("--search EXPR or --ids", err)

    def test_usage_is_validated_before_checking_calibre(self):
        cases = [
            (
                "convert",
                "--to",
                "PDF",
                "--ids",
                "bad",
                "--backup-dir",
                str(self.backups),
            ),
            ("clone", "--target", str(self.db_path)),
            ("fts-index", "--enable"),
            ("trash", "--expire", "nan"),
        ]
        with mock.patch.object(
            integrate.guards, "calibre_running", return_value=True
        ) as probe:
            for args in cases:
                with self.subTest(args=args):
                    code, _, err = self.run_cli(
                        "run", *args, "--apply", "--db", str(self.db_path)
                    )
                    self.assertEqual(code, 2, err)
            probe.assert_not_called()
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_writer_lock_is_a_single_error(self):
        with mock.patch.object(
            integrate,
            "WritableCalibreDB",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            code, _, err = self.run_cli(
                "run",
                "cover",
                "--remove-cover",
                "--ids",
                "1",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1)
        self.assertEqual(len(err.splitlines()), 1)
        self.assertIn("could not acquire the database write lock", err)

    def test_export_and_catalog_refuse_library_destinations(self):
        alias = self.backups / "library-alias"
        alias.symlink_to(self.tmpdir, target_is_directory=True)
        with mock.patch("subprocess.run") as spawn:
            for opts, target in [
                (("export", "--ids", "1"), self.tmpdir / "export"),
                (("catalog-epub",), self.tmpdir / "catalog.epub"),
                (("export", "--ids", "1"), alias / "export"),
                (("catalog-bibtex",), alias / "catalog.bib"),
            ]:
                for mode in ((), ("--apply",)):
                    with self.subTest(opts=opts, mode=mode, target=target):
                        code, _, err = self.run_cli(
                            "run",
                            *opts,
                            "--dest",
                            str(target),
                            *mode,
                            "--db",
                            str(self.db_path),
                        )
                        self.assertEqual(code, 2, err)
                        self.assertIn("library directory", err)
                        self.assertFalse(target.exists())
            spawn.assert_not_called()

    def test_calibre_running_refusal_is_exit_one(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=True):
            code, _, err = self.run_cli(
                "run",
                "convert",
                "--to",
                "EPUB",
                "--ids",
                "1",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1)
        self.assertIn("Calibre is running", err)


class TestFlushIdTargets(unittest.TestCase):
    """3.41.0 regression: embed_metadata gets SPACE-SEPARATED ids. The
    old cut joined a chunk's distinct ids into one hyphen range
    ("5-900"), and calibredb reads a range as EVERY book between the
    endpoints, so a non-contiguous dirtied set wrote embedded metadata
    into books the queue never named."""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp(prefix="cquarry_flush_"))
        self.addCleanup(_rm, self.tmpdir)
        self.db_path = _build(self.tmpdir)
        self.enterContext(
            mock.patch.object(integrate, "inspect_metadata_edit", return_value=None)
        )
        self.backups = Path(tempfile.mkdtemp(prefix="cquarry_flush_bak_"))
        self.addCleanup(_rm, self.backups)
        # The fixture EPUBs contain fake bytes.
        self.norm = self.enterContext(
            mock.patch.object(
                integrate,
                "normalize_epub",
                return_value=EpubNormalization(True, True, True),
            )
        )

        self.enterContext(
            mock.patch.object(
                content_proof,
                "prove",
                return_value={"method": "fixture", "same": False, "cover": []},
            )
        )
        self.enterContext(
            mock.patch.object(integrate, "_flush_read_back", return_value=[])
        )

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err):
            with contextlib.redirect_stdout(out):
                code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def _dirty(self, *ids):
        import sqlite3 as s3

        con = s3.connect(self.db_path)
        con.execute(
            "CREATE TABLE IF NOT EXISTS metadata_dirtied (book INT, "
            "seq INTEGER PRIMARY KEY AUTOINCREMENT, format TEXT, "
            "timestamp TIMESTAMP)"
        )
        for bid in ids:
            con.execute("INSERT INTO metadata_dirtied (book) VALUES (?)", (bid,))
        con.commit()
        con.close()

    def test_flush_resyncs_uncompressed_size_after_normalization(self):
        # #86: the normalizers rewrite the EPUB archive on disk, so the
        # size calibredb's embed just wrote is stale the moment they
        # run; the flush must re-sync data.uncompressed_size to what
        # the file now is.
        self._dirty(1)
        epub = self.tmpdir / "Auth A" / "Keeper Book (1)" / "Book1.epub"

        def grow(fpath, **kwargs):
            fpath.write_bytes(b"grown archive bytes " * 40)
            return EpubNormalization(True, True, True)

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ),
            mock.patch.object(integrate, "normalize_epub", side_effect=grow),
        ):
            code, out, _ = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            row = con.execute(
                "SELECT uncompressed_size FROM data WHERE book=1 AND format='EPUB'"
            ).fetchone()
        self.assertEqual(row[0], epub.stat().st_size)
        self.assertIn("size re-synced", out)

    def test_flush_drains_sizes_before_a_normalization_failure(self):
        # A later book's failure must not strand the earlier books'
        # rewrites with stale embed sizes.
        self._dirty(1, 3)
        epub1 = self.tmpdir / "Auth A" / "Keeper Book (1)" / "Book1.epub"

        def normalize(fpath, **kwargs):
            if "Book1" in str(fpath):
                fpath.write_bytes(b"grown before the failure " * 30)
                return EpubNormalization(True, True, True)
            return EpubNormalization(False, False, False)

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ),
            mock.patch.object(integrate, "normalize_epub", side_effect=normalize),
        ):
            code, out, _ = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1)
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            row = con.execute(
                "SELECT uncompressed_size FROM data WHERE book=1 AND format='EPUB'"
            ).fetchone()
        self.assertEqual(row[0], epub1.stat().st_size)
        # The failed book's file in the library was never opened for writing.
        epub3 = self.tmpdir / "Auth B" / "Polish Me (3)" / "Book3.epub"
        self.assertEqual(epub3.read_bytes(), b"book bytes " * 10)

    def test_noncontiguous_queue_never_becomes_a_range(self):
        self._dirty(1, 3)  # book 2 sits between and must NOT be touched
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, out, _ = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        self.assertIn("Flushed 2 book(s)", out)
        cmd = calls[-1]
        tail = cmd[cmd.index("embed_metadata") + 1 :]
        ids = [t for t in tail if t not in ("--library",) and not t.startswith("/")]
        # Every dirtied id named individually; no "1-3" range that would
        # silently cover the untouched book 2.
        self.assertIn("1", ids)
        self.assertIn("3", ids)
        self.assertNotIn("1-3", ids)
        self.assertEqual(len(ids), 2, cmd)

    def test_contiguous_queue_stays_individual_ids(self):
        self._dirty(1, 2, 3)
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, _, _ = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0)
        cmd = calls[-1]
        self.assertIn("1", cmd)
        self.assertIn("2", cmd)
        self.assertIn("3", cmd)
        self.assertNotIn("1-3", cmd)

    def test_bad_ids_list_is_a_usage_error_not_a_traceback(self):
        code, _, err = self.run_cli(
            "run", "flush", "--ids", "1,notanid", "--db", str(self.db_path)
        )
        self.assertEqual(code, 2)
        self.assertIn("invalid book id", err)
        self.assertNotIn("Traceback", err)

    def test_bad_search_expression_is_a_usage_error(self):
        code, _, err = self.run_cli(
            "run", "flush", "--search", "((", "--db", str(self.db_path)
        )
        self.assertEqual(code, 2)
        self.assertIn("could not parse", err)
        self.assertNotIn("Traceback", err)

    def test_empty_intersection_is_named_apart_from_an_empty_queue(self):
        # Flush honesty: with a target set and a non-empty queue holding none
        # of the targets, the old cut printed "The OPF queue is empty", a lie
        # about the queue's state.
        self._dirty(1)
        code, out, _ = self.run_cli(
            "run", "flush", "--ids", "2", "--db", str(self.db_path)
        )
        self.assertEqual(code, 0)
        self.assertIn("No targeted book is in the OPF queue", out)

    def test_empty_queue_still_says_so(self):
        code, out, _ = self.run_cli("run", "flush", "--db", str(self.db_path))
        self.assertEqual(code, 0)
        self.assertIn("The OPF queue is empty", out)

    def test_apply_reports_queue_remaining(self):
        # The test fixture's fake embed never drains metadata_dirtied, so the
        # post-apply re-read must report what is still queued instead of
        # silence.
        self._dirty(1)
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ),
        ):
            code, out, _ = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        self.assertIn("Flushed 1 book(s)", out)
        self.assertIn("still queued", out)

    def test_apply_json_carries_queue_remaining(self):
        self._dirty(1)
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ),
        ):
            code, out, _ = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--format",
                "json",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        self.assertEqual(payload["results"]["flushed"], 1)
        self.assertEqual(payload["results"]["queue_remaining"], 1)

    def test_apply_normalizes_epub_dates(self):
        # The dc:date pass rides the flush: every flushed book's EPUB gets
        # normalized to the database pubdate, date-only (the 3.56.0 pass,
        # shared with reconcile_file_metadata via cquarry_cli.epubdates).
        self._dirty(1, 3)  # both EPUB books; book 2 stays untouched
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ),
        ):
            code, out, _ = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        names = sorted(c.args[0].name for c in self.norm.call_args_list)
        self.assertEqual(names, ["Book1.epub", "Book3.epub"])
        self.assertEqual(
            {c.kwargs["date_target"] for c in self.norm.call_args_list},
            {"2024-01-01T00:00:00Z"},
        )
        self.assertIn("dc:date normalized in 2 EPUB file(s)", out)

    def test_apply_normalization_failure_fails_flush(self):
        self._dirty(1)
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ),
            mock.patch(
                "cquarry_cli.integrate.normalize_epub",
                return_value=EpubNormalization(False, False, False),
            ),
        ):
            code, out, err = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1, out)
        self.assertIn("dc:date normalization failed", err)
        self.assertIn("Book1.epub", err)

    def test_apply_json_carries_epub_normalized(self):
        self._dirty(1)
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ),
        ):
            code, out, _ = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--format",
                "json",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        self.assertEqual(payload["results"]["epub_dates_normalized"], 1)

    def test_apply_normalizes_epub_identifiers(self):
        # Issue #11's reopen: the identifier pass rides the same flush seam
        # with the book's curated identifier dict and its uuid (the uuid
        # feeds the stale unique-identifier rewrite in the shared pass).
        self._dirty(1, 3)  # both EPUB books; book 2 stays untouched
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ),
        ):
            code, out, _ = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        names = sorted(c.args[0].name for c in self.norm.call_args_list)
        self.assertEqual(names, ["Book1.epub", "Book3.epub"])
        for c in self.norm.call_args_list:
            self.assertIsInstance(c.kwargs["identifiers"], dict)
            self.assertTrue(c.kwargs["uuid"])
            self.assertTrue(c.kwargs["stop_on_failure"])
        self.assertIn("identifiers normalized in 2 EPUB file(s)", out)

    def test_apply_json_carries_epub_identifiers_normalized(self):
        self._dirty(1)
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ),
        ):
            code, out, _ = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--format",
                "json",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        self.assertEqual(payload["results"]["epub_identifiers_normalized"], 1)

    def test_apply_identifier_normalization_failure_fails_flush(self):
        self._dirty(1)
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ),
            mock.patch(
                "cquarry_cli.integrate.normalize_epub",
                return_value=EpubNormalization(True, False, False),
            ),
        ):
            code, out, err = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1, out)
        self.assertIn("identifier normalization failed", err)
        self.assertIn("Book1.epub", err)

    def test_apply_normalizes_epub_ncx(self):
        # Issue #37: the NCX dtb:uid sync rides the same flush seam as the
        # two OPF passes (the embed updates the OPF's unique-identifier
        # element and never the NCX's dtb:uid meta), so every flushed EPUB
        # gets it.
        self._dirty(1, 3)  # both EPUB books; book 2 stays untouched
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ),
        ):
            code, out, _ = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        names = sorted(c.args[0].name for c in self.norm.call_args_list)
        self.assertEqual(names, ["Book1.epub", "Book3.epub"])
        self.assertIn("NCX dtb:uid normalized in 2 EPUB file(s)", out)

    def test_apply_json_carries_epub_ncx_normalized(self):
        self._dirty(1)
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ),
        ):
            code, out, _ = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--format",
                "json",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        self.assertEqual(payload["results"]["epub_ncx_normalized"], 1)

    def test_apply_ncx_normalization_failure_fails_flush(self):
        self._dirty(1)
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch(
                "subprocess.run",
                return_value=mock.Mock(returncode=0, stdout="", stderr=""),
            ),
            mock.patch.object(
                integrate,
                "normalize_epub",
                return_value=EpubNormalization(True, True, False),
            ),
        ):
            code, out, err = self.run_cli(
                "run",
                "flush",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1, out)
        self.assertIn("NCX dtb:uid normalization failed", err)
        self.assertIn("Book1.epub", err)


class TestBackfillHardening(unittest.TestCase):
    """3.41.0: a backfill book that cannot apply is a COUNTED failure
    (the old cut reported Applied 0, failed 0 and exited 0), a malformed
    OPF is a report row rather than a traceback, and --fields isbn picks
    the scheme-tagged identifier instead of the first dc:identifier."""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp(prefix="cquarry_bf_"))
        self.addCleanup(_rm, self.tmpdir)
        self.db_path = _build(self.tmpdir)
        self.backups = Path(tempfile.mkdtemp(prefix="cquarry_bf_bak_"))
        self.addCleanup(_rm, self.backups)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err):
            with contextlib.redirect_stdout(out):
                code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def _apply(self, stdout):
        def fake_fetch(cmd, **kw):
            return mock.Mock(returncode=0, stdout=stdout, stderr="")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/fetch"
            ),
            mock.patch("subprocess.run", side_effect=fake_fetch),
        ):
            return self.run_cli(
                "run",
                "backfill",
                "--fields",
                "isbn",
                "--ids",
                "1",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )

    def _identifiers(self):
        con = sqlite3.connect(self.db_path)
        try:
            return con.execute(
                "SELECT type, val FROM identifiers WHERE book=1"
            ).fetchall()
        finally:
            con.close()

    def test_malformed_opf_is_a_counted_failure(self):
        code, out, err = self._apply("this is not xml at all")
        self.assertEqual(code, 1)
        self.assertIn("Applied 0, failed/skipped 1", out)
        self.assertIn("OPF unreadable", out)
        self.assertNotIn("Traceback", err)

    def test_refused_write_is_a_counted_failure(self):
        with mock.patch(
            "cquarry_cli.integrate.WritableCalibreDB",
            side_effect=RuntimeError("database is locked"),
        ):
            code, out, err = self._apply(
                "<?xml version='1.0'?><package "
                "xmlns='http://www.idpf.org/2007/opf' "
                "xmlns:opf='http://www.idpf.org/2007/opf' "
                "xmlns:dc='http://purl.org/dc/elements/1.1/'>"
                "<metadata><dc:identifier opf:scheme='ISBN'>"
                "9780306406157</dc:identifier></metadata></package>"
            )
        self.assertEqual(code, 1)
        self.assertIn("Applied 0, failed/skipped 1", out)
        self.assertIn("database is locked", out)
        self.assertNotIn("Traceback", err)

    def test_isbn_prefers_the_scheme_tagged_identifier(self):
        code, out, _ = self._apply(
            "<?xml version='1.0'?><package "
            "xmlns='http://www.idpf.org/2007/opf' "
            "xmlns:opf='http://www.idpf.org/2007/opf' "
            "xmlns:dc='http://purl.org/dc/elements/1.1/'>"
            "<metadata>"
            "<dc:identifier>GR-999</dc:identifier>"
            "<dc:identifier opf:scheme='ISBN'>978-0-306-40615-7</dc:identifier>"
            "</metadata></package>"
        )
        self.assertEqual(code, 0, out)
        self.assertEqual(self._identifiers(), [("isbn", "9780306406157")])

    def test_isbn_falls_back_to_an_isbn_shape(self):
        code, out, _ = self._apply(
            "<?xml version='1.0'?><package "
            "xmlns='http://www.idpf.org/2007/opf' "
            "xmlns:opf='http://www.idpf.org/2007/opf' "
            "xmlns:dc='http://purl.org/dc/elements/1.1/'>"
            "<metadata>"
            "<dc:identifier>GR-999</dc:identifier>"
            "<dc:identifier>0061020052</dc:identifier>"
            "</metadata></package>"
        )
        self.assertEqual(code, 0, out)
        # The 10-digit shape normalized through cquarry's to_isbn13,
        # which recomputes the 13-digit check digit (it does not carry
        # the ISBN-10 one over).
        self.assertEqual(self._identifiers(), [("isbn", "9780061020056")])

    def test_no_isbn_shape_writes_nothing(self):
        code, out, _ = self._apply(
            "<?xml version='1.0'?><package "
            "xmlns='http://www.idpf.org/2007/opf' "
            "xmlns:opf='http://www.idpf.org/2007/opf' "
            "xmlns:dc='http://purl.org/dc/elements/1.1/'>"
            "<metadata><dc:identifier>GR-999</dc:identifier>"
            "</metadata></package>"
        )
        self.assertEqual(code, 0, out)
        self.assertEqual(self._identifiers(), [])


class TestBackupMetadata(_IntegrateCase):
    """`run backup-metadata`: calibredb backup_metadata over the dirtied
    queue (the headless form of the daemon sidecar job). Pairs with run
    flush: flush embeds into the format files, this refreshes the sidecars.
    The queue read is cquarry's (get_dirtied_books); the missing-binary
    seam refusal and the backup requirement follow the flush precedent."""

    def _dirty(self, *ids):
        con = sqlite3.connect(self.db_path)
        con.execute(
            "CREATE TABLE IF NOT EXISTS metadata_dirtied (book INT, "
            "seq INTEGER PRIMARY KEY AUTOINCREMENT, format TEXT, "
            "timestamp TIMESTAMP)"
        )
        for bid in ids:
            con.execute("INSERT INTO metadata_dirtied (book) VALUES (?)", (bid,))
        con.commit()
        con.close()

    def test_empty_queue_is_an_honest_no_op(self):
        code, out, _ = self.run_cli("run", "backup-metadata", "--db", str(self.db_path))
        self.assertEqual(code, 0)
        self.assertIn("The OPF queue is empty", out)

    def test_dry_run_lists_the_queue_and_runs_nothing(self):
        self._dirty(1, 3)
        code, out, _ = self.run_cli("run", "backup-metadata", "--db", str(self.db_path))
        self.assertEqual(code, 0)
        self.assertIn("backup-metadata plan (2)", out)
        self.assertIn("Dry run", out)

    def test_all_widens_to_every_book(self):
        code, out, _ = self.run_cli(
            "run", "backup-metadata", "--all", "--db", str(self.db_path)
        )
        self.assertEqual(code, 0)
        self.assertIn("backup-metadata plan (3)", out)

    def test_apply_demands_backup_dir(self):
        self._dirty(1)
        code, _, err = self.run_cli(
            "run", "backup-metadata", "--apply", "--db", str(self.db_path)
        )
        self.assertEqual(code, 2)
        self.assertIn("--backup-dir", err)

    def test_apply_writes_queued_opfs_natively(self):
        from cquarry.opf import parse_opf

        self._dirty(1, 2)
        with mock.patch("subprocess.run") as spawn:
            code, out, err = self.run_cli(
                "run",
                "backup-metadata",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, err)
        self.assertIn("Regenerated sidecar OPFs for 2 book(s)", out)
        spawn.assert_not_called()
        for bid, title, relpath in _BOOKS[:2]:
            self.assertEqual(
                parse_opf((self.tmpdir / relpath / "metadata.opf").read_bytes())[
                    "title"
                ],
                title,
            )
        self.assertFalse((self.tmpdir / _BOOKS[2][2] / "metadata.opf").exists())
        with CalibreDB(self.db_path) as db:
            self.assertEqual(db.get_dirtied_books(), [])
        self.assertEqual(len(list(self.backups.glob("metadata-*.db"))), 1)


class TestRestoreDatabase(_IntegrateCase):
    """`run restore-database` creates a database, so destination confusion
    is refused at the plan door: explicit --target, an existing
    metadata.db only over --force, and at least one stored OPF."""

    def _target(self, *, opfs=2, db=False):
        d = self.tmpdir / "restore_target"
        d.mkdir(exist_ok=True)
        for i in range(1, opfs + 1):
            book = d / "Author" / f"Book {i} ({i})"
            book.mkdir(parents=True, exist_ok=True)
            (book / "metadata.opf").write_text(
                f"<package><metadata><title>Book {i}</title><creator>Author</creator></metadata></package>"
            )
        if db:
            (d / "metadata.db").write_bytes(b"corrupt")
        return d

    def test_restore_uses_opfs_without_resolving_or_opening_a_database(self):
        target = self._target(db=True)
        with (
            mock.patch(
                "cquarry_cli.cli.find_db",
                side_effect=AssertionError("resolved library"),
            ),
            mock.patch("subprocess.run") as spawn,
        ):
            args = ("run", "restore-database", "--target", str(target), "--force")
            code, out, err = self.run_cli(*args)
            self.assertEqual(code, 0, err)
            self.assertIn("2 recoverable book(s)", out)
            self.assertEqual((target / "metadata.db").read_bytes(), b"corrupt")
            code, out, err = self.run_cli(*args, "--apply")
            self.assertEqual(code, 0, err)
            self.assertIn("Restored 2 book(s)", out)
        spawn.assert_not_called()
        self.assertEqual((target / "metadata_pre_restore.db").read_bytes(), b"corrupt")
        with CalibreDB(target / "metadata.db") as db:
            self.assertEqual(db.all_ids(), {1, 2})

    def test_preview_and_apply_report_conflicting_entity_links(self):
        target = self._target()
        conflict = {
            "kind": "authors",
            "name": "Author",
            "values": ["https://example.invalid/a", "https://example.invalid/b"],
            "book_ids": [1, 2],
            "selected": "https://example.invalid/a",
        }
        report = {
            "conflicts": [conflict],
            "errors": [],
            "failed": 0,
            "recoverable": 2,
            "restored": 2,
            "pre_restore_path": None,
        }
        args = ("run", "restore-database", "--target", str(target))
        with mock.patch("cquarry.write.restore_database", return_value=report):
            for flags in ((), ("--apply",)):
                with self.subTest(flags=flags):
                    code, _, err = self.run_cli(*args, *flags)
                    self.assertEqual(code, 0, err)
                    self.assertEqual(err.count("Restore finding:"), 1)
                    self.assertIn("authors 'Author'", err)
                    self.assertIn("'https://example.invalid/a' (book 1)", err)
                    self.assertIn("'https://example.invalid/b' (book 2)", err)
                    self.assertIn("selected 'https://example.invalid/a'", err)

    def test_missing_target_is_a_usage_error(self):
        code, _, err = self.run_cli(
            "run", "restore-database", "--db", str(self.db_path)
        )
        self.assertEqual(code, 2)
        self.assertIn("--target DIR", err)

    def test_nonexistent_target_refused(self):
        code, _, err = self.run_cli(
            "run",
            "restore-database",
            "--target",
            str(self.tmpdir / "nope"),
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("not a directory", err)

    def test_existing_db_refused_without_force(self):
        target = self._target(db=True)
        code, _, err = self.run_cli(
            "run",
            "restore-database",
            "--target",
            str(target),
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("--force", err)

    def test_no_opfs_refused(self):
        target = self._target(opfs=0)
        code, _, err = self.run_cli(
            "run",
            "restore-database",
            "--target",
            str(target),
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("nothing to restore from", err)

    def test_dry_run_describes_and_executes_nothing(self):
        target = self._target()
        code, out, _ = self.run_cli(
            "run",
            "restore-database",
            "--target",
            str(target),
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 0)
        self.assertIn("2 recoverable book(s)", out)
        self.assertIn("Dry run", out)
        self.assertIn("unrecorded settings", out)
        self.assertFalse((target / "metadata.db").exists())

    def test_invalid_opf_is_reported_before_mutating(self):
        target = self._target(opfs=1, db=True)
        (target / "Author/Book 1 (1)/metadata.opf").write_text("<bad/>")
        code, out, err = self.run_cli(
            "run", "restore-database", "--target", str(target), "--force"
        )
        self.assertEqual(code, 1)
        self.assertIn("0 recoverable", out)
        self.assertIn("No <metadata>", err)
        self.assertEqual((target / "metadata.db").read_bytes(), b"corrupt")


class TestClone(_IntegrateCase):
    """`run clone`: calibredb clone, the schema-fresh half of a library copy.
    The clone carries the columns and settings but NO books, so the target
    guards and the dry-run honesty are the point."""

    def _target(self, *, files=0):
        # Outside the fixture library: a nested empty target is refused by
        # the very guard this class pins.
        d = Path(tempfile.mkdtemp(prefix="cquarry_clone_tgt_")) / "clone_target"
        self.addCleanup(_rm, d.parent)
        d.mkdir(exist_ok=True)
        for i in range(files):
            (d / f"junk{i}.txt").write_text("x")
        return d

    def test_missing_target_is_a_usage_error(self):
        code, _, err = self.run_cli("run", "clone", "--db", str(self.db_path))
        self.assertEqual(code, 2)
        self.assertIn("--target DIR", err)

    def test_target_may_not_be_the_library(self):
        code, _, err = self.run_cli(
            "run",
            "clone",
            "--target",
            str(self.tmpdir),
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("current library", err)

    def test_nonempty_target_refused(self):
        target = self._target(files=2)
        code, _, err = self.run_cli(
            "run", "clone", "--target", str(target), "--db", str(self.db_path)
        )
        self.assertEqual(code, 2)
        self.assertIn("not empty", err)

    def test_library_subdirectory_target_refused(self):
        target = self.tmpdir / "nested_empty"
        target.mkdir()
        code, _, err = self.run_cli(
            "run", "clone", "--target", str(target), "--db", str(self.db_path)
        )
        self.assertEqual(code, 2)
        self.assertIn("sits inside the library", err)

    def test_dry_run_says_no_books_copy(self):
        target = self._target()
        code, out, _ = self.run_cli(
            "run", "clone", "--target", str(target), "--db", str(self.db_path)
        )
        self.assertEqual(code, 0)
        self.assertIn("NO books", out)
        self.assertIn("Dry run", out)

    def test_clone_natively_copies_settings_without_books(self):
        from cquarry.write import WritableCalibreDB

        target = self.backups / "clone"
        with WritableCalibreDB(self.db_path) as db:
            db.set_preference("virtual_libraries", {"Example": "id:1"})
        before = self.db_path.read_bytes()
        with mock.patch("subprocess.run") as spawn:
            code, _, err = self.run_cli(
                "run",
                "clone",
                "--target",
                str(target),
                "--db",
                str(self.db_path),
                "--apply",
            )
        self.assertEqual(code, 0, err)
        spawn.assert_not_called()
        with CalibreDB(target / "metadata.db") as db:
            self.assertEqual(db.all_ids(), set())
            self.assertEqual(db.get_virtual_libraries(), {"Example": "id:1"})
        self.assertEqual(self.db_path.read_bytes(), before)

    def test_clone_accepts_a_hyphenated_directory(self):
        target = self.backups / "-library"
        code, _, err = self.run_cli(
            "run",
            "clone",
            "--target",
            str(target),
            "--apply",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 0, err)
        self.assertTrue((target / "metadata.db").is_file())

    def test_standalone_create_library_has_no_source_and_refuses_content(self):
        target = self.backups / "empty"
        with (
            mock.patch(
                "cquarry_cli.cli.find_db",
                side_effect=AssertionError("resolved library"),
            ),
            mock.patch("subprocess.run") as spawn,
        ):
            args = ("run", "create-library", "--target", str(target))
            self.assertEqual(self.run_cli(*args)[0], 0)
            self.assertFalse(target.exists())
            self.assertEqual(self.run_cli(*args, "--apply")[0], 0)
            self.assertEqual(self.run_cli(*args, "--apply")[0], 2)
        spawn.assert_not_called()
        with CalibreDB(target / "metadata.db") as db:
            self.assertEqual(db.all_ids(), set())


class TestFtsIndex(_IntegrateCase):
    """`run fts-index`: calibredb fts_index over the dirtied queue (read
    through cquarry's get_dirtied_formats). The default action reindexes
    exactly the queued (book:format) pairs; --status and --enable are the
    other two doors. No metadata.db backup for the reindex (sidecar only);
    --enable writes a preference row and carries its own backup rule."""

    def _sidecar_queue(self, *pairs):
        # cquarry's sidecar read requires the plain books_text table to
        # exist (a bare sidecar counts as absent), so create the real shape.
        con = sqlite3.connect(self.tmpdir / "full-text-search.db")
        con.execute(
            "CREATE TABLE IF NOT EXISTS books_text (book INTEGER, "
            "format TEXT, format_size INTEGER, format_hash TEXT, "
            "searchable_text TEXT, text_size INTEGER, text_hash TEXT, "
            "err_msg TEXT, timestamp TEXT)"
        )
        con.execute(
            "CREATE TABLE IF NOT EXISTS dirtied_formats (book INTEGER, "
            "format TEXT, timestamp TEXT)"
        )
        for book, fmt in pairs:
            con.execute(
                "INSERT INTO dirtied_formats (book, format) VALUES (?, ?)",
                (book, fmt),
            )
        con.commit()
        con.close()

    def test_status_runs_without_extraction_tool(self):
        with mock.patch("subprocess.run") as spawn:
            code, out, err = self.run_cli(
                "run", "fts-index", "--fts-status", "--db", str(self.db_path)
            )
        self.assertEqual(code, 0, err)
        self.assertIn("FTS indexing is disabled", out)
        spawn.assert_not_called()

    def test_dry_run_runs_without_the_binary(self):
        # The CI shape: no calibredb anywhere, and the plan still prints.
        with mock.patch("cquarry_cli.integrate.shutil.which", return_value=None):
            self._sidecar_queue((1, "EPUB"))
            code, out, _ = self.run_cli("run", "fts-index", "--db", str(self.db_path))
        self.assertEqual(code, 0)
        self.assertIn("fts-index plan", out)

    def test_status_and_enable_are_exclusive(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as status:
                main(
                    [
                        "run",
                        "fts-index",
                        "--fts-status",
                        "--enable",
                        "--db",
                        str(self.db_path),
                    ]
                )
        self.assertEqual(status.exception.code, 2)
        self.assertIn("not allowed with", err.getvalue())

    def test_empty_queue_is_an_honest_no_op(self):
        self._sidecar_queue()
        code, out, _ = self.run_cli("run", "fts-index", "--db", str(self.db_path))
        self.assertEqual(code, 0)
        self.assertIn("extraction queue is empty", out)

    def test_dry_run_lists_queued_pairs(self):
        self._sidecar_queue((1, "EPUB"), (3, "PDF"))
        code, out, _ = self.run_cli("run", "fts-index", "--db", str(self.db_path))
        self.assertEqual(code, 0)
        self.assertIn("2 queued (book:format) pair(s)", out)
        self.assertIn("1:EPUB", out)
        self.assertIn("3:PDF", out)

    def test_apply_reindexes_exactly_the_queue(self):
        self._sidecar_queue((1, "EPUB"), (3, "PDF"))
        calls = []

        def fake_run(cmd, capture_output, text, timeout, **kwargs):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, out, _ = self.run_cli(
                "run", "fts-index", "--apply", "--db", str(self.db_path)
            )
        self.assertEqual(code, 0, out)
        cmd = calls[0]
        self.assertEqual(cmd[:2], ["calibredb", "fts_index"])
        self.assertIn("reindex", cmd)
        self.assertIn("1:EPUB", cmd)
        self.assertIn("3:PDF", cmd)

    def test_apply_chunks_the_queue_and_stops_on_a_failed_span(self):
        self._sidecar_queue(*((book_id, "EPUB") for book_id in range(1, 206)))
        results = [
            mock.Mock(returncode=0, stdout="", stderr=""),
            mock.Mock(returncode=1, stdout="", stderr="fixture reindex failure"),
        ]
        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch("subprocess.run", side_effect=results) as run,
        ):
            code, _, err = self.run_cli(
                "run", "fts-index", "--apply", "--db", str(self.db_path)
            )
        self.assertEqual(code, 1)
        self.assertIn("101–200 of 205", err)
        self.assertIn("fixture reindex failure", err)
        chunks = [call.args[0][5:] for call in run.call_args_list]
        self.assertEqual(
            chunks, [[f"{i}:EPUB" for i in range(a, a + 100)] for a in (1, 101)]
        )

    def test_status_disabled_reads_as_a_report(self):
        # Upstream exits 2 when indexing is disabled: a report outcome here,
        # not a usage error.
        def fake_run(cmd, capture_output, text, timeout, **kwargs):
            return mock.Mock(returncode=2, stdout="", stderr="disabled")

        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, out, _ = self.run_cli(
                "run", "fts-index", "--fts-status", "--db", str(self.db_path)
            )
        self.assertEqual(code, 0)
        self.assertIn("disabled", out)

    def test_enable_apply_demands_backup_dir(self):
        code, _, err = self.run_cli(
            "run", "fts-index", "--enable", "--apply", "--db", str(self.db_path)
        )
        self.assertEqual(code, 2)
        self.assertIn("--backup-dir", err)

    def test_enable_dry_run_needs_nothing(self):
        code, out, _ = self.run_cli(
            "run", "fts-index", "--enable", "--db", str(self.db_path)
        )
        self.assertEqual(code, 0)
        self.assertIn("enable plan", out)


class TestCatalogVerbs(_IntegrateCase):
    """`run catalog-epub` / `run catalog-bibtex`: calibredb catalog through
    the catalog plugins. calibredb picks the plugin from the output
    extension and SILENTLY falls back to EPUB, so the extension is
    enforced here; the verb reads the library and never writes it."""

    def test_missing_dest_refused(self):
        code, _, err = self.run_cli("run", "catalog-epub", "--db", str(self.db_path))
        self.assertEqual(code, 2)
        self.assertIn("--dest FILE", err)

    def test_wrong_extension_refused(self):
        # The silent plugin fallback is exactly what this refuses.
        code, _, err = self.run_cli(
            "run",
            "catalog-bibtex",
            "--dest",
            "catalog.epub",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn(".bib file", err)

    def test_unknown_id_refused(self):
        code, _, err = self.run_cli(
            "run",
            "catalog-epub",
            "--dest",
            "catalog.epub",
            "--ids",
            "999",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("unknown book id 999", err)

    def test_dry_run_plans_the_whole_library_without_a_selection(self):
        code, out, _ = self.run_cli(
            "run",
            "catalog-epub",
            "--dest",
            "catalog.epub",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 0)
        self.assertIn("3 book(s)", out)
        self.assertIn("Dry run", out)

    def test_empty_explicit_selection_never_calls_calibredb(self):
        with mock.patch("subprocess.run") as spawn:
            for mode in ((), ("--apply",)):
                for selector in [("--search", "title:=Nonexistent"), ("--ids", ",")]:
                    with self.subTest(mode=mode, selector=selector):
                        code, out, err = self.run_cli(
                            "run",
                            "catalog-epub",
                            "--dest",
                            str(self.backups / "cat.epub"),
                            *selector,
                            *mode,
                            "--db",
                            str(self.db_path),
                        )
                        if selector[0] == "--ids":  # 5.13.1 (#433)
                            self.assertEqual((code, out), (2, ""))
                            self.assertIn("names no book", err)
                            continue
                        self.assertEqual(code, 0, err)
                        self.assertIn("0 book(s) matched", out)
            spawn.assert_not_called()

    def test_catalog_passes_an_absolute_path_for_a_hyphenated_filename(self):
        with (
            contextlib.chdir(self.backups),
            mock.patch("shutil.which", return_value="/usr/bin/calibredb"),
            mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)) as spawn,
        ):
            code, _, err = self.run_cli(
                "run",
                "catalog-epub",
                "--dest=-catalog.epub",
                "--apply",
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            spawn.call_args.args[0][2], str(self.backups / "-catalog.epub")
        )

    def test_native_bibtex_preserves_selection(self):
        output = self.backups / "refs.bib"
        with mock.patch("subprocess.run") as spawn:
            code, _, err = self.run_cli(
                "run",
                "catalog-bibtex",
                "--dest",
                str(output),
                "--ids",
                "2,1",
                "--apply",
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 0, err)
        spawn.assert_not_called()
        text = output.read_text()
        self.assertLess(text.index("@book{calibre1,"), text.index("@book{calibre2,"))
        self.assertIn("title = {Keeper Book}", text)
        self.assertNotIn("Polish Me", text)


class TestCustomize(unittest.TestCase):
    """`run customize`: calibre-customize headless. Needs no library: main()
    routes it before any database resolution, so these tests build none."""

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err):
            with contextlib.redirect_stdout(out):
                code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def setUp(self):
        # Everything runs closed-Calibre; the guard tests override.
        pg = mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        pg.start()
        self.addCleanup(pg.stop)

    def test_no_action_is_a_usage_error(self):
        code, _, err = self.run_cli("run", "customize")
        self.assertEqual(code, 2)
        self.assertIn("needs one of", err)

    def test_two_actions_refused(self):
        code, _, err = self.run_cli(
            "run", "customize", "--list-plugins", "--enable-plugin", "X"
        )
        self.assertEqual(code, 2)
        self.assertIn("exactly one action", err)

    def test_list_drives_calibre_customize(self):
        calls = []

        def fake_run(cmd, capture_output, text, timeout, **kwargs):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="Type|Name|Version", stderr="")

        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which",
                return_value="/usr/bin/calibre-customize",
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, out, _ = self.run_cli("run", "customize", "--list-plugins")
        self.assertEqual(code, 0, out)
        self.assertEqual(calls[0], ["calibre-customize", "-l"])

    def test_add_plugin_dry_run_touches_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = Path(tmp) / "plugin.zip"
            zip_path.write_bytes(b"zip")
            code, out, _ = self.run_cli(
                "run", "customize", "--add-plugin", str(zip_path)
            )
        self.assertEqual(code, 0)
        self.assertIn("customize plan: install", out)
        self.assertIn("Dry run", out)

    def test_add_plugin_missing_zip_refused(self):
        code, _, err = self.run_cli(
            "run", "customize", "--add-plugin", "/no/such/plugin.zip"
        )
        self.assertEqual(code, 2)
        self.assertIn("not found", err)

    def test_apply_drives_calibre_customize(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = Path(tmp) / "bindery_repair.zip"
            zip_path.write_bytes(b"zip")

            def fake_run(cmd, capture_output, text, timeout, **kwargs):
                calls.append(cmd)
                return mock.Mock(
                    returncode=0, stdout="Plugin added: Bindery", stderr=""
                )

            with (
                mock.patch(
                    "cquarry_cli.integrate.shutil.which",
                    return_value="/usr/bin/calibre-customize",
                ),
                mock.patch("subprocess.run", side_effect=fake_run),
            ):
                code, out, _ = self.run_cli(
                    "run",
                    "customize",
                    "--add-plugin",
                    str(zip_path),
                    "--apply",
                )
        self.assertEqual(code, 0, out)
        cmd = calls[0]
        self.assertEqual(cmd[0], "calibre-customize")
        self.assertEqual(cmd[1], "-a")
        self.assertEqual(cmd[2], str(zip_path))

    def test_apply_refuses_a_live_calibre(self):
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = Path(tmp) / "plugin.zip"
            zip_path.write_bytes(b"zip")
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=True):
                code, _, err = self.run_cli(
                    "run", "customize", "--add-plugin", str(zip_path), "--apply"
                )
        self.assertEqual(code, 1)
        self.assertIn("Calibre is running", err)

    def test_missing_binary_at_spawn_refused(self):
        with mock.patch("cquarry_cli.integrate.shutil.which", return_value=None):
            code, _, err = self.run_cli("run", "customize", "--list-plugins")
        self.assertEqual(code, 2)
        self.assertIn("calibre-customize is not on PATH", err)


class TestDebugTools(unittest.TestCase):
    """`run debug-tools`: the curated calibre-debug subset. No library; the
    -e/--exec-file surface is deliberately unparseable."""

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err):
            with contextlib.redirect_stdout(out):
                code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def setUp(self):
        pg = mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        pg.start()
        self.addCleanup(pg.stop)

    def test_no_action_is_a_usage_error(self):
        code, _, err = self.run_cli("run", "debug-tools")
        self.assertEqual(code, 2)
        self.assertIn("exactly one of", err)

    def test_two_actions_refused(self):
        code, _, err = self.run_cli(
            "run", "debug-tools", "--diff", "a", "b", "--diff", "c", "d"
        )
        self.assertEqual(code, 2)

    def test_exec_file_is_not_a_verb(self):
        # The parser does not offer it: argparse refuses the unknown flag
        # with its own usage error (exit 2), which is the point.
        with self.assertRaises(SystemExit) as cm:
            self.run_cli("run", "debug-tools", "--exec-file", "x.py")
        self.assertEqual(cm.exception.code, 2)

    def test_missing_path_refused_at_the_plan_door(self):
        code, _, err = self.run_cli(
            "run", "debug-tools", "--kepubify", "/no/such/book.epub"
        )
        self.assertEqual(code, 2)
        self.assertIn("no such path", err)

    def test_dry_run_prints_the_exact_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = Path(tmp) / "book.epub"
            book.write_bytes(b"epub")
            code, out, _ = self.run_cli("run", "debug-tools", "--kepubify", str(book))
        self.assertEqual(code, 0)
        self.assertIn("debug-tools plan: calibre-debug --kepubify", out)

    def test_debug_tools_passes_an_absolute_path_for_a_hyphenated_filename(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            contextlib.chdir(directory),
            mock.patch("shutil.which", return_value="/usr/bin/calibre-debug"),
            mock.patch(
                "subprocess.run", return_value=mock.Mock(returncode=0, stdout="")
            ) as spawn,
        ):
            Path("-sample.mobi").write_bytes(b"fixture")
            code, _, err = self.run_cli(
                "run", "debug-tools", "--inspect-mobi=./-sample.mobi"
            )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            spawn.call_args.args[0][-1], os.path.join(directory, "-sample.mobi")
        )

    def test_apply_drives_calibre_debug(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            book = Path(tmp) / "book.epub"
            book.write_bytes(b"epub")

            def fake_run(cmd, capture_output, text, timeout, **kwargs):
                calls.append(cmd)
                return mock.Mock(returncode=0, stdout="converted", stderr="")

            with (
                mock.patch(
                    "cquarry_cli.integrate.shutil.which",
                    return_value="/usr/bin/calibre-debug",
                ),
                mock.patch("subprocess.run", side_effect=fake_run),
            ):
                code, out, _ = self.run_cli(
                    "run", "debug-tools", "--kepubify", str(book), "--apply"
                )
        self.assertEqual(code, 0, out)
        self.assertEqual(calls[0], ["calibre-debug", "--kepubify", str(book)])

    def test_diff_is_a_read_and_runs_without_apply(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp) / "a.epub"
            b = Path(tmp) / "b.epub"
            a.write_bytes(b"a")
            b.write_bytes(b"b")

            def fake_run(cmd, capture_output, text, timeout, **kwargs):
                calls.append(cmd)
                return mock.Mock(returncode=0, stdout="", stderr="")

            with (
                mock.patch(
                    "cquarry_cli.integrate.shutil.which",
                    return_value="/usr/bin/calibre-debug",
                ),
                mock.patch("subprocess.run", side_effect=fake_run),
            ):
                code, _, _ = self.run_cli(
                    "run", "debug-tools", "--diff", str(a), str(b)
                )
        self.assertEqual(code, 0)
        self.assertEqual(calls[0], ["calibre-debug", "--diff", str(a), str(b)])

    def test_apply_refuses_a_live_calibre(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = Path(tmp) / "book.epub"
            book.write_bytes(b"epub")
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=True):
                code, _, err = self.run_cli(
                    "run", "debug-tools", "--kepubify", str(book), "--apply"
                )
        self.assertEqual(code, 1)
        self.assertIn("Calibre is running", err)


class TestDevice(unittest.TestCase):
    """`run device`: the ebook-device USBMS subset. Reads execute
    immediately; writes are dry-run by default. No database anywhere, so
    no closed-Calibre guard exists to mock."""

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err):
            with contextlib.redirect_stdout(out):
                code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_no_action_is_a_usage_error(self):
        code, _, err = self.run_cli("run", "device")
        self.assertEqual(code, 2)
        self.assertIn("exactly one of", err)

    def test_two_actions_refused(self):
        code, _, err = self.run_cli("run", "device", "--device-df", "--device-ls", "/")
        self.assertEqual(code, 2)
        self.assertIn("exactly one action", err)

    def test_read_drives_ebook_device_immediately(self):
        calls = []

        def fake_run(cmd, capture_output, text, timeout, **kwargs):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="/books", stderr="")

        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which",
                return_value="/usr/bin/ebook-device",
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, out, _ = self.run_cli("run", "device", "--device-ls", "/")
        self.assertEqual(code, 0, out)
        self.assertEqual(calls[0], ["ebook-device", "ls", "/"])

    def test_write_dry_run_touches_nothing(self):
        code, out, _ = self.run_cli("run", "device", "--device-mkdir", "/books/new")
        self.assertEqual(code, 0)
        self.assertIn("device plan: ebook-device mkdir /books/new", out)
        self.assertIn("Dry run", out)

    def test_write_apply_drives_ebook_device(self):
        calls = []

        def fake_run(cmd, capture_output, text, timeout, **kwargs):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which",
                return_value="/usr/bin/ebook-device",
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, _, _ = self.run_cli(
                "run", "device", "--device-rm", "/books/old", "--apply"
            )
        self.assertEqual(code, 0)
        self.assertEqual(calls[0], ["ebook-device", "rm", "/books/old"])

    def test_missing_binary_at_spawn_refused(self):
        with mock.patch("cquarry_cli.integrate.shutil.which", return_value=None):
            code, _, err = self.run_cli("run", "device", "--device-df")
        self.assertEqual(code, 2)
        self.assertIn("ebook-device is not on PATH", err)

    def test_upstreams_no_device_error_is_exit_one(self):
        def fake_run(cmd, capture_output, text, timeout, **kwargs):
            return mock.Mock(
                returncode=1,
                stdout="",
                stderr="Unable to find a connected ebook reader.",
            )

        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which",
                return_value="/usr/bin/ebook-device",
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, _, err = self.run_cli("run", "device", "--device-df")
        self.assertEqual(code, 1)
        # Upstream's own no-device answer rides out on stderr.
        self.assertIn("Unable to find", err)


class TestVerbFailureArms(_IntegrateCase):
    """The subprocess failure arm of every calibredb-driving verb: a nonzero
    exit is exit 1 with the tool's own stderr, never a traceback and never
    silence. One shape, four verbs."""

    def _dirty(self, *ids):
        con = sqlite3.connect(self.db_path)
        con.execute(
            "CREATE TABLE IF NOT EXISTS metadata_dirtied (book INT, "
            "seq INTEGER PRIMARY KEY AUTOINCREMENT, format TEXT, "
            "timestamp TIMESTAMP)"
        )
        for bid in ids:
            con.execute("INSERT INTO metadata_dirtied (book) VALUES (?)", (bid,))
        con.commit()
        con.close()

    def _assert_failure_arm(self, *argv):
        def fake_run(cmd, capture_output, text, timeout, **kwargs):
            return mock.Mock(returncode=3, stdout="", stderr="tool exploded")

        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/tool"
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, _, err = self.run_cli(*argv, "--db", str(self.db_path))
        self.assertEqual(code, 1)
        self.assertIn("tool exploded", err)
        self.assertNotIn("Traceback", err)

    def test_backup_metadata_failure_arm(self):
        self._dirty(1)
        with mock.patch(
            "cquarry.write.WritableCalibreDB.backup_metadata",
            return_value={
                "written": [],
                "skipped": [],
                "failed": {1: "read-only book folder"},
            },
        ):
            code, _, err = self.run_cli(
                "run",
                "backup-metadata",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1)
        self.assertIn("read-only book folder", err)

    def test_restore_database_failure_arm(self):
        with mock.patch(
            "cquarry.write.restore_database",
            side_effect=[
                {"recoverable": 1, "errors": [], "failed": 0},
                OSError("cannot swap"),
            ],
        ):
            code, _, err = self.run_cli(
                "run",
                "restore-database",
                "--target",
                str(self._restore_target()),
                "--apply",
            )
        self.assertEqual(code, 1)
        self.assertIn("cannot swap", err)
        self.assertNotIn("Traceback", err)

    def _restore_target(self):
        d = self.tmpdir / "restore_target"
        d.mkdir(exist_ok=True)
        (d / "Author - Book (1)").mkdir(exist_ok=True)
        (d / "Author - Book (1)" / "metadata.opf").write_text("<opf/>")
        return d

    def test_clone_failure_arm(self):
        with mock.patch(
            "cquarry.write.clone_library", side_effect=OSError("cannot clone")
        ):
            code, _, err = self.run_cli(
                "run",
                "clone",
                "--target",
                str(self.backups / "clone"),
                "--db",
                str(self.db_path),
                "--apply",
            )
        self.assertEqual(code, 1)
        self.assertIn("cannot clone", err)
        self.assertNotIn("_index", err)

    def test_legacy_index_refusal_names_the_heal(self):
        # Issue #243: a library carrying a column whose label ends in
        # _index cannot be cloned or restored (the engine's guarded creator
        # refuses the reserved suffix); each arm says what to do about it.
        refusal = ValueError(
            "The label must not end with _index, as such names are "
            "reserved for the index of a series column"
        )
        with mock.patch("cquarry.write.clone_library", side_effect=refusal):
            code, _, err = self.run_cli(
                "run",
                "clone",
                "--target",
                str(self.backups / "clone"),
                "--db",
                str(self.db_path),
                "--apply",
            )
        self.assertEqual(code, 1)
        self.assertIn(
            "rename or remove that column in Calibre before cloning or restoring.",
            err,
        )
        self.assertIn("series column. The library holds", err)
        # A restore that cannot even plan is the validation-class exit.
        with mock.patch("cquarry.write.restore_database", side_effect=refusal):
            code, _, err = self.run_cli(
                "run", "restore-database", "--target", str(self._restore_target())
            )
        self.assertEqual(code, 2)
        self.assertIn("could not plan restore", err)
        self.assertIn("rename or remove that column in Calibre", err)
        # A planned restore that fails at apply is the runtime exit.
        with mock.patch(
            "cquarry.write.restore_database",
            side_effect=[{"recoverable": 1, "errors": [], "failed": 0}, refusal],
        ):
            code, _, err = self.run_cli(
                "run",
                "restore-database",
                "--target",
                str(self._restore_target()),
                "--apply",
            )
        self.assertEqual(code, 1)
        self.assertIn("rename or remove that column in Calibre", err)

    def test_legacy_index_hint_stays_quiet_for_other_refusals(self):
        from cquarry_cli.db_lifecycle import _legacy_index_hint

        for text in (
            "cannot clone",
            "invalid series_index value for book 3",
            "disk full",
        ):
            with self.subTest(text=text):
                self.assertEqual(_legacy_index_hint(OSError(text)), "")
        for text in (
            "The label must not end with _index, as such names are reserved",
            "cannot create custom column reading_index: reserved",
            "column #foo_index cannot be recreated",
        ):
            with self.subTest(text=text):
                hint = _legacy_index_hint(ValueError(text))
                self.assertIn("rename or remove that column", hint)
                self.assertTrue(hint.startswith(". The library"))
        self.assertTrue(
            _legacy_index_hint(ValueError("ends with _index.")).startswith(" The")
        )

    def test_catalog_failure_arm(self):
        self._assert_failure_arm("run", "catalog-epub", "--dest", "out.epub", "--apply")

    def test_clone_refuses_a_file_target_without_a_traceback(self):
        target = Path(tempfile.mkdtemp(prefix="cquarry_file_")) / "a_file"
        self.addCleanup(_rm, target.parent)
        target.write_text("x")
        code, _, err = self.run_cli(
            "run", "clone", "--target", str(target), "--db", str(self.db_path)
        )
        self.assertEqual(code, 2)
        self.assertIn("not a directory", err)
        self.assertNotIn("Traceback", err)


class TestFtsIndexGaps(_IntegrateCase):
    """The remaining fts-index arms: enable's full apply path (preference
    row behind a backup), the reindex failure arm, and the two spawn-point
    refusals 339cb06 added but only one of which was pinned."""

    def _sidecar_queue(self, *pairs):
        con = sqlite3.connect(self.tmpdir / "full-text-search.db")
        con.execute(
            "CREATE TABLE IF NOT EXISTS books_text (book INTEGER, "
            "format TEXT, format_size INTEGER, format_hash TEXT, "
            "searchable_text TEXT, text_size INTEGER, text_hash TEXT, "
            "err_msg TEXT, timestamp TEXT)"
        )
        con.execute(
            "CREATE TABLE IF NOT EXISTS dirtied_formats (book INTEGER, "
            "format TEXT, timestamp TEXT)"
        )
        for book, fmt in pairs:
            con.execute(
                "INSERT INTO dirtied_formats (book, format) VALUES (?, ?)",
                (book, fmt),
            )
        con.commit()
        con.close()

    def test_enable_and_disable_apply_write_the_preference_behind_a_backup(self):
        with mock.patch("subprocess.run") as spawn:
            for action in ("enable", "disable"):
                code, _, err = self.run_cli(
                    "run",
                    "fts-index",
                    f"--{action}",
                    "--apply",
                    "--backup-dir",
                    str(self.backups),
                    "--db",
                    str(self.db_path),
                )
                self.assertEqual(code, 0, err)
                with CalibreDB(self.db_path) as db:
                    self.assertIs(db.is_fts_enabled(), action == "enable")
                code, out, err = self.run_cli(
                    "run", "fts-index", "--fts-status", "--db", str(self.db_path)
                )
                self.assertEqual(code, 0, err)
                self.assertIn(
                    "has not initialized the index sidecar"
                    if action == "enable"
                    else "disabled",
                    out,
                )
            spawn.assert_not_called()
        self.assertEqual(len(list(self.backups.glob("metadata-*.db"))), 2)

    def test_reindex_failure_arm_surfaces_calibres_message(self):
        self._sidecar_queue((1, "EPUB"))

        def fake_run(cmd, capture_output, text, timeout, **kwargs):
            return mock.Mock(
                returncode=1,
                stdout="",
                stderr="Full text indexing is not enabled on this library",
            )

        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, _, err = self.run_cli(
                "run", "fts-index", "--apply", "--db", str(self.db_path)
            )
        self.assertEqual(code, 1)
        self.assertIn("not enabled", err)

    def test_reindex_spawn_refuses_without_the_binary(self):
        self._sidecar_queue((1, "EPUB"))
        with mock.patch("cquarry_cli.integrate.shutil.which", return_value=None):
            code, _, err = self.run_cli(
                "run", "fts-index", "--apply", "--db", str(self.db_path)
            )
        self.assertEqual(code, 2)
        self.assertIn("calibredb is not on PATH", err)

    def test_enable_refuses_when_calibre_is_running(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=True):
            code, _, err = self.run_cli(
                "run",
                "fts-index",
                "--enable",
                "--apply",
                "--backup-dir",
                str(self.backups),
                "--db",
                str(self.db_path),
            )
        self.assertEqual(code, 1)
        self.assertIn("Calibre is running", err)
        self.assertEqual(list(self.backups.glob("metadata-*.db")), [])
        with CalibreDB(self.db_path) as db:
            self.assertFalse(db.is_fts_enabled())


class TestCustomizeMapping(_IntegrateCase):
    """The remove/enable/disable flag-to-argv mapping and the failure arm;
    only --add-plugin was pinned before."""

    def _apply(self, *argv, stdout=""):
        calls = []

        def fake_run(cmd, capture_output, text, timeout, **kwargs):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout=stdout, stderr="")

        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which",
                return_value="/usr/bin/calibre-customize",
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, out, _ = self.run_cli("run", "customize", *argv, "--apply")
        return code, out, calls

    def test_remove_plugin_maps_to_r(self):
        code, out, calls = self._apply("--remove-plugin", "Zap")
        self.assertEqual(code, 0, out)
        self.assertEqual(calls[0], ["calibre-customize", "-r", "Zap"])

    def test_enable_plugin_maps_long(self):
        code, out, calls = self._apply("--enable-plugin", "Zap")
        self.assertEqual(code, 0, out)
        self.assertEqual(calls[0], ["calibre-customize", "--enable-plugin", "Zap"])

    def test_disable_plugin_maps_long(self):
        code, out, calls = self._apply("--disable-plugin", "Zap")
        self.assertEqual(code, 0, out)
        self.assertEqual(calls[0], ["calibre-customize", "--disable-plugin", "Zap"])

    def test_empty_stdout_conjugates_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = Path(tmp) / "plugin.zip"
            zip_path.write_bytes(b"zip")
            code, out, _ = self._apply("--add-plugin", str(zip_path))
        self.assertEqual(code, 0, out)
        self.assertIn("Installed:", out)

    def test_failure_arm_is_exit_one_with_stderr(self):
        calls = []

        def fake_run(cmd, capture_output, text, timeout, **kwargs):
            calls.append(cmd)
            return mock.Mock(returncode=1, stdout="", stderr="no such plugin")

        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which",
                return_value="/usr/bin/calibre-customize",
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, _, err = self.run_cli(
                "run", "customize", "--remove-plugin", "Zap", "--apply"
            )
        self.assertEqual(code, 1)
        self.assertIn("no such plugin", err)


class TestDebugToolsGaps(_IntegrateCase):
    """The explode/implode command shapes (the output side is created by
    upstream, so the plan door must not refuse it), and the one
    missing-binary refusal no test pinned."""

    def _book(self):
        book = self.tmpdir / "book.epub"
        book.write_bytes(b"epub")
        return book

    def test_explode_refuses_only_a_missing_input(self):
        code, _, err = self.run_cli(
            "run",
            "debug-tools",
            "--explode",
            "/no/book.epub",
            str(self.tmpdir / "parts"),
        )
        self.assertEqual(code, 2)
        self.assertIn("no such path", err)

    def test_explode_plans_with_a_new_output_dir(self):
        # The canonical first run: the output folder does not exist yet.
        book = self._book()
        code, out, _ = self.run_cli(
            "run",
            "debug-tools",
            "--explode",
            str(book),
            str(self.tmpdir / "fresh_parts"),
        )
        self.assertEqual(code, 0, out)
        self.assertIn("debug-tools plan: calibre-debug --explode-book", out)

    def test_implode_plans_with_a_new_output_file(self):
        parts = self.tmpdir / "parts"
        parts.mkdir()
        code, out, _ = self.run_cli(
            "run",
            "debug-tools",
            "--implode",
            str(parts),
            str(self.tmpdir / "rebuilt.epub"),
        )
        self.assertEqual(code, 0, out)
        self.assertIn("--implode-book", out)

    def test_explode_apply_drives_calibre_debug(self):
        calls = []
        book = self._book()

        def fake_run(cmd, capture_output, text, timeout, **kwargs):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which",
                return_value="/usr/bin/calibre-debug",
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, _, _ = self.run_cli(
                "run",
                "debug-tools",
                "--explode",
                str(book),
                str(self.tmpdir / "parts"),
                "--apply",
            )
        self.assertEqual(code, 0)
        self.assertEqual(
            calls[0],
            ["calibre-debug", "--explode-book", str(book), str(self.tmpdir / "parts")],
        )

    def test_missing_binary_refuses_at_the_spawn(self):
        book = self._book()
        with mock.patch("cquarry_cli.integrate.shutil.which", return_value=None):
            code, _, err = self.run_cli(
                "run", "debug-tools", "--diff", str(book), str(book)
            )
        self.assertEqual(code, 2)
        self.assertIn("calibre-debug is not on PATH", err)


class TestDeviceCpShape(_IntegrateCase):
    def test_cp_maps_two_positionals(self):
        calls = []

        def fake_run(cmd, capture_output, text, timeout, **kwargs):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which",
                return_value="/usr/bin/ebook-device",
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            code, _, _ = self.run_cli(
                "run",
                "device",
                "--device-cp",
                "book.epub",
                "carda:/books/",
                "--apply",
            )
        self.assertEqual(code, 0)
        self.assertEqual(calls[0], ["ebook-device", "cp", "book.epub", "carda:/books/"])


class TestRemoveCover(_IntegrateCase):
    """`run cover --remove-cover` (the 2026-09-20 test-gap audit's item 2):
    the destructive half of the cover verb had zero coverage -- only
    --cover FILE (the set half) was exercised. Removal clears the
    catalogued flag, deletes cover.jpg/cover.png from the book directory
    after the commit, and queues metadata_dirtied exactly when the flag
    actually changed."""

    def setUp(self):
        super().setUp()
        # _mark_dirty skips schemas predating the queue table; the real
        # libraries have it, so the fixture carries it for the assertions.
        con = sqlite3.connect(self.db_path)
        con.execute(
            "CREATE TABLE IF NOT EXISTS metadata_dirtied "
            "(id INTEGER PRIMARY KEY, book INTEGER NOT NULL, UNIQUE(book))"
        )
        con.commit()
        con.close()

    def _covered_book(self):
        cover = self.tmpdir / "Auth A" / "Keeper Book (1)" / "cover.jpg"
        cover.write_bytes(b"\xff\xd8fakejpeg")
        con = sqlite3.connect(self.db_path)
        con.execute("UPDATE books SET has_cover = 1 WHERE id = 1")
        con.commit()
        con.close()
        return cover

    def test_dry_run_names_the_action_and_writes_nothing(self):
        cover = self._covered_book()
        code, out, _ = self.run_cli(
            "run", "cover", "--remove-cover", "--ids", "1", "--db", str(self.db_path)
        )
        self.assertEqual(code, 0)
        self.assertIn("cover plan (1):", out)
        self.assertIn("#1 remove_cover", out)
        self.assertIn("Dry run: nothing executed", out)
        con = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                con.execute("SELECT has_cover FROM books WHERE id = 1").fetchone()[0],
                1,
            )
        finally:
            con.close()
        self.assertTrue(cover.exists())

    def test_apply_clears_the_flag_and_deletes_the_cover_files(self):
        cover = self._covered_book()
        png = self.tmpdir / "Auth A" / "Keeper Book (1)" / "cover.png"
        png.write_bytes(b"\x89PNGfake")
        code, out, _ = self.run_cli(
            "run",
            "cover",
            "--remove-cover",
            "--ids",
            "1",
            "--apply",
            "--backup-dir",
            str(self.backups),
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 0, out)
        self.assertIn("Applied 1, failed/skipped 0.", out)
        con = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                con.execute("SELECT has_cover FROM books WHERE id = 1").fetchone()[0],
                0,
            )
            queued = [r[0] for r in con.execute("SELECT book FROM metadata_dirtied")]
        finally:
            con.close()
        self.assertEqual(queued, [1])  # the flag changed, so OPF sync is queued
        self.assertFalse(cover.exists())  # both catalogued names go
        self.assertFalse(png.exists())
        self.assertEqual(len(list(self.backups.iterdir())), 1)

    def test_apply_on_an_uncovered_book_is_already_so(self):
        code, out, _ = self.run_cli(
            "run",
            "cover",
            "--remove-cover",
            "--ids",
            "1",
            "--apply",
            "--backup-dir",
            str(self.backups),
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 0, out)
        self.assertIn("Applied 0, failed/skipped 0.", out)
        con = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(
                [r[0] for r in con.execute("SELECT book FROM metadata_dirtied")],
                [],  # no change, no queue entry
            )
        finally:
            con.close()

    def test_cover_file_and_remove_cover_are_exclusive(self):
        code, _, err = self.run_cli(
            "run",
            "cover",
            "--cover",
            "some.jpg",
            "--remove-cover",
            "--ids",
            "1",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 2)
        self.assertIn("exclusive", err)

    def test_json_plan_carries_the_remove_action(self):
        self._covered_book()
        code, out, _ = self.run_cli(
            "run",
            "cover",
            "--remove-cover",
            "--ids",
            "1",
            "--format",
            "json",
            "--db",
            str(self.db_path),
        )
        self.assertEqual(code, 0)
        plan = json.loads(out)["plan"]
        self.assertEqual(plan, [{"book": 1, "action": "remove_cover", "cover": None}])


class TestNativeMaintenance(_IntegrateCase):
    def test_export_checks_file_collisions_and_copies_without_a_spawn(self):
        destination = self.backups / "export"
        args = (
            "run",
            "export",
            "--db",
            str(self.db_path),
            "--ids",
            "1,2",
            "--dest",
            str(destination),
            "--template",
            "{title}",
            "--write-opf",
            "--single-dir",
            "--replace-whitespace",
            "--to-lowercase",
        )
        with mock.patch("subprocess.run") as spawn:
            code, out, err = self.run_cli(*args)
            self.assertEqual(code, 0, err)
            self.assertIn("keeper_book.opf", out)
            self.assertFalse(destination.exists())
            code, _, err = self.run_cli(*args, "--apply")
            self.assertEqual(code, 0, err)
            self.assertEqual(
                {p.name for p in destination.iterdir()},
                {
                    "keeper_book.epub",
                    "keeper_book.opf",
                    "duplicate_book.pdf",
                    "duplicate_book.epub",
                    "duplicate_book.opf",
                },
            )
            code, _, err = self.run_cli(*args)
            self.assertEqual(code, 2)
            self.assertIn("destination collision", err)
            spawn.assert_not_called()

    def test_opf_is_guarded_round_trip_with_supported_custom_values(self):
        from cquarry.opf import parse_opf
        from cquarry.write import WritableCalibreDB

        with WritableCalibreDB(self.db_path) as db:
            db.create_custom_column("shelf", "Shelf", "text")
            db.set_custom_column(1, "shelf", "Reference")
        opf = self.backups / "portable.opf"
        export = ("--db", str(self.db_path), "--book", "1", "--as-opf")
        self.assertEqual(self.run_cli(*export, "--output", str(self.db_path))[0], 2)
        code, _, err = self.run_cli(*export, "--output", str(opf))
        self.assertEqual(code, 0, err)
        self.assertEqual(parse_opf(opf.read_bytes())["title"], "Keeper Book")

        with CalibreDB(self.db_path) as db:
            original_uuid = db.get_book(2)["uuid"]
        args = ("--db", str(self.db_path), "--set-from-opf", "2", str(opf))
        snapshot = self.db_path.read_bytes()
        self.assertEqual(self.run_cli(*args)[0], 0)
        self.assertEqual(self.db_path.read_bytes(), snapshot)
        self.assertEqual(self.run_cli(*args, "--apply")[0], 2)
        code, _, err = self.run_cli(*args, "--apply", "--backup-dir", str(self.backups))
        self.assertEqual(code, 0, err)
        with CalibreDB(self.db_path) as db:
            self.assertEqual(db.get_book(2)["title"], "Keeper Book")
            self.assertEqual(db.get_book(2)["uuid"], original_uuid)
            self.assertEqual(db.field(2, "#shelf"), "Reference")
        self.assertEqual(len(list(self.backups.glob("metadata-*.db"))), 1)

        with WritableCalibreDB(self.db_path) as db:
            db.create_custom_column("reading_status", "Reading Status", "text")
            db.set_custom_column(1, "reading_status", "read")
        self.assertEqual(self.run_cli(*export, "--output", str(opf))[0], 0)
        snapshot = self.db_path.read_bytes()
        code, _, err = self.run_cli(*args, "--apply", "--backup-dir", str(self.backups))
        self.assertEqual(code, 2)
        self.assertIn("reading_status is banned", err)
        self.assertEqual(self.db_path.read_bytes(), snapshot)
        self.assertEqual(len(list(self.backups.glob("metadata-*.db"))), 1)

    def test_opf_transplant_surfaces_a_foreign_stamp(self):
        # The calibre-id cross-check (#283): the exported OPF carries the
        # source book's stamped id, so importing it into another book
        # names the disagreement in the plan and at apply while the
        # transplant itself proceeds (the uuid round-trip contract).
        opf = self.backups / "transplant.opf"
        export = ("--db", str(self.db_path), "--book", "1", "--as-opf")
        code, _, err = self.run_cli(*export, "--output", str(opf))
        self.assertEqual(code, 0, err)
        args = ("--db", str(self.db_path), "--set-from-opf", "2", str(opf))
        code, out, err = self.run_cli(*args)
        self.assertEqual(code, 0)
        self.assertIn("OPF import plan", out)
        # Both phases carry the note on stderr (the advisory channel).
        self.assertIn("stamped for book 1, not the target book 2", err)
        code, _out, err = self.run_cli(
            *args, "--apply", "--backup-dir", str(self.backups)
        )
        self.assertEqual(code, 0, err)
        self.assertIn("stamped for book 1, not the target book 2", err)

    def test_queue_actions_back_up_the_sidecar_and_keep_other_books(self):
        sidecar = self.tmpdir / "full-text-search.db"
        with contextlib.closing(sqlite3.connect(sidecar)) as conn, conn:
            conn.execute(
                "CREATE TABLE dirtied_formats(book INT, format TEXT, UNIQUE(book, format))"
            )
            conn.execute("INSERT INTO dirtied_formats VALUES(3, 'EPUB')")
        common = (
            "--db",
            str(self.db_path),
            "--ids",
            "2",
            "--apply",
            "--backup-dir",
            str(self.backups),
        )
        with mock.patch("subprocess.run") as spawn:
            code, out, err = self.run_cli(
                "run", "fts-index", "--queue-reindex", *common
            )
            self.assertEqual(code, 0, err)
            self.assertIn("Added 2 pair(s)", out)
            code, out, err = self.run_cli("run", "fts-index", "--queue-clear", *common)
            self.assertEqual(code, 0, err)
            self.assertIn("Removed 2 pair(s)", out)
        spawn.assert_not_called()
        with contextlib.closing(sqlite3.connect(sidecar)) as conn:
            self.assertEqual(
                conn.execute("SELECT book, format FROM dirtied_formats").fetchall(),
                [(3, "EPUB")],
            )
        snapshots = sorted(self.backups.glob("full-text-search-*.db"))
        self.assertEqual(len(snapshots), 2)
        sizes = set()
        for path in snapshots:
            with contextlib.closing(sqlite3.connect(path)) as conn:
                sizes.add(
                    conn.execute("SELECT COUNT(*) FROM dirtied_formats").fetchone()[0]
                )
        self.assertEqual(sizes, {1, 3})

    def test_trash_restore_reads_fresh_opf_with_custom_values_and_annotations(self):
        from cquarry.write import WritableCalibreDB, create_library

        library = self.backups / "authentic"
        db_path = create_library(library)
        ebook = self.backups / "Fixture.epub"
        ebook.write_bytes(b"fixture")
        with WritableCalibreDB(db_path) as db:
            db.add_book("Fixture", ["Author"], formats=[ebook])
            db.create_custom_column("shelf", "Shelf", "text")
            db.set_custom_column(1, "shelf", "Reference")
            db.merge_annotations(
                1,
                "EPUB",
                [
                    {
                        "type": "bookmark",
                        "title": "Return here",
                        "pos_type": "epubcfi",
                        "pos": "epubcfi(/2)",
                        "timestamp": "2026-12-16T00:00:00Z",
                    }
                ],
            )
            db.remove_book(1, delete_files="trash")
        args = ("run", "trash", "--restore", "1", "--db", str(db_path))
        code, out, err = self.run_cli(*args)
        self.assertEqual(code, 0, err)
        self.assertIn("restore_book", out)
        self.assertNotIn("missing metadata.opf", out)
        code, _, err = self.run_cli(*args, "--apply", "--backup-dir", str(self.backups))
        self.assertEqual(code, 0, err)
        with CalibreDB(db_path) as db:
            self.assertEqual(db.field(1, "#shelf"), "Reference")
            self.assertEqual(
                [row["annot_data"]["title"] for row in db.get_annotations(1)],
                ["Return here"],
            )


if __name__ == "__main__":
    unittest.main()
