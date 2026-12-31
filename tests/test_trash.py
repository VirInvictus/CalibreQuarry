"""Tests for the trash surface (3.45.0): the read-only ``--trash``
listing and ``run trash`` (the .caltrash lifecycle over cquarry's
verbs, dry-run by default)."""

import io
import json
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from cquarry.db import CalibreDB

from cquarry_cli.cli import main
from cquarry_cli.modes.trash import trash_entries


class _TrashCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cquarry_trash_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.lib = os.path.join(self.tmp, "library")
        os.makedirs(self.lib)
        self.db_path = os.path.join(self.lib, "metadata.db")
        con = sqlite3.connect(self.db_path)
        con.execute("CREATE TABLE books (id INTEGER PRIMARY KEY)")
        con.commit()
        con.close()
        # One old book entry, one fresh format entry: expire's age rule
        # needs both.
        old = os.path.join(self.lib, ".caltrash", "b", "7")
        os.makedirs(old)
        with open(os.path.join(old, "Old Book.epub"), "wb") as f:
            f.write(b"x")
        fresh = os.path.join(self.lib, ".caltrash", "f", "9")
        os.makedirs(fresh)
        with open(os.path.join(fresh, "Book.pdf"), "wb") as f:
            f.write(b"y")
        now = time.time()
        os.utime(old, (now - 40 * 86400, now - 40 * 86400))
        os.utime(fresh, (now - 1 * 86400, now - 1 * 86400))

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()


class TestTrashListing(_TrashCase):
    def test_listing_reports_both_entries(self):
        code, out, _ = self.run_cli("--trash", "--db", self.db_path)
        self.assertEqual(code, 0)
        self.assertIn("[book] book 7", out)
        self.assertIn("[format] book 9", out)
        self.assertIn("40.0 days old", out)
        self.assertIn("Old Book.epub", out)

    def inventory(self):
        with CalibreDB(self.db_path) as db:
            return trash_entries(db)

    def test_listing_writes_nothing(self):
        def stable(entries):
            return [(e["category"], e["book_id"], tuple(e["files"])) for e in entries]

        before = stable(self.inventory())
        code, _, _ = self.run_cli("--trash", "--db", self.db_path)
        self.assertEqual(code, 0)
        self.assertEqual(stable(self.inventory()), before)

    def test_rich_listing_preserves_files_and_reports_opf_metadata(self):
        book = Path(self.lib) / ".caltrash/b/7"
        (book / "metadata.opf").write_text(
            "<package><metadata><title>Old Book</title><creator>Writer</creator></metadata></package>"
        )
        with mock.patch("cquarry.write.WritableCalibreDB") as writer:
            code, out, err = self.run_cli(
                "--trash", "--db", self.db_path, "--format", "json"
            )
        self.assertEqual(code, 0, err)
        writer.assert_not_called()
        entry = json.loads(out)["entries"][0]
        self.assertEqual(entry["title"], "Old Book")
        self.assertEqual(entry["author"], "Writer")
        self.assertEqual(entry["formats"], ["EPUB"])
        self.assertEqual(entry["files"], ["Old Book.epub", "metadata.opf"])
        self.assertTrue(entry["restorable"])
        self.assertTrue(entry["removed"].endswith("+00:00"))

    def test_a_library_without_trash_reports_none(self):
        shutil.rmtree(os.path.join(self.lib, ".caltrash"))
        code, out, _ = self.run_cli("--trash", "--db", self.db_path)
        self.assertEqual(code, 0)
        self.assertIn("No trash", out)


class TestRunTrash(_TrashCase):
    def setUp(self):
        super().setUp()
        # The apply half opens metadata.db writable, so the house
        # closed-Calibre guard applies; pin it like every other verb test.
        pg = mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        pg.start()
        self.addCleanup(pg.stop)

    def test_dry_run_deletes_nothing(self):
        code, out, _ = self.run_cli("run", "trash", "--db", self.db_path)
        self.assertEqual(code, 0)
        self.assertIn("2 entries", out)
        self.assertTrue(os.path.exists(os.path.join(self.lib, ".caltrash", "b", "7")))
        self.assertTrue(os.path.exists(os.path.join(self.lib, ".caltrash", "f", "9")))

    def test_copy_exports_book_and_format_without_changing_trash(self):
        source = Path(self.lib) / ".caltrash"
        (source / "f/9/Book.pdf").rename(source / "f/9/pdf")
        output = Path(self.tmp) / "copies"
        before = Path(self.db_path).read_bytes()
        args = (
            "run",
            "trash",
            "--db",
            self.db_path,
            "--copy-to",
            str(output),
            "--ids",
            "7,9",
        )
        code, _, err = self.run_cli(*args)
        self.assertEqual(code, 0, err)
        self.assertFalse(output.exists())
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=True):
            code, _, err = self.run_cli(*args, "--apply")
        self.assertEqual(code, 0, err)
        self.assertEqual((output / "book-7/Old Book.epub").read_bytes(), b"x")
        self.assertEqual((output / "formats-9/pdf").read_bytes(), b"y")
        self.assertEqual((source / "f/9/pdf").read_bytes(), b"y")
        self.assertEqual(Path(self.db_path).read_bytes(), before)
        self.assertEqual(self.run_cli(*args, "--apply")[0], 2)

    def test_format_copy_accepts_filter_and_refuses_library_target(self):
        source = Path(self.lib) / ".caltrash/f/9"
        (source / "Book.pdf").rename(source / "pdf")
        (source / "epub").write_bytes(b"epub")
        base = (
            "run",
            "trash",
            "--db",
            self.db_path,
            "--ids",
            "9",
            "--formats",
            "PDF",
            "--apply",
        )
        refused = Path(self.lib) / "exports"
        self.assertEqual(self.run_cli(*base, "--copy-to", str(refused))[0], 2)
        self.assertFalse(refused.exists())
        exported = Path(self.tmp) / "filtered"
        self.assertEqual(self.run_cli(*base, "--copy-to", str(exported))[0], 0)
        self.assertEqual([p.name for p in (exported / "formats-9").iterdir()], ["pdf"])

    def test_dry_run_names_what_would_go(self):
        code, out, _ = self.run_cli(
            "run", "trash", "--expire", "14", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("1 would be deleted", out)
        self.assertIn("(would delete)", out)
        self.assertTrue(os.path.exists(os.path.join(self.lib, ".caltrash", "b", "7")))

    def test_empty_apply_deletes_everything(self):
        code, out, _ = self.run_cli(
            "run", "trash", "--empty", "--apply", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("Removed 2 trash entry(ies).", out)
        self.assertFalse(os.path.exists(os.path.join(self.lib, ".caltrash", "b", "7")))
        self.assertFalse(os.path.exists(os.path.join(self.lib, ".caltrash", "f", "9")))
        # Upstream recreates the empty layout.
        self.assertTrue(os.path.isdir(os.path.join(self.lib, ".caltrash", "b")))

    def test_expire_apply_respects_the_age_rule(self):
        code, out, _ = self.run_cli(
            "run", "trash", "--expire", "14", "--apply", "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertIn("Removed 1 trash entry(ies).", out)
        self.assertFalse(os.path.exists(os.path.join(self.lib, ".caltrash", "b", "7")))
        self.assertTrue(os.path.exists(os.path.join(self.lib, ".caltrash", "f", "9")))

    def test_empty_and_expire_are_exclusive(self):
        code, _, err = self.run_cli(
            "run", "trash", "--empty", "--expire", "3", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("not both", err)

    def test_bad_days_value_is_a_usage_error(self):
        code, _, err = self.run_cli(
            "run", "trash", "--expire", "soon", "--db", self.db_path
        )
        self.assertEqual(code, 2)
        self.assertIn("number of days", err)

    def test_expiry_rejects_non_finite_days_and_conversion_overflow(self):
        for days in ("nan", "inf", "1e308"):
            with self.subTest(days=days):
                code, _, err = self.run_cli(
                    "run", "trash", "--expire", days, "--db", self.db_path
                )
                self.assertEqual(code, 2)
                self.assertIn("finite", err)

    def test_json_shape_carries_plan_and_results(self):
        code, out, _ = self.run_cli(
            "run",
            "trash",
            "--empty",
            "--apply",
            "--format",
            "json",
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["plan"]["mode"], "empty")
        self.assertEqual(data["plan"]["entries"], 2)
        self.assertEqual(data["results"]["removed"], 2)


if __name__ == "__main__":
    unittest.main()
