"""Phase 3's reconcile evidence and its recovery path (issue #412).

calibredb stamps ``last_expired_trash_at`` whenever it expires old trash.
Phase 3 must record that one change, refuse every other one, and recover a
reconcile whose file work finished before its evidence was refused.
"""

import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest import mock

from _fixtures import build_library, seed_acquisition_receipt
from cquarry.catalogue import capture_catalogue
from cquarry.db import CalibreDB

from cquarry_cli import acquisition, manifest
from cquarry_cli.backups import make_backup
from cquarry_cli.cli import main

_TOOLS = ("calibredb", "ebook-meta", "exiftool", "djvused", "qpdf")
_HAVE_TOOLS = all(shutil.which(tool) for tool in _TOOLS)


def _set_preference(db_path, key, value):
    with closing(sqlite3.connect(db_path)) as con, con:
        con.execute("DELETE FROM preferences WHERE key = ?", (key,))
        con.execute(
            "INSERT INTO preferences (key, val) VALUES (?, ?)",
            (key, json.dumps(value)),
        )


def _seed_pages(db_path, size):
    with closing(sqlite3.connect(db_path)) as con, con:
        con.execute(
            "INSERT OR REPLACE INTO books_pages_link "
            "(book, pages, algorithm, format, format_size, needs_scan) "
            "VALUES (1, 175, 1, 'EPUB', ?, 0)",
            (size,),
        )


def _result(code=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class RecoveryCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = self.root / "library"
        self.library.mkdir()
        self.db_path = str(self.library / "metadata.db")
        self.backups = self.root / "backups"
        self.manifest = str(self.root / "batch.json")
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def _seed(self, book_id=1):
        man = manifest.new_manifest(str(self.root))
        entry = manifest.new_file_entry("book.epub")
        entry["import"]["imported_id"] = book_id
        manifest.add_file(man, entry)
        seed_acquisition_receipt(self.db_path, self.manifest, man)

    def _receipt(self):
        return acquisition.load_receipt(acquisition.receipt_path(self.manifest))

    def _phases(self):
        return [row["phase"] for row in self._receipt()["history"]]

    def _cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--db", self.db_path, "run", "phase3", *args])
        return code, out.getvalue(), err.getvalue()

    def _phase3(self):
        answers = self.root / "answers.json"
        answers.write_text(json.dumps({"1": {"tags": ["Curated"]}}))
        return self._cli(
            "--manifest",
            self.manifest,
            "--backup-dir",
            str(self.backups),
            "--answer-file",
            str(answers),
        )

    def _recover(self, backup):
        return self._cli(
            "--manifest", self.manifest, "--recover-reconcile", str(backup)
        )


class TestTrashExpiryEvidence(RecoveryCase):
    def setUp(self):
        super().setUp()
        build_library(
            self.db_path,
            [{"book_id": 1, "title": "Import", "formats": [("EPUB", "Import", 7)]}],
        )
        self._seed()
        _set_preference(self.db_path, "last_expired_trash_at", 1000.0)
        self.enterContext(
            mock.patch("cquarry_cli.run.shutil.which", return_value="/bin/bindery")
        )
        self.bindery = self.enterContext(
            mock.patch("cquarry_cli.run._run", return_value=_result())
        )

    def _epub(self):
        return next(self.library.rglob("*.epub"))

    def _reconcile(self, change):
        """Stand in for reconcile: back up, then make the given change."""

        def capture(function, argv):
            if function.__module__.endswith("validate_metadata"):
                return _result()
            if "--apply" not in argv:
                return self.readback
            self.backup = make_backup(self.db_path, str(self.backups))
            self._epub().write_bytes(b"embedded")
            change()
            return _result(stdout=f"Database backup: {self.backup}\n")

        self.readback = _result(stdout="checked 1 file(s): 1 in sync")
        return mock.patch("cquarry_cli.run.capture", side_effect=capture)

    def test_forward_trash_clock_is_recorded_and_passes(self):
        now = time.time()
        with self._reconcile(
            lambda: _set_preference(self.db_path, "last_expired_trash_at", now)
        ):
            code, _out, err = self._phase3()
        self.assertEqual(code, 0, err)
        entry = self._receipt()["history"][-2]
        self.assertEqual(entry["phase"], "reconcile")
        self.assertEqual(
            entry["calibre_bookkeeping"],
            [{"preference": "last_expired_trash_at", "before": 1000.0, "after": now}],
        )
        self.assertIn("1", entry["files"])

    def _invalidate_pages(self, *, pages=175):
        size = self._epub().stat().st_size
        with closing(sqlite3.connect(self.db_path)) as con, con:
            con.execute("UPDATE data SET uncompressed_size=? WHERE book=1", (size,))
            con.execute(
                "UPDATE books_pages_link SET pages=?, format_size=?, needs_scan=1 WHERE book=1",
                (pages, size),
            )

    def test_reconcile_and_recovery_accept_the_verified_page_cache_update(self):
        _seed_pages(self.db_path, self._epub().stat().st_size)
        with (
            self._reconcile(self._invalidate_pages),
            mock.patch(
                "cquarry_cli.run_phases.phase3._pages_invalidated",
                return_value=False,
            ),
        ):
            code, _out, err = self._phase3()
        self.assertEqual(code, 1, err)
        self.assertIn("unexpected catalogue changes", err)
        with self._reconcile(lambda: None):
            code, _out, err = self._recover(self.backup)
        self.assertEqual(code, 0, err)
        entry = self._receipt()["history"][-1]
        self.assertTrue(entry["recovered"])
        self.assertIn("1", entry["files"])

    def test_reconcile_and_recovery_refuse_a_changed_page_count(self):
        _seed_pages(self.db_path, self._epub().stat().st_size)
        with self._reconcile(lambda: self._invalidate_pages(pages=176)):
            code, _out, err = self._phase3()
            self.assertEqual(code, 1, err)
            self.assertIn("unexpected catalogue changes", err)
            code, _out, err = self._recover(self.backup)
        self.assertEqual(code, 2, err)
        self.assertIn("unexpected catalogue changes", err)
        self.assertEqual(self._phases()[-1], "bindery")

    def test_every_other_preference_change_is_refused(self):
        changes = {
            "unrelated key": ("user_categories", {"Mine": []}),
            "clock moved back": ("last_expired_trash_at", 1.0),
            "clock ahead of now": ("last_expired_trash_at", time.time() + 9999),
            "clock is not a number": ("last_expired_trash_at", "soon"),
            "clock is a boolean": ("last_expired_trash_at", True),
        }
        receipt = acquisition.receipt_path(self.manifest)
        saved_receipt = receipt.read_bytes()
        saved_db = Path(self.db_path).read_bytes()
        saved_epub = self._epub().read_bytes()
        for name, (key, value) in changes.items():
            with self.subTest(name):
                receipt.write_bytes(saved_receipt)
                Path(self.db_path).write_bytes(saved_db)
                self._epub().write_bytes(saved_epub)

                def change(key=key, value=value):
                    _set_preference(self.db_path, "last_expired_trash_at", time.time())
                    _set_preference(self.db_path, key, value)

                with self._reconcile(change):
                    code, _out, err = self._phase3()
                    self.assertEqual(code, 1)
                    self.assertIn("unexpected catalogue changes", err)
                    self.assertEqual(self._phases()[-1], "bindery")
                    # Recovery holds the same line as the stage itself.
                    code, _out, err = self._recover(self.backup)
                self.assertEqual(code, 2)
                self.assertIn("unexpected catalogue changes", err)
                self.assertEqual(self._phases()[-1], "bindery")

    def test_bindery_stage_gets_no_trash_clock_allowance(self):
        def bindery(*_args, **_kwargs):
            _set_preference(self.db_path, "last_expired_trash_at", time.time())
            return _result()

        self.bindery.side_effect = bindery
        with self._reconcile(lambda: None):
            code, _out, err = self._phase3()
        self.assertEqual(code, 1)
        self.assertIn("Bindery phase-3 evidence", err)

    def _strand(self):
        """The 5.0.0 state: files reconciled, the clock moved, no record."""
        with (
            self._reconcile(
                lambda: _set_preference(
                    self.db_path, "last_expired_trash_at", time.time()
                )
            ),
            mock.patch(
                "cquarry_cli.acquisition.trash_expiry_change", return_value=None
            ),
        ):
            code, _out, err = self._phase3()
        self.assertEqual(code, 1)
        self.assertIn(f"--recover-reconcile {self.backup}", err)
        self.assertEqual(self._phases(), ["phase3-backup", "curation", "bindery"])

    def test_recovery_records_actual_bytes_once_and_phase_3_can_finish(self):
        self._strand()
        database = Path(self.db_path).read_bytes()
        with self._reconcile(lambda: None):
            code, out, err = self._recover(self.backup)
            self.assertEqual(code, 0, err)
            self.assertIn("last_expired_trash_at", out)
            entry = self._receipt()["history"][-1]
            self.assertTrue(entry["recovered"])
            self.assertIsNone(entry["exit_code"])  # never claimed as a clean run
            self.assertEqual(
                entry["files"]["1"]["after"]["EPUB"], acquisition.content(self._epub())
            )
            self.assertEqual(Path(self.db_path).read_bytes(), database)

            before = acquisition.receipt_path(self.manifest).read_bytes()
            code, out, _err = self._recover(self.backup)
            self.assertEqual(code, 0)
            self.assertIn("nothing to recover", out)
            self.assertEqual(
                acquisition.receipt_path(self.manifest).read_bytes(), before
            )

            code, _out, err = self._phase3()
        self.assertEqual(code, 0, err)
        self.assertEqual(self._phases().count("curation"), 1)
        self.assertEqual(self._phases()[-2:], ["reconcile", "validation"])

    def test_recovery_refuses_evidence_it_cannot_tie_to_the_receipt(self):
        self._strand()
        receipt = acquisition.receipt_path(self.manifest).read_bytes()
        curated_too_early = next(
            path
            for path in sorted(self.backups.glob("metadata-*.db"))
            if str(path) != self.backup
        )
        with self._reconcile(lambda: None):
            for backup, message in (
                (curated_too_early, "does not match the catalogue"),
                (self.db_path, "is the live library"),
                (self.root / "missing.db", "No such file"),
            ):
                with self.subTest(message):
                    code, _out, err = self._recover(backup)
                    self.assertEqual(code, 2)
                    self.assertIn(message, err)
            self.readback = _result(1, stdout="DRIFT (1 file(s))")
            code, _out, err = self._recover(self.backup)
            self.assertEqual(code, 2)
            self.assertIn("not in sync", err)
        self.assertEqual(acquisition.receipt_path(self.manifest).read_bytes(), receipt)

    def test_recovery_needs_the_bindery_stage_and_takes_no_answers(self):
        self.assertEqual(self._recover(self.db_path)[0], 2)
        self.assertEqual(self._recover("  ")[0], 2)
        code, _out, err = self._cli(
            "--manifest",
            self.manifest,
            "--recover-reconcile",
            "saved.db",
            "--answer-file",
            "answers.json",
        )
        self.assertEqual(code, 2)
        self.assertIn("next phase 3 run", err)


class TestRecoveryAfterImport(RecoveryCase):
    """A batch of PDFs skips Bindery, so an interrupted reconcile may be the
    first stage after the import (#501)."""

    def setUp(self):
        super().setUp()
        build_library(
            self.db_path,
            [{"book_id": 1, "title": "Import", "formats": [("PDF", "Import", 7)]}],
        )
        self._seed()
        self.backup = make_backup(self.db_path, str(self.backups))
        next(self.library.rglob("*.pdf")).write_bytes(b"embedded")
        with CalibreDB(self.db_path) as db:
            digest = capture_catalogue(db).digest
        self._edit(running={"phase": "reconcile"}, catalogue={"after": digest})
        self.enterContext(
            mock.patch(
                "cquarry_cli.run.capture",
                return_value=_result(stdout="checked 1 file(s): 1 in sync"),
            )
        )

    def _edit(self, **changes):
        path = acquisition.receipt_path(self.manifest)
        acquisition.save_receipt(path, self._receipt() | changes)

    def test_the_backup_is_checked_against_the_import(self):
        code, _out, err = self._recover(self.backup)
        self.assertEqual(code, 0, err)
        self.assertEqual(self._phases(), ["reconcile"])

    def test_another_backup_is_refused(self):
        _set_preference(self.backup, "changed", 1)
        code, _out, err = self._recover(self.backup)
        self.assertEqual(code, 2)
        self.assertIn("recorded after the import", err)

    def test_a_receipt_without_a_catalogue_is_refused(self):
        self._edit(catalogue={})
        code, _out, err = self._recover(self.backup)
        self.assertEqual(code, 2)
        self.assertIn("records no catalogue", err)


@unittest.skipUnless(_HAVE_TOOLS, "needs Calibre, exiftool, qpdf and djvused")
class TestInstalledCalibre(RecoveryCase):
    """The real calibredb seam over a disposable library."""

    def test_real_embed_leaves_calibre_bookkeeping_alone(self):
        config = self.root / "calibre-config"
        config.mkdir()
        self.enterContext(
            mock.patch.dict(os.environ, {"CALIBRE_CONFIG_DIRECTORY": str(config)})
        )
        source = self.root / "source.epub"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("mimetype", "application/epub+zip")
            archive.writestr(
                "META-INF/container.xml",
                '<container version="1.0" '
                'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                '<rootfile full-path="content.opf" '
                'media-type="application/oebps-package+xml"/></rootfiles></container>',
            )
            archive.writestr(
                "content.opf",
                '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" '
                'unique-identifier="id"><metadata '
                'xmlns:dc="http://purl.org/dc/elements/1.1/">'
                '<dc:identifier id="id">test-id</dc:identifier>'
                "<dc:title>Fixture</dc:title><dc:creator>Ada Author</dc:creator>"
                "<dc:language>en</dc:language></metadata><manifest>"
                '<item id="t" href="t.xhtml" media-type="application/xhtml+xml"/>'
                '</manifest><spine><itemref idref="t"/></spine></package>',
            )
            archive.writestr(
                "t.xhtml",
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title>'
                "</head><body><p>Text</p></body></html>",
            )
        subprocess.run(
            ["calibredb", "add", "--with-library", str(self.library), str(source)],
            check=True,
            capture_output=True,
            timeout=120,
        )
        _set_preference(self.db_path, "last_expired_trash_at", 1000.0)
        epub = next(self.library.rglob("*.epub"))
        _seed_pages(self.db_path, epub.stat().st_size)
        self._seed()
        # Bindery and the taxonomy validator are other seams; only
        # reconcile runs for real here.
        from cquarry_cli.intake.common import capture

        def run_reconcile(function, argv):
            if function.__module__.endswith("validate_metadata"):
                return _result()
            return capture(function, argv)

        real_which = shutil.which
        with (
            mock.patch(
                "cquarry_cli.run.shutil.which",
                side_effect=lambda name, *a, **k: (
                    "/bin/bindery" if name == "bindery" else real_which(name, *a, **k)
                ),
            ),
            mock.patch("cquarry_cli.run._run", return_value=_result()),
            mock.patch("cquarry_cli.run.capture", side_effect=run_reconcile),
        ):
            code, _out, err = self._phase3()
        self.assertEqual(code, 0, err)
        entry = self._receipt()["history"][-2]
        self.assertEqual(entry["phase"], "reconcile")
        # calibredb opens a stand-in library, so the real one keeps its clock.
        self.assertNotIn("calibre_bookkeeping", entry)
        with CalibreDB(str(self.db_path)) as db:
            self.assertEqual(acquisition.trash_expiry(db), 1000.0)
        self.assertIn("1", entry["files"])
        with closing(sqlite3.connect(self.db_path)) as con:
            pages = con.execute(
                "SELECT pages, algorithm, format_size, needs_scan FROM books_pages_link WHERE book=1"
            ).fetchone()
        self.assertEqual(pages, (175, 1, epub.stat().st_size, 1))


if __name__ == "__main__":
    unittest.main()
