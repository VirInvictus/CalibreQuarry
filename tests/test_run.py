"""Tests for the acquisition run verbs (`cquarry run phase1/2/3`).

The orchestrators drive external instruments (companion scripts, bindery,
calibredb) through subprocess seams; those seams are mocked here so the
suite exercises each verb's contract — guards, manifest flow, the one-
batch import, the decisions taxonomy, and phase 3's answer-file curation —
against throwaway fixture databases. The exception is TestPhase1Seams,
which pins the two phase-1 seams to their instruments' REAL shapes (the
2026-09-08 sweep found both seams mocked everywhere else, so a phase 1
that crashed on first real contact shipped green).
"""

from copy import deepcopy
import glob
import io
import json
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

from cquarry_cli import manifest
from cquarry_cli.backups import make_backup
from cquarry_cli.cli import main
from cquarry_cli.coverfind import declared_epub_cover
from cquarry_cli.run import (
    _apply_opf,
    _run,
    _bindery_phase1,
    _date_only,
    _drive_stamp,
    _fetch_metadata,
    _repair_is_lossy,
    LOSSY_REPAIR_MARKERS,
    _inventory,
    _precedent_tags,
    _provenance_from_filename,
    _screen_duplicates,
    _stamps_from_embedded,
    _stamps_from_filename,
    _walk,
    approve_manifest,
    run_phase1,
    run_phase2,
    run_phase3,
    sign_manifest,
)

# The phase-2 import fixture rides the shared base (AUTOINCREMENT books
# included) plus the add_book INSERT-path hazards (books_insert_trg
# needing title_sort()/uuid4()) and the #source (normalized enumeration)
# and #audience (multi-valued link) columns the run stamps.
from _fixtures import SCHEMA as _RUN_BASE

# Phase 2's import path needs more than the shared base: the add_book
# INSERT-path hazards (books_insert_trg needing title_sort()/uuid4()) and the
# #source (normalized enumeration)
# plus #audience (multi-valued text) columns the run stamps. `Z-Lib` is
# the renamed enum value (Brandon's spelling, 2026-09-13); the 3.40-era
# "Z-Library" string no longer exists in the enum.
_RUN_SCHEMA = (
    _RUN_BASE
    + """
INSERT INTO library_id (uuid) VALUES (lower(hex(randomblob(16))));
CREATE TRIGGER books_insert_trg AFTER INSERT ON books
BEGIN
    UPDATE books SET sort = title_sort(NEW.title), uuid = uuid4()
    WHERE id = NEW.id;
END;
CREATE TABLE custom_column_10 (id INTEGER PRIMARY KEY, value TEXT UNIQUE);
CREATE TABLE books_custom_column_10_link (book INTEGER, value INTEGER,
    UNIQUE(book, value));
CREATE TABLE custom_column_11 (id INTEGER PRIMARY KEY, value TEXT UNIQUE);
CREATE TABLE books_custom_column_11_link (book INTEGER, value INTEGER,
    UNIQUE(book, value));
INSERT INTO custom_columns (id, label, name, datatype, is_multiple, editable,
    display, normalized) VALUES (10, 'source', 'Source', 'enumeration', 0, 1,
    '{"enum_values": ["Standard Ebooks", "Library Genesis", "Bought EPUB", "Bought physical", "ripped", "Anna''s Archive", "Free", "Gifted", "Other", "Z-Lib"]}', 1);
INSERT INTO custom_columns (id, label, name, datatype, is_multiple, editable,
    display, normalized) VALUES (11, 'audience', 'Audience', 'text', 1, 1, '{}', 1);
"""
)


def _build_library(db_path: str) -> None:
    con = sqlite3.connect(db_path)
    con.executescript(_RUN_SCHEMA)
    # The seeded inserts fire books_insert_trg.
    from cquarry.write import register_udfs

    register_udfs(con)
    con.commit()
    con.close()


class RunCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="cquarry_run_")
        self.library = os.path.join(self.temp_dir, "library")
        self.downloads = os.path.join(self.temp_dir, "downloads")
        os.makedirs(self.library)
        os.makedirs(self.downloads)
        self.db_path = os.path.join(self.library, "metadata.db")
        _build_library(self.db_path)
        # The ebook-meta seam is mocked OFF by default: the fixture files
        # are payload bytes, and a real calibre on PATH would exit 0 with
        # its own filename-derived guess (CI has no calibre at all). The
        # seeding tests opt back in with explicit patching.
        # NOTE: the patch retargets the SHARED shutil module object, so
        # test bodies must not read shutil.which directly; the real
        # which is saved first for environment guards.
        self._real_which = shutil.which
        which = mock.patch("cquarry_cli.run.shutil.which", return_value=None)
        which.start()
        self.addCleanup(which.stop)

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def _make_file(self, name: str, payload: bytes = b"EPUBDATA") -> str:
        path = os.path.join(self.downloads, name)
        with open(path, "wb") as f:
            f.write(payload)
        return path


class TestFilenameStamps(unittest.TestCase):
    def test_author_title_pattern(self):
        stamps = _stamps_from_filename("Ann Leckie - Fifth Head of Data.epub")
        self.assertEqual(stamps["title"], "Fifth Head of Data")
        self.assertEqual(stamps["authors"], ["Ann Leckie"])

    def test_observed_libgen_name_keeps_the_author_first_reading(self):
        # The decided convention (roadmap :902, 2026-09-10): the stamp
        # parser reads "Author - Title", the direction the real corpus
        # uses (libgen.li names, verified in the 09-10 Redwall run).
        # Calibre's import fallback guesses the opposite on purpose;
        # stamp_pdf's preview mirrors Calibre, this parser does not.
        stamps = _stamps_from_filename(
            "Brian Jacques - Mossflower (2012, Random House UK) - libgen.li.epub"
        )
        self.assertEqual(
            stamps["title"], "Mossflower (2012, Random House UK) - libgen.li"
        )
        self.assertEqual(stamps["authors"], ["Brian Jacques"])

    def test_unparseable_falls_back_to_stem(self):
        stamps = _stamps_from_filename("random_download_9812.epub")
        self.assertEqual(stamps["title"], "random_download_9812")
        self.assertEqual(stamps["authors"], [])


class TestProvenanceSeeds(unittest.TestCase):
    """The observed download naming (2026-09-08 and 2026-09-10 runs),
    mapped onto the library's #source vocabulary."""

    def test_the_anna_s_archive_trailer_seeds_anna_s_archive(self):
        # The real 09-10 name, typographic apostrophe and all.
        self.assertEqual(
            _provenance_from_filename(
                "Mattimeo (Redwall #3) -- Brian Jacques - -- Firebird -- "
                "Anna\u2019s Archive.epub"
            ),
            "Anna's Archive",
        )

    def test_z_library_site_naming_seeds_the_z_lib_enum_value(self):
        # The Z-Library enum decision (2026-09-12) as renamed on
        # 2026-09-13: z-lib naming seeds `Z-Lib`, Brandon's entry spelling
        # and the only form the library's #source enum carries now. The
        # 3.40-era "Z-Library" seed failed every phase-2 stamp until the
        # manifest was hand-corrected (the 2026-09-14 run).
        self.assertEqual(
            _provenance_from_filename(
                "How to do things with videogames (Bogost, Ian) "
                "(z-library.sk, 1lib.sk, z-lib.sk).pdf"
            ),
            "Z-Lib",
        )

    def test_welib_mirrors_are_an_explicit_zlib_match(self):
        with mock.patch(
            "cquarry_cli.run_phases.phase1._PROVENANCE_BARE_DEFAULT", "Free"
        ):
            for marker in ("WeLib.org", "WELIB.GL"):
                with self.subTest(marker=marker):
                    self.assertEqual(
                        _provenance_from_filename(f"Title -- ( {marker} ).epub"),
                        "Z-Lib",
                    )
            self.assertEqual(
                _provenance_from_filename("Title (welib.org.uk).epub"), "Free"
            )

    def test_libgen_names_seed_library_genesis(self):
        self.assertEqual(
            _provenance_from_filename(
                "[Redwall Book 2] Brian Jacques - Mossflower "
                "(2012, Random House UK) - libgen.li.epub"
            ),
            "Library Genesis",
        )

    def test_a_bare_name_seeds_z_lib_per_the_standing_ruling(self):
        # The 2026-10-12 standing ruling (issue #23): marker files seed
        # their site, bare names seed Z-Lib; the ruling leaves no None
        # case, so the wave's hand correction becomes a verify.
        self.assertEqual(_provenance_from_filename("Lord Brocktree.epub"), "Z-Lib")


class TestRunPhase1(RunCase):
    def test_inventory_only_prunes_exact_directory_names_under_the_root(self):
        root = Path(self.downloads) / "completed" / "_quarantine" / "batch"
        expected = []
        for name, keep in (
            ("ordinary", True),
            ("completed_books", True),
            ("completed", False),
            ("one/_quarantine", False),
            ("_stamp_backups", False),
        ):
            path = root / name / "Fixture.epub"
            path.parent.mkdir(parents=True)
            path.touch()
            if keep:
                expected.append(str(path))
        self.assertEqual(_inventory(str(root)), sorted(expected))

    def test_bindery_report_uses_inventory_and_restores_original_paths(self):
        book = Path(self._make_file("Fixture.epub", payload=b"original"))
        nested = Path(self.downloads) / "subdir"
        nested.mkdir()
        (nested / book.name).write_bytes(b"another")
        for reserved in ("completed", "_quarantine", "_stamp_backups"):
            folder = nested / reserved
            folder.mkdir()
            (folder / "old.epub").write_bytes(b"old")
        report = Path(self.temp_dir) / "report.json"

        def bindery(directory, *, apply_lossy):
            stage = Path(directory)
            self.assertEqual(
                sorted(str(path.relative_to(stage)) for path in stage.rglob("*.epub")),
                [book.name, f"subdir/{book.name}"],
            )
            staged_book = stage / book.name
            self.assertFalse(staged_book.is_symlink())
            staged_book.write_bytes(b"repaired")
            return {
                "root": directory,
                "books": [
                    {
                        "path": str(staged_book),
                        "status": "clean",
                        "audit": {"path": str(staged_book)},
                        "repair": {"path": str(staged_book), "applied": True},
                    }
                ],
                "decisions_needed": [],
            }

        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", side_effect=bindery),
        ):
            self.assertEqual(
                run_phase1(
                    self.downloads,
                    self.db_path,
                    bindery_report=str(report),
                    apply_lossy=True,
                    quiet=True,
                ),
                0,
            )
        shape = json.loads(report.read_text())
        self.assertEqual(shape["root"], self.downloads)
        (record,) = shape["books"]
        self.assertEqual(record["path"], str(book))
        self.assertEqual(record["audit"]["path"], str(book))
        self.assertEqual(record["repair"]["path"], str(book))
        self.assertEqual(book.read_bytes(), b"repaired")
        self.assertEqual((nested / book.name).read_bytes(), b"another")
        self.assertEqual((nested / "completed" / "old.epub").read_bytes(), b"old")

    def test_bindery_is_skipped_when_only_reserved_children_have_epubs(self):
        self._make_file("Only.pdf")
        completed = Path(self.downloads) / "completed"
        completed.mkdir()
        (completed / "old.epub").write_bytes(b"old")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}) as bindery,
        ):
            self.assertEqual(run_phase1(self.downloads, self.db_path, quiet=True), 0)
            bindery.assert_not_called()
            self.assertEqual(run_phase1(str(completed), self.db_path, quiet=True), 0)
            bindery.assert_called_once()

    def test_a_surrogate_filename_refuses_before_any_work(self):
        # #532: a name the filesystem only spells with surrogate escapes
        # can never seal into a manifest. The sweep refuses naming it,
        # before any stamping, screening, or bindery work.
        (Path(self.downloads) / "bad\udcffname.epub").touch()
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch(
                "cquarry_cli.run._bindery_phase1",
                side_effect=AssertionError("no bindery"),
            ),
        ):
            code = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(code, 2)

    def test_same_day_manifests_reserve_different_names_before_saving(self):
        self._make_file("Fixture.epub")
        meeting = threading.Barrier(2, timeout=10)
        save = manifest.save

        def save_together(man, path):
            meeting.wait()
            save(man, path)

        with (
            mock.patch("cquarry_cli.run._now_stamp", return_value="2026-12-16"),
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
            mock.patch("cquarry_cli.run._stamps_from_embedded", return_value={}),
            mock.patch("cquarry_cli.run.manifest.save", side_effect=save_together),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            tasks = [
                pool.submit(run_phase1, self.downloads, self.db_path, quiet=True)
                for _ in range(2)
            ]
            self.assertEqual([task.result(timeout=15) for task in tasks], [0, 0])
        paths = Path(self.library, ".agents", "manifests").glob("*.json")
        self.assertEqual(
            sorted(path.name for path in paths),
            ["2026-12-16-batch-2.json", "2026-12-16-batch.json"],
        )

    def test_drm_csv_is_outside_downloads_and_cleaned_on_error(self):
        self._make_file("Fixture.epub")
        reports = []

        def interrupted(_command, args):
            path = Path(args[-1])
            reports.append(path)
            path.write_text("partial")
            raise RuntimeError("test interrupted the audit")

        with mock.patch("cquarry_cli.run.capture", side_effect=interrupted):
            with self.assertRaisesRegex(RuntimeError, "interrupted the audit"):
                run_phase1(self.downloads, self.db_path, quiet=True)

        (report,) = reports
        self.assertFalse(report.is_relative_to(self.downloads))
        self.assertFalse(report.exists())

    def test_unverified_pdf_is_not_approved_for_import(self):
        path = self._make_file("Fixture.pdf")
        with (
            mock.patch(
                "cquarry_cli.run._drm_verdicts",
                return_value={path: "UNVERIFIED: qpdf could not read it"},
            ),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
        ):
            self.assertEqual(run_phase1(self.downloads, self.db_path, quiet=True), 0)
        (saved,) = Path(self.library, ".agents", "manifests").glob("*.json")
        man = manifest.load(str(saved))
        self.assertEqual(man["approved_for_import"], [])
        self.assertEqual(man["files"][0]["verdict"], "quarantined")
        self.assertEqual(
            man["quarantines"][0]["reason"], "UNVERIFIED: qpdf could not read it"
        )
        self.assertTrue(Path(path).exists())

    def test_report_target_is_checked_before_inventory_or_writes(self):
        with mock.patch("cquarry_cli.run._walk", return_value=([], [])) as inventory:
            rc = main(
                [
                    "--db",
                    self.db_path,
                    "run",
                    "phase1",
                    self.downloads,
                    "--bindery-report",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        inventory.assert_not_called()

    def test_bindery_report_directory_is_refused_before_inventory(self):
        with (
            mock.patch("cquarry_cli.run._walk") as inventory,
            redirect_stderr(io.StringIO()) as err,
        ):
            rc = main(
                [
                    "--db",
                    self.db_path,
                    "run",
                    "phase1",
                    self.downloads,
                    "--bindery-report",
                    self.temp_dir,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("needs a file path", err.getvalue())
        inventory.assert_not_called()

    def test_bindery_report_creates_parent_directories(self):
        self._make_file("Fixture.epub")
        report = Path(self.temp_dir) / "reports" / "summary.json"
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={"books": []}),
        ):
            self.assertEqual(
                run_phase1(self.downloads, self.db_path, bindery_report=str(report)), 0
            )
        self.assertEqual(json.loads(report.read_text()), {"books": []})

    def test_vets_creates_manifest_quarantines_and_flags(self):
        good = self._make_file("Ann Leckie - Fifth Head of Data.epub")
        bad = self._make_file("locked.pdf")
        dup = self._make_file("already_here.epub")
        with (
            mock.patch(
                "cquarry_cli.run._screen_duplicates",
                return_value={dup},
            ),
            mock.patch(
                "cquarry_cli.run._drm_verdicts",
                return_value={bad: "DRM", good: "CLEAN", dup: "CLEAN"},
            ),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path, quarantine=True)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(bad))  # quarantined away
        self.assertTrue(os.path.isdir(os.path.join(self.downloads, "_quarantine")))
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        paths = {f["path"]: f["verdict"] for f in man["files"]}
        self.assertEqual(paths[good], "approved_for_import")
        self.assertEqual(paths[dup], "duplicate_refused")
        self.assertEqual(paths[bad], "quarantined")  # in files[] AND quarantines
        self.assertEqual(len(man["quarantines"]), 1)
        kinds = [d["kind"] for d in man["decisions_needed"]]
        self.assertIn("duplicate", kinds)
        self.assertIn("manual_repair", kinds)
        self.assertEqual(man["approved_for_import"], [good])
        entry = manifest.file_by_path(man, good)
        self.assertEqual(entry["stamps"]["authors"], ["Ann Leckie"])

    def test_printed_isbns_are_evidence_and_never_a_stamp(self):
        """#578: the manifest notes what a file prints for the review."""
        import zipfile

        def epub(name, text):
            path = self._make_file(name)
            with zipfile.ZipFile(path, "w") as z:
                z.writestr(
                    "META-INF/container.xml",
                    '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                    '<rootfiles><rootfile full-path="c.opf"/></rootfiles></container>',
                )
                z.writestr(
                    "c.opf",
                    '<package xmlns="http://www.idpf.org/2007/opf"><manifest>'
                    '<item id="a" href="copyright.xhtml"/></manifest>'
                    '<spine><itemref idref="a"/></spine></package>',
                )
                z.writestr("copyright.xhtml", f"<html><body>{text}</body></html>")
            return path

        prints = epub(
            "Prints - One.epub",
            "eISBN: 978-0-306-40615-7. 9780140445688 (HBK). "
            "9780000000002 (EBK). 9780000000003 (PBK). 9780061806698 (preorder).",
        )
        silent = epub("Silent - Two.epub", "No number here")
        broken = self._make_file("Broken - Three.epub")
        other = self._make_file("Other - Four.mobi")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            self.assertEqual(run_phase1(self.downloads, self.db_path), 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (name,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, name))
        checks = {
            path: manifest.file_by_path(man, path)["checks"]
            for path in (prints, silent, broken, other)
        }
        self.assertEqual(
            checks[prints]["printed_isbns"],
            [
                {"label": "eISBN", "raw": "978-0-306-40615-7"},
                {"label": "HBK", "raw": "9780140445688"},
                {"label": "EBK", "raw": "9780000000002"},
            ],
        )
        self.assertEqual(checks[silent]["printed_isbns"], [])
        self.assertNotIn("printed_isbns", checks[broken])
        self.assertNotIn("printed_isbns", checks[other])
        self.assertFalse(manifest.file_by_path(man, prints)["stamps"].get("isbn"))

    def test_battery_findings_survive_into_the_manifest(self):
        # Issue #73: the battery entry collapsed check_pdf's findings to
        # a count, so the review pass saw "3" and never the kinds and
        # details behind it. The list rides verbatim now, with the DPI
        # context (avg_dpi, image_px) alongside it.
        pdf = self._make_file("Scan Test - One.pdf")
        findings = [
            {
                "kind": "text_layer",
                "detail": "no text on any sampled page (scan?)",
            },
            {
                "kind": "low_dpi",
                "detail": "area-weighted 72.0 dpi "
                "(below 150: soft or screen-resolution scans)",
            },
        ]
        battery = {
            pdf: {
                "pages": 4,
                "qpdf_check": "clean",
                "findings": findings,
                "avg_dpi": 72.0,
                "image_px": 792,
            }
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={pdf: "CLEAN"}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value=battery),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        entry = manifest.file_by_path(man, pdf)
        batt = entry["checks"]["pdf_battery"]
        self.assertEqual(batt["findings"], findings)
        self.assertEqual(batt["avg_dpi"], 72.0)
        self.assertEqual(batt["image_px"], 792)

    def test_duplicate_of_names_the_library_hit(self):
        # Issue #74: the refusal evidence went into the duplicate
        # decision's detail prose only; the manifest's duplicate_of field
        # stayed null, so nothing machine-readable named the held book.
        dup = self._make_file("already_here.epub")
        refusals = {
            dup: {
                "library": [
                    {"id": 12311, "title": "Already Here", "basis": "isbn"},
                ],
            }
        }

        def fake_screen(files, db_path, notes, refs):
            refs.update(refusals)
            return {dup}

        with (
            mock.patch(
                "cquarry_cli.run._screen_duplicates",
                side_effect=fake_screen,
            ),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={dup: "CLEAN"}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        entry = manifest.file_by_path(man, dup)
        self.assertEqual(entry["verdict"], "duplicate_refused")
        self.assertEqual(entry["duplicate_of"], 12311)

    def test_duplicate_of_names_the_batch_sibling_without_a_library_hit(self):
        # The within-batch refusal class names the sibling file instead:
        # nothing exists in the library yet for an id to point at.
        dup = self._make_file("volume_two.epub")
        sibling = os.path.join(self.downloads, "volume_one.epub")
        refusals = {dup: {"batch": [sibling]}}

        def fake_screen(files, db_path, notes, refs):
            refs.update(refusals)
            return {dup}

        with (
            mock.patch(
                "cquarry_cli.run._screen_duplicates",
                side_effect=fake_screen,
            ),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={dup: "CLEAN"}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        entry = manifest.file_by_path(man, dup)
        self.assertEqual(entry["duplicate_of"], sibling)

    def test_phase1_prints_the_exact_sign_command(self):
        # Issue #74: the summary printed "Manifest: <path>" and a generic
        # sign instruction, but `run sign` demands --manifest; the
        # summary now names the command that actually works.
        good = self._make_file("Ann Leckie - Fifth Head of Data.epub")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={good: "CLEAN"}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = run_phase1(self.downloads, self.db_path)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_name,) = os.listdir(manifests)
        self.assertIn(
            f"cquarry run sign --manifest {os.path.join(manifests, manifest_name)}",
            out.getvalue(),
        )

    def test_phase1_heartbeats_stages_and_files(self):
        # Issue #544: a tee'd run log stayed 0 bytes across the whole
        # 10-15 minute sweep and every progress watcher went blind. The
        # stage banner, the per-file [i/N] lines (stamp intake's
        # convention), and the bindery banner keep the log fed; --quiet
        # suppresses all of it like every other decoration.
        good = self._make_file("Ann Leckie - Fifth Head of Data.epub")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={good: "CLEAN"}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            err = io.StringIO()
            with redirect_stderr(err):
                rc = run_phase1(self.downloads, self.db_path)
        self.assertEqual(rc, 0)
        text = err.getvalue()
        self.assertIn("vetting 1 file(s)", text)
        self.assertIn("[1/1] Ann Leckie - Fifth Head of Data.epub", text)
        self.assertIn("bindery sweep starting", text)

    def test_phase1_quiet_stays_silent(self):
        # The heartbeat is decoration: --quiet suppresses it.
        good = self._make_file("Ann Leckie - Fifth Head of Data.epub")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={good: "CLEAN"}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            err = io.StringIO()
            with redirect_stderr(err):
                rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        self.assertNotIn("[1/1]", err.getvalue())
        self.assertNotIn("bindery sweep starting", err.getvalue())

    def test_sign_command_quotes_a_spaced_library_path(self):
        # Review finding on the #74 fix: the household library lives at
        # "docs/Calibre Library", and an unquoted path in the printed
        # command splits at the space into a stray positional argparse
        # rejects -- the exact failure mode #74 was filed to fix.
        spaced_lib = os.path.join(self.temp_dir, "my library")
        os.makedirs(spaced_lib)
        db_path = os.path.join(spaced_lib, "metadata.db")
        _build_library(db_path)
        good = self._make_file("Ann Leckie - Fifth Head of Data.epub")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={good: "CLEAN"}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = run_phase1(self.downloads, db_path)
        self.assertEqual(rc, 0)
        manifests = os.path.join(spaced_lib, ".agents", "manifests")
        (manifest_name,) = os.listdir(manifests)
        self.assertIn(
            "cquarry run sign --manifest "
            + shlex.quote(os.path.join(manifests, manifest_name)),
            out.getvalue(),
        )

    def test_provenance_seeds_land_in_the_manifest(self):
        # The 09-10 box: the manifest's provenance field was writer-dead,
        # so phase 2's cc6 stamp fell back to a blanket Anna's Archive and
        # phase 3 re-derived provenance from filenames every batch.
        named = self._make_file(
            "Mattimeo (Redwall #3) -- Brian Jacques - -- Firebird -- "
            "Anna\u2019s Archive.epub"
        )
        bare = self._make_file("Lord Brocktree.epub", payload=b"BARE")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        self.assertEqual(
            manifest.file_by_path(man, named)["provenance"], "Anna's Archive"
        )
        # The bare name rides the standing ruling's Z-Lib default, not None.
        self.assertEqual(manifest.file_by_path(man, bare)["provenance"], "Z-Lib")

    def test_benign_and_na_verdicts_never_quarantine(self):
        # The sweep's finding: audit_drm's BENIGN (font obfuscation) and
        # N/A (DJVU) are not locks; quarantining them moved every DJVU in
        # a batch and contradicted phase 1's dry promise.
        epub = self._make_file("font_obf.epub")
        djvu = self._make_file("plain_scan.djvu", payload=b"DJVUDATA")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch(
                "cquarry_cli.run._drm_verdicts",
                return_value={epub: "BENIGN", djvu: "N/A"},
            ),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(os.path.join(self.downloads, "_quarantine")))
        self.assertTrue(os.path.exists(epub))
        self.assertTrue(os.path.exists(djvu))
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        self.assertEqual(man["decisions_needed"], [])
        self.assertEqual(man["quarantines"], [])

    def test_drm_hit_without_the_flag_is_recorded_but_stays(self):
        path = self._make_file("locked.epub")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={path: "DRM"}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(path))  # dry: nothing moved
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        self.assertEqual(man["quarantines"][0]["moved_to"], None)
        self.assertEqual(man["decisions_needed"][0]["kind"], "manual_repair")
        self.assertEqual(man["decisions_needed"][0]["detail"], "DRM: DRM")
        self.assertNotIn(path, man["approved_for_import"])

    def test_drm_residue_verdict_is_not_quarantined(self):
        # Issue #53: an orphaned handler dict (signature present, no
        # /Encrypt in the trailer) is already-decrypted residue, not a
        # lock. audit_drm reports DRM_RESIDUE; the runner records the
        # check and approves the file exactly like BENIGN, never
        # quarantining.
        path = self._make_file("tea.pdf")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch(
                "cquarry_cli.run._drm_verdicts",
                return_value={path: "DRM_RESIDUE"},
            ),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(path))
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        self.assertEqual(man["quarantines"], [])
        entry = manifest.file_by_path(man, path)
        self.assertEqual(entry["checks"]["drm"], "DRM_RESIDUE")
        self.assertEqual(entry["verdict"], "approved_for_import")

    def test_error_verdict_quarantines_like_drm(self):
        # ERROR is the other half of audit_drm's is_problem set: a scan
        # that could not verify gets the same conservative treatment.
        path = self._make_file("unreadable.epub")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={path: "ERROR"}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path, quarantine=True)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(path))
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        self.assertNotEqual(man["quarantines"][0]["moved_to"], None)
        # Its own reason class (issue #15): no "DRM:" prefix on a file
        # whose problem is that it cannot be read at all.
        self.assertEqual(man["decisions_needed"][0]["detail"], "UNREADABLE")

    def test_unreadable_reason_carries_the_audit_detail(self):
        # The live class (issue #15, The Truthful Art): a dead 0-byte
        # download used to surface as "DRM: ERROR" and sent triage looking
        # for encryption in a file that is not a zip. _drm_verdicts now
        # carries the audit's parse failure after the class, the check
        # keeps it, and the quarantine/decision reason reads UNREADABLE.
        path = self._make_file("dead.epub")
        verdict = "ERROR: bad zip: File is not a zip file"
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={path: verdict}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path, quarantine=True)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(path))
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        reason = "UNREADABLE: bad zip: File is not a zip file"
        self.assertEqual(man["quarantines"][0]["reason"], reason)
        self.assertTrue(man["quarantines"][0]["moved_to"])
        self.assertEqual(man["decisions_needed"][0]["detail"], reason)
        (entry,) = man["files"]
        self.assertEqual(entry["checks"]["drm"], verdict)

    def test_same_day_batches_never_overwrite_the_first_manifest(self):
        # THE FINAL AUDIT's HIGH: the fixed {date}-batch.json name let a
        # second same-day batch silently destroy the first batch's durable
        # record (imported ids, decisions) that phase 2 resume and phase 3
        # consume. The newcomer takes a numbered sibling instead.
        def vet():
            with (
                mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
                mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
                mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
                mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
            ):
                return run_phase1(self.downloads, self.db_path, quiet=True)

        first = self._make_file("Ann Leckie - First Book.epub")
        self.assertEqual(vet(), 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (first_manifest,) = os.listdir(manifests)
        with open(os.path.join(manifests, first_manifest), encoding="utf-8") as f:
            first_record = json.load(f)

        os.unlink(first)
        second = self._make_file("Ann Leckie - Second Book.epub")
        self.assertEqual(vet(), 0)
        self.assertEqual(len(os.listdir(manifests)), 2)
        second_manifest = first_manifest[: -len("-batch.json")] + "-batch-2.json"
        self.assertIn(second_manifest, os.listdir(manifests))
        with open(os.path.join(manifests, second_manifest), encoding="utf-8") as f:
            second_record = json.load(f)
        # The first record stands exactly as written; the sibling carries
        # the second batch's file.
        self.assertEqual([p["path"] for p in first_record["files"]], [first])
        self.assertEqual([p["path"] for p in second_record["files"]], [second])

    def test_quarantine_collision_gets_a_sibling_not_a_replacement(self):
        # Two same-named DRM files in different subdirs: the second move
        # used to land on the first and destroy it.
        first = self._make_file("same.epub")
        subdir = os.path.join(self.downloads, "sub")
        os.makedirs(subdir)
        second = os.path.join(subdir, "same.epub")
        with open(second, "wb") as f:
            f.write(b"SECOND")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch(
                "cquarry_cli.run._drm_verdicts",
                return_value={first: "DRM", second: "DRM"},
            ),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path, quarantine=True)
        self.assertEqual(rc, 0)
        quarantine_dir = os.path.join(self.downloads, "_quarantine")
        moved = sorted(os.listdir(quarantine_dir))
        self.assertEqual(moved, ["same-2.epub", "same.epub"])
        for name in moved:
            self.assertTrue(os.path.getsize(os.path.join(quarantine_dir, name)) > 0)

    def test_bindery_gate_accepted_repairs_mirror_into_lossy(self):
        # The 2026-09-14 hole: bindery's apply_lossy decision named books
        # with gate-accepted repairs, and the manifest still wrote
        # {flagged: false, repairs: []} -- the seal bound nothing, so
        # signing consented to repairs it never saw.
        pending = self._make_file("Security in Computing.epub")
        partial = self._make_file("half_stripped.epub")
        untouched = self._make_file("clean_edition.epub")
        shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": pending,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_pagination:3",
                        "fixes": {"stripped_pagination": 3},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                },
                {
                    "path": partial,
                    "repair": {
                        "status": "partial",
                        "summary": "stripped_watermarks:1 dropped_marker:1",
                        "fixes": {"stripped_watermarks": 1, "dropped_marker": 1},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                },
                {"path": untouched, "repair": None},
            ],
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        lossy = manifest.file_by_path(man, pending)["lossy"]
        self.assertTrue(lossy["flagged"])
        self.assertEqual(
            lossy["repairs"],
            [
                {
                    "tool": "bindery",
                    "summary": "stripped_pagination:3",
                    "applied": False,
                    "lossy": True,
                    "markers": {"stripped_pagination": {"count": 3, "lossy": True}},
                }
            ],
        )
        self.assertTrue(manifest.file_by_path(man, partial)["lossy"]["flagged"])
        self.assertFalse(manifest.file_by_path(man, untouched)["lossy"]["flagged"])

    def test_structural_only_repairs_record_but_never_consent_gate(self):
        # The 2026-09-17/19 roadmap box: bindery's gate-accepted STRUCTURAL
        # fixes (alt text, invalid values, NCX sync) used to fire a
        # lossy_consent decision per file and the reviewer signed vacuous
        # consent. They still land in the sealed record (lossy: false on
        # each repair), but nothing flags and no decision is emitted.
        structural = self._make_file("confusable_classic.epub")
        shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": structural,
                    "repair": {
                        "status": "accept",
                        "summary": "add-img-alt:4, strip-invalid-value:2, ncx_uid_synced",
                        "fixes": {"add-img-alt": 4, "strip-invalid-value": 2},
                        "ncx_uid_synced": True,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        entry = manifest.file_by_path(man, structural)
        self.assertFalse(entry["lossy"]["flagged"])
        self.assertEqual(
            entry["lossy"]["repairs"],
            [
                {
                    "tool": "bindery",
                    "summary": "add-img-alt:4, strip-invalid-value:2, ncx_uid_synced",
                    "applied": False,
                    "lossy": False,
                    "markers": {
                        "add-img-alt": {"count": 4, "lossy": False},
                        "strip-invalid-value": {"count": 2, "lossy": False},
                    },
                }
            ],
        )
        self.assertEqual(
            [d for d in man["decisions_needed"] if d["kind"] == "lossy_consent"], []
        )

    def test_mixed_lossy_and_structural_families_name_both_classes(self):
        # Issue #543: batch 54's flagged EPUBs mixed a lossy family with
        # structural repairs (dead_font_faces_stripped +
        # doctype_normalized), and the pre-authorization vocabulary could
        # not see the structural keys at all. Every marker name rides on
        # the record now, with its class, so a pre-authorization binds
        # families by name instead of guessing behind the summary.
        mixed = self._make_file("mixed_families.epub")
        shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": mixed,
                    "repair": {
                        "status": "accept",
                        "summary": ("dead_font_faces_stripped:2, doctype_normalized:1"),
                        "fixes": {
                            "dead_font_faces_stripped": 2,
                            "doctype_normalized": 1,
                        },
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        entry = manifest.file_by_path(man, mixed)
        self.assertTrue(entry["lossy"]["flagged"])
        (record,) = entry["lossy"]["repairs"]
        self.assertEqual(
            record["markers"],
            {
                "dead_font_faces_stripped": {"count": 2, "lossy": True},
                "doctype_normalized": {"count": 1, "lossy": False},
            },
        )

    def test_dead_font_faces_stripped_is_a_lossy_marker(self):
        # Issue #80: bindery 1.2.0's fourth LOSSY strip was missing from
        # the marker set, so a book whose only lossy fix is the dead-font
        # drop never flagged, no consent fired, and phase 2 proceeded
        # without the consent the seal binds. The set now tracks bindery's
        # own _LOSSY_FIX_MARKERS exactly; presentational attrs stay OUT
        # (the recorded mirror-exact ruling: bindery excludes it, its bar
        # is no_worse, not consent).
        self.assertTrue(_repair_is_lossy({"dead_font_faces_stripped": 2}))
        self.assertFalse(_repair_is_lossy({"stripped_presentational_attrs": 1}))
        self.assertFalse(_repair_is_lossy({"add-img-alt": 4}))

    def test_dead_font_only_repair_flags_and_consents(self):
        # The issue's live shape: the book's only fix is the dead-font
        # drop, so the record must flag and the dry mint must emit the
        # consent decision the reviewer resolves.
        path = self._make_file("dead_font_edition.epub")
        shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": path,
                    "repair": {
                        "status": "accept",
                        "summary": "dead_font_faces_stripped:2",
                        "fixes": {"dead_font_faces_stripped": 2},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        entry = manifest.file_by_path(man, path)
        self.assertTrue(entry["lossy"]["flagged"])
        self.assertTrue(
            any(
                d["kind"] == "lossy_consent" and d["file"] == path
                for d in man["decisions_needed"]
            )
        )

    def test_inline_dead_font_faces_stays_structural(self):
        # Issue #423: bindery 1.35.0 added inline_dead_font_faces_stripped
        # under --fix-css-images with lossy=False -- only provably dead
        # @font-face blocks inside inline styles strip, live assets are
        # untouched. It stays OUT of the marker set, keeping the mirror
        # 1-to-1 with bindery's own LOSSY_FIX_MARKERS.
        self.assertFalse(_repair_is_lossy({"inline_dead_font_faces_stripped": 3}))
        self.assertFalse(_repair_is_lossy({"css_image_refs_recovered": 2}))
        self.assertFalse(_repair_is_lossy({"css_missing_images_fixed": 1}))

    def test_bindery_136_repairs_mirror_structural(self):
        # Issue #423's representative counters: the v1.33.0-v1.36.0
        # opt-in repairs are structural upstream, so a book whose fixes
        # carry only them records every repair, flags nothing, and emits
        # no consent decision.
        path = self._make_file("modern_edition.epub")
        shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": path,
                    "repair": {
                        "status": "accept",
                        "summary": (
                            "fix-ncx-structure:1, normalize-media-types:2, "
                            "fix-css-syntax:3, fix-lang-dir:1"
                        ),
                        "fixes": {
                            "fix_ncx_structure": 1,
                            "recover_uid_from_ncx": 1,
                            "normalize_media_types": 2,
                            "fix_ocf_hygiene": 1,
                            "fix_css_syntax": 3,
                            "inline_dead_font_faces_stripped": 4,
                            "fix_lang_dir": 1,
                        },
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        entry = manifest.file_by_path(man, path)
        self.assertFalse(entry["lossy"]["flagged"])
        self.assertEqual(entry["lossy"]["repairs"][0]["lossy"], False)
        self.assertEqual(
            [d for d in man["decisions_needed"] if d["kind"] == "lossy_consent"], []
        )

    def test_lossy_marker_set_matches_bindery_when_importable(self):
        # The 1-to-1 doctrine against bindery's own set, verified where
        # bindery is importable; where it is not, the checkout's
        # _repair_options.py stays the authority.
        try:
            from bindery._repair_options import LOSSY_FIX_MARKERS
        except ImportError:
            self.skipTest("bindery-cli is not importable here")
        self.assertEqual(set(LOSSY_REPAIR_MARKERS), set(LOSSY_FIX_MARKERS))

    def test_bindery_trouble_books_are_never_auto_approved(self):
        # Issue #83: bindery's problem/error rollup (corrupt archive,
        # EMPTY stub, a still-fatal or rejected repair) used to be
        # approved on a bare "see report" check. A trouble book keeps
        # needs_decision and carries a manual_repair decision naming what
        # bindery saw; only clean files flip to approved.
        clean = self._make_file("healthy_edition.epub")
        bad = self._make_file("corrupt_stub.epub", payload=b"EPUBDATA-BAD")
        shape = {
            "apply_lossy": False,
            "books": [
                {"path": clean, "status": "clean", "audit": None, "repair": None},
                {
                    "path": bad,
                    "status": "problem",
                    "audit": {"status": "PARTIAL", "verdicts": {}},
                    "repair": {
                        "status": "partial",
                        "summary": "still fatal",
                        "fixes": {},
                    },
                },
            ],
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        approved = [
            f["path"] for f in man["files"] if f["verdict"] == "approved_for_import"
        ]
        self.assertEqual(approved, [clean])
        decision = next(d for d in man["decisions_needed"] if d.get("file") == bad)
        self.assertEqual(decision["kind"], "manual_repair")
        self.assertIn("bindery flagged", decision["detail"])
        self.assertIn("audit PARTIAL", decision["detail"])

    def test_accepted_repair_with_residual_errors_is_held(self):
        # Issue #222: bindery 1.26.1+ rolls an accepted repair that still
        # leaves validation errors up as a ``problem`` book (bindery PR
        # #152). The vetting gate keeps it out of approved_for_import with
        # a manual_repair decision naming the repair it saw; an older
        # bindery labelled this class ``clean`` and it imported, which is
        # why _BINDERY_MIN_VERSION refuses those binaries outright. The
        # clean and fully repairable paths approve as before.
        healthy = self._make_file("healthy_edition.epub")
        repaired = self._make_file("fully_repaired.edition.epub")
        residual = self._make_file("residual_error.edition.epub")

        def accept(errors_after):
            return {
                "status": "accept",
                "summary": "add-img-alt:2",
                "fixes": {"add-img-alt": 2},
                "applied": False,
                "before": {"fatals": 0, "errors": 3, "warnings": 0},
                "after": {"fatals": 0, "errors": errors_after, "warnings": 0},
            }

        shape = {
            "apply_lossy": False,
            "books": [
                {"path": healthy, "status": "clean", "audit": None, "repair": None},
                {
                    "path": repaired,
                    "status": "clean",
                    "audit": {"status": "PASS", "verdicts": {}},
                    "repair": accept(0),
                },
                {
                    "path": residual,
                    "status": "problem",
                    "audit": {"status": "ERROR", "verdicts": {}},
                    "repair": accept(1),
                },
            ],
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        approved = [
            f["path"] for f in man["files"] if f["verdict"] == "approved_for_import"
        ]
        self.assertEqual(sorted(approved), sorted([healthy, repaired]))
        decision = next(d for d in man["decisions_needed"] if d.get("file") == residual)
        self.assertEqual(decision["kind"], "manual_repair")
        self.assertIn("repair accept", decision["detail"])
        self.assertFalse(
            any(d.get("file") == repaired for d in man["decisions_needed"])
        )

    def test_mixed_repair_flags_and_names_the_lossy_classes(self):
        # One file, both classes: the record carries each repair's class
        # and the decision detail names the lossy ones, so the reviewer
        # can see exactly what consent buys.
        mixed = self._make_file("annotated_edition.epub")
        shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": mixed,
                    "repair": {
                        "status": "accept",
                        "summary": "add-img-alt:2, stripped_watermarks:1",
                        "fixes": {"add-img-alt": 2, "stripped_watermarks": 1},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        entry = manifest.file_by_path(man, mixed)
        self.assertTrue(entry["lossy"]["flagged"])
        # One combined summary per book: the record is classed by its
        # whole string, and it carries the lossy key.
        self.assertEqual(
            [(r["summary"], r["lossy"]) for r in entry["lossy"]["repairs"]],
            [("add-img-alt:2, stripped_watermarks:1", True)],
        )
        (decision,) = [
            d for d in man["decisions_needed"] if d["kind"] == "lossy_consent"
        ]
        self.assertIn("stripped_watermarks:1", decision["detail"])

    def test_lossy_class_comes_from_the_fixes_data_not_the_summary(self):
        # The 2026-09-21 adoption of bindery v0.45.0's structured records:
        # the class is judged by the fixes dict, never by vocabulary in the
        # rendered summary. This summary names no marker string, and under
        # the old substring contract the strip would have consent-gated as
        # structural -- the exact hole the data contract closes.
        terse = self._make_file("quiet_strip.epub")
        shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": terse,
                    "repair": {
                        "status": "accept",
                        "summary": "3 page layers removed",
                        "fixes": {"stripped_pagination": 3},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        entry = manifest.file_by_path(man, terse)
        self.assertTrue(entry["lossy"]["flagged"])
        (decision,) = [
            d for d in man["decisions_needed"] if d["kind"] == "lossy_consent"
        ]
        self.assertIn("3 page layers removed", decision["detail"])

    def test_embedded_metadata_seeds_stamps_over_the_filename_parse(self):
        # The 2026-09-18 seeding box: the file's embedded metadata (the
        # skill's deep-stamp pass wrote it) beats the filename parse;
        # ISBN is never seeded.
        path = self._make_file("Ann Leckie - Fifth Head of Data.epub")
        embedded = {
            "title": "Verified Title",
            "authors": ["Verified Author"],
            "publisher": "Verified Press",
            "pubdate": "2001-05-01T00:00:00+00:00",
            "language": "eng",
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
            mock.patch(
                "cquarry_cli.run.shutil.which", return_value="/usr/bin/ebook-meta"
            ),
            mock.patch("cquarry_cli.run._stamps_from_embedded", return_value=embedded),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        entry = manifest.file_by_path(man, path)
        self.assertEqual(entry["stamps"], embedded)
        self.assertNotIn("isbn", entry["stamps"])
        self.assertEqual(entry["repairs"], [])

    def test_unreadable_embedded_metadata_falls_back_with_a_record(self):
        # A file ebook-meta cannot read still ships: filename seeds plus
        # the failure on the record for the review pass to see.
        path = self._make_file("Ann Leckie - Fifth Head of Data.epub")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
            mock.patch(
                "cquarry_cli.run.shutil.which", return_value="/usr/bin/ebook-meta"
            ),
            mock.patch("cquarry_cli.run._stamps_from_embedded", return_value=None),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        entry = manifest.file_by_path(man, path)
        self.assertEqual(entry["stamps"]["title"], "Fifth Head of Data")
        self.assertEqual(entry["stamps"]["authors"], ["Ann Leckie"])
        self.assertEqual(
            entry["repairs"],
            [
                "ebook-meta could not read embedded metadata; "
                "stamps seeded from the filename"
            ],
        )

    def test_missing_ebook_meta_binary_keeps_the_filename_seeds(self):
        path = self._make_file("Ann Leckie - Fifth Head of Data.epub")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
            mock.patch("cquarry_cli.run.shutil.which", return_value=None),
        ):
            buffer = io.StringIO()
            with redirect_stderr(buffer):
                rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        self.assertIn("ebook-meta not found", buffer.getvalue())
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        entry = manifest.file_by_path(man, path)
        self.assertEqual(entry["stamps"]["title"], "Fifth Head of Data")
        self.assertEqual(entry["repairs"], [])

    def test_apply_lossy_run_records_the_repairs_as_applied(self):
        # --apply-lossy means the strips already happened file-side during
        # phase 1: the manifest's record must say so, or the batch record
        # understates what was done to the books.
        path = self._make_file("stripped_already.epub")
        shape = {
            "apply_lossy": True,
            "books": [
                {
                    "path": path,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_watermarks:1",
                        "fixes": {"stripped_watermarks": 1},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        lossy = manifest.file_by_path(man, path)["lossy"]
        self.assertEqual(lossy["repairs"][0]["applied"], True)

    def test_dry_phase1_emits_lossy_consent_decisions(self):
        # The lossy-pending flow's in-manifest home (roadmap: the double-
        # manifest wrinkle): a read-only phase 1 records a lossy_consent
        # decision per flagged file, so the reviewer can resolve it in
        # the manifest instead of the --apply-lossy re-run minting a
        # second batch file.
        flagged = self._make_file("Security in Computing.epub")
        clean = self._make_file("clean_edition.epub")
        shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": flagged,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_watermarks:1",
                        "fixes": {"stripped_watermarks": 1},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                },
                {"path": clean, "repair": None},
            ],
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        consents = [d for d in man["decisions_needed"] if d["kind"] == "lossy_consent"]
        self.assertEqual([d["file"] for d in consents], [flagged])

    def test_apply_lossy_phase1_emits_no_consent_decisions(self):
        # The consent was carried by the flag itself; the applied record
        # needs no open decision (one would block phase 2 forever).
        path = self._make_file("stripped_already.epub")
        shape = {
            "apply_lossy": True,
            "books": [
                {
                    "path": path,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_watermarks:1",
                        "fixes": {"stripped_watermarks": 1},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
        ):
            rc = run_phase1(self.downloads, self.db_path, apply_lossy=True, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        self.assertEqual(
            [d for d in man["decisions_needed"] if d["kind"] == "lossy_consent"], []
        )

    def test_watermark_refusals_mirror_as_manual_repair_decisions(self):
        # bindery's manual_watermark_repair books used to vanish from the
        # durable record entirely (the 3.43.0 lossy mirror's sibling gap).
        refused = self._make_file("watermarked_edition.epub")
        outside = "/tmp/not-in-this-batch.epub"
        shape = {
            "apply_lossy": False,
            "books": [{"path": refused, "repair": None}],
            "decisions_needed": [
                {
                    "decision": "manual_watermark_repair",
                    "detail": "1 book(s) carry a watermark the strip refused",
                    "books": [refused, outside],
                }
            ],
        }
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        mirrored = [d for d in man["decisions_needed"] if d["kind"] == "manual_repair"]
        # The in-tree book mirrors; a path bindery names that is not in
        # the manifest cannot.
        self.assertEqual([d["file"] for d in mirrored], [refused])
        self.assertIn("watermark", mirrored[0]["detail"])

    def test_inventory_skips_stamp_backups(self):
        # A rerun used to sweep _stamp_backups into the batch as books.
        backups = os.path.join(self.downloads, "_stamp_backups")
        os.makedirs(backups)
        with open(os.path.join(backups, "original.pdf"), "wb") as f:
            f.write(b"ORIGINAL")
        live = self._make_file("real_book.epub")
        self.assertEqual(_inventory(self.downloads), [live])

    def test_inventory_skips_populated_staging_dir(self):
        # Issue #32: a vetting pass over ~/Downloads after staging must not
        # re-inventory the files a signed completed/ mint already covers;
        # the union manifest double-imports in phase 2.
        completed = os.path.join(self.downloads, "completed")
        os.makedirs(completed)
        with open(os.path.join(completed, "staged.epub"), "wb") as f:
            f.write(b"STAGED")
        live = self._make_file("re-source.epub")
        self.assertEqual(_inventory(self.downloads), [live])

    def test_inventory_skips_staging_subtrees(self):
        completed = os.path.join(self.downloads, "completed")
        os.makedirs(os.path.join(completed, "sub"))
        with open(os.path.join(completed, "staged.epub"), "wb") as f:
            f.write(b"STAGED")
        with open(os.path.join(completed, "sub", "nested.epub"), "wb") as f:
            f.write(b"NESTED")
        live = self._make_file("re-source.epub")
        self.assertEqual(_inventory(self.downloads), [live])

    def test_inventory_over_a_staging_root_still_inventories_it(self):
        # Step 5c mints over completed/ itself; the vetted root is never
        # its own staging skip, trailing slash included (abspath rounding).
        completed = os.path.join(self.downloads, "completed")
        os.makedirs(completed)
        staged = os.path.join(completed, "staged.epub")
        with open(staged, "wb") as f:
            f.write(b"STAGED")
        self.assertEqual(_inventory(completed), [staged])
        self.assertEqual(_inventory(completed + os.sep), [staged])

    def test_exclude_dir_drops_every_ebook_under_that_name(self):
        # Issue #230: a homework folder inside the batch root is not a
        # book. The name matches at any depth below the root, and the
        # walk reports what it left out for the verb's summary.
        os.makedirs(os.path.join(self.downloads, "homework", "week3"))
        os.makedirs(os.path.join(self.downloads, "books"))
        dropped = [
            self._make_file("homework/syllabus.pdf"),
            self._make_file("homework/week3/notes.epub"),
        ]
        kept = [
            self._make_file("books/novel.epub"),
            self._make_file("top.epub"),
        ]
        self.assertEqual(_inventory(self.downloads, exclude_dirs=["homework"]), kept)
        self.assertEqual(
            _walk(self.downloads, exclude_dirs=["homework"]), (kept, dropped)
        )
        # Without the exclusion the same tree inventories whole.
        self.assertEqual(_inventory(self.downloads), sorted(kept + dropped))

    def test_exclude_glob_drops_files_by_a_case_insensitive_pattern(self):
        os.makedirs(os.path.join(self.downloads, "subs"))
        dropped = [
            self._make_file("sample-chapter.epub"),
            self._make_file("subs/Sample Chapter.pdf"),
        ]
        (novel,) = [self._make_file("novel.epub")]
        self._make_file("notes.txt")  # not an ebook: in neither list
        self.assertEqual(
            _walk(self.downloads, exclude_globs=["sample*"]), ([novel], sorted(dropped))
        )
        self.assertEqual(
            _inventory(self.downloads, exclude_globs=["*.PDF", "*.epub"]), []
        )

    def test_exclusions_leave_the_reserved_prune_alone(self):
        # A reserved directory is pruned outright, so it is never also
        # counted as an exclusion (the summary lists real omissions only).
        os.makedirs(os.path.join(self.downloads, "homework", "completed"))
        self._make_file("homework/completed/staged.epub")
        (novel,) = [self._make_file("novel.epub")]
        self.assertEqual(
            _walk(self.downloads, exclude_dirs=["homework"]),
            ([novel], []),
        )

    def test_exclusions_do_not_apply_to_a_batch_rooted_in_that_directory(self):
        # The reserved-directory precedent: the vetted root is never its
        # own --exclude-dir, so a batch rooted in the excluded name still
        # vets its files. A glob is about file names, so it still applies.
        homework = os.path.join(self.downloads, "homework")
        os.makedirs(homework)
        book = self._make_file("homework/reader.epub")
        self.assertEqual(_inventory(homework, exclude_dirs=["homework"]), [book])
        self.assertEqual(_inventory(homework, exclude_globs=["reader*"]), [])

    def test_phase1_keeps_excluded_files_out_of_the_manifest_and_lists_them(self):
        # Issue #230: the excluded files never enter the vetting manifest
        # (not as files, not as decisions), and the run names what it left
        # out so a silent gap cannot be mistaken for a clean batch.
        os.makedirs(os.path.join(self.downloads, "homework"))
        kept = self._make_file("novel.epub")
        left_out = [
            self._make_file("homework/syllabus.pdf"),
            self._make_file("sample-chapter.epub"),
        ]

        def vetted(**options):
            with (
                mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
                mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
                mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
                mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
                redirect_stderr(io.StringIO()) as err,
            ):
                rc = run_phase1(
                    self.downloads,
                    self.db_path,
                    exclude_dirs=["homework"],
                    exclude_globs=["sample*"],
                    **options,
                )
            return rc, err.getvalue()

        rc, err = vetted()
        self.assertEqual(rc, 0)
        self.assertIn(
            "Excluded 2 file(s) by --exclude-dir/--exclude: "
            + ", ".join(os.path.relpath(p, self.downloads) for p in sorted(left_out)),
            err,
        )
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        self.assertEqual([f["path"] for f in man["files"]], [kept])
        self.assertEqual(man["decisions_needed"], [])
        # --quiet still omits the excluded files; it only silences the line.
        rc, quiet_err = vetted(quiet=True)
        self.assertEqual(rc, 0)
        self.assertNotIn("Excluded", quiet_err)

    def test_phase1_names_what_it_left_out_when_everything_is_excluded(self):
        # The exclusions can empty the batch: the run still lists what it
        # left out, then the no-ebooks message, and mints no manifest.
        self._make_file("sample-chapter.epub")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}) as bindery,
            redirect_stderr(io.StringIO()) as err,
            redirect_stdout(io.StringIO()) as out,
        ):
            rc = run_phase1(self.downloads, self.db_path, exclude_globs=["sample*"])
        self.assertEqual(rc, 0)
        self.assertIn(
            "Excluded 1 file(s) by --exclude-dir/--exclude: sample-chapter.epub",
            err.getvalue(),
        )
        self.assertIn("No ebook files under", out.getvalue())
        bindery.assert_not_called()
        self.assertFalse(
            os.path.exists(os.path.join(self.library, ".agents", "manifests"))
        )

    def test_exclusion_values_that_can_never_match_are_refused(self):
        # A path, "." or "..", an empty value, or one padded with
        # whitespace would exclude nothing and the run would report zero
        # exclusions; the door refuses the invocation instead.
        self._make_file("novel.epub")
        cases = [
            ({"exclude_dirs": ["sub/homework"]}, "a directory name, not a path"),
            ({"exclude_dirs": ["."]}, "a directory name, not a path"),
            ({"exclude_dirs": [".."]}, "a directory name, not a path"),
            ({"exclude_dirs": [""]}, "an empty or whitespace-padded value"),
            ({"exclude_dirs": [" homework"]}, "' homework'"),
            ({"exclude_globs": ["**/sample*"]}, "no path separator"),
            ({"exclude_globs": ["sub/*.pdf"]}, "'sub/*.pdf'"),
            ({"exclude_globs": ["."]}, "'.'"),
            ({"exclude_globs": [".."]}, "'..'"),
            ({"exclude_globs": [""]}, "no padding whitespace"),
            ({"exclude_globs": ["*.pdf "]}, "'*.pdf '"),
        ]
        for options, message in cases:
            with (
                self.subTest(options=options),
                mock.patch("cquarry_cli.run._walk") as walk,
                redirect_stderr(io.StringIO()) as err,
            ):
                rc = run_phase1(self.downloads, self.db_path, **options)
            self.assertEqual(rc, 2)
            self.assertIn("ERROR: --exclude", err.getvalue())
            self.assertIn(message, err.getvalue())
            self.assertNotIn("Excluded", err.getvalue())
            walk.assert_not_called()
        self.assertFalse(
            os.path.exists(os.path.join(self.library, ".agents", "manifests"))
        )

    def test_manifest_after_staging_covers_top_level_only(self):
        completed = os.path.join(self.downloads, "completed")
        os.makedirs(completed)
        with open(os.path.join(completed, "staged.epub"), "wb") as f:
            f.write(b"STAGED")
        live = self._make_file("new_arrival.epub")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        self.assertEqual(man["approved_for_import"], [live])

    def test_stamp_backups_live_outside_the_tree(self):
        seen = {}
        self._make_file("Ann Leckie - Fifth Head of Data.epub")

        def fake_drive(files, backups):
            seen["backups"] = backups
            return []

        with (
            mock.patch("cquarry_cli.run._drive_stamp", side_effect=fake_drive),
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path, stamp=True)
        self.assertEqual(rc, 0)
        self.assertFalse(seen["backups"].startswith(self.downloads))

    def test_stamp_failure_warns_instead_of_passing_silently(self):
        pdf = self._make_file("Ann Leckie - Fifth Head of Data.pdf", payload=b"PDF")
        proc = mock.Mock(returncode=1, stdout="", stderr="STAMP_FAILED: XMP refuses")
        with mock.patch("cquarry_cli.run.capture", return_value=proc):
            err = io.StringIO()
            with redirect_stderr(err):
                stamped = _drive_stamp([pdf], "/tmp/cq-stamp-test")
        self.assertEqual(stamped, [])
        self.assertIn("STAMP_FAILED", err.getvalue())

    def test_apply_lossy_reaches_the_bindery_slice(self):
        # The sweep: --apply-lossy was accepted and never used.
        self._make_file("Ann Leckie - Fifth Head of Data.epub")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}) as bindery,
        ):
            rc = run_phase1(self.downloads, self.db_path, apply_lossy=True)
        self.assertEqual(rc, 0)
        self.assertTrue(bindery.call_args.kwargs["apply_lossy"])

    def test_missing_directory_exits_two(self):
        rc = run_phase1(os.path.join(self.temp_dir, "nope"), self.db_path)
        self.assertEqual(rc, 2)

    def test_empty_directory_is_clean_zero(self):
        rc = run_phase1(self.downloads, self.db_path)
        self.assertEqual(rc, 0)

    def test_phase1_records_screen_advisories_without_refusing(self):
        # The 2026-09-21 semantics: related containment candidates and
        # multi-volume sets ride out of the screen into the manifest's
        # checks, and never set a verdict. The file stays approved; the
        # review pass judges.
        epub = self._make_file("Luke Gearing - Wages of Sin.epub")
        notes = {
            epub: {
                "related": [{"with": "#3", "title": "Mothership: Wages of Sin"}],
                "volumes": [],
            }
        }

        def fake_screen(files, db, out_notes=None, refusals=None):
            if out_notes is not None:
                out_notes.update(notes)
            return set()

        with (
            mock.patch("cquarry_cli.run._screen_duplicates", side_effect=fake_screen),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={epub: "CLEAN"}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        entry = manifest.file_by_path(man, epub)
        self.assertEqual(entry["verdict"], "approved_for_import")
        self.assertEqual(
            entry["checks"]["related_works"],
            [{"with": "#3", "title": "Mothership: Wages of Sin"}],
        )
        self.assertNotIn("volume_siblings", entry["checks"])

    def test_duplicate_detail_names_the_in_batch_sibling(self):
        # Issue #18's live shape: two files of one edition shared only a
        # mobi-asin, the screen's raw output was exactly right
        # (batch_duplicates set, library_hits empty), and the decision
        # detail still read "matches an existing library book" -- triage
        # queried the library by title and ASIN for a book that was never
        # there. The detail now quotes the split the report carried.
        epub = self._make_file("Rust Author - Rust Title.epub")
        mate = self._make_file("Rust Author - Rust Title (copy).epub", payload=b"COPY")

        def fake_screen(files, db, notes=None, refusals=None):
            if refusals is not None:
                refusals[epub] = {"batch": [mate]}
            return {epub}

        with (
            mock.patch("cquarry_cli.run._screen_duplicates", side_effect=fake_screen),
            mock.patch(
                "cquarry_cli.run._drm_verdicts",
                return_value={epub: "CLEAN", mate: "CLEAN"},
            ),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        (decision,) = [d for d in man["decisions_needed"] if d["kind"] == "duplicate"]
        self.assertEqual(
            decision["detail"],
            f"matches another file in this batch: {os.path.basename(mate)}",
        )

    def test_duplicate_detail_names_the_library_hit_and_the_sibling(self):
        # When both refusal classes fire the detail says which: the held
        # book by id and title, the batch sibling by filename.
        epub = self._make_file("Rust Author - Rust Title.epub")

        def fake_screen(files, db, notes=None, refusals=None):
            if refusals is not None:
                refusals[epub] = {
                    "library": [{"id": 3123, "title": "Rust Title, 3rd Edition"}],
                    "batch": ["/tmp/the-other-copy.epub"],
                }
            return {epub}

        with (
            mock.patch("cquarry_cli.run._screen_duplicates", side_effect=fake_screen),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={epub: "CLEAN"}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path, quiet=True)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        (decision,) = [d for d in man["decisions_needed"] if d["kind"] == "duplicate"]
        self.assertEqual(
            decision["detail"],
            "matches an existing library book: #3123 Rust Title, 3rd Edition; "
            "matches another file in this batch: the-other-copy.epub",
        )

    def test_preempted_lossy_strips_leave_a_record(self):
        # Issue #19's live shape: the vetting pass flagged a lossy repair
        # set (Black Man's Burden, pagination x22) into the first
        # manifest, the step-3 repair sweep then ran `--apply --all`
        # (which includes the lossy strips), and the completed mint's
        # fresh battery read the file clean -- so the lossy_consent
        # decision silently vanished from the signed manifest. The mint
        # now records the preemption on the file's repairs, naming the
        # earlier manifest and the pending strips.
        flagged = self._make_file("Black Mans Burden.epub")
        pending_shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": flagged,
                    "repair": {
                        "status": "accept",
                        "summary": "page_map_stripped, stripped_pagination x22",
                        "fixes": {"stripped_pagination": 22},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }
        clean_shape = {
            "apply_lossy": False,
            "books": [{"path": flagged, "repair": None}],
        }

        def vet(shape):
            with (
                mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
                mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
                mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
                mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
            ):
                return run_phase1(self.downloads, self.db_path, quiet=True)

        self.assertEqual(vet(pending_shape), 0)
        self.assertEqual(vet(clean_shape), 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        names = os.listdir(manifests)
        # Lexical order lies here ("-batch-2.json" < "-batch.json"); the
        # unsuffixed name is the first run.
        first = next(n for n in names if n.endswith("-batch.json"))
        second = next(n for n in names if n != first)
        man = manifest.load(os.path.join(manifests, first))
        entry = manifest.file_by_path(man, flagged)
        self.assertTrue(entry["lossy"]["flagged"])
        self.assertEqual(entry["repairs"], [])
        fresh = manifest.load(os.path.join(manifests, second))
        fresh_entry = manifest.file_by_path(fresh, flagged)
        self.assertFalse(fresh_entry["lossy"]["flagged"])
        (note,) = fresh_entry["repairs"]
        self.assertIn(f"recorded pending in {first}", note)
        self.assertIn("page_map_stripped, stripped_pagination x22", note)
        self.assertIn("applied outside the consent gate", note)
        self.assertEqual(
            [d for d in fresh["decisions_needed"] if d["kind"] == "lossy_consent"],
            [],
        )

    def test_duplicate_detail_falls_back_neutral_without_the_breakdown(self):
        # A refusal whose class breakdown never arrived (a mocked seam, a
        # future shape change) reads a neutral string: neither refusal
        # class may be claimed without the evidence.
        from cquarry_cli.run import _duplicate_detail

        self.assertEqual(
            _duplicate_detail(None),
            "duplicate detected by the screen (class breakdown unavailable)",
        )
        self.assertEqual(
            _duplicate_detail({}),
            "duplicate detected by the screen (class breakdown unavailable)",
        )

    def test_duplicate_detail_quotes_the_match_basis(self):
        # Issue #30: each named match carries the binding evidence the
        # screen reported, so the CQ#28 junk-identifier pair and the
        # seven-volume stamp collapse are diagnosable from the decision
        # alone. A refusal without the basis (a mocked seam) renders
        # exactly as before.
        from cquarry_cli.run import _duplicate_detail

        self.assertEqual(
            _duplicate_detail(
                {
                    "library": [
                        {
                            "id": 3123,
                            "title": "Same Title",
                            "basis": "isbn 9780140445688",
                        }
                    ],
                    "batch": ["/tmp/mate.epub"],
                    "basis": {
                        "/tmp/mate.epub": "title+author, isbn absent on one side"
                    },
                }
            ),
            "matches an existing library book: #3123 Same Title "
            "(matched on isbn 9780140445688); "
            "matches another file in this batch: mate.epub "
            "(title+author, isbn absent on one side)",
        )
        self.assertEqual(
            _duplicate_detail({"batch": ["/tmp/mate.epub"]}),
            "matches another file in this batch: mate.epub",
        )
        self.assertEqual(
            _duplicate_detail({"library": [{"id": 1, "title": "T"}]}),
            "matches an existing library book: #1 T",
        )
        # A basis key naming a path that is not in the batch list is
        # ignored (the map only ever suffixes its own sibling).
        self.assertEqual(
            _duplicate_detail(
                {"batch": ["/tmp/mate.epub"], "basis": {"/tmp/other.epub": "isbn X"}}
            ),
            "matches another file in this batch: mate.epub",
        )

    def test_preempted_note_yields_to_a_consent_path_record(self):
        # A same-day manifest recording the strips as APPLIED means the
        # consent path ran (an --apply-lossy mint, or phase 2 consuming an
        # in-manifest resolution): its own record is the history, and the
        # preemption note would claim a false WHY.
        flagged = self._make_file("Security in Computing.epub")
        pending_shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": flagged,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_watermarks:1",
                        "fixes": {"stripped_watermarks": 1},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }
        clean_shape = {
            "apply_lossy": False,
            "books": [{"path": flagged, "repair": None}],
        }

        def vet(shape):
            with (
                mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
                mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
                mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
                mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
            ):
                return run_phase1(self.downloads, self.db_path, quiet=True)

        self.assertEqual(vet(pending_shape), 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        names = os.listdir(manifests)
        first = next(n for n in names if n.endswith("-batch.json"))
        # The consent drive's own save: the record flips to applied.
        consented = manifest.load(os.path.join(manifests, first))
        for record in manifest.file_by_path(consented, flagged)["lossy"]["repairs"]:
            record["applied"] = True
        manifest.save(consented, os.path.join(manifests, first))
        self.assertEqual(vet(clean_shape), 0)
        names = os.listdir(manifests)
        second = next(n for n in names if n != first)
        fresh = manifest.load(os.path.join(manifests, second))
        self.assertEqual(manifest.file_by_path(fresh, flagged)["repairs"], [])

    def test_preempted_note_needs_a_clean_fresh_read(self):
        # A fresh mint that STILL reads the file lossy-flagged keeps the
        # consent flow: the pending state stands, the decision fires
        # again, and no preemption note contradicts it.
        flagged = self._make_file("Security in Computing.epub")
        pending_shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": flagged,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_watermarks:1",
                        "fixes": {"stripped_watermarks": 1},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }

        def vet(shape):
            with (
                mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
                mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
                mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
                mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
            ):
                return run_phase1(self.downloads, self.db_path, quiet=True)

        self.assertEqual(vet(pending_shape), 0)
        self.assertEqual(vet(pending_shape), 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        names = os.listdir(manifests)
        first = next(n for n in names if n.endswith("-batch.json"))
        second = next(n for n in names if n != first)
        fresh = manifest.load(os.path.join(manifests, second))
        entry = manifest.file_by_path(fresh, flagged)
        self.assertTrue(entry["lossy"]["flagged"])
        self.assertEqual(entry["repairs"], [])
        self.assertEqual(
            len([d for d in fresh["decisions_needed"] if d["kind"] == "lossy_consent"]),
            1,
        )

    def test_preempted_note_needs_a_fresh_battery(self):
        # Without a bindery battery there is no evidence the strips were
        # applied (the file may read clean because the instrument was
        # simply unavailable): the mint claims nothing.
        flagged = self._make_file("Security in Computing.epub")
        pending_shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": flagged,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_watermarks:1",
                        "fixes": {"stripped_watermarks": 1},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }

        def vet(shape):
            with (
                mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
                mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
                mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
                mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
            ):
                return run_phase1(self.downloads, self.db_path, quiet=True)

        self.assertEqual(vet(pending_shape), 0)
        self.assertEqual(vet({}), 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        names = os.listdir(manifests)
        first = next(n for n in names if n.endswith("-batch.json"))
        second = next(n for n in names if n != first)
        fresh = manifest.load(os.path.join(manifests, second))
        entry = manifest.file_by_path(fresh, flagged)
        self.assertFalse(entry["lossy"]["flagged"])
        self.assertEqual(entry["repairs"], [])

    def test_preempted_note_survives_the_staging_move(self):
        # Issue #260, the live batch-38 shape: the deep-stamp wave moves
        # the file between same-day mints (the vetting mint over the
        # downloads tree, the completed mint over completed/), so the
        # mirror's abspath keying missed and the note never fired. The
        # fallback matches the basename across the move, and the note
        # names both paths and its own match basis.
        flagged = self._make_file("Black Mans Burden.epub")
        pending_shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": flagged,
                    "repair": {
                        "status": "accept",
                        "summary": "page_map_stripped, stripped_pagination x22",
                        "fixes": {"stripped_pagination": 22},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }
        completed_dir = os.path.join(self.downloads, "completed")
        os.makedirs(completed_dir)
        staged = os.path.join(completed_dir, "Black Mans Burden.epub")
        clean_shape = {
            "apply_lossy": False,
            "books": [{"path": staged, "repair": None}],
        }

        def vet(root, shape):
            with (
                mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
                mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
                mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
                mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
            ):
                return run_phase1(root, self.db_path, quiet=True)

        self.assertEqual(vet(self.downloads, pending_shape), 0)
        # The pipeline's own step 5b moves the file before the completed
        # mint; the fresh battery reads it clean at the new path.
        os.rename(flagged, staged)
        self.assertEqual(vet(completed_dir, clean_shape), 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        names = os.listdir(manifests)
        # Lexical order lies here ("-batch-2.json" < "-batch.json"); the
        # unsuffixed name is the first run.
        first = next(n for n in names if n.endswith("-batch.json"))
        second = next(n for n in names if n != first)
        fresh = manifest.load(os.path.join(manifests, second))
        fresh_entry = manifest.file_by_path(fresh, staged)
        self.assertFalse(fresh_entry["lossy"]["flagged"])
        (note,) = fresh_entry["repairs"]
        self.assertIn(f"recorded pending in {first}", note)
        self.assertIn("stripped_pagination x22", note)
        self.assertIn("applied outside the consent gate", note)
        self.assertIn(flagged, note)
        self.assertIn(staged, note)
        self.assertIn("matched by basename", note)

    def test_preempted_note_fallback_refuses_an_ambiguous_basename(self):
        # Two same-day pending candidates sharing the basename make the
        # staging fallback a guess: which pending record belongs to the
        # moved file? No note claims either.
        os.makedirs(os.path.join(self.downloads, "a"))
        os.makedirs(os.path.join(self.downloads, "b"))
        one = os.path.join(self.downloads, "a", "Book.epub")
        two = os.path.join(self.downloads, "b", "Book.epub")
        for path in (one, two):
            with open(path, "wb") as f:
                f.write(b"EPUBDATA")
        pending_shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": one,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_watermarks:1",
                        "fixes": {"stripped_watermarks": 1},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                },
                {
                    "path": two,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_pagination:2",
                        "fixes": {"stripped_pagination": 2},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                },
            ],
        }
        completed_dir = os.path.join(self.downloads, "completed")
        os.makedirs(completed_dir)
        staged = os.path.join(completed_dir, "Book.epub")
        clean_shape = {
            "apply_lossy": False,
            "books": [{"path": staged, "repair": None}],
        }

        def vet(root, shape):
            with (
                mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
                mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
                mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
                mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
            ):
                return run_phase1(root, self.db_path, quiet=True)

        self.assertEqual(vet(self.downloads, pending_shape), 0)
        os.rename(one, staged)
        self.assertEqual(vet(completed_dir, clean_shape), 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        names = os.listdir(manifests)
        second = next(n for n in names if not n.endswith("-batch.json"))
        fresh = manifest.load(os.path.join(manifests, second))
        fresh_entry = manifest.file_by_path(fresh, staged)
        self.assertEqual(fresh_entry["repairs"], [])

    def test_preempted_note_fallback_yields_to_a_consented_basename_twin(self):
        # A consented record sharing the basename suppresses the staging
        # fallback too: the clean moved file could be the pending twin or
        # the consented one, and the mirror never guesses.
        os.makedirs(os.path.join(self.downloads, "pending"))
        os.makedirs(os.path.join(self.downloads, "done"))
        pending_one = os.path.join(self.downloads, "pending", "Book.epub")
        consented_one = os.path.join(self.downloads, "done", "Book.epub")
        for path in (pending_one, consented_one):
            with open(path, "wb") as f:
                f.write(b"EPUBDATA")
        pending_shape = {
            "apply_lossy": False,
            "books": [
                {
                    "path": pending_one,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_watermarks:1",
                        "fixes": {"stripped_watermarks": 1},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }
        consented_shape = {
            "apply_lossy": True,
            "books": [
                {
                    "path": consented_one,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_pagination:3",
                        "fixes": {"stripped_pagination": 3},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                    },
                }
            ],
        }
        completed_dir = os.path.join(self.downloads, "completed")
        os.makedirs(completed_dir)
        staged = os.path.join(completed_dir, "Book.epub")
        clean_shape = {
            "apply_lossy": False,
            "books": [{"path": staged, "repair": None}],
        }

        def vet(root, shape, *, apply_lossy=False):
            with (
                mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
                mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
                mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
                mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
            ):
                return run_phase1(
                    root, self.db_path, apply_lossy=apply_lossy, quiet=True
                )

        self.assertEqual(vet(self.downloads, pending_shape), 0)
        self.assertEqual(vet(self.downloads, consented_shape, apply_lossy=True), 0)
        os.rename(pending_one, staged)
        self.assertEqual(vet(completed_dir, clean_shape), 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        names = os.listdir(manifests)
        # This test minted three manifests; the completed pass is the
        # third ("-batch-3.json"), the one whose entry the fallback judged.
        completed_name = next(n for n in names if n.endswith("-batch-3.json"))
        completed = manifest.load(os.path.join(manifests, completed_name))
        fresh_entry = manifest.file_by_path(completed, staged)
        self.assertEqual(fresh_entry["repairs"], [])


class TestPhase1Seams(RunCase):
    """The two phase-1 subprocess seams, against their instruments' real
    contract (the 2026-09-08 sweep's P0: both seams used to be mocked in
    every test, and both crashed on first real contact — the duplicate
    report was read as a dict, and bindery's --json was invoked with no
    value). Mocked here at the subprocess boundary with the real payload
    shapes, plus one run against the actual screen_duplicate.py."""

    def test_stream_run_does_not_capture(self):
        # Issue #544's seam: a streamed child writes straight through to
        # the caller's stdout/stderr (its progress lands in a tee'd log),
        # while the default stays capturing.
        from cquarry_cli import run as run_module

        with mock.patch("cquarry_cli.run.subprocess.run") as sp:
            run_module._run(["bindery", "run"], stream=True)
        self.assertNotIn("capture_output", sp.call_args.kwargs)
        with mock.patch("cquarry_cli.run.subprocess.run") as sp:
            run_module._run(["bindery", "run"])
        self.assertTrue(sp.call_args.kwargs.get("capture_output"))

    def test_run_decodes_non_utf8_tool_output(self):
        # Issue #8's class, run.py's copy: _run spawned check_pdf,
        # bindery, and audit_drm with text=True and no errors=, so any
        # non-UTF-8 byte in their output raised UnicodeDecodeError (a
        # ValueError, outside any seam handler) and killed the phase
        # verb. The decode is lossy-replace now; real subprocess, since
        # the mocked seam tests never exercise the decoder.
        proc = _run(
            [
                sys.executable,
                "-c",
                "import sys; sys.stdout.buffer.write(b'x \\xa0\\xff y')",
            ]
        )
        # The strict-decode crash only exists under a UTF-8 locale (a
        # single-byte codec decodes every byte), so the replacement
        # assertion is locale-gated.
        import locale

        self.assertEqual(proc.returncode, 0)
        if "UTF" in locale.getpreferredencoding(False).upper():
            self.assertIn("\ufffd", proc.stdout)

    def test_screen_duplicates_keeps_only_hit_records(self):
        # screen_duplicate's JSON report is a bare list holding EVERY
        # screened file; only records with hits mean a duplicate.
        hit = self._make_file("Hit Author - Hit Title.epub")
        clean = self._make_file("Clean Author - Clean Title.epub")
        report = [
            {
                "file": hit,
                "title": "Hit Title",
                "authors": ["Hit Author"],
                "isbn": "",
                "library_hits": [{"id": 1, "title": "Hit Title"}],
            },
            {
                "file": clean,
                "title": "Clean Title",
                "authors": ["Clean Author"],
                "isbn": "",
                "library_hits": [],
            },
            {
                "file": "/tmp/batch_mate.epub",
                "title": "Clean Title",
                "authors": ["Clean Author"],
                "isbn": "",
                "library_hits": [],
                "batch_duplicates": [clean],
            },
        ]
        proc = mock.Mock(returncode=0, stdout=json.dumps(report), stderr="")
        with mock.patch("cquarry_cli.run.capture", return_value=proc):
            dups = _screen_duplicates([hit, clean], self.db_path)
        self.assertEqual(dups, {hit, "/tmp/batch_mate.epub"})

    def test_screen_duplicates_skips_the_subprocess_when_nothing_screenable(self):
        with mock.patch("cquarry_cli.run.capture") as run_mock:
            self.assertEqual(_screen_duplicates([], self.db_path), set())
        run_mock.assert_not_called()

    def test_screen_duplicates_raises_on_setup_error(self):
        # rc 2 is screen_duplicate's setup error (unreadable library);
        # silence would approve files the screen never judged.
        proc = mock.Mock(returncode=2, stdout="", stderr="cannot open the library")
        with mock.patch("cquarry_cli.run.capture", return_value=proc):
            with self.assertRaisesRegex(RuntimeError, "screen_duplicate failed"):
                _screen_duplicates([self._make_file("x.epub")], self.db_path)

    def test_screen_duplicates_raises_on_unparseable_report(self):
        proc = mock.Mock(returncode=0, stdout="not json", stderr="")
        with mock.patch("cquarry_cli.run.capture", return_value=proc):
            with self.assertRaisesRegex(RuntimeError, "unreadable"):
                _screen_duplicates([self._make_file("x.epub")], self.db_path)

    def test_screen_duplicates_notes_carry_the_related_basis(self):
        # Issue #48: the title-only lane's evidence rides the advisory
        # notes -- a library descriptor's `basis` and the report's
        # `batch_related_basis` map -- while the older author-gated
        # pairs, which carry no basis, keep their bare {"with", "title"}
        # shape byte-identical.
        hit = self._make_file("based-related.epub")
        clean = self._make_file("bare-related.epub")
        report = [
            {
                "file": hit,
                "title": "Mage: The Awakening Second Edition",
                "authors": ["Chris Allen"],
                "isbn": "",
                "library_hits": [],
                "related_hits": [
                    {
                        "id": 10,
                        "title": "Mage: The Awakening",
                        "authors": ["Kraig Blackwelder"],
                        "formats": ["PDF"],
                        "basis": "title only, authors differ",
                    }
                ],
                "batch_related": ["/tmp/mate.epub"],
                "batch_related_basis": {"/tmp/mate.epub": "title only, authors differ"},
            },
            {
                "file": clean,
                "title": "Wages of Sin",
                "authors": ["Luke Gearing"],
                "isbn": "",
                "library_hits": [],
                "related_hits": [
                    {
                        "id": 3,
                        "title": "Mothership: Wages of Sin",
                        "authors": ["Luke Gearing"],
                        "formats": ["EPUB"],
                    }
                ],
                "batch_related": ["/tmp/other.epub"],
            },
        ]
        proc = mock.Mock(returncode=0, stdout=json.dumps(report), stderr="")
        notes: dict = {}
        with mock.patch("cquarry_cli.run.capture", return_value=proc):
            self.assertEqual(
                _screen_duplicates([hit, clean], self.db_path, notes=notes), set()
            )
        self.assertEqual(
            notes[hit]["related"],
            [
                {
                    "with": "#10",
                    "title": "Mage: The Awakening",
                    "basis": "title only, authors differ",
                },
                {
                    "with": "/tmp/mate.epub",
                    "title": "",
                    "basis": "title only, authors differ",
                },
            ],
        )
        self.assertEqual(
            notes[clean]["related"],
            [
                {"with": "#3", "title": "Mothership: Wages of Sin"},
                {"with": "/tmp/other.epub", "title": ""},
            ],
        )

    def test_screen_duplicates_against_the_real_script(self):
        # Use real embedded metadata; invalid payload bytes are now
        # reported as incomplete rather than guessed from the filename.
        if self._real_which("ebook-meta") is None:
            self.skipTest("needs Calibre's ebook-meta on PATH")
        epub = _write_epub(
            os.path.join(self.downloads, "Seeded Title.epub"),
            "<package xmlns='http://www.idpf.org/2007/opf' version='2.0' "
            "unique-identifier='book-id'>"
            "<metadata xmlns:dc='http://purl.org/dc/elements/1.1/'>"
            "<dc:identifier id='book-id'>urn:uuid:fixture</dc:identifier>"
            "<dc:title>Seeded Title</dc:title>"
            "<dc:creator>Seeded Author</dc:creator>"
            "<dc:language>en</dc:language></metadata>"
            "<manifest><item id='chapter' href='chapter.xhtml' "
            "media-type='application/xhtml+xml'/></manifest>"
            "<spine><itemref idref='chapter'/></spine></package>",
            {
                "OEBPS/chapter.xhtml": (
                    b"<html xmlns='http://www.w3.org/1999/xhtml'>"
                    b"<head><title>Fixture</title></head><body><p>Test</p></body></html>"
                ),
            },
        )
        con = sqlite3.connect(self.db_path)
        from cquarry.write import register_udfs

        register_udfs(con)
        book = con.execute(
            "INSERT INTO books (title) VALUES ('Seeded Title')"
        ).lastrowid
        author = con.execute(
            "INSERT INTO authors (name) VALUES ('Seeded Author')"
        ).lastrowid
        con.execute(
            "INSERT INTO books_authors_link (book, author) VALUES (?, ?)",
            (book, author),
        )
        con.commit()
        con.close()
        refusals: dict = {}
        # This test opts the real executable discovery back in.
        with mock.patch("shutil.which", side_effect=self._real_which):
            self.assertEqual(
                _screen_duplicates([epub], self.db_path, refusals=refusals), {epub}
            )
        # The refusal evidence rides out of the same real run (issue #18):
        # a library hit, described by the descriptor the detail quotes.
        (lib,) = refusals[epub]["library"]
        self.assertEqual(lib["id"], book)
        self.assertIsNone(refusals[epub].get("batch"))

    def test_screen_duplicates_notes_carry_advisories_not_refusals(self):
        # The advisory half of the report: related containment candidates
        # and volume-set siblings reach the notes dict, and a file with
        # ONLY advisories stays out of the refused set.
        hit = self._make_file("Luke Gearing - Wages of Sin.epub")
        report = [
            {
                "file": hit,
                "title": "Wages of Sin",
                "authors": ["Luke Gearing"],
                "isbn": "",
                "library_hits": [],
                "related_hits": [{"id": 3, "title": "Mothership: Wages of Sin"}],
                "batch_volumes": ["/tmp/vault2.epub"],
            },
        ]
        proc = mock.Mock(returncode=1, stdout=json.dumps(report), stderr="")
        notes: dict = {}
        with mock.patch("cquarry_cli.run.capture", return_value=proc):
            dups = _screen_duplicates([hit], self.db_path, notes)
        self.assertEqual(dups, set())
        self.assertEqual(
            notes,
            {
                hit: {
                    "related": [{"with": "#3", "title": "Mothership: Wages of Sin"}],
                    "volumes": [{"with": "/tmp/vault2.epub", "title": ""}],
                }
            },
        )

    def test_screen_duplicates_carries_the_refusal_split(self):
        # Issue #18: the report always carried the two refusal classes;
        # the seam hands them to the runner so the duplicate decision's
        # detail can tell a library hit from the in-batch sibling.
        hit = self._make_file("Hit Author - Hit Title.epub")
        clean = self._make_file("Clean Author - Clean Title.epub")
        report = [
            {
                "file": hit,
                "title": "Hit Title",
                "authors": ["Hit Author"],
                "isbn": "",
                "library_hits": [{"id": 3123, "title": "Hit Title, 3rd Edition"}],
                "batch_duplicates": ["/tmp/batch_mate.epub"],
            },
            {
                "file": clean,
                "title": "Clean Title",
                "authors": ["Clean Author"],
                "isbn": "",
                "library_hits": [],
            },
        ]
        proc = mock.Mock(returncode=1, stdout=json.dumps(report), stderr="")
        refusals: dict = {}
        with mock.patch("cquarry_cli.run.capture", return_value=proc):
            dups = _screen_duplicates([hit, clean], self.db_path, refusals=refusals)
        self.assertEqual(dups, {hit})
        self.assertEqual(
            refusals,
            {
                hit: {
                    "library": [{"id": 3123, "title": "Hit Title, 3rd Edition"}],
                    "batch": ["/tmp/batch_mate.epub"],
                }
            },
        )

    def test_screen_duplicates_carries_the_batch_basis(self):
        # Issue #30: the report's batch_duplicate_basis map rides the
        # refusal evidence out as `basis`, keyed by the sibling path, for
        # the duplicate decision's detail to quote. A report without the
        # map (an older screen) carries no basis key at all.
        hit = self._make_file("Basis Author - Basis Title.epub")
        report = [
            {
                "file": hit,
                "title": "Basis Title",
                "authors": ["Basis Author"],
                "isbn": "",
                "library_hits": [],
                "batch_duplicates": ["/tmp/the-mate.epub"],
                "batch_duplicate_basis": {
                    "/tmp/the-mate.epub": "title+author, isbn absent on one side"
                },
            },
        ]
        proc = mock.Mock(returncode=1, stdout=json.dumps(report), stderr="")
        refusals: dict = {}
        with mock.patch("cquarry_cli.run.capture", return_value=proc):
            dups = _screen_duplicates([hit], self.db_path, refusals=refusals)
        self.assertEqual(dups, {hit})
        self.assertEqual(
            refusals[hit]["basis"],
            {"/tmp/the-mate.epub": "title+author, isbn absent on one side"},
        )

    def test_phase1_hands_the_screen_only_screenable_files(self):
        # The pre-filter is screen_duplicate's own extension set: a djvu
        # inventory never reaches it (its exit-2 "no ebook files" was the
        # djvu-only crash), so the seam runs only when it has work.
        epub = self._make_file("Ann Leckie - Fifth Head of Data.epub")
        djvu = self._make_file("broken_scan.djvu", payload=b"DJVUDATA")
        seen = {}

        def fake_screen(files, db, notes=None, refusals=None):
            seen["files"] = files
            return set()

        with (
            mock.patch("cquarry_cli.run._screen_duplicates", side_effect=fake_screen),
            mock.patch(
                "cquarry_cli.run._drm_verdicts",
                return_value={epub: "clean", djvu: "clean"},
            ),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path)
        self.assertEqual(rc, 0)
        self.assertEqual(seen["files"], [epub])

    def test_djvu_only_directory_runs_clean(self):
        # The regression: a djvu-only tree used to die at the screen seam
        # (AttributeError on the list report, or the script's exit 2).
        scan = self._make_file("broken_scan.djvu", payload=b"DJVUDATA")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={scan: "clean"}),
            mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
        ):
            rc = run_phase1(self.downloads, self.db_path)
        self.assertEqual(rc, 0)
        manifests = os.path.join(self.library, ".agents", "manifests")
        (manifest_path,) = os.listdir(manifests)
        man = manifest.load(os.path.join(manifests, manifest_path))
        self.assertEqual(
            manifest.file_by_path(man, scan)["verdict"], "approved_for_import"
        )

    @staticmethod
    def _bindery_proc(returncode, payload=None, stderr=""):
        def side_effect(cmd, **kw):
            if "--version" in cmd:
                return mock.Mock(returncode=0, stdout="bindery 1.47.8\n", stderr="")
            report = cmd[cmd.index("--json") + 1]
            if payload is not None:
                with open(report, "w", encoding="utf-8") as f:
                    json.dump(payload, f)
            return mock.Mock(returncode=returncode, stdout="prose", stderr=stderr)

        return side_effect

    @staticmethod
    def _version_proc(line):
        return mock.Mock(returncode=0, stdout=line, stderr="")

    _BINDERY_PAYLOAD = {
        "mode": "phase1",
        "root": "/tmp/downloads",
        "apply_lossy": False,
        "summary": {"books": 1, "clean": 0, "problem": 1, "error": 0},
        "decisions_needed": [],
        "books": [{"path": "/tmp/downloads/x.epub", "status": "problem"}],
    }

    # The bindery seam tests pin the entry-point lookup so they exercise
    # the report handling on hosts without a bindery installed (CI); the
    # absent-entry-point degrade has its own test below.
    @staticmethod
    def _has_bindery():
        return mock.patch("shutil.which", return_value="/opt/bindery/bin/bindery")

    def test_bindery_phase1_reads_the_report_file_and_tolerates_trouble(self):
        # Exit 2 is bindery's "trouble found" — the normal outcome over a
        # directory holding any problem book — with the report still
        # written; it must parse, not raise.
        seen = {}
        real_side_effect = self._bindery_proc(2, payload=self._BINDERY_PAYLOAD)

        def side_effect(cmd, **kw):
            if "--version" in cmd:
                return mock.Mock(returncode=0, stdout="bindery 1.47.8\n", stderr="")
            seen["report"] = cmd[cmd.index("--json") + 1]
            return real_side_effect(cmd, **kw)

        with (
            self._has_bindery(),
            mock.patch("cquarry_cli.run._run", side_effect=side_effect),
        ):
            shape = _bindery_phase1(self.downloads, apply_lossy=False)
        self.assertEqual(shape["summary"]["problem"], 1)
        self.assertFalse(os.path.exists(seen["report"]))  # temp file cleaned up
        self.assertNotIn(self.downloads, seen["report"])  # never litter the tree

    def test_bindery_phase1_degrades_on_an_epubless_tree(self):
        # rc 1 over a tree with NO EPUBs is the vacuous slice: no report,
        # and the slice is simply unavailable (the historical shape).
        empty = os.path.join(self.downloads, "_empty")
        os.makedirs(empty, exist_ok=True)
        proc = mock.Mock(returncode=1, stdout="", stderr="no .epub files under root")
        with (
            self._has_bindery(),
            mock.patch(
                "cquarry_cli.run._run",
                side_effect=[self._version_proc("bindery 1.47.8"), proc],
            ),
        ):
            self.assertEqual(_bindery_phase1(empty, apply_lossy=False), {})

    def test_bindery_phase1_raises_when_invocation_fails_with_epubs_present(self):
        # Issue #83: rc 1 also covers a real invocation failure (epubcheck
        # missing, bad args) -- conflating it with the epub-less shape
        # approved every EPUB unvetted. EPUBs present + rc 1 is a hard
        # error naming the stderr, never a silent skip.
        self._make_file("victim.edition.epub")
        proc = mock.Mock(returncode=1, stdout="", stderr="epubcheck: not found")
        with (
            self._has_bindery(),
            mock.patch(
                "cquarry_cli.run._run",
                side_effect=[self._version_proc("bindery 1.47.8"), proc],
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "epubcheck: not found"):
                _bindery_phase1(self.downloads, apply_lossy=False)

    def test_bindery_phase1_raises_when_trouble_writes_no_report(self):
        # The pre-run-slices entry point: argparse rejects `run` with its
        # own exit 2 and no report. The seam names it instead of sailing on.
        proc = mock.Mock(returncode=2, stdout="", stderr="invalid choice: 'run'")
        with (
            self._has_bindery(),
            mock.patch(
                "cquarry_cli.run._run",
                side_effect=[self._version_proc("bindery 1.47.8"), proc],
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "no readable report"):
                _bindery_phase1(self.downloads, apply_lossy=False)

    def test_bindery_phase1_raises_on_unexpected_exit_codes(self):
        proc = mock.Mock(returncode=3, stdout="", stderr="boom")
        with (
            self._has_bindery(),
            mock.patch(
                "cquarry_cli.run._run",
                side_effect=[self._version_proc("bindery 1.47.8"), proc],
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "bindery run phase1 failed"):
                _bindery_phase1(self.downloads, apply_lossy=False)

    def test_bindery_phase1_refuses_a_bindery_below_the_floor(self):
        # The structured fix records, the measured-residual nochange
        # semantics, the accepted-repair residual rollup, the expanded
        # opt-in repair set, and the published lossy vocabulary are a
        # versioned contract, now at bindery-cli 1.47.0 (issue #413 for
        # the 1.26.1 digests; #112 for the 1.3.2 semantics; issue #222 /
        # bindery PR #152: pre-1.9.8 emitted top-level clean on an
        # accepted repair that still left validation errors; #423 pins
        # the v1.33-v1.36 repair set; #543 moves the floor to the 1.47.x
        # vocabulary line). Anything below the floor is a hard error
        # naming the upgrade, never a silent downgrade.
        for stale in ("bindery 1.36.0", "bindery 1.9.8", "bindery 1.3.2"):
            with (
                self.subTest(version=stale),
                self._has_bindery(),
                mock.patch(
                    "cquarry_cli.run._run",
                    return_value=self._version_proc(stale + "\n"),
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "needs 1\\.47\\.0\\+") as ctx:
                    _bindery_phase1(self.downloads, apply_lossy=False)
            self.assertIn("upgrade", str(ctx.exception))

    def test_bindery_phase1_refuses_an_unreadable_version(self):
        with (
            self._has_bindery(),
            mock.patch("cquarry_cli.run._run", return_value=self._version_proc("")),
        ):
            with self.assertRaisesRegex(RuntimeError, "unreadable"):
                _bindery_phase1(self.downloads, apply_lossy=False)

    def test_bindery_phase1_without_the_entry_point_degrades(self):
        with (
            mock.patch("shutil.which", return_value=None),
            mock.patch("cquarry_cli.run._run") as run_mock,
        ):
            self.assertEqual(_bindery_phase1(self.downloads, apply_lossy=False), {})
        run_mock.assert_not_called()


class TestPrecedentTags(RunCase):
    """The phase-3 prompt's tag-by-precedent read: the four-table JOIN
    was promoted to cquarry 1.22 (CalibreDB.precedent_tags, THE FINAL
    AUDIT L2.6); this pins the read end to end through the wrapper."""

    def test_precedent_tags_read_through_cquarry(self):
        con = sqlite3.connect(self.db_path)
        # The books INSERT fires books_insert_trg, which calls Calibre's
        # title_sort()/uuid4() UDFs; the raw connection needs them too.
        from cquarry.write import register_udfs

        register_udfs(con)
        con.executescript(
            """
            INSERT INTO books (id,title) VALUES (10,'Existing'),
                (11,'New Import');
            INSERT INTO authors (id,name) VALUES (10,'Ann Leckie');
            INSERT INTO books_authors_link (book,author) VALUES (10,10),
                (11,10);
            INSERT INTO tags (id,name) VALUES (1,'Fic.SciFi'),(2,'Redwall');
            INSERT INTO books_tags_link (book,tag) VALUES (10,1),(10,2);
            """
        )
        con.commit()
        con.close()
        # Alphabetical: the promoted read orders for stability (the raw
        # JOIN relied on SQLite's arbitrary DISTINCT order).
        self.assertEqual(
            _precedent_tags(self.db_path, ["Ann Leckie"]),
            ["Fic.SciFi", "Redwall"],
        )
        self.assertEqual(_precedent_tags(self.db_path, []), [])
        self.assertEqual(_precedent_tags(self.db_path, ["Nobody, Alice"]), [])


class TestApplyOpfPubdate(RunCase):
    """The 2026-09-16/21 pubdate poison: the downloaded OPF carried the
    edition date at the download run's clock time (42 of 47 books in one
    batch shared the same minute-band), and phase 3 had to normalize every
    one by hand. The apply seam writes date-only precision now."""

    def _book_and_opf(self, date_text):
        con = sqlite3.connect(self.db_path)
        from cquarry.write import register_udfs

        register_udfs(con)
        book_id = con.execute(
            "INSERT INTO books (title) VALUES ('Some Title')"
        ).lastrowid
        con.commit()
        con.close()
        opf = os.path.join(self.temp_dir, "book.opf")
        with open(opf, "w", encoding="utf-8") as f:
            f.write(
                "<?xml version='1.0' encoding='utf-8'?>\n"
                "<package xmlns='http://www.idpf.org/2007/opf' version='2.0'>"
                "<metadata xmlns:dc='http://purl.org/dc/elements/1.1/'>"
                "<dc:title>Some Title</dc:title>"
                f"<dc:date>{date_text}</dc:date>"
                "</metadata></package>"
            )
        return book_id, opf

    def test_date_only_shapes(self):
        # The run clock is stripped; a bare date survives unchanged; exotic
        # input rides through to fail set_pubdate exactly as before.
        self.assertEqual(_date_only("2010-05-25T01:49:00.233821+00:00"), "2010-05-25")
        self.assertEqual(_date_only("2010-05-25"), "2010-05-25")
        self.assertEqual(_date_only("2010"), "2010")

    def test_apply_writes_the_edition_date_without_the_run_clock(self):
        book_id, opf = self._book_and_opf("2010-05-25T01:49:00.233821+00:00")
        self.assertTrue(_apply_opf(book_id, opf, self.db_path))
        con = sqlite3.connect(self.db_path)
        stored = con.execute(
            "SELECT pubdate FROM books WHERE id = ?", (book_id,)
        ).fetchone()[0]
        con.close()
        # cquarry's canonical midnight form: no 01:49 minute-band anywhere.
        self.assertTrue(stored.startswith("2010-05-25 00:00:00"), stored)

    def test_apply_of_a_date_only_opf_is_unchanged(self):
        book_id, opf = self._book_and_opf("2010-05-25")
        self.assertTrue(_apply_opf(book_id, opf, self.db_path))
        con = sqlite3.connect(self.db_path)
        stored = con.execute(
            "SELECT pubdate FROM books WHERE id = ?", (book_id,)
        ).fetchone()[0]
        con.close()
        self.assertTrue(stored.startswith("2010-05-25 00:00:00"), stored)


class TestApplyOpfWritesNoReaderCuratedFields(RunCase):
    """The fetched record's tags and average rating never reach the book
    (issue #26). The 2026-10-04 and 2026-10-15 arrivals carried bare genre
    tags and a machine-set rating; the actual injector was the manual
    passes' own metadata fetch, but the contract is worth pinning: the
    apply seam is field-limited (title/authors/publisher/pubdate/comments/
    identifiers) and structurally ignores everything else a fetched OPF
    carries, so a future seam change cannot start writing reader-curated
    fields silently. Tags belong to phase 3's tagging pass; ratings are
    Brandon-curated, never machine-set."""

    _CONTAMINATED_OPF = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        "<package xmlns='http://www.idpf.org/2007/opf' version='2.0'>"
        "<metadata xmlns:dc='http://purl.org/dc/elements/1.1/'>"
        "<dc:title>Fetched Title</dc:title>"
        "<dc:creator>Ann Leckie</dc:creator>"
        "<dc:subject>Science Fiction</dc:subject>"
        "<dc:subject>Feminism</dc:subject>"
        "<meta name='rating' content='4.0'/>"
        "<dc:date>2005-01-01</dc:date>"
        "</metadata></package>"
    )

    def test_creator_roles_apply_in_both_fetch_modes(self):
        from cquarry.db import CalibreDB

        from cquarry_cli.integrate import _apply_backfill

        for backfill in (False, True):
            for contributors_only in (False, True):
                with self.subTest(
                    backfill=backfill, contributors_only=contributors_only
                ):
                    book_id, opf = self._book_and_opf()
                    self.assertTrue(_apply_opf(book_id, opf, self.db_path))
                    creators = '<dc:creator opf:role="trl">Translator</dc:creator>'
                    creators += '<dc:creator role="edt">Editor</dc:creator>'
                    if not contributors_only:
                        creators += '<dc:creator opf:role="AUT">New Author</dc:creator>'
                        creators += "<dc:creator>Coauthor</dc:creator>"
                    Path(opf).write_text(
                        '<package xmlns="http://www.idpf.org/2007/opf" '
                        'xmlns:opf="http://www.idpf.org/2007/opf">'
                        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                        f"{creators}</metadata></package>",
                        encoding="utf-8",
                    )
                    if backfill:
                        with CalibreDB(self.db_path) as db:
                            plan = {"book": book_id, "fields": ["authors"]}
                            self.assertTrue(_apply_backfill(db, plan, opf), plan)
                    else:
                        self.assertTrue(_apply_opf(book_id, opf, self.db_path))
                    with CalibreDB(self.db_path) as db:
                        self.assertEqual(
                            db.get_book(book_id)["authors"],
                            ["Ann Leckie"]
                            if contributors_only
                            else ["New Author", "Coauthor"],
                        )

    def _book_and_opf(self, curated=False):
        con = sqlite3.connect(self.db_path)
        from cquarry.write import register_udfs

        register_udfs(con)
        book_id = con.execute(
            "INSERT INTO books (title) VALUES ('Imported Title')"
        ).lastrowid
        if curated:
            # Curated state from before the fetch: one human tag, one rating.
            con.executescript(
                f"""
                INSERT INTO tags (id, name) VALUES (1, 'Fic.SciFi');
                INSERT INTO books_tags_link (book, tag) VALUES ({book_id}, 1);
                INSERT INTO ratings (id, rating) VALUES (1, 6);
                INSERT INTO books_ratings_link (book, rating) VALUES ({book_id}, 1);
                """
            )
        con.commit()
        con.close()
        opf = os.path.join(self.temp_dir, "book.opf")
        with open(opf, "w", encoding="utf-8") as f:
            f.write(self._CONTAMINATED_OPF)
        return book_id, opf

    def _tags_and_rating(self, book_id):
        con = sqlite3.connect(self.db_path)
        tags = [
            r[0]
            for r in con.execute(
                "SELECT t.name FROM books_tags_link bt JOIN tags t "
                "ON t.id = bt.tag WHERE bt.book = ?",
                (book_id,),
            )
        ]
        ratings = [
            r[0]
            for r in con.execute(
                "SELECT r.rating FROM books_ratings_link br JOIN ratings r "
                "ON r.id = br.rating WHERE br.book = ?",
                (book_id,),
            )
        ]
        con.close()
        return tags, ratings

    def test_preexisting_curated_tags_and_rating_survive_the_apply(self):
        book_id, opf = self._book_and_opf(curated=True)
        self.assertTrue(_apply_opf(book_id, opf, self.db_path))
        tags, ratings = self._tags_and_rating(book_id)
        # The fetched subjects ('Science Fiction', 'Feminism') and the
        # average rating never land; the curated rows stand untouched.
        self.assertEqual(tags, ["Fic.SciFi"])
        self.assertEqual(ratings, [6])
        # The seam actually ran: the descriptive fields applied.
        con = sqlite3.connect(self.db_path)
        title = con.execute(
            "SELECT title FROM books WHERE id = ?", (book_id,)
        ).fetchone()[0]
        con.close()
        self.assertEqual(title, "Fetched Title")

    def test_no_tags_or_rating_are_added_from_zero(self):
        book_id, opf = self._book_and_opf()
        self.assertTrue(_apply_opf(book_id, opf, self.db_path))
        tags, ratings = self._tags_and_rating(book_id)
        self.assertEqual(tags, [])
        self.assertEqual(ratings, [])


# --- issue #34: the declared-cover extractor and its phase-2 wiring ----

# Magic-byte image fixtures: both sniffs this chain depends on
# (coverfind's tier gate and add_book's sniff-or-raise) read signatures
# only, so no real encoder is needed.
_JPEG = b"\xff\xd8\xff\xe0" + b"jpeg-payload" * 8
_PNG = b"\x89PNG\r\n\x1a\n" + b"png-payload" * 8
_SVG = b"<?xml version='1.0'?><svg xmlns='http://www.w3.org/2000/svg'/>"


def _cover_opf(items: str, meta: str = "") -> str:
    return (
        "<?xml version='1.0'?><package version='2.0' "
        "xmlns='http://www.idpf.org/2007/opf' "
        "xmlns:dc='http://purl.org/dc/elements/1.1/'>"
        f"<metadata>{meta}<dc:title>T</dc:title>"
        "<dc:creator>A</dc:creator></metadata>"
        f"<manifest>{items}</manifest><spine/></package>"
    )


def _write_epub(path: str, opf: str, files: dict[str, bytes]) -> str:
    """A fixture EPUB: mimetype, container.xml, the given OPF and payload
    entries. The OPF always sits at OEBPS/content.opf, so every href in
    the fixtures is exercised against a real OPF-relative resolution."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml",
            "<?xml version='1.0'?><container version='1.0' "
            "xmlns='urn:oasis:names:tc:opendocument:xmlns:container'>"
            "<rootfiles><rootfile full-path='OEBPS/content.opf' "
            "media-type='application/oebps-package+xml'/></rootfiles>"
            "</container>",
        )
        z.writestr("OEBPS/content.opf", opf)
        for name, data in files.items():
            z.writestr(name, data)
    return path


class TestDeclaredEpubCover(unittest.TestCase):
    """The issue-#34 extractor tiers over fixture EPUBs. Preference is
    TIER-ordered, never size-ordered across tiers: a resolving declared
    cover wins over any named-cover image at any size. Only the
    named-cover fallback tier compares sizes, and its name gate is what
    keeps a distributor logo from being catalogued as the art."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="cquarry_cover_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def _epub(self, opf: str, files: dict[str, bytes]) -> str:
        return _write_epub(os.path.join(self.temp_dir, "book.epub"), opf, files)

    def test_epub2_declaration_wins_over_everything(self):
        # All three tiers present, EPUB2-declared smallest: the EPUB3
        # declaration and the larger named cover must both lose.
        opf = _cover_opf(
            "<item id='my-cover' href='images/declared.jpg' "
            "media-type='image/jpeg'/>"
            "<item id='epub3-cover' href='images/epub3.png' "
            "properties='cover-image' media-type='image/png'/>"
            "<item id='thumb' href='images/cover.jpg' "
            "media-type='image/jpeg'/>",
            meta="<meta name='cover' content='my-cover'/>",
        )
        path = self._epub(
            opf,
            {
                "OEBPS/images/declared.jpg": _JPEG,
                "OEBPS/images/epub3.png": _PNG * 20,
                "OEBPS/images/cover.jpg": _JPEG * 30,
            },
        )
        self.assertEqual(declared_epub_cover(path), _JPEG)

    def test_epub3_declaration_when_no_epub2_meta(self):
        # properties is space-separated; cover-image among others counts.
        # The bigger cover-named bystander loses to the declaration.
        opf = _cover_opf(
            "<item id='epub3-cover' href='images/epub3.png' "
            "properties='cover-image thumbnail' media-type='image/png'/>"
            "<item id='other' href='images/cover.jpg' "
            "media-type='image/jpeg'/>"
        )
        path = self._epub(
            opf,
            {
                "OEBPS/images/epub3.png": _PNG,
                "OEBPS/images/cover.jpg": _JPEG * 20,
            },
        )
        self.assertEqual(declared_epub_cover(path), _PNG)

    def test_dangling_epub2_path_falls_through_to_epub3(self):
        # The observed batch shape (issue #34 detail 1): the EPUB2 meta
        # names an item whose file is not in the archive; the EPUB3
        # declaration is real and must be the pick.
        opf = _cover_opf(
            "<item id='gone' href='images/gone.jpg' "
            "media-type='image/jpeg'/>"
            "<item id='epub3-cover' href='images/epub3.png' "
            "properties='cover-image' media-type='image/png'/>",
            meta="<meta name='cover' content='gone'/>",
        )
        path = self._epub(
            opf,
            {"OEBPS/images/epub3.png": _PNG, "OEBPS/images/other.jpg": _JPEG},
        )
        self.assertEqual(declared_epub_cover(path), _PNG)

    def test_declared_svg_falls_through_to_named_cover(self):
        # add_book refuses non-JPEG/PNG cover bytes sniff-or-raise, so a
        # declared SVG is not an extraction result; the named-cover tier
        # takes over, largest first (the thumbnail loses).
        opf = _cover_opf(
            "<item id='my-cover' href='images/cover.svg' media-type='image/svg+xml'/>",
            meta="<meta name='cover' content='my-cover'/>",
        )
        path = self._epub(
            opf,
            {
                "OEBPS/images/cover.svg": _SVG,
                "OEBPS/images/cover.jpg": _JPEG * 10,
                "OEBPS/images/cover_thumb.jpg": _JPEG,
            },
        )
        self.assertEqual(declared_epub_cover(path), _JPEG * 10)

    def test_largest_named_cover_beats_the_unnamed_logo(self):
        # No declarations at all. The largest image in the archive is a
        # distributor logo and must NOT be catalogued; the largest
        # cover-NAMED image is the pick.
        opf = _cover_opf(
            "<item id='logo' href='images/logo.png' media-type='image/png'/>"
        )
        path = self._epub(
            opf,
            {
                "OEBPS/images/logo.png": _PNG * 50,
                "OEBPS/images/cover.png": _PNG,
            },
        )
        self.assertEqual(declared_epub_cover(path), _PNG)

    def test_fallback_takes_the_largest_not_the_first_named(self):
        # Archive order puts the small named cover first; the fallback
        # tier is size-ordered WITHIN itself, so the later, bigger cover
        # wins (a first-named-raster implementation fails this).
        opf = _cover_opf("")
        path = self._epub(
            opf,
            {
                "OEBPS/images/cover_thumb.jpg": _JPEG,
                "OEBPS/images/text/cover.png": _PNG * 12,
            },
        )
        self.assertEqual(declared_epub_cover(path), _PNG * 12)

    def test_no_cover_anywhere_is_none(self):
        opf = _cover_opf(
            "<item id='logo' href='images/logo.png' media-type='image/png'/>"
        )
        path = self._epub(
            opf, {"OEBPS/images/logo.png": _PNG, "OEBPS/chapter1.jpg": _JPEG}
        )
        self.assertIsNone(declared_epub_cover(path))

    def test_percent_encoded_href_and_fragment_resolve(self):
        opf = _cover_opf(
            "<item id='my-cover' href='images/cover%20front.jpg#page=1' "
            "media-type='image/jpeg'/>",
            meta="<meta name='cover' content='my-cover'/>",
        )
        path = self._epub(opf, {"OEBPS/images/cover front.jpg": _JPEG})
        self.assertEqual(declared_epub_cover(path), _JPEG)

    def test_unreadable_sources_are_none(self):
        plain = os.path.join(self.temp_dir, "plain.epub")
        with open(plain, "wb") as f:
            f.write(b"not a zip")
        self.assertIsNone(declared_epub_cover(plain))
        rootless = os.path.join(self.temp_dir, "rootless.epub")
        with zipfile.ZipFile(rootless, "w") as z:
            z.writestr(
                "META-INF/container.xml",
                "<?xml version='1.0'?><container version='1.0' "
                "xmlns='urn:oasis:names:tc:opendocument:xmlns:container'>"
                "<rootfiles/></container>",
            )
        self.assertIsNone(declared_epub_cover(rootless))
        malformed = os.path.join(self.temp_dir, "malformed.epub")
        with zipfile.ZipFile(malformed, "w") as z:
            z.writestr(
                "META-INF/container.xml",
                "<?xml version='1.0'?><container version='1.0' "
                "xmlns='urn:oasis:names:tc:opendocument:xmlns:container'>"
                "<rootfiles><rootfile full-path='OEBPS/content.opf' "
                "media-type='application/oebps-package+xml'/></rootfiles>"
                "</container>",
            )
            z.writestr("OEBPS/content.opf", "<package><metadata>")
        self.assertIsNone(declared_epub_cover(malformed))


class TestRunPhase2(RunCase):
    def _manifest(self, *paths, signed=True):
        man = manifest.new_manifest(self.downloads)
        for path in paths:
            entry = manifest.new_file_entry(path)
            entry["size"] = os.path.getsize(path)
            entry["provenance"] = "Standard Ebooks"
            entry["stamps"] = {
                "title": os.path.splitext(os.path.basename(path))[0],
                "authors": ["Ann Leckie"],
                "isbn": "9780000000000",
            }
            entry["verdict"] = "approved_for_import"
            manifest.add_file(man, entry)
        manifest.approve(man, list(paths))
        if signed:
            manifest.sign(man)
        fd, path = tempfile.mkstemp(prefix="batch-", suffix=".json", dir=self.temp_dir)
        os.close(fd)
        manifest.save(man, path)
        return path

    def _import(self, manifest_path, **kw):
        backup = os.path.join(self.temp_dir, "backups")
        from cquarry_cli import run

        instrument = run._bindery_phase1

        def report_for_stage(directory, *, apply_lossy):
            shape = deepcopy(instrument(directory, apply_lossy=apply_lossy))
            paths = list(Path(directory).glob("*/*.epub"))
            for row in shape.get("books", []):
                if "path" not in row:
                    continue
                old = Path(row["path"])
                matches = [path for path in paths if path.name == old.name]
                if old.is_relative_to(self.downloads) and len(matches) == 1:
                    row["path"] = str(matches[0])
                    if (row.get("repair") or {}).get("applied"):
                        with matches[0].open("ab") as candidate:
                            candidate.write(b"reviewed fixture repair")
            return shape

        with (
            mock.patch("cquarry_cli.run._bindery_phase1", side_effect=report_for_stage),
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry_cli.run._fetch_metadata", return_value="no_result"),
        ):
            rc = run_phase2(manifest_path, self.db_path, backup_dir=backup, **kw)
        return rc, backup

    def test_changed_approved_source_refuses_the_entire_import(self):
        first = self._make_file("First.epub", b"first")
        second = self._make_file("Second.epub", b"second")
        path = self._manifest(first, second)
        Path(second).write_bytes(b"latest")  # Same size as the reviewed bytes.

        with mock.patch("cquarry_cli.run._bindery_phase1") as repair:
            rc, _ = self._import(path, no_download=True)
        self.assertEqual(rc, 2)
        repair.assert_not_called()
        self.assertFalse(Path(path + ".receipt.json").exists())
        with closing(sqlite3.connect(self.db_path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM books").fetchone()[0], 0)
        self.assertEqual(Path(first).read_bytes(), b"first")

    def test_replaced_symlink_cannot_reuse_the_previous_approval(self):
        path = self._make_file("Fixture.epub", b"fixture")
        man_path = self._manifest(path)
        moved = Path(self.downloads) / "older.epub"
        Path(path).rename(moved)
        Path(path).symlink_to(moved)
        self.assertEqual(self._import(man_path, no_download=True)[0], 2)
        self.assertFalse(Path(man_path + ".receipt.json").exists())

    def test_repair_cannot_apply_an_operation_outside_the_review(self):
        source = self._make_file("Fixture.epub", b"fixture")
        man_path = self._lossy_manifest(source, resolved=True)
        unexpected = self._apply_shape(source)
        unexpected["books"][0]["repair"]["summary"] = "different-operation:1"
        with mock.patch("cquarry_cli.run._bindery_phase1", return_value=unexpected):
            self.assertEqual(self._import(man_path, no_download=True)[0], 1)
        self.assertEqual(Path(source).read_bytes(), b"fixture")
        self.assertFalse(Path(man_path + ".receipt.json").exists())

    def test_guards_fire_before_anything_touches_the_library(self):
        path = self._make_file("Fifth Head.epub")
        unsigned = self._manifest(path, signed=False)
        self.assertEqual(self._import(unsigned)[0], 2)
        signed = self._manifest(path)
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=True):
            rc = run_phase2(
                signed, self.db_path, backup_dir=os.path.join(self.temp_dir, "b")
            )
        # Lock-class refusal (exit 1): the run doors used to exit 2 here
        # while set mode exited 1; unified to the recorded discipline
        # (usage problems exit 2, an open Calibre is not a usage problem).
        self.assertEqual(rc, 1)
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            rc = run_phase2(signed, self.db_path, backup_dir=None)
        self.assertEqual(rc, 2)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 0)  # nothing imported by any refused run

    def test_open_decisions_block_the_import(self):
        path = self._make_file("Fifth Head.epub")
        man_path = self._manifest(path)
        man = manifest.load(man_path)
        manifest.add_decision(man, "duplicate", file=path, existing_id=1)
        manifest.save(man, man_path)
        rc, _ = self._import(man_path)
        self.assertEqual(rc, 2)

    def test_duplicate_refusal_is_its_own_resolution(self):
        # Issue #60: a duplicate decision on a file the mint refused is
        # not open work -- the verdict IS the resolution, and the
        # approved list already excludes the file, so the import proceeds
        # with the rest of the batch. The same decision on any other
        # verdict still blocks (the test above: its file verdict is
        # approved_for_import, the fail-closed shape).
        path = self._make_file("Fifth Head.epub")
        man_path = self._manifest(path)
        man = manifest.load(man_path)
        entry = manifest.file_by_path(man, path)
        entry["verdict"] = "duplicate_refused"
        man["approved_for_import"] = []
        manifest.add_decision(man, "duplicate", file=path, existing_id=1)
        manifest.save(man, man_path)
        rc, _ = self._import(man_path)
        self.assertEqual(rc, 0)

    def _lossy_manifest(self, *paths, resolved=False):
        """A signed manifest with one lossy-flagged file and its
        lossy_consent decision (resolved in-manifest on request)."""
        man_path = self._manifest(*paths)
        man = manifest.load(man_path)
        for p in paths:
            entry = manifest.file_by_path(man, p)
            entry["lossy"]["flagged"] = True
            entry["lossy"]["repairs"].append(
                {
                    "tool": "bindery",
                    "summary": "stripped_watermarks:1",
                    "applied": False,
                }
            )
            decision = manifest.add_decision(
                man, "lossy_consent", file=p, detail="pending consent"
            )
            if resolved:
                decision["resolution"] = "apply"
        manifest.save(man, man_path)
        return man_path

    _APPLY_SHAPE = {
        "apply_lossy": True,
        "books": [],  # filled per test; the paths differ per fixture
    }

    def _apply_shape(self, *paths):
        # `applied` is bindery 1.3.0's per-book record of what the re-drive
        # actually wrote (issue #84's refuse gate reads it).
        return {
            "apply_lossy": True,
            "books": [
                {
                    "path": p,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_watermarks:1",
                        "applied": True,
                    },
                }
                for p in paths
            ],
        }

    def test_unresolved_lossy_consent_blocks_the_import(self):
        path = self._make_file("Security in Computing.epub")
        man_path = self._lossy_manifest(path)
        rc, _ = self._import(man_path)
        self.assertEqual(rc, 2)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 0)

    def test_resolved_lossy_consent_applies_then_imports(self):
        # The double-manifest wrinkle's fix: resolution "apply" in the
        # manifest replaces the --apply-lossy phase-1 re-run; phase 2
        # drives the strips itself, flips the lossy records to applied,
        # consumes the decisions, and imports the repaired files.
        path = self._make_file("Security in Computing.epub")
        man_path = self._lossy_manifest(path, resolved=True)
        with mock.patch(
            "cquarry_cli.run._bindery_phase1",
            return_value=self._apply_shape(path),
        ) as bindery:
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 0)
        self.assertTrue(bindery.call_args.kwargs["apply_lossy"])
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 1)
        man = manifest.load(man_path)
        self.assertEqual(
            [d for d in man["decisions_needed"] if d["kind"] == "lossy_consent"], []
        )
        self.assertTrue(
            manifest.file_by_path(man, path)["lossy"]["repairs"][0]["applied"]
        )

    def test_clean_lossy_re_drive_resumes_after_database_failure(self):
        for repair in (None, {"status": "nochange", "applied": False}):
            with self.subTest(repair=repair):
                variant = "without repair" if repair is None else "with nochange"
                path = self._make_file(
                    f"Already clean {variant}.epub", variant.encode()
                )
                man_path = self._lossy_manifest(path, resolved=True)
                shape = {
                    "apply_lossy": True,
                    "books": [
                        {"path": path, "status": "clean", "repair": repair},
                    ],
                }
                with (
                    mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
                    mock.patch(
                        "cquarry.write.WritableCalibreDB.add_book",
                        side_effect=sqlite3.OperationalError("fixture lock"),
                    ),
                ):
                    self.assertEqual(self._import(man_path)[0], 1)
                man = manifest.load(man_path)
                self.assertFalse(
                    manifest.file_by_path(man, path)["lossy"]["repairs"][0]["applied"]
                )
                self.assertTrue(
                    any(d["kind"] == "lossy_consent" for d in man["decisions_needed"])
                )
                with mock.patch(
                    "cquarry_cli.run._bindery_phase1", return_value=shape
                ) as bindery:
                    self.assertEqual(self._import(man_path)[0], 0)
                    bindery.assert_called_once()

    def test_partial_lossy_consent_refused_before_anything_runs(self):
        # Consent is all-or-nothing: bindery's re-drive applies every
        # gate-accepted repair in the tree, so resolving one of two
        # flagged files would silently outpace the consent.
        first = self._make_file("Security in Computing.epub")
        second = self._make_file("watermarked_edition.epub")
        man_path = self._lossy_manifest(first, second)
        man = manifest.load(man_path)
        next(
            d
            for d in man["decisions_needed"]
            if d["kind"] == "lossy_consent" and d["file"] == first
        )["resolution"] = "apply"
        manifest.save(man, man_path)
        with mock.patch("cquarry_cli.run._bindery_phase1") as bindery:
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 2)
        bindery.assert_not_called()
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 0)

    def test_failed_consent_apply_leaves_the_library_unwritten(self):
        # The re-drive's report is the proof: a book bindery could not
        # strip fails the verb BEFORE the import batch opens.
        path = self._make_file("Security in Computing.epub")
        man_path = self._lossy_manifest(path, resolved=True)
        shape = {
            "apply_lossy": True,
            "books": [{"path": path, "repair": None}],
        }
        with mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape):
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 1)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 0)

    def test_unapplied_partial_repairs_refuse_record_and_stay_unimported(self):
        # Issue #84: the re-drive refused on status alone, so bindery's
        # never-applied still-fatal partial stamped applied=True into the
        # records and imported the unrepaired EPUB; and the failure
        # returned WITHOUT saving, so the retry's nochange reports
        # deadlocked the batch forever. Now the unapplied book lands a
        # durable manual_repair decision, nothing imports, and the record
        # stays honest.
        path = self._make_file("still_fatal.epub")
        man_path = self._lossy_manifest(path, resolved=True)
        shape = {
            "apply_lossy": True,
            "books": [
                {
                    "path": path,
                    "repair": {
                        "status": "partial",
                        "summary": "still fatal after repair",
                        "applied": False,
                    },
                }
            ],
        }
        with mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape):
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 1)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 0)
        man = manifest.load(man_path)
        decision = next(
            d
            for d in man["decisions_needed"]
            if d["kind"] == "manual_repair" and d.get("file") == path
        )
        self.assertIn("did not match the reviewed repair", decision["detail"])
        # The record stays honest: nothing stamped the unapplied strip.
        self.assertFalse(
            manifest.file_by_path(man, path)["lossy"]["repairs"][0]["applied"]
        )

    def test_redrive_imports_reported_candidate_under_a_symlinked_tmpdir(self):
        path = self._make_file("fixture.epub")
        man_path = self._lossy_manifest(path, resolved=True)
        tmp_root = Path(self.temp_dir) / "real-temp"
        tmp_root.mkdir()
        tmp_link = Path(self.temp_dir) / "linked-temp"
        tmp_link.symlink_to(tmp_root)

        def bindery(stage, *, apply_lossy):
            self.assertTrue(apply_lossy)
            (candidate,) = Path(stage).glob("*/*.epub")
            candidate.write_bytes(b"Repaired EPUB fixture")
            return self._apply_shape(str(candidate.resolve()))

        with (
            mock.patch.object(tempfile, "tempdir", str(tmp_link)),
            mock.patch("cquarry_cli.run._bindery_phase1", side_effect=bindery),
        ):
            rc, _ = self._import(man_path, no_download=True)
        self.assertEqual(rc, 0)
        entry = manifest.file_by_path(manifest.load(man_path), path)
        self.assertIsNotNone(entry["import"]["imported_id"])
        self.assertTrue(entry["lossy"]["repairs"][0]["applied"])
        self.assertEqual(Path(path).read_bytes(), b"EPUBDATA")
        from cquarry.db import CalibreDB

        with CalibreDB(self.db_path) as db:
            installed = Path(db.get_format_path(entry["import"]["imported_id"], "EPUB"))
            self.assertEqual(installed.read_bytes(), b"Repaired EPUB fixture")

    def test_pending_structural_repairs_trigger_the_re_drive(self):
        # Issue #97: bindery 1.3.0's gate-accepted NON-lossy repairs need
        # no consent, but phase 1 is read-only, so phase 2 owns the
        # application. The old trigger keyed only on lossy consent, and a
        # wave with only structural repairs imported unrepaired EPUBs.
        path = self._make_file("structural_only.epub")
        man_path = self._manifest(path)
        man = manifest.load(man_path)
        entry = manifest.file_by_path(man, path)
        entry["lossy"]["repairs"].append(
            {
                "tool": "bindery",
                "summary": "add-img-alt:4",
                "applied": False,
                "lossy": False,
            }
        )
        manifest.save(man, man_path)
        shape = self._apply_shape(path)
        shape["books"][0]["repair"]["summary"] = "add-img-alt:4"
        with mock.patch(
            "cquarry_cli.run._bindery_phase1", return_value=shape
        ) as bindery:
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 0)
        self.assertTrue(bindery.call_args.kwargs["apply_lossy"])
        man = manifest.load(man_path)
        self.assertTrue(
            manifest.file_by_path(man, path)["lossy"]["repairs"][0]["applied"]
        )
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 1)

    def test_nochange_re_drive_report_satisfies_a_preempted_record(self):
        # The #19 preemption class riding the #97 trigger: a same-day
        # sweep already applied the repairs (the record says applied=false,
        # the file is clean), so the re-drive reads the book CLEAN with an
        # explicit nochange -- satisfied, not refused -- and the
        # retry-after-a-sibling-failure shape lands here too.
        path = self._make_file("preempted_edition.epub")
        man_path = self._manifest(path)
        man = manifest.load(man_path)
        entry = manifest.file_by_path(man, path)
        entry["lossy"]["repairs"].append(
            {
                "tool": "bindery",
                "summary": "add-img-alt:4",
                "applied": False,
                "lossy": False,
            }
        )
        manifest.save(man, man_path)
        shape = {
            "apply_lossy": True,
            "books": [
                {
                    "path": path,
                    "status": "clean",
                    "repair": {
                        "status": "nochange",
                        "summary": "",
                        "applied": False,
                    },
                }
            ],
        }
        with mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape):
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 1)

    def test_problem_nochange_with_measured_residuals_refuses_flip_gate(self):
        # Issue #112 (bindery #62, v1.3.2): a nochange book carrying
        # measured epubcheck residual errors/fatals reclassifies its
        # top-level status to "problem". The flip gate checks
        # status == "clean" before accepting nochange, so the residual
        # book refuses into manual_repair instead of silently importing.
        path = self._make_file("residual_nochange.epub")
        man_path = self._lossy_manifest(path, resolved=True)
        shape = {
            "apply_lossy": True,
            "books": [
                {
                    "path": path,
                    "status": "problem",
                    "repair": {
                        "status": "nochange",
                        "summary": "",
                        "applied": False,
                        "before": {"fatals": 0, "errors": 2, "warnings": 0},
                        "after": {"fatals": 0, "errors": 2, "warnings": 0},
                    },
                }
            ],
        }
        with (
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
            redirect_stderr(io.StringIO()) as err,
        ):
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 1)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 0)
        man = manifest.load(man_path)
        decision = next(
            d
            for d in man["decisions_needed"]
            if d["kind"] == "manual_repair" and d.get("file") == path
        )
        self.assertIn("repair nochange with measured errors", decision["detail"])
        self.assertIn("repair nochange with measured errors", err.getvalue())
        self.assertFalse(
            manifest.file_by_path(man, path)["lossy"]["repairs"][0]["applied"]
        )

    def test_nochange_residuals_and_unapplied_repairs_are_named_apart(self):
        # One batch, both classes: each failure carries its own manual
        # repair decision, and the stderr line counts only the
        # nochange-with-measured-errors files.
        residual = self._make_file("residual_nochange.epub")
        fatal = self._make_file("still_fatal.epub")
        man_path = self._lossy_manifest(residual, fatal, resolved=True)
        shape = {
            "apply_lossy": True,
            "books": [
                {
                    "path": residual,
                    "status": "problem",
                    "repair": {
                        "status": "nochange",
                        "summary": "",
                        "applied": False,
                        "before": {"fatals": 0, "errors": 2, "warnings": 0},
                        "after": {"fatals": 0, "errors": 2, "warnings": 0},
                    },
                },
                {
                    "path": fatal,
                    "status": "problem",
                    "repair": {
                        "status": "partial",
                        "summary": "still fatal after repair",
                        "applied": False,
                    },
                },
            ],
        }
        with (
            mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape),
            redirect_stderr(io.StringIO()) as err,
        ):
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 1)
        man = manifest.load(man_path)
        details = {
            d["file"]: d["detail"]
            for d in man["decisions_needed"]
            if d["kind"] == "manual_repair"
        }
        self.assertEqual(set(details), {residual, fatal})
        self.assertIn("repair nochange with measured errors", details[residual])
        self.assertIn("did not match the reviewed repair", details[fatal])
        self.assertIn(Path(residual).name, err.getvalue())
        self.assertIn(Path(fatal).name, err.getvalue())

    def test_hand_fixed_file_reads_clean_and_satisfies_the_flip_pass(self):
        # The reviewer's (b) shape: the failed decision's own advice is
        # "fix the file by hand" -- when the hand-fix lands epubcheck-
        # clean, the re-drive answers no repair record at all (bindery's
        # sweep skips a 0/0/0 book) with a clean rollup, and that must
        # SATISFY the pass, not refuse forever.
        path = self._make_file("hand_fixed.edition.epub")
        man_path = self._manifest(path)
        man = manifest.load(man_path)
        entry = manifest.file_by_path(man, path)
        entry["lossy"]["repairs"].append(
            {
                "tool": "bindery",
                "summary": "add-img-alt:4",
                "applied": False,
                "lossy": False,
            }
        )
        manifest.save(man, man_path)
        shape = {
            "apply_lossy": True,
            "books": [
                {
                    "path": path,
                    "status": "clean",
                    "audit": None,
                    "repair": None,
                }
            ],
        }
        with mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape):
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 1)

    def test_equal_verdict_refuses_a_consented_strip_that_never_landed(self):
        # The reviewer's (a) shape: bindery's equal branch SKIPS the apply
        # (its bar said no change was warranted -- the dead-font strip has
        # no no_worse promotion), so equal is NOT satisfaction: the
        # consented strip never landed and the file may not import on a
        # silently unconsumed consent.
        path = self._make_file("equal_bar.edition.epub")
        man_path = self._manifest(path)
        man = manifest.load(man_path)
        entry = manifest.file_by_path(man, path)
        entry["lossy"]["repairs"].append(
            {
                "tool": "bindery",
                "summary": "dead_font_faces_stripped:2",
                "applied": False,
                "lossy": False,
            }
        )
        manifest.save(man, man_path)
        shape = {
            "apply_lossy": True,
            "books": [
                {
                    "path": path,
                    "status": "clean",
                    "repair": {
                        "status": "equal",
                        "summary": "",
                        "applied": False,
                    },
                }
            ],
        }
        with mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape):
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 1)
        man = manifest.load(man_path)
        self.assertTrue(
            any(
                d["kind"] == "manual_repair" and d.get("file") == path
                for d in man["decisions_needed"]
            )
        )

    def test_consent_re_drive_flips_structural_records_too(self):
        # The narrowed consent gates only lossy-flagged files, but
        # bindery's re-drive applies EVERY recorded repair; walking only
        # the flagged files left a structural record at applied=false,
        # lying about the file on disk.
        lossy_path = self._make_file("watermarked_edition.epub")
        # A distinct payload: cquarry refuses a byte-identical re-import,
        # and both fixture files are approved in one manifest.
        structural_path = self._make_file(
            "confusable_classic.epub", payload=b"EPUBDATA-STRUCTURAL"
        )
        man_path = self._manifest(lossy_path, structural_path)
        man = manifest.load(man_path)
        lossy_entry = manifest.file_by_path(man, lossy_path)
        lossy_entry["lossy"]["flagged"] = True
        lossy_entry["lossy"]["repairs"].append(
            {
                "tool": "bindery",
                "summary": "stripped_watermarks:1",
                "applied": False,
                "lossy": True,
            }
        )
        decision = manifest.add_decision(
            man, "lossy_consent", file=lossy_path, detail="pending consent"
        )
        decision["resolution"] = "apply"
        entry = manifest.file_by_path(man, structural_path)
        entry["lossy"]["repairs"].append(
            {
                "tool": "bindery",
                "summary": "add-img-alt:4, ncx_uid_synced",
                "applied": False,
                "lossy": False,
            }
        )
        manifest.save(man, man_path)
        shape = {
            "apply_lossy": True,
            "books": [
                {
                    "path": lossy_path,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_watermarks:1",
                        "fixes": {"stripped_watermarks": 1},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                        "applied": True,
                    },
                },
                {
                    "path": structural_path,
                    "repair": {
                        "status": "accept",
                        "summary": "add-img-alt:4, ncx_uid_synced",
                        "fixes": {"add-img-alt": 4},
                        "ncx_uid_synced": True,
                        "watermark_refusals": 0,
                        "applied": True,
                    },
                },
            ],
        }
        with mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape):
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 2)
        man = manifest.load(man_path)
        self.assertTrue(
            manifest.file_by_path(man, structural_path)["lossy"]["repairs"][0][
                "applied"
            ]
        )
        self.assertTrue(
            manifest.file_by_path(man, lossy_path)["lossy"]["repairs"][0]["applied"]
        )

    def test_consent_re_drive_refuses_when_a_structural_repair_fails(self):
        # The refuse pass walks every recorded repair, not just the
        # consented lossy ones: a file the re-drive can no longer repair
        # fails the verb before the import opens. The lossy book applies
        # cleanly (applied: true, the 1.3.0 record) while the structural
        # one answers nothing -- the per-file discrimination the gate is
        # for.
        lossy_path = self._make_file("watermarked_edition.epub")
        structural_path = self._make_file("confusable_classic.epub")
        man_path = self._manifest(lossy_path, structural_path)
        man = manifest.load(man_path)
        lossy_entry = manifest.file_by_path(man, lossy_path)
        lossy_entry["lossy"]["flagged"] = True
        lossy_entry["lossy"]["repairs"].append(
            {
                "tool": "bindery",
                "summary": "stripped_watermarks:1",
                "applied": False,
                "lossy": True,
            }
        )
        decision = manifest.add_decision(
            man, "lossy_consent", file=lossy_path, detail="pending consent"
        )
        decision["resolution"] = "apply"
        entry = manifest.file_by_path(man, structural_path)
        entry["lossy"]["repairs"].append(
            {
                "tool": "bindery",
                "summary": "add-img-alt:4",
                "applied": False,
                "lossy": False,
            }
        )
        manifest.save(man, man_path)
        shape = {
            "apply_lossy": True,
            "books": [
                {
                    "path": lossy_path,
                    "repair": {
                        "status": "accept",
                        "summary": "stripped_watermarks:1",
                        "fixes": {"stripped_watermarks": 1},
                        "ncx_uid_synced": False,
                        "watermark_refusals": 0,
                        "applied": True,
                    },
                }
            ],
        }
        with mock.patch("cquarry_cli.run._bindery_phase1", return_value=shape):
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 1)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 0)
        man = manifest.load(man_path)
        # The successful staged repair is discarded with the refused batch.
        self.assertFalse(
            manifest.file_by_path(man, lossy_path)["lossy"]["repairs"][0]["applied"]
        )
        self.assertTrue(
            any(
                d["kind"] == "manual_repair" and d.get("file") == structural_path
                for d in man["decisions_needed"]
            )
        )

    def test_source_default_matching_the_manifest_imports(self):
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute(
                "UPDATE custom_columns SET display=? WHERE label='source'",
                (
                    json.dumps(
                        {
                            "enum_values": ["Standard Ebooks"],
                            "default_value": "Standard Ebooks",
                        }
                    ),
                ),
            )
        path = self._make_file("Fixture.epub")
        man_path = self._manifest(path)
        self.assertEqual(self._import(man_path)[0], 0)
        imported_id = manifest.load(man_path)["files"][0]["import"]["imported_id"]
        self.assertIsNotNone(imported_id)
        from cquarry.db import CalibreDB

        with CalibreDB(self.db_path) as db:
            self.assertEqual(
                db.load_custom_column("#source")[imported_id], "Standard Ebooks"
            )

    def test_silent_source_stamp_failure_rolls_the_batch_back(self):
        # The 2026-09-18/19 cc6 observations: a #source stamp that writes
        # no state must fail the batch, never land an import whose
        # provenance did not reach the column. set_custom_column's
        # changed flag is the in-batch signal (a fresh book's first
        # #source write always changes state); False raises inside the
        # one batch() and the whole import rolls back.
        path = self._make_file("Fifth Head.epub")
        man_path = self._manifest(path)
        with mock.patch(
            "cquarry.write.WritableCalibreDB.set_custom_column",
            return_value=False,
        ):
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 1)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 0)
        man = manifest.load(man_path)
        self.assertIsNone(man["files"][0]["import"]["imported_id"])

    def test_phase2_refuses_a_tampered_manifest(self):
        # The seal (the sweep's P0): a manifest edited after signing must
        # fail the load loudly, never import the tampered content.
        path = self._make_file("Fifth Head.epub")
        man_path = self._manifest(path)
        with open(man_path, encoding="utf-8") as f:
            data = json.load(f)
        data["files"][0]["stamps"]["title"] = "Tampered"
        with open(man_path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        rc, _ = self._import(man_path)
        self.assertEqual(rc, 2)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 0)  # nothing imported from the forged stamps

    def test_import_stamps_audience_source_and_records_download(self):
        # Distinct payloads: add_book's byte-identity floor (cquarry 1.15)
        # refuses two catalogued-identical files in one pass, as it should.
        first = self._make_file("Fifth Head of Data.epub")
        second = self._make_file("Ancillary Justice.epub", payload=b"ANCILLARY")
        man_path = self._manifest(first, second)
        rc, backup = self._import(man_path)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(backup))  # the pre-run restore point
        con = sqlite3.connect(self.db_path)
        rows = con.execute("SELECT id, title FROM books ORDER BY id").fetchall()
        con.close()
        self.assertEqual(len(rows), 2)  # both approved files imported
        man = manifest.load(man_path)
        ids = [f["import"]["imported_id"] for f in man["files"]]
        self.assertEqual(sorted(ids), sorted(r[0] for r in rows))
        for entry in man["files"]:
            self.assertEqual(entry["import"]["clears"]["rating_cleared"], False)
            self.assertEqual(entry["import"]["download_outcome"], "no_result")
        kinds = [d["kind"] for d in man["decisions_needed"]]
        self.assertEqual(kinds, ["metadata_download", "metadata_download"])

    def test_source_and_audience_columns_written(self):
        path = self._make_file("Fifth Head of Data.epub")
        man_path = self._manifest(path)
        rc, _ = self._import(man_path)
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        source = con.execute(
            "SELECT c.value FROM books_custom_column_10_link l "
            "JOIN custom_column_10 c ON c.id = l.value"
        ).fetchall()
        audience = con.execute(
            "SELECT c.value FROM books_custom_column_11_link l "
            "JOIN custom_column_11 c ON c.id = l.value"
        ).fetchall()
        con.close()
        self.assertEqual(source, [("Standard Ebooks",)])
        self.assertEqual(audience, [("Brandon",)])

    def test_crash_in_downloads_still_leaves_the_resume_record(self):
        # The resume record used to be saved only after the unguarded
        # download segment, so a crash there cost the imported ids.
        path = self._make_file("Fifth Head of Data.epub")
        man_path = self._manifest(path)
        backup = os.path.join(self.temp_dir, "backups")
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.run._fetch_metadata",
                side_effect=RuntimeError("network exploded"),
            ),
        ):
            with self.assertRaises(RuntimeError):
                run_phase2(man_path, self.db_path, backup_dir=backup)
        man = manifest.load(man_path)
        self.assertEqual(man["files"][0]["import"]["imported_id"], 1)

    def test_no_audience_flag_means_the_documented_default(self):
        # Through the real dispatch: the argparse None used to be stamped
        # into #audience as the literal string 'None'.
        path = self._make_file("Fifth Head of Data.epub")
        man_path = self._manifest(path)
        backup = os.path.join(self.temp_dir, "backups")
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry_cli.run._fetch_metadata", return_value="no_result"),
        ):
            rc = main(
                [
                    "--db",
                    self.db_path,
                    "run",
                    "phase2",
                    "--manifest",
                    man_path,
                    "--backup-dir",
                    backup,
                ]
            )
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        try:
            none_rows = con.execute(
                "SELECT COUNT(*) FROM books_custom_column_11_link l "
                "JOIN custom_column_11 c ON c.id = l.value WHERE c.value = 'None'"
            ).fetchone()[0]
            brandon = con.execute(
                "SELECT COUNT(*) FROM books_custom_column_11_link l "
                "JOIN custom_column_11 c ON c.id = l.value WHERE c.value = 'Brandon'"
            ).fetchone()[0]
        finally:
            con.close()
        self.assertEqual(none_rows, 0)
        self.assertEqual(brandon, 1)

    def test_empty_and_completed_imports_do_not_take_another_backup(self):
        empty = self._manifest()
        self.assertEqual(self._import(empty)[0], 0)
        backups = Path(self.temp_dir) / "backups"
        self.assertEqual(list(backups.glob("*.db")), [])

        path = self._manifest(self._make_file("Fifth Head of Data.epub"))
        self.assertEqual(self._import(path)[0], 0)
        before = list(backups.glob("*.db"))
        self.assertEqual(len(before), 1)
        self.assertEqual(self._import(path)[0], 0)
        self.assertEqual(list(backups.glob("*.db")), before)

    def test_download_receipt_refusal_keeps_import_and_removes_download(self):
        from cquarry_cli import acquisition

        path = self._manifest(self._make_file("Fifth Head of Data.epub"))
        backup = os.path.join(self.temp_dir, "backups")
        downloads = []

        def fetch(_isbn, output):
            downloads.append(Path(output))
            downloads[-1].write_text("<package />")
            return "ok"

        original = acquisition.check_receipt

        def check(*args, **kwargs):
            if downloads:
                raise ValueError("fixture receipt changed")
            return original(*args, **kwargs)

        err = io.StringIO()
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry_cli.run._fetch_metadata", side_effect=fetch),
            mock.patch.object(acquisition, "check_receipt", side_effect=check),
            mock.patch("cquarry_cli.run._apply_opf") as apply,
            redirect_stderr(err),
        ):
            code = run_phase2(path, self.db_path, backup_dir=backup)
        self.assertEqual(code, 1)
        self.assertIn(
            "ERROR: phase 2 metadata download for book #1: fixture receipt changed",
            err.getvalue(),
        )
        apply.assert_not_called()
        (download,) = downloads
        self.assertFalse(download.exists())
        self.assertEqual(manifest.load(path)["files"][0]["import"]["imported_id"], 1)

    def test_downloaded_opf_applies_without_calibredb(self):
        # The repo constraint is no calibredb: the ok path now applies the
        # OPF through cquarry's write module in one batch.
        path = self._make_file("Fifth Head of Data.epub")
        man_path = self._manifest(path)
        backup = os.path.join(self.temp_dir, "backups")

        def fake_fetch(isbn, opf_path):
            with open(opf_path, "w", encoding="utf-8") as f:
                f.write(
                    "<?xml version='1.0'?><package "
                    "xmlns='http://www.idpf.org/2007/opf' "
                    "xmlns:dc='http://purl.org/dc/elements/1.1/' "
                    "xmlns:opf='http://www.idpf.org/2007/opf'>"
                    "<metadata><dc:title>Real Title</dc:title>"
                    "<dc:creator>Ann Leckie</dc:creator>"
                    "<dc:publisher>Orbit</dc:publisher>"
                    "<dc:date>2019-01-01</dc:date>"
                    "<dc:identifier opf:scheme='ISBN'>9780000000000</dc:identifier>"
                    "<dc:description>Real description.</dc:description>"
                    "</metadata></package>"
                )
            return "ok"

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry_cli.run._fetch_metadata", side_effect=fake_fetch),
        ):
            rc = run_phase2(man_path, self.db_path, backup_dir=backup)
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        title = con.execute("SELECT title FROM books").fetchone()[0]
        publisher = con.execute(
            "SELECT p.name FROM books_publishers_link pl "
            "JOIN publishers p ON p.id = pl.publisher"
        ).fetchone()[0]
        comments = con.execute("SELECT text FROM comments").fetchone()[0]
        ident = con.execute("SELECT type, val FROM identifiers").fetchall()
        con.close()
        self.assertEqual(title, "Real Title")
        self.assertEqual(publisher, "Orbit")
        self.assertEqual(comments, "Real description.")
        self.assertIn(("isbn", "9780000000000"), ident)
        man = manifest.load(man_path)
        self.assertEqual(man["files"][0]["import"]["download_outcome"], "ok")

    def test_no_download_flag_preserves_stamps_and_defers_only_once(self):
        path = self._make_file("Reviewed Metadata.epub")
        man_path = self._manifest(path)
        argv = [
            "--db",
            self.db_path,
            "run",
            "phase2",
            "--manifest",
            man_path,
            "--backup-dir",
            os.path.join(self.temp_dir, "backups"),
            "--no-download",
        ]

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry_cli.run._fetch_metadata") as fetch,
            mock.patch("cquarry_cli.run._apply_opf") as apply_opf,
        ):
            self.assertEqual(main(argv), 0)
            self.assertEqual(main(argv), 0)
        fetch.assert_not_called()
        apply_opf.assert_not_called()
        with closing(sqlite3.connect(self.db_path)) as con:
            self.assertEqual(
                con.execute("SELECT title FROM books").fetchall(),
                [("Reviewed Metadata",)],
            )
        man = manifest.load(man_path)
        imported = man["files"][0]["import"]
        self.assertEqual(imported["download_outcome"], "deferred_to_phase3")
        self.assertEqual(
            man["decisions_needed"],
            [
                {
                    "kind": "metadata_download",
                    "file": path,
                    "book_id": imported["imported_id"],
                    "detail": "deferred_to_phase3",
                }
            ],
        )

    def test_non_deferred_decisions_do_not_suppress_eligible_downloads(self):
        # #321: the deferral map keys on detail == "deferred_to_phase3"
        # only; a stale decision of any other detail (a prior run's
        # no_result) never suppresses a pending eligible download.
        path = self._make_file("Fresh Import.epub")
        man_path = self._manifest(path)
        man = manifest.load(man_path)
        manifest.add_decision(
            man, "metadata_download", file=path, book_id=1, detail="no_result"
        )
        manifest.save(man, man_path)
        argv = [
            "--db",
            self.db_path,
            "run",
            "phase2",
            "--manifest",
            man_path,
            "--backup-dir",
            os.path.join(self.temp_dir, "backups"),
        ]
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch(
                "cquarry_cli.run._fetch_metadata", return_value="no_result"
            ) as fetch,
            mock.patch("cquarry_cli.run._apply_opf", return_value=True),
        ):
            self.assertEqual(main(argv), 0)
        fetch.assert_called_once()

    def test_no_isbn_book_defers_with_and_without_downloads_allowed(self):
        # #321's pinned intent: a book without an ISBN never fetches,
        # and its download still defers to phase 3 with a decision --
        # both with downloads allowed and under --no-download (the two
        # arms ride the same `downloads_allowed and isbn` gate).
        for extra in ([], ["--no-download"]):
            with self.subTest(extra=extra):
                # a fresh name AND payload per arm: the engine's
                # byte-identity floor refuses a second import of the
                # same bytes under any name
                path = self._make_file(
                    f"No Isbn Book {len(extra)}.epub",
                    payload=f"EPUBDATA-{len(extra)}".encode(),
                )
                man_path = self._manifest(path)
                man = manifest.load(man_path)
                del man["files"][0]["stamps"]["isbn"]
                manifest.save(man, man_path)
                argv = [
                    "--db",
                    self.db_path,
                    "run",
                    "phase2",
                    "--manifest",
                    man_path,
                    "--backup-dir",
                    os.path.join(self.temp_dir, "backups"),
                    *extra,
                ]
                with (
                    mock.patch(
                        "cquarry_cli.guards.calibre_running", return_value=False
                    ),
                    mock.patch("cquarry_cli.run._fetch_metadata") as fetch,
                    mock.patch("cquarry_cli.run._apply_opf") as apply_opf,
                ):
                    self.assertEqual(main(argv), 0)
                fetch.assert_not_called()
                apply_opf.assert_not_called()
                man = manifest.load(man_path)
                imported = man["files"][0]["import"]
                self.assertEqual(imported["download_outcome"], "deferred_to_phase3")
                self.assertEqual(
                    [d["kind"] for d in man["decisions_needed"]],
                    ["metadata_download"],
                )

    def test_signed_per_file_deferral_applies_only_to_the_named_file(self):
        deferred = self._make_file("Reviewed Metadata.epub")
        eligible = self._make_file("Unreviewed Metadata.epub", payload=b"distinct")
        man_path = self._manifest(deferred, eligible)
        man = manifest.load(man_path)
        manifest.add_decision(
            man,
            "metadata_download",
            file=deferred,
            detail="deferred_to_phase3",
        )
        manifest.save(man, man_path)

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry_cli.run._fetch_metadata", return_value="ok") as fetch,
            mock.patch("cquarry_cli.run._apply_opf", return_value=True) as apply_opf,
        ):
            self.assertEqual(
                run_phase2(
                    man_path,
                    self.db_path,
                    backup_dir=os.path.join(self.temp_dir, "backups"),
                ),
                0,
            )
        fetch.assert_called_once()
        apply_opf.assert_called_once()
        man = manifest.load(man_path)
        deferred_import = manifest.file_by_path(man, deferred)["import"]
        eligible_import = manifest.file_by_path(man, eligible)["import"]
        self.assertEqual(apply_opf.call_args.args[0], eligible_import["imported_id"])
        self.assertEqual(eligible_import["download_outcome"], "ok")
        self.assertEqual(deferred_import["download_outcome"], "deferred_to_phase3")
        self.assertEqual(
            man["decisions_needed"],
            [
                {
                    "kind": "metadata_download",
                    "file": deferred,
                    "book_id": deferred_import["imported_id"],
                    "detail": "deferred_to_phase3",
                }
            ],
        )

    def test_downloads_defer_when_calibre_opens_after_the_commit(self):
        # The guard window closed at commit: a Calibre that opens before
        # the download segment is never raced with calibredb.
        path = self._make_file("Fifth Head of Data.epub")
        man_path = self._manifest(path)
        backup = os.path.join(self.temp_dir, "backups")
        with (
            mock.patch(
                "cquarry_cli.guards.calibre_running",
                side_effect=[False, False, False, True],
            ),
            mock.patch("cquarry_cli.run._fetch_metadata") as fetch,
        ):
            rc = run_phase2(man_path, self.db_path, backup_dir=backup)
        self.assertEqual(rc, 0)
        fetch.assert_not_called()
        man = manifest.load(man_path)
        self.assertEqual(
            man["files"][0]["import"]["download_outcome"], "deferred_to_phase3"
        )

    def test_backup_cleans_up_a_reserved_name_when_the_engine_copy_fails(self):
        bdir = Path(self.temp_dir) / "backups"
        with mock.patch(
            "cquarry.db.CalibreDB.backup_to",
            side_effect=sqlite3.OperationalError("fixture backup failure"),
        ) as copy:
            with self.assertRaisesRegex(ValueError, "fixture backup failure"):
                make_backup(self.db_path, str(bdir))
        copy.assert_called_once()
        self.assertEqual(list(bdir.iterdir()), [])

    def test_backup_survives_a_second_run(self):
        bdir = os.path.join(self.temp_dir, "backups")
        first = make_backup(self.db_path, bdir)
        second = make_backup(self.db_path, bdir)
        self.assertNotEqual(first, second)
        self.assertTrue(os.path.exists(first))  # the first restore point survives
        con = sqlite3.connect(first)
        try:
            con.execute("SELECT COUNT(*) FROM books").fetchone()
        finally:
            con.close()

    def test_concurrent_backups_with_one_stamp_share_no_destination(self):
        # #96: two writers that compute the same timestamped name used to
        # pass the exists check together and serialize on sqlite's file
        # lock, the later snapshot silently replacing the earlier one
        # while both calls reported success. The name is now reserved
        # O_EXCL before any sqlite work (the loser takes the next
        # suffix), and the barrier parks both writers at their
        # destination connect: the exact interleaving the old
        # exists-check race lived behind, now with distinct names.
        bdir = os.path.join(self.temp_dir, "backups")
        # The fixture library ships an empty schema, so each source gets
        # one distinguishable book: A through the registered-UDF door
        # the rest of the file uses (the insert fires books_insert_trg),
        # B as a minimal standalone sqlite database.
        con = sqlite3.connect(self.db_path)
        from cquarry.write import register_udfs

        register_udfs(con)
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES "
            "(1,'Library A snapshot','Library A snapshot','A','2020-01-01',"
            "'2020-01-01',0,'2020-01-01 00:00:00',1.0,'p1','ua')"
        )
        con.commit()
        con.close()
        lib_b = os.path.join(self.temp_dir, "lib_b")
        os.makedirs(lib_b)
        db_b = os.path.join(lib_b, "metadata.db")
        con = sqlite3.connect(db_b)
        con.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT)")
        con.execute("INSERT INTO books (title) VALUES ('Library B snapshot')")
        con.commit()
        con.close()

        barrier = threading.Barrier(2)
        real_connect = sqlite3.connect

        def gated_connect(path, *args, **kwargs):
            if os.path.dirname(str(path)) == bdir:
                barrier.wait(timeout=10)
            return real_connect(path, *args, **kwargs)

        results: dict[str, str] = {}
        failures: list[BaseException] = []

        def worker(key: str, source: str) -> None:
            try:
                results[key] = make_backup(source, bdir)
            except BaseException as e:  # surfaced below, not swallowed
                failures.append(e)

        with (
            mock.patch("cquarry_cli.backups.datetime") as fake_clock,
            mock.patch(
                "cquarry_cli.backups.sqlite3.connect", side_effect=gated_connect
            ),
        ):
            fake_clock.now.return_value = datetime(2026, 11, 30, 23, 0, 0)
            threads = [
                threading.Thread(target=worker, args=("a", self.db_path)),
                threading.Thread(target=worker, args=("b", db_b)),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
        self.assertEqual(failures, [])
        self.assertEqual(len(results), 2)
        self.assertNotEqual(results["a"], results["b"])
        # Each successful return names a usable snapshot of ITS source,
        # and the shared directory holds exactly the two reservations.
        con = sqlite3.connect(results["a"])
        try:
            (title_a,) = con.execute("SELECT title FROM books LIMIT 1").fetchone()
        finally:
            con.close()
        con = sqlite3.connect(results["b"])
        try:
            (title_b,) = con.execute("SELECT title FROM books LIMIT 1").fetchone()
        finally:
            con.close()
        self.assertNotEqual(title_a, title_b)
        self.assertEqual(title_b, "Library B snapshot")
        self.assertEqual(
            sorted(os.listdir(bdir)),
            sorted(os.path.basename(results[key]) for key in ("a", "b")),
        )

    def test_a_failed_post_commit_save_recovers_on_retry(self):
        # #91: the import commits, then the manifest save dies -- the
        # committed book had no id anywhere, the retry refused on the
        # byte-identity floor, and phase 3 refused for lack of ids. The
        # journal written before the batch names the pending files; the
        # retry's recovery pass restores the id instead of refusing.
        path = self._make_file("Fifth Head.epub")
        man_path = self._manifest(path)
        backup = os.path.join(self.temp_dir, "backups")
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry_cli.run._fetch_metadata", return_value="no_result"),
            mock.patch(
                "cquarry_cli.run.manifest.save", side_effect=OSError("disk full")
            ),
        ):
            self.assertEqual(run_phase2(man_path, self.db_path, backup_dir=backup), 1)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 1)  # committed
        man = manifest.load(man_path)
        self.assertIsNone(manifest.file_by_path(man, path)["import"]["imported_id"])
        # The retry verifies the receipt's UUID and installed bytes.
        self.assertEqual(self._import(man_path)[0], 0)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 1)
        man = manifest.load(man_path)
        imported = manifest.file_by_path(man, path)["import"]
        self.assertIsNotNone(imported["imported_id"])
        self.assertEqual(imported["download_outcome"], "no_result")
        self.assertTrue(
            any(d["kind"] == "metadata_download" for d in man["decisions_needed"])
        )
        self.assertFalse(os.path.exists(man_path + ".import-journal.json"))

    def test_retry_recovers_normalized_import_and_finishes_its_metadata(self):
        path = self._make_file("Fixture.epub")
        man_path = self._manifest(path)
        man = manifest.load(man_path)
        stamps = manifest.file_by_path(man, path)["stamps"]
        stamps.update(title="   ", authors=[" Ada| Lovelace  ", "ada, lovelace", " "])
        manifest.save(man, man_path)
        backup = os.path.join(self.temp_dir, "backups")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry_cli.run._fetch_metadata", return_value="ok") as fetch,
            mock.patch("cquarry_cli.run._apply_opf", return_value=True) as apply,
        ):
            with mock.patch(
                "cquarry_cli.run.manifest.save", side_effect=OSError("disk full")
            ):
                self.assertEqual(
                    run_phase2(man_path, self.db_path, backup_dir=backup), 1
                )
            fetch.assert_not_called()

            self.assertEqual(run_phase2(man_path, self.db_path, backup_dir=backup), 0)
            self.assertEqual(run_phase2(man_path, self.db_path, backup_dir=backup), 0)
            fetch.assert_called_once()
            apply.assert_called_once()

        with closing(sqlite3.connect(self.db_path)) as connection:
            self.assertEqual(
                connection.execute("SELECT title FROM books").fetchall(), [("Unknown",)]
            )
        entry = manifest.file_by_path(manifest.load(man_path), path)
        self.assertEqual(entry["import"]["download_outcome"], "ok")
        self.assertEqual(
            entry["import"]["clobber_watch"]["post_download"], ["Ada| Lovelace"]
        )

    def test_recovery_never_adopts_a_foreign_provenance_book(self):
        # The issue's last criterion: a byte-identical book whose #source
        # disagrees with the manifest's provenance is NOT adopted; the
        # byte-identity floor refuses exactly as before.
        path = self._make_file("Fifth Head.epub")
        man_path = self._manifest(path)
        rc, _ = self._import(man_path)
        self.assertEqual(rc, 0)
        man = manifest.load(man_path)
        bid = manifest.file_by_path(man, path)["import"]["imported_id"]
        from cquarry.write import WritableCalibreDB

        with WritableCalibreDB(self.db_path) as wdb:
            wdb.set_custom_column(bid, "#source", "Z-Lib")
        manifest.file_by_path(man, path)["import"]["imported_id"] = None
        manifest.save(man, man_path)  # re-seals the rewound state
        Path(man_path + ".receipt.json").unlink()
        with open(man_path + ".import-journal.json", "w") as f:
            json.dump(
                {
                    "manifest": os.path.abspath(man_path),
                    "files": [os.path.abspath(path)],
                },
                f,
            )
        rc, _ = self._import(man_path)
        self.assertEqual(rc, 2)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 1)

    def test_legacy_journal_requires_review_before_import(self):
        # A numeric-only legacy journal cannot prove whether an import committed.
        path = self._make_file("Fifth Head.epub")
        man_path = self._manifest(path)
        with open(man_path + ".import-journal.json", "w") as f:
            json.dump(
                {
                    "manifest": os.path.abspath(man_path),
                    "files": [os.path.abspath(path)],
                },
                f,
            )
        rc, _ = self._import(man_path)
        self.assertEqual(rc, 2)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 0)
        self.assertTrue(os.path.exists(man_path + ".import-journal.json"))

    def _re_drive_import(self, man_path, foreign=None):
        """`foreign` is the staged path of another mint's EPUB under the
        downloads tree."""
        """`_import` with the bindery seam mocked at the STAGING slice:
        the fake asserts the re-drive never sees the downloads root and
        answers for exactly the files under the directory it was handed."""
        seen = {}

        def fake_phase1(directory, *, apply_lossy):
            seen["directory"] = directory
            staged = []
            for root, _dirs, names in os.walk(directory):
                for n in names:
                    staged.append(os.path.join(root, n))
                    if foreign and n == os.path.basename(foreign[0]):
                        seen["foreign_staged"] = True
            shape = {
                "apply_lossy": True,
                "books": [
                    {
                        "path": p,
                        "repair": {
                            "status": "accept",
                            "summary": "add-img-alt:4",
                            "applied": True,
                            "fixes": {"add-img-alt": 4},
                        },
                    }
                    for p in staged
                ],
            }
            # The "repair" rewrites the staged archive in place.
            for p in staged:
                with open(p, "ab") as f:
                    f.write(b"<repaired/>")
            return shape

        with (
            mock.patch("cquarry_cli.run._bindery_phase1", side_effect=fake_phase1),
        ):
            rc, _ = self._import(man_path)
        return rc, seen

    def test_candidate_staging_failure_leaves_the_repair_pending(self):
        path = self._make_file("Fixture.epub")
        man_path = self._manifest(path)
        man = manifest.load(man_path)
        entry = manifest.file_by_path(man, path)
        entry["lossy"]["repairs"].append(
            {
                "tool": "bindery",
                "summary": "add-img-alt:4",
                "applied": False,
                "lossy": False,
            }
        )
        manifest.save(man, man_path)
        with mock.patch(
            "cquarry_cli.run_phases.phase2.shutil.copyfile",
            side_effect=OSError("candidate staging fixture failure"),
        ):
            self.assertEqual(self._re_drive_import(man_path)[0], 1)
        man = manifest.load(man_path)
        self.assertFalse(
            manifest.file_by_path(man, path)["lossy"]["repairs"][0]["applied"]
        )
        self.assertEqual(Path(path).read_bytes(), b"EPUBDATA")

    def test_re_drive_is_scoped_to_the_manifests_own_files(self):
        # #108: bindery's sweep walks whatever tree it is handed, so the
        # whole-downloads re-drive applied repairs to other mints'
        # completed/ staging trees and _quarantine/ refusals. The re-drive
        # now stages its own files into a temp slice; the foreign EPUB
        # never enters it, and the repaired bytes land back on the real
        # file.
        path = self._make_file("structural_only.epub")
        man_path = self._manifest(path)
        man = manifest.load(man_path)
        entry = manifest.file_by_path(man, path)
        entry["lossy"]["repairs"].append(
            {
                "tool": "bindery",
                "summary": "add-img-alt:4",
                "applied": False,
                "lossy": False,
            }
        )
        manifest.save(man, man_path)
        # Another mint's completed tree, with its own pending-repair EPUB.
        foreign = self._make_file("foreign_mint.epub", payload=b"FOREIGN EPUB BYTES")
        completed = os.path.join(self.downloads, "completed")
        os.makedirs(completed, exist_ok=True)
        foreign_staged = os.path.join(completed, "foreign_mint.epub")
        shutil.move(foreign, foreign_staged)
        rc, seen = self._re_drive_import(
            man_path, foreign=(foreign_staged, b"FOREIGN EPUB BYTES")
        )
        self.assertEqual(rc, 0)
        self.assertNotEqual(seen["directory"], self.downloads)
        self.assertNotIn("foreign_staged", seen)  # the slice holds ours only
        # The repaired bytes copied back onto the REAL file.
        self.assertEqual(Path(path).read_bytes(), b"EPUBDATA")
        from cquarry.db import CalibreDB

        entry = manifest.file_by_path(manifest.load(man_path), path)
        with CalibreDB(self.db_path) as db:
            installed = Path(db.get_format_path(entry["import"]["imported_id"], "EPUB"))
            self.assertTrue(installed.read_bytes().endswith(b"<repaired/>"))
        # The foreign file is byte-untouched.
        with open(foreign_staged, "rb") as f:
            self.assertEqual(f.read(), b"FOREIGN EPUB BYTES")
        man = manifest.load(man_path)
        self.assertTrue(
            manifest.file_by_path(man, path)["lossy"]["repairs"][0]["applied"]
        )

    def test_resumable_second_run_skips_imported(self):
        path = self._make_file("Fifth Head of Data.epub")
        man_path = self._manifest(path)
        rc, _ = self._import(man_path)
        self.assertEqual(rc, 0)
        rc, _ = self._import(man_path)
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        count = con.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        con.close()
        self.assertEqual(count, 1)  # the second run imported nothing new

    def test_phase2_ok_path_is_live_end_to_end(self):
        # The 3.41.0 fetch fix's end-to-end half: only the subprocess
        # seam is mocked, so the staging, the ok branch, _apply_opf, and
        # the clobber watch all run for real (they were dead code while
        # _fetch_metadata passed a stray positional after -o).
        path = self._make_file("Fifth Head of Data.epub")
        man_path = self._manifest(path)
        backup = os.path.join(self.temp_dir, "backups")

        def fake_fetch(cmd, **kw):
            opf = (
                "<?xml version='1.0'?><package "
                "xmlns='http://www.idpf.org/2007/opf' "
                "xmlns:dc='http://purl.org/dc/elements/1.1/'>"
                "<metadata><dc:title>Real Title</dc:title>"
                "<dc:creator>Someone Else</dc:creator>"
                "</metadata></package>"
            )
            return mock.Mock(returncode=0, stdout=opf, stderr="")

        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry_cli.run.subprocess.run", side_effect=fake_fetch),
        ):
            rc = run_phase2(man_path, self.db_path, backup_dir=backup)
        self.assertEqual(rc, 0)
        man = manifest.load(man_path)
        entry = man["files"][0]
        self.assertEqual(entry["import"]["download_outcome"], "ok")
        # The ok branch applied the OPF through cquarry writes (no
        # metadata_download decision queued), and the author clobber
        # watch recorded the stamped-vs-downloaded drift.
        kinds = [d["kind"] for d in man["decisions_needed"]]
        self.assertEqual(kinds, [])
        con = sqlite3.connect(self.db_path)
        try:
            title = con.execute("SELECT title FROM books").fetchone()[0]
            author = con.execute(
                "SELECT a.name FROM books_authors_link l "
                "JOIN authors a ON a.id = l.author"
            ).fetchall()
        finally:
            con.close()
        self.assertEqual(title, "Real Title")
        self.assertEqual(author, [("Someone Else",)])
        self.assertEqual(
            entry["import"]["clobber_watch"]["post_download"], ["Someone Else"]
        )

    def test_import_applies_the_declared_epub_cover(self):
        # The issue-#34 verb-side fix end to end: a fixture EPUB whose
        # OPF declares an EPUB2 cover imports with has_cover=1 and the
        # cover file in the book directory, and the manifest records
        # what landed.
        opf = _cover_opf(
            "<item id='my-cover' href='cover.png' media-type='image/png'/>",
            meta="<meta name='cover' content='my-cover'/>",
        )
        path = _write_epub(
            os.path.join(self.downloads, "MaddAddam.epub"),
            opf,
            {"OEBPS/cover.png": _PNG},
        )
        man_path = self._manifest(path)
        rc, _ = self._import(man_path)
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        try:
            has_cover = con.execute("SELECT has_cover FROM books").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(has_cover, 1)
        self.assertTrue(
            glob.glob(os.path.join(self.library, "**", "cover.*"), recursive=True)
        )
        entry = manifest.load(man_path)["files"][0]
        self.assertIn("declared EPUB cover applied", entry["import"]["fixes"])

    def test_import_without_a_declared_cover_stays_uncovered(self):
        # Detail 2: a genuinely cover-less EPUB imports exactly as
        # before (has_cover=0, rc 0, no refusal; the library linter's
        # EVERY_BOOK_COVER check is the surfacing mechanism).
        opf = _cover_opf("<item id='ch1' href='chapter1.jpg' media-type='image/jpeg'/>")
        path = _write_epub(
            os.path.join(self.downloads, "Bare.epub"),
            opf,
            {"OEBPS/chapter1.jpg": _JPEG},
        )
        man_path = self._manifest(path)
        rc, _ = self._import(man_path)
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        try:
            # Falsy, not literal 0: add_book inserts without the column
            # and the fixture schema carries no DEFAULT 0 (a real library
            # reads 0; the fixture reads NULL).
            has_cover = con.execute("SELECT has_cover FROM books").fetchone()[0]
        finally:
            con.close()
        self.assertFalse(has_cover)
        entry = manifest.load(man_path)["files"][0]
        self.assertNotIn("declared EPUB cover applied", entry["import"]["fixes"])

    def test_non_epub_imports_never_extract_a_cover(self):
        # The extraction gate is the entry's format; a PDF import never
        # opens the extractor (and imports as before either way).
        path = self._make_file("Manual.pdf")
        man_path = self._manifest(path)
        with mock.patch("cquarry_cli.run.declared_epub_cover") as extract:
            rc, _ = self._import(man_path)
        self.assertEqual(rc, 0)
        extract.assert_not_called()


class TestFetchMetadataSeam(unittest.TestCase):
    """3.41.0 regression: the phase-2 fetch stages STDOUT. fetch-ebook-
    metadata's -o/--opf is a store flag (the OPF arrives on stdout), so
    the old cut's `-o <path>` made the path a silently-ignored stray
    positional: the success gate always failed, every import queued a
    bogus metadata_download decision, and the ok branch, _apply_opf,
    and the clobber watch were dead code. These tests mock the
    subprocess seam, not _fetch_metadata, so the real staging runs."""

    _FETCH_OPF = (
        "<?xml version='1.0'?><package "
        "xmlns='http://www.idpf.org/2007/opf' "
        "xmlns:dc='http://purl.org/dc/elements/1.1/' "
        "xmlns:opf='http://www.idpf.org/2007/opf'>"
        "<metadata><dc:title>Real Title</dc:title>"
        "<dc:creator>Ann Leckie</dc:creator>"
        "<dc:publisher>Orbit</dc:publisher>"
        "<dc:identifier opf:scheme='ISBN'>9780000000000</dc:identifier>"
        "</metadata></package>"
    )

    def test_the_command_has_no_stray_positional_and_stages_stdout(self):
        opf_path = os.path.join(tempfile.mkdtemp(prefix="cquarry_fetch_"), "staged.opf")
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout=self._FETCH_OPF, stderr="")

        with mock.patch("cquarry_cli.run.subprocess.run", side_effect=fake_run):
            outcome = _fetch_metadata("9780000000000", opf_path)
        self.assertEqual(outcome, "ok")
        # Exactly the flag and nothing after it: the old cut appended the
        # path here, and the binary ignored it.
        self.assertEqual(calls[0][-1], "-o")
        self.assertEqual(len(calls[0]), 4, calls[0])
        with open(opf_path, encoding="utf-8") as f:
            self.assertEqual(f.read(), self._FETCH_OPF)

    def test_no_result_output_is_not_ambiguous(self):
        # The no-result log says "No matches found with query", so the
        # old bare-word "matches" sniff classified every empty lookup as
        # ambiguous; only "multiple" carries the ambiguity signal.
        with mock.patch(
            "cquarry_cli.run.subprocess.run",
            return_value=mock.Mock(
                returncode=1, stdout="", stderr="No matches found with query"
            ),
        ):
            outcome = _fetch_metadata("9780000000000", "unused.opf")
        self.assertEqual(outcome, "no_result")

    def test_multiple_matches_stays_ambiguous(self):
        with mock.patch(
            "cquarry_cli.run.subprocess.run",
            return_value=mock.Mock(
                returncode=1, stdout="", stderr="Multiple matches for query"
            ),
        ):
            outcome = _fetch_metadata("9780000000000", "unused.opf")
        self.assertEqual(outcome, "ambiguous")

    def test_a_hung_lookup_is_failed(self):
        import subprocess as sp

        with mock.patch(
            "cquarry_cli.run.subprocess.run",
            side_effect=sp.TimeoutExpired(cmd="fetch", timeout=120),
        ):
            outcome = _fetch_metadata("9780000000000", "unused.opf")
        self.assertEqual(outcome, "failed")


class TestRunSign(RunCase):
    """`cquarry run sign`: the sanctioned sealing path. Hand-editing
    `"signed": true` stopped being a signature the moment signatures bound
    to content."""

    def _unsigned_manifest(self):
        man = manifest.new_manifest(self.downloads)
        path = self._make_file("Fifth Head.epub")
        entry = manifest.new_file_entry(path)
        entry["size"] = os.path.getsize(path)
        entry["verdict"] = "approved_for_import"
        entry["stamps"] = {"title": "Fifth Head", "authors": ["Ann Leckie"]}
        manifest.add_file(man, entry)
        manifest.approve(man, [path])
        man_path = os.path.join(self.temp_dir, "batch.json")
        manifest.save(man, man_path)
        return man_path

    def test_signs_and_loads(self):
        man_path = self._unsigned_manifest()
        self.assertEqual(sign_manifest(man_path), 0)
        man = manifest.load(man_path)
        self.assertTrue(man["signed"])
        self.assertTrue(man["signature"])

    def test_resign_after_a_post_sign_edit(self):
        man_path = self._unsigned_manifest()
        self.assertEqual(sign_manifest(man_path), 0)
        with open(man_path, encoding="utf-8") as f:
            data = json.load(f)
        data["files"][0]["stamps"]["title"] = "Corrected"
        with open(man_path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        with self.assertRaises(ValueError):
            manifest.load(man_path)
        self.assertEqual(sign_manifest(man_path), 0)
        man = manifest.load(man_path)
        self.assertEqual(man["files"][0]["stamps"]["title"], "Corrected")

    def test_missing_manifest_exits_two(self):
        self.assertEqual(sign_manifest(os.path.join(self.temp_dir, "nope.json")), 2)

    # -- the lossy-consent coverage gate (#281) ------------------------

    def _lossy_manifest(self, *, with_consent=False, repairs_applied=False):
        """One approved file whose lossy record is flagged with a pending
        (unapplied) repair, the shape phase 2 refuses without surviving
        consent decisions."""
        man = manifest.new_manifest(self.downloads)
        path = self._make_file("Lossy Book.epub")
        entry = manifest.new_file_entry(path)
        entry["size"] = os.path.getsize(path)
        entry["verdict"] = "approved_for_import"
        entry["stamps"] = {"title": "Lossy Book", "authors": ["Ann Leckie"]}
        entry["lossy"] = {
            "flagged": True,
            "repairs": [{"repair": "font-face-strip", "applied": repairs_applied}],
        }
        manifest.add_file(man, entry)
        manifest.approve(man, [path])
        if with_consent:
            manifest.add_decision(man, "lossy_consent", file=path, resolution="apply")
        man_path = os.path.join(self.temp_dir, "lossy.json")
        manifest.save(man, man_path)
        return man_path

    def test_sign_refuses_pending_lossy_without_consent(self):
        # The batch-40 shape: consents resolved then hand-deleted; the
        # seal must refuse what phase 2 would refuse, BEFORE the
        # signature act.
        man_path = self._lossy_manifest()
        code, err = self._capture_sign(man_path)
        self.assertEqual(code, 2)
        self.assertIn("lossy consent is all-or-nothing", err)
        self.assertIn("still pending consent", err)
        # Nothing sealed: the manifest stays unsigned.
        man = json.loads(Path(man_path).read_text(encoding="utf-8"))
        self.assertFalse(man.get("signed"))

    def test_sign_accepts_pending_lossy_with_surviving_consent(self):
        man_path = self._lossy_manifest(with_consent=True)
        code, err = self._capture_sign(man_path)
        self.assertEqual(code, 0, err)
        man = manifest.load(man_path)
        self.assertTrue(man["signed"])

    def test_sign_accepts_an_already_applied_lossy_mint(self):
        # The --apply-lossy mint carries applied repairs and deliberately
        # NO consent decisions; the gate must not dead-end that
        # documented path.
        man_path = self._lossy_manifest(repairs_applied=True)
        code, err = self._capture_sign(man_path)
        self.assertEqual(code, 0, err)
        self.assertTrue(manifest.load(man_path)["signed"])

    def _capture_sign(self, man_path):
        err = io.StringIO()
        with redirect_stderr(err):
            code = sign_manifest(man_path)
        return code, err.getvalue()


class TestRunApprove(RunCase):
    """`cquarry run approve`: the sanctioned propagation for a reviewer
    verdict flip. The 2026-09-19 hole: flipping `verdict` by hand left
    `approved_for_import` rebuilt by hand too -- two places, no warning on
    divergence, and sign sealed whatever the list said."""

    def _manifest(self, verdicts):
        man = manifest.new_manifest(self.downloads)
        approved = []
        for name, verdict in verdicts.items():
            path = self._make_file(name)
            entry = manifest.new_file_entry(path)
            entry["size"] = os.path.getsize(path)
            entry["verdict"] = verdict
            entry["stamps"] = {"title": "T", "authors": ["Ann Leckie"]}
            manifest.add_file(man, entry)
            if verdict == "approved_for_import":
                approved.append(path)
        manifest.approve(man, approved)
        man_path = os.path.join(self.temp_dir, "batch.json")
        manifest.save(man, man_path)
        return man_path

    def test_flip_to_refused_propagates_as_removal(self):
        a = "Fifth Head.epub"
        man_path = self._manifest({a: "approved_for_import"})
        with open(man_path, encoding="utf-8") as f:
            data = json.load(f)
        data["files"][0]["verdict"] = "rejected"
        with open(man_path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        rc = approve_manifest(man_path)
        self.assertEqual(rc, 0)
        man = manifest.load(man_path)
        self.assertEqual(man["approved_for_import"], [])

    def test_flip_to_approved_propagates_as_addition(self):
        a = "Fifth Head.epub"
        man_path = self._manifest({a: "rejected"})
        self.assertEqual(manifest.load(man_path)["approved_for_import"], [])
        with open(man_path, encoding="utf-8") as f:
            data = json.load(f)
        data["files"][0]["verdict"] = "approved_for_import"
        with open(man_path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        rc = approve_manifest(man_path)
        self.assertEqual(rc, 0)
        man = manifest.load(man_path)
        self.assertEqual(len(man["approved_for_import"]), 1)

    def test_consistent_manifest_is_a_no_op(self):
        man_path = self._manifest({"Fifth Head.epub": "approved_for_import"})
        before = manifest.load(man_path)["approved_for_import"]
        rc = approve_manifest(man_path)
        self.assertEqual(rc, 0)
        self.assertEqual(manifest.load(man_path)["approved_for_import"], before)

    def test_missing_manifest_exits_two(self):
        self.assertEqual(approve_manifest(os.path.join(self.temp_dir, "nope.json")), 2)


class TestSignRejectsVerdictDivergence(RunCase):
    """sign is the door that seals the approved set; since the approve verb
    exists, a list that disagrees with the verdicts refuses instead of
    sealing the lie (the verdict field is the single source of truth)."""

    def _divergent_manifest(self, verdict="rejected"):
        man = manifest.new_manifest(self.downloads)
        path = self._make_file("Fifth Head.epub")
        entry = manifest.new_file_entry(path)
        entry["size"] = os.path.getsize(path)
        entry["verdict"] = verdict
        entry["stamps"] = {"title": "T", "authors": ["Ann Leckie"]}
        manifest.add_file(man, entry)
        man_path = os.path.join(self.temp_dir, "batch.json")
        if verdict == "rejected":
            # The over-listed lie: listed as approved while the verdict says
            # rejected. validate() refuses this pairing, so it is written as
            # raw JSON -- the shape a hand editor produces and the sign verb
            # (which reads raw, no seal check) must still judge.
            man["approved_for_import"] = [path]
            with open(man_path, "w", encoding="utf-8") as f:
                json.dump(man, f)
        else:
            # The under-listed lie: the verdict says approved but the list
            # never names the file. save() cannot catch this direction;
            # phase 2 would silently import less than the verdicts approve.
            with open(man_path, "w", encoding="utf-8") as f:
                json.dump(man, f)
        return man_path

    def test_sign_refuses_and_approve_then_sign_works(self):
        man_path = self._divergent_manifest()
        self.assertEqual(sign_manifest(man_path), 2)
        # The sanctioned propagation closes the gap; then sign seals.
        self.assertEqual(approve_manifest(man_path), 0)
        self.assertEqual(sign_manifest(man_path), 0)
        man = manifest.load(man_path)
        self.assertTrue(man["signed"])
        self.assertEqual(man["approved_for_import"], [])

    def test_under_listed_approval_refuses_and_approve_closes_it(self):
        man_path = self._divergent_manifest(verdict="approved_for_import")
        # The approved-verdict file is missing from the list entirely: the
        # divergence validate() cannot see (over-listing is refused at save,
        # this direction is not), so phase 2 would import less than the
        # verdicts approve.
        self.assertEqual(manifest.load(man_path)["approved_for_import"], [])
        self.assertEqual(sign_manifest(man_path), 2)
        self.assertEqual(approve_manifest(man_path), 0)
        self.assertEqual(sign_manifest(man_path), 0)
        man = manifest.load(man_path)
        self.assertTrue(man["signed"])
        self.assertEqual(len(man["approved_for_import"]), 1)


class TestRunPhase3(RunCase):
    def setUp(self):
        super().setUp()
        # The whole class runs closed-Calibre: only the refusal test
        # exercises the guard itself (it overrides this patch). Without
        # it, a desktop Calibre that happens to be open flips every
        # outcome to the guard's exit 2.
        pg = mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        pg.start()
        self.addCleanup(pg.stop)
        self.capture = self.enterContext(
            mock.patch(
                "cquarry_cli.run.capture",
                return_value=mock.Mock(returncode=0, stderr="", stdout=""),
            )
        )

    def _curate(self, manifest_path, db_path, **kwargs):
        return run_phase3(
            manifest_path,
            db_path,
            backup_dir=os.path.join(self.temp_dir, "backups"),
            **kwargs,
        )

    def _ready_manifest(self, imported_ids):
        from _fixtures import seed_acquisition_receipt

        man = manifest.new_manifest(self.downloads)
        entry = manifest.new_file_entry("book.epub")
        entry["import"]["imported_id"] = imported_ids[0]
        manifest.add_file(man, entry)
        for extra in imported_ids[1:]:
            e = manifest.new_file_entry(f"book{extra}.epub")
            e["import"]["imported_id"] = extra
            manifest.add_file(man, e)
        path = os.path.join(self.temp_dir, "batch.json")
        seed_acquisition_receipt(self.db_path, path, man)
        return path

    def _rich_library(self):
        """Books 10 (untagged) and 11 (tagged) in a dossier-capable schema,
        reusing test_read_modes' builder plus extra rows."""
        from test_read_modes import _build

        os.remove(self.db_path)  # setUp built the run schema; rebuild rich
        _build(self.db_path)
        con = sqlite3.connect(self.db_path)
        con.executescript(
            """
            INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,
                has_cover,last_modified,series_index,path,uuid) VALUES
                (10,'New Import','New Import','X','2026-09-06','2026-09-06',
                 0,'2026-09-06',1.0,'x/new','uuid-10'),
                (11,'Tagged Import','Tagged Import','X','2026-09-06',
                 '2026-09-06',0,'2026-09-06',1.0,'x/tagged','uuid-11');
            INSERT INTO data (book,format,name,uncompressed_size) VALUES
                (10,'EPUB','New Import',10),(11,'EPUB','Tagged Import',10);
            INSERT INTO books_tags_link (book,tag) VALUES (11,1);
            """
        )
        con.commit()
        con.close()

    def _answers(self):
        path = os.path.join(self.temp_dir, "answers.json")
        with open(path, "w") as f:
            json.dump(
                {
                    "10": {
                        "tags": ["SciFi", "Curated"],
                        "comments_html": "<p>House voice.</p>",
                        "fixes": {"publisher": "Ace"},
                    }
                },
                f,
            )
        return path

    def test_refuses_wrong_library_and_changed_already_tagged_book(self):
        from cquarry.db import CalibreDB

        self._rich_library()
        man_path = self._ready_manifest([10, 11])
        with CalibreDB(self.db_path) as db:
            tagged_format = Path(db.get_format_path(11, "EPUB"))
        original = tagged_format.read_bytes()
        with mock.patch("cquarry_cli.run._run") as mechanical:
            with closing(sqlite3.connect(self.db_path)) as connection, connection:
                original_uuid = connection.execute(
                    "SELECT uuid FROM library_id"
                ).fetchone()[0]
                connection.execute(
                    "UPDATE library_id SET uuid = 'different fixture library'"
                )
            self.assertEqual(
                self._curate(man_path, self.db_path, answer_file=self._answers()), 2
            )
            with closing(sqlite3.connect(self.db_path)) as connection, connection:
                connection.execute("UPDATE library_id SET uuid = ?", (original_uuid,))
            tagged_format.write_bytes(b"changed")
            self.assertEqual(
                self._curate(man_path, self.db_path, answer_file=self._answers()), 2
            )
            tagged_format.write_bytes(original)
            data = manifest.load(man_path)
            data["files"][0]["import"]["imported_id"] = 11
            manifest.save(data, man_path)
            self.assertEqual(
                self._curate(man_path, self.db_path, answer_file=self._answers()), 2
            )
        mechanical.assert_not_called()
        self.assertEqual(self._tags_of(10), [])
        self.assertFalse((Path(self.temp_dir) / "backups").exists())

    def test_legacy_import_requires_an_explicit_reviewed_association(self):
        from cquarry_cli import acquisition

        self._rich_library()
        path = self._ready_manifest([10])
        receipt_file = acquisition.receipt_path(path)
        receipt = acquisition.load_receipt(receipt_file)
        receipt_file.unlink()
        old = manifest.load(path)
        old["schema"] = manifest.LEGACY_SCHEMA_NAME
        manifest.sign(old)
        manifest.save(old, path)
        answers = self._answers()
        self.assertEqual(self._curate(path, self.db_path, answer_file=answers), 2)

        association = Path(self.temp_dir) / "legacy-association.json"
        association.write_text(
            json.dumps(
                {
                    "schema": "acquisition-association/1",
                    "library": receipt["library"],
                    "books": receipt["books"],
                }
            )
        )
        clean = mock.Mock(returncode=0, stderr="", stdout="")
        with (
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch("cquarry_cli.run._run", return_value=clean),
        ):
            self.assertEqual(
                self._curate(
                    path,
                    self.db_path,
                    answer_file=answers,
                    reviewed_associations=str(association),
                ),
                0,
            )
        recorded = acquisition.load_receipt(receipt_file)
        self.assertTrue(recorded["legacy"])
        self.assertEqual(self._tags_of(10), ["SciFi", "Curated"])

    def test_backup_is_required_and_calibre_reopen_holds_curation(self):
        self._rich_library()
        man_path = self._ready_manifest([10, 11])
        answers = self._answers()
        self.assertEqual(run_phase3(man_path, self.db_path, answer_file=answers), 2)
        with (
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch(
                "cquarry_cli.guards.calibre_running", side_effect=[False, False, True]
            ),
            mock.patch("cquarry_cli.run._run") as mechanical,
        ):
            self.assertEqual(
                self._curate(man_path, self.db_path, answer_file=answers), 1
            )
        mechanical.assert_not_called()
        self.assertEqual(self._tags_of(10), [])

    def test_curation_batch_mechanical_pass_and_record(self):
        self._rich_library()
        man_path = self._ready_manifest([10, 11])
        answers = self._answers()
        proc = mock.Mock(returncode=0, stderr="", stdout="")
        # The phase-3 gate probes PATH for bindery (issue #84); the suite
        # hermetically patches shutil.which, so the pin restores a hit.
        with (
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch("cquarry_cli.run._run", return_value=proc) as run_mock,
        ):
            rc = self._curate(man_path, self.db_path, answer_file=answers)
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        tags = [
            r[0]
            for r in con.execute(
                "SELECT t.name FROM books_tags_link l JOIN tags t "
                "ON t.id = l.tag WHERE l.book = 10"
            )
        ]
        comments = con.execute("SELECT text FROM comments WHERE book = 10").fetchone()[
            0
        ]
        publisher = con.execute(
            "SELECT p.name FROM books_publishers_link pl JOIN publishers p "
            "ON p.id = pl.publisher WHERE pl.book = 10"
        ).fetchone()[0]
        con.close()
        self.assertEqual(sorted(tags), ["Curated", "SciFi"])
        self.assertEqual(comments, "<p>House voice.</p>")
        self.assertEqual(publisher, "Ace")
        driven = [" ".join(c.args[0][:2]) for c in run_mock.call_args_list]
        self.assertIn("bindery run", driven)
        reconcile, validate = self.capture.call_args_list
        self.assertEqual(
            reconcile.args[0].__module__, "cquarry_cli.intake.reconcile_file_metadata"
        )
        self.assertEqual(
            reconcile.args[1],
            [
                self.db_path,
                "--apply",
                "--repair-pdf",
                "--id",
                "10,11",
                "--backup-dir",
                os.path.join(self.temp_dir, "backups"),
            ],
        )
        self.assertEqual(
            validate.args[0].__module__, "cquarry_cli.intake.validate_metadata"
        )
        self.assertEqual(validate.args[1], [self.db_path])
        records = os.listdir(os.path.join(self.library, ".agents"))
        self.assertTrue(any(n.startswith("project_import_") for n in records))

    def test_already_tagged_books_are_skipped(self):
        self._rich_library()
        man_path = self._ready_manifest([10, 11])
        answers = self._answers()
        with (
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch(
                "cquarry_cli.run._run",
                return_value=mock.Mock(returncode=0, stderr="", stdout=""),
            ),
        ):
            rc = self._curate(man_path, self.db_path, answer_file=answers)
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        kept = con.execute(
            "SELECT COUNT(*) FROM books_tags_link WHERE book = 11"
        ).fetchone()[0]
        con.close()
        self.assertEqual(kept, 1)  # book 11 was not in the untagged batch set

    def _answers_raw(self, payload):
        path = os.path.join(self.temp_dir, "answers.json")
        with open(path, "w") as f:
            json.dump(payload, f)
        return path

    def _tags_of(self, book_id):
        con = sqlite3.connect(self.db_path)
        rows = [
            r[0]
            for r in con.execute(
                "SELECT t.name FROM books_tags_link l JOIN tags t "
                "ON t.id = l.tag WHERE l.book = ?",
                (book_id,),
            )
        ]
        con.close()
        return rows

    def _run_phase3_with(self, answers):
        self._rich_library()
        man_path = self._ready_manifest([10, 11])
        with (
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch(
                "cquarry_cli.run._run",
                return_value=mock.Mock(returncode=0, stderr="", stdout=""),
            ),
        ):
            return self._curate(man_path, self.db_path, answer_file=answers)

    def test_string_tags_refused_before_any_write(self):
        # #98: a JSON string where the per-book tag list belongs used to
        # commit one tag per CHARACTER at exit 0. The whole file is
        # validated before the writer opens, so the valid first answer
        # did not apply either.
        answers = self._answers_raw(
            {
                "10": {"tags": ["SciFi"], "comments_html": "<p>x</p>"},
                "11": {"tags": "Curated"},
            }
        )
        rc = self._run_phase3_with(answers)
        self.assertEqual(rc, 2)
        self.assertEqual(self._tags_of(10), [])
        self.assertEqual(self._tags_of(11), ["Fic.SciFi"])

    def test_non_object_answer_refused(self):
        answers = self._answers_raw({"10": ["tags", "Curated"]})
        rc = self._run_phase3_with(answers)
        self.assertEqual(rc, 2)
        self.assertEqual(self._tags_of(11), ["Fic.SciFi"])

    def test_non_object_fixes_refused(self):
        # A string 'fixes' died inside the writer (or iterated as
        # characters in the banned-field gate); it is a usage refusal.
        answers = self._answers_raw({"10": {"fixes": "publisher=Ace"}})
        rc = self._run_phase3_with(answers)
        self.assertEqual(rc, 2)
        self.assertEqual(self._tags_of(11), ["Fic.SciFi"])

    def test_authors_in_fixes_must_be_a_nonempty_string_list(self):
        answers = self._answers_raw(
            {
                "10": {"comments_html": "<p>Keep pending</p>"},
                "11": {"fixes": {"authors": "Sample Author"}},
            }
        )
        with mock.patch(
            "cquarry_cli.writeops.run_write_batch", return_value=0
        ) as writer:
            self.assertEqual(self._run_phase3_with(answers), 2)
        writer.assert_not_called()

    def test_non_string_comments_refused(self):
        answers = self._answers_raw({"10": {"comments_html": 42}})
        rc = self._run_phase3_with(answers)
        self.assertEqual(rc, 2)

    def test_empty_tag_list_is_accepted(self):
        # The valid shape the validation must not break: an empty list
        # means "no tags" (the issue's preserved-semantics bar). Only an
        # untagged import is curated, so there is never one to clear here.
        answers = self._answers_raw({"10": {"tags": []}})
        rc = self._run_phase3_with(answers)
        self.assertEqual(rc, 0)
        self.assertEqual(self._tags_of(10), [])

    def test_no_answers_and_no_tty_exits_two(self):
        # Issue #64: the isatty branch must be pinned SHUT, not left to
        # the environment -- under an interactive terminal the unmocked
        # probe returned True and the test hung on _prompt_answers'
        # input() waiting for keyboard input (it only ever passed on
        # headless CI, where stdin is not a tty).
        self._rich_library()
        man_path = self._ready_manifest([10])
        with (
            mock.patch("sys.stdin.isatty", return_value=False),
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
        ):
            rc = self._curate(man_path, self.db_path, answer_file=None)
        self.assertEqual(rc, 2)

    def test_interactive_eof_refuses_before_opening_writer(self):
        self._rich_library()
        man_path = self._ready_manifest([10])
        with (
            mock.patch("sys.stdin.isatty", return_value=True),
            mock.patch("builtins.input", side_effect=EOFError),
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry.write.WritableCalibreDB") as writer,
            redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(self._curate(man_path, self.db_path), 2)
        writer.assert_not_called()
        self.assertIn("input ended", err.getvalue())

    def test_phase3_refuses_when_calibre_is_running(self):
        # The same rail as phase 2 and set mode; the sweep found phase 3
        # opening a writable handle with no closed-Calibre check at all.
        self._rich_library()
        man_path = self._ready_manifest([10])
        answers = self._answers()
        with (
            mock.patch("cquarry_cli.guards.calibre_running", return_value=True),
            mock.patch("cquarry_cli.run._run") as run_mock,
        ):
            rc = self._curate(man_path, self.db_path, answer_file=answers)
        # Lock-class refusal (exit 1), unified with phase 2/setwrite.
        self.assertEqual(rc, 1)
        run_mock.assert_not_called()  # nothing mechanical, nothing written
        con = sqlite3.connect(self.db_path)
        untagged = con.execute(
            "SELECT COUNT(*) FROM books_tags_link WHERE book = 10"
        ).fetchone()[0]
        con.close()
        self.assertEqual(untagged, 0)

    def test_answer_file_may_not_name_banned_columns(self):
        # The fixes fallback set_custom_column would have taken
        # #reading_status from the answer file: the NON-NEGOTIABLES column.
        self._rich_library()
        man_path = self._ready_manifest([10])
        answers = os.path.join(self.temp_dir, "banned.json")
        with open(answers, "w") as f:
            json.dump({"10": {"fixes": {"#reading_status": "read"}}}, f)
        with (
            # The pre-answer environment gates (Calibre, the bindery
            # probe) restore hits so the ANSWER gate is what refuses.
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
        ):
            rc = self._curate(man_path, self.db_path, answer_file=answers)
        self.assertEqual(rc, 2)
        con = sqlite3.connect(self.db_path)
        kept = con.execute(
            "SELECT COUNT(*) FROM books_tags_link WHERE book = 10"
        ).fetchone()[0]
        con.close()
        self.assertEqual(kept, 0)  # refused before anything opened writable

    def test_mechanical_trouble_fails_the_verb(self):
        # bindery's rc 2 (trouble found) used to be a warning suppressed
        # under --quiet while a clean validator still exited 0.
        self._rich_library()
        man_path = self._ready_manifest([10])
        answers = self._answers()
        procs = [
            mock.Mock(returncode=2, stderr="trouble found", stdout=""),
            mock.Mock(returncode=0, stderr="", stdout=""),
            mock.Mock(returncode=0, stderr="", stdout=""),
        ]
        with (
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch("cquarry_cli.run._run", return_value=procs[0]),
        ):
            rc = self._curate(man_path, self.db_path, answer_file=answers)
        self.assertEqual(rc, 1)
        records = sorted(
            n
            for n in os.listdir(os.path.join(self.library, ".agents"))
            if n.startswith("project_import_")
        )
        with open(os.path.join(self.library, ".agents", records[-1])) as f:
            record = f.read()
        self.assertIn("bindery/reconcile trouble: yes", record)

    def test_bindery_residuals_the_seal_adjudicated_are_advisory(self):
        # Issue #548: phase 1 adjudicated the batch's cosmetic residuals
        # (the errors-are-nits flips recorded at seal), so a mechanical
        # re-sweep that finds NOTHING NEW -- decisions_needed 0, nothing
        # applied, no unreadable or rejected book -- must not fail the
        # stage the way batch 54's bindery exit 2 did over 13 nochange
        # books.
        self._rich_library()
        man_path = self._ready_manifest([10])
        answers = self._answers()
        report = {
            "ids": [10],
            "decisions_needed": [],
            "summary": {
                "repair": {
                    "accepted": 0,
                    "applied": 0,
                    "partial": 0,
                    "nochange": 1,
                    "equal": 0,
                    "unvalidated": 0,
                    "errors": 0,
                    "unreadable": 0,
                    "rejected": 0,
                }
            },
        }

        def fake_run(cmd, **kwargs):
            if "--json" in cmd:
                with open(cmd[cmd.index("--json") + 1], "w") as f:
                    json.dump(report, f)
            return mock.Mock(returncode=2, stderr="trouble found", stdout="")

        err = io.StringIO()
        with (
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch("cquarry_cli.run._run", side_effect=fake_run),
            redirect_stderr(err),
        ):
            rc = self._curate(man_path, self.db_path, answer_file=answers)
        self.assertEqual(rc, 0)
        self.assertIn("advisory", err.getvalue())
        with open(f"{man_path}.receipt.json") as f:
            receipt = json.load(f)
        stage = next(e for e in receipt["history"] if e["phase"] == "bindery")
        self.assertEqual(stage["exit_code"], 2)
        self.assertTrue(stage["advisory"])
        self.assertEqual(stage["repair"]["nochange"], 1)
        self.assertTrue(os.path.exists(f"{man_path}.bindery-phase3-report.json"))
        records = sorted(
            n
            for n in os.listdir(os.path.join(self.library, ".agents"))
            if n.startswith("project_import_")
        )
        with open(os.path.join(self.library, ".agents", records[-1])) as f:
            record = f.read()
        self.assertIn("bindery/reconcile trouble: no", record)

    def test_a_new_bindery_decision_is_still_trouble(self):
        # The #548 guard rail: an exit 2 whose report names a decision or
        # any applied/rejected/unreadable book is NEW trouble, not the
        # seal's adjudicated residuals, and still fails the verb.
        self._rich_library()
        man_path = self._ready_manifest([10])
        answers = self._answers()
        report = {
            "ids": [10],
            "decisions_needed": [{"kind": "lossy_consent", "path": "book.epub"}],
            "summary": {
                "repair": {
                    "accepted": 1,
                    "applied": 1,
                    "partial": 0,
                    "nochange": 0,
                    "equal": 0,
                    "unvalidated": 0,
                    "errors": 0,
                    "unreadable": 0,
                    "rejected": 0,
                }
            },
        }

        def fake_run(cmd, **kwargs):
            if "--json" in cmd:
                with open(cmd[cmd.index("--json") + 1], "w") as f:
                    json.dump(report, f)
            return mock.Mock(returncode=2, stderr="trouble found", stdout="")

        with (
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch("cquarry_cli.run._run", side_effect=fake_run),
        ):
            rc = self._curate(man_path, self.db_path, answer_file=answers)
        self.assertEqual(rc, 1)

    def test_resume_after_drift_names_what_changed_and_the_way_back(self):
        # Issue #546: a phase-3 apply whose own committed stages changed
        # library files no stage record had re-sealed left every resume
        # refusing with a bare "format or cover changed" line. The
        # refusal now names the drifted artifact and the way back.
        self._rich_library()
        man_path = self._ready_manifest([10])
        book = os.path.join(self.library, "x", "new", "New Import.epub")
        with open(book, "ab") as f:
            f.write(b"drifted")
        err = io.StringIO()
        with redirect_stderr(err):
            rc = self._curate(man_path, self.db_path, resume=True)
        self.assertEqual(rc, 2)
        text = err.getvalue()
        self.assertIn("format or cover changed", text)
        self.assertIn("content changed", text)
        self.assertIn("--rebaseline", text)

    def test_rebaseline_adopts_the_current_files_and_records_it(self):
        # The #546 recovery path: --resume --rebaseline adopts the
        # library's current files into the receipt (stage work completed
        # by hand, or the apply's own committed stages), records every
        # before/after in one history entry, and lets the resume finish.
        self._rich_library()
        man_path = self._ready_manifest([10])
        book = os.path.join(self.library, "x", "new", "New Import.epub")
        with open(book, "ab") as f:
            f.write(b"hand-completed stage work")
        with (
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch(
                "cquarry_cli.run._run",
                return_value=mock.Mock(returncode=0, stderr="", stdout=""),
            ),
        ):
            rc = self._curate(man_path, self.db_path, resume=True, rebaseline=True)
        self.assertEqual(rc, 0)
        with open(f"{man_path}.receipt.json") as f:
            receipt = json.load(f)
        entry = next(e for e in receipt["history"] if e["phase"] == "resume-rebaseline")
        (adopted,) = entry["books"].values()
        self.assertNotEqual(adopted["before"], adopted["after"])
        self.assertEqual(adopted["after"], receipt["books"]["book.epub"]["artifacts"])

    def test_rebaseline_still_refuses_a_changed_identity(self):
        # The adoption keeps every structural guard: a book whose UUID no
        # longer matches the receipt is drift the operator must resolve,
        # not file evidence to vouch for.
        self._rich_library()
        man_path = self._ready_manifest([10])
        con = sqlite3.connect(self.db_path)
        con.execute("UPDATE books SET uuid='changed-uuid' WHERE id=10")
        con.commit()
        con.close()
        err = io.StringIO()
        with redirect_stderr(err):
            rc = self._curate(man_path, self.db_path, resume=True, rebaseline=True)
        self.assertEqual(rc, 2)
        self.assertIn("UUID check failed", err.getvalue())

    def test_rebaseline_requires_resume(self):
        self._rich_library()
        man_path = self._ready_manifest([10])
        err = io.StringIO()
        with redirect_stderr(err):
            rc = self._curate(man_path, self.db_path, rebaseline=True)
        self.assertEqual(rc, 2)
        self.assertIn("goes with --resume", err.getvalue())

    def test_validator_failure_exits_one(self):
        self._rich_library()
        man_path = self._ready_manifest([10])
        # All three mechanical passes return 1; the validator's 1 is what
        # fails the verb. (The which patch restores the bindery probe the
        # suite hermetically blanks; without it the pre-check refuses
        # first and the test would pass for the wrong reason.)
        self.capture.side_effect = [
            mock.Mock(returncode=0, stderr="", stdout=""),
            mock.Mock(returncode=1, stderr="", stdout=""),
            mock.Mock(returncode=1, stderr="", stdout=""),
        ]
        with (
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch(
                "cquarry_cli.run._run",
                return_value=mock.Mock(returncode=1, stderr="", stdout=""),
            ),
        ):
            rc = self._curate(
                man_path, self.db_path, answer_file=self._answers(), quiet=True
            )
        self.assertEqual(rc, 1)

    def test_reconcile_exit_one_is_mechanical_trouble(self):
        # Issue #84's second half: reconcile's own 1 (its COMPLETED WITH
        # ERRORS contract: failed operations, unresolved drift) read as a
        # clean pass under the old `not in (0, 1)`. Now it fails the verb
        # and names itself in the durable record; its captured detail
        # reaches the console too.
        self._rich_library()
        man_path = self._ready_manifest([10])
        answers = self._answers()
        procs = [
            mock.Mock(returncode=0, stderr="", stdout=""),
            mock.Mock(
                returncode=1,
                stderr="COMPLETED WITH ERRORS: 2 residual(s)",
                stdout="",
            ),
            mock.Mock(returncode=0, stderr="", stdout=""),
        ]
        self.capture.side_effect = procs[1:]
        with (
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch("cquarry_cli.run._run", return_value=procs[0]),
        ):
            rc = self._curate(man_path, self.db_path, answer_file=answers)
        self.assertEqual(rc, 1)
        records = sorted(
            n
            for n in os.listdir(os.path.join(self.library, ".agents"))
            if n.startswith("project_import_")
        )
        with open(os.path.join(self.library, ".agents", records[-1])) as f:
            record = f.read()
        self.assertIn("bindery/reconcile trouble: yes", record)

    def test_validator_failure_keeps_stdout_and_stderr_under_quiet(self):
        self._rich_library()
        man_path = self._ready_manifest([10])
        answers = self._answers()
        ok = mock.Mock(returncode=0, stderr="", stdout="")
        invalid = mock.Mock(
            returncode=1,
            stdout="ERRORS: EVERY_BOOK_LANGUAGE",
            stderr="taxonomy warning",
        )
        # The second validator call reads the same errors as JSON.
        self.capture.side_effect = [ok, invalid, invalid]
        with (
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch("cquarry_cli.run._run", return_value=ok),
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(
                self._curate(man_path, self.db_path, answer_file=answers, quiet=True), 1
            )
        self.assertNotIn(invalid.stdout, out.getvalue())
        self.assertIn(invalid.stdout, err.getvalue())
        self.assertIn(invalid.stderr, err.getvalue())

    def test_missing_bindery_refuses_before_the_curation_batch(self):
        # Issue #84: the old shape raised FileNotFoundError AFTER the
        # curation batch had committed. The pre-check refuses first --
        # nothing mechanical runs, nothing curates, and the gate sits
        # with the pre-answer rails so the reviewer is never prompted.
        self._rich_library()
        man_path = self._ready_manifest([10])
        with (
            mock.patch("cquarry_cli.run.shutil.which", return_value=None),
            mock.patch("cquarry_cli.run._run") as run_mock,
        ):
            rc = self._curate(man_path, self.db_path, answer_file=self._answers())
        self.assertEqual(rc, 1)
        run_mock.assert_not_called()
        con = sqlite3.connect(self.db_path)
        curated = con.execute(
            "SELECT COUNT(*) FROM books_tags_link WHERE book = 10"
        ).fetchone()[0]
        con.close()
        self.assertEqual(curated, 0)


class TestEmbeddedStamps(unittest.TestCase):
    """The ebook-meta seam's parse (the 2026-09-18 seeding box): embedded
    metadata seeds the manifest, the filename parse is the fallback, and
    a wrong-format pubdate must never reach phase 2."""

    def _proc(self, stdout, returncode=0):
        return mock.Mock(returncode=returncode, stdout=stdout, stderr="")

    def test_labels_parse_into_stamps_and_identifiers_stay_out(self):
        # The real calibre 9.14 display form: padded labels, " : "
        # separator, authors joined with " & ". Identifiers are read but
        # never seeded (misidentification-prone).
        stdout = (
            "Title               : Probe Title\n"
            "Author(s)           : Ada Author & Bob B. Author\n"
            "Publisher           : Probe Press\n"
            "Languages           : eng\n"
            "Published           : 2001-05-01T04:00:00+00:00\n"
            "Identifiers         : isbn:9780123456789, goodreads:1234\n"
        )
        with mock.patch("cquarry_cli.run._run", return_value=self._proc(stdout)):
            stamps = _stamps_from_embedded("/tmp/probe.epub")
        self.assertEqual(
            stamps,
            {
                "title": "Probe Title",
                "authors": ["Ada Author", "Bob B. Author"],
                "publisher": "Probe Press",
                "language": "eng",
                "pubdate": "2001-05-01T04:00:00+00:00",
            },
        )
        self.assertNotIn("isbn", stamps)

    def test_multi_author_bracket_is_cut_before_the_split(self):
        # calibre renders N authors as `A & B [SortA & SortB]`: the
        # bracket wraps the WHOLE list. Splitting on " & " before cutting
        # it seeded the sort forms as phantom authors (the 2026-09-26
        # HFT 2nd-ed live case: 4 stamped authors seeded as 7).
        stdout = (
            "Title               : Probe Title\n"
            "Author(s)           : Ada Author & Bob B. Author & Cara Author"
            " & Dee Author [Author, Ada & Author, Bob B. & Author, Cara"
            " & Author, Dee]\n"
        )
        with mock.patch("cquarry_cli.run._run", return_value=self._proc(stdout)):
            stamps = _stamps_from_embedded("/tmp/probe.epub")
        self.assertEqual(
            stamps,
            {
                "title": "Probe Title",
                "authors": [
                    "Ada Author",
                    "Bob B. Author",
                    "Cara Author",
                    "Dee Author",
                ],
            },
        )

    def test_single_author_sort_suffix_is_cut(self):
        # The one-author display form `Name [Sort, Form]`: only the
        # display segment before the bracket seeds.
        stdout = (
            "Title               : T\nAuthor(s)           : Ada Author [Author, Ada]\n"
        )
        with mock.patch("cquarry_cli.run._run", return_value=self._proc(stdout)):
            stamps = _stamps_from_embedded("/tmp/probe.epub")
        self.assertEqual(stamps, {"title": "T", "authors": ["Ada Author"]})

    def test_unknown_author_placeholder_is_dropped(self):
        # Bare and bracketed Unknown forms both stay out of the seeds.
        for line in ("Unknown", "Unknown [Unknown]"):
            stdout = f"Title               : T\nAuthor(s)           : {line}\n"
            with mock.patch("cquarry_cli.run._run", return_value=self._proc(stdout)):
                stamps = _stamps_from_embedded("/tmp/probe.epub")
            self.assertEqual(stamps, {"title": "T"}, line)

    def test_year_only_pubdate_is_dropped(self):
        # cquarry's add_book raises on an unparseable pubdate: a bare
        # year (common in PDF metadata) must not seed one.
        stdout = "Title               : T\nPublished           : 2001\n"
        with mock.patch("cquarry_cli.run._run", return_value=self._proc(stdout)):
            stamps = _stamps_from_embedded("/tmp/probe.pdf")
        self.assertEqual(stamps, {"title": "T"})

    def test_a_failed_read_returns_none(self):
        with mock.patch(
            "cquarry_cli.run._run", return_value=self._proc("", returncode=1)
        ):
            self.assertIsNone(_stamps_from_embedded("/tmp/probe.epub"))

    def test_a_timeout_returns_none(self):
        with mock.patch(
            "cquarry_cli.run._run",
            side_effect=subprocess.TimeoutExpired(cmd="ebook-meta", timeout=120),
        ):
            self.assertIsNone(_stamps_from_embedded("/tmp/probe.epub"))

    def test_an_empty_read_is_a_dict_not_a_failure(self):
        # returncode 0 with nothing usable: the caller keeps the filename
        # seeds and records no failure.
        with mock.patch("cquarry_cli.run._run", return_value=self._proc("")):
            self.assertEqual(_stamps_from_embedded("/tmp/probe.epub"), {})


class TestPhaseFlagWiring(RunCase):
    """The 2026-09-20 test-gap audit's item 3: --quarantine/--stamp and
    phase 3's --answer-file were tested only at the run_phase1/run_phase3
    function level; the argv wiring (parser dest -> dispatch_run kwarg)
    was invisible. The phase functions are stubbed so this class pins
    exactly the dispatch contract, defaults included."""

    def _run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stderr(err), redirect_stdout(out):
            code = main(list(argv))
        return code

    def test_phase1_flags_reach_run_phase1(self):
        with mock.patch("cquarry_cli.run.run_phase1", return_value=0) as phase1:
            code = self._run_main(
                "run",
                "phase1",
                self.downloads,
                "--quarantine",
                "--stamp",
                "--db",
                self.db_path,
            )
        self.assertEqual(code, 0)
        phase1.assert_called_once_with(
            self.downloads,
            self.db_path,
            bindery_report=None,
            stamp=True,
            apply_lossy=False,
            quarantine=True,
            quiet=False,
            exclude_dirs=(),
            exclude_globs=(),
        )

    def test_phase1_exclusion_flags_reach_run_phase1(self):
        # Issue #230: both flags are repeatable and keep their order.
        with mock.patch("cquarry_cli.run.run_phase1", return_value=0) as phase1:
            code = self._run_main(
                "run",
                "phase1",
                self.downloads,
                "--exclude-dir",
                "homework",
                "--exclude-dir",
                "misc",
                "--exclude",
                "sample*",
                "--exclude",
                "*.pdf",
                "--db",
                self.db_path,
            )
        self.assertEqual(code, 0)
        self.assertEqual(phase1.call_args.kwargs["exclude_dirs"], ["homework", "misc"])
        self.assertEqual(phase1.call_args.kwargs["exclude_globs"], ["sample*", "*.pdf"])

    def test_phase1_flags_default_off(self):
        with mock.patch("cquarry_cli.run.run_phase1", return_value=0) as phase1:
            code = self._run_main("run", "phase1", self.downloads, "--db", self.db_path)
        self.assertEqual(code, 0)
        self.assertFalse(phase1.call_args.kwargs["stamp"])
        self.assertFalse(phase1.call_args.kwargs["quarantine"])
        self.assertFalse(phase1.call_args.kwargs["apply_lossy"])

    def test_phase3_answer_file_reaches_run_phase3(self):
        manifest_path = os.path.join(self.temp_dir, "batch.json")
        answer_path = os.path.join(self.temp_dir, "answers.json")
        with mock.patch("cquarry_cli.run.run_phase3", return_value=0) as phase3:
            code = self._run_main(
                "run",
                "phase3",
                "--manifest",
                manifest_path,
                "--answer-file",
                answer_path,
                "--db",
                self.db_path,
            )
        self.assertEqual(code, 0)
        phase3.assert_called_once_with(
            manifest_path,
            self.db_path,
            answer_file=answer_path,
            backup_dir=None,
            reviewed_associations=None,
            quiet=False,
            resume=False,
            rebaseline=False,
        )

    def test_phase3_answer_file_defaults_to_none(self):
        manifest_path = os.path.join(self.temp_dir, "batch.json")
        with mock.patch("cquarry_cli.run.run_phase3", return_value=0) as phase3:
            code = self._run_main(
                "run", "phase3", "--manifest", manifest_path, "--db", self.db_path
            )
        self.assertEqual(code, 0)
        self.assertIsNone(phase3.call_args.kwargs["answer_file"])

    def test_phase1_missing_dir_is_refused_before_the_library(self):
        # The usage guard fires before find_db, so a bad --db cannot turn
        # the argument problem into an environment failure.
        with mock.patch("cquarry_cli.run.run_phase1") as phase1:
            code = self._run_main("run", "phase1", "", "--db", self.db_path)
        self.assertEqual(code, 2)
        phase1.assert_not_called()


if __name__ == "__main__":
    unittest.main()
