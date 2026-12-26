"""Regression coverage for EPUB date, archive, and protection checks."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
import warnings
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest import mock

from _fixtures import build_library

from cquarry_cli.cli import main
from cquarry_cli.epub_archive import inspect_metadata_edit
from cquarry_cli.epubdates import (
    canonical_dc_dates,
    normalize_epub,
    normalize_epub_dates,
)


DC = "http://purl.org/dc/elements/1.1/"
OPF = (
    '<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="original">'
    '<metadata><dc:title xmlns:dc="' + DC + '">Title</dc:title>'
    '<dc:date xmlns:dc="' + DC + '">2015</dc:date>'
    '<dc:identifier id="original" xmlns:dc="' + DC + '">publisher-id</dc:identifier>'
    "</metadata></package>"
)


def make_epub(path, *, container_extra="", marker=None, entries=()):
    with zipfile.ZipFile(path, "w") as archive:
        archive.comment = b"Archive comment"
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="package.opf"/>'
            f"{container_extra}</rootfiles></container>",
        )
        archive.writestr("package.opf", OPF)
        if marker:
            archive.writestr(f"META-INF/{marker}", b"<fixture/>")
        for name, data in entries:
            archive.writestr(name, data)


class TestEpubPreservation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        incoming = self.root / "incoming"
        incoming.mkdir()
        self.path = incoming / "specimen.epub"

    def test_local_dc_namespace_survives_archive_rewrite(self):
        make_epub(self.path, entries=(("chapter.xhtml", b"<p>Fixture</p>"),))
        target = "2015-01-01T00:00:00Z"
        self.assertTrue(normalize_epub_dates(self.path, target))
        with zipfile.ZipFile(self.path) as archive:
            result = archive.read("package.opf").decode()
            date = ET.fromstring(result).find(f".//{{{DC}}}date")
            self.assertEqual(date.text, target)
            self.assertEqual(canonical_dc_dates(result, target), result)
            self.assertEqual(archive.comment, b"Archive comment")
            self.assertEqual(archive.read("chapter.xhtml"), b"<p>Fixture</p>")

    def test_date_insertion_does_not_use_a_sibling_namespace_binding(self):
        existing = f'<dc:date xmlns:dc="{DC}">2015</dc:date>'
        candidate = canonical_dc_dates(OPF.replace(existing, ""), "2015-01-01")
        date = ET.fromstring(candidate).find(f".//{{{DC}}}date")
        self.assertEqual(date.text, "2015-01-01")

    def test_archive_ambiguity_refuses_without_rewrite(self):
        for entries, rootfile, reason in (
            (
                (("chapter.xhtml", b"A"), ("chapter.xhtml", b"B")),
                "",
                "duplicate_member",
            ),
            (
                (("chapter.xhtml", b"A"), ("chapter.xhtml", b"A")),
                "",
                "duplicate_member",
            ),
            ((("a b.xhtml", b"A"), ("a%20b.xhtml", b"B")), "", "duplicate_member"),
            ((), '<rootfile full-path="alternate.opf"/>', "multiple_packages"),
        ):
            with (
                self.subTest(entries=entries, rootfile=rootfile),
                warnings.catch_warnings(),
            ):
                warnings.simplefilter("ignore", UserWarning)
                make_epub(self.path, container_extra=rootfile, entries=entries)
                before = self.path.read_bytes()
                self.assertFalse(normalize_epub_dates(self.path, "2016-02-01"))
                self.assertEqual(inspect_metadata_edit(self.path).code, reason)
                self.assertEqual(self.path.read_bytes(), before)

    def test_missing_container_or_oversize_member_refuses(self):
        make_epub(self.path, entries=(("chapter.xhtml", b"A" * 2048),))
        before = self.path.read_bytes()
        with mock.patch("cquarry_cli.epub_archive.MAX_ENTRY_BYTES", 1024):
            self.assertEqual(inspect_metadata_edit(self.path).code, "archive_limit")
            self.assertFalse(normalize_epub_dates(self.path, "2016-02-01"))
        self.assertEqual(self.path.read_bytes(), before)
        with zipfile.ZipFile(self.path, "w") as archive:
            archive.writestr("META-INF/container.xml", "<broken")
        self.assertEqual(inspect_metadata_edit(self.path).code, "invalid_container")

    def test_protected_publication_held_by_normalizer_and_stamp(self):
        for marker, reason in (
            ("encryption.xml", "protected_resources"),
            ("signatures.xml", "signed_epub"),
            ("rights.xml", "rights_metadata"),
        ):
            with self.subTest(marker=marker):
                make_epub(self.path, marker=marker)
                before = self.path.read_bytes()
                result = normalize_epub(
                    self.path,
                    date_target="2016-02-01",
                    identifiers={},
                    uuid="new-catalogue-uuid",
                )
                self.assertEqual(tuple(result), (False, False, False))
                stdout, stderr = io.StringIO(), io.StringIO()
                with (
                    contextlib.redirect_stdout(stdout),
                    contextlib.redirect_stderr(stderr),
                    mock.patch(
                        "cquarry_cli.intake.stamp_epub._check_tools", return_value=None
                    ),
                    mock.patch(
                        "cquarry_cli.intake.stamp_epub._run_ebook_meta"
                    ) as writer,
                ):
                    code = main(
                        [
                            "stamp",
                            "epub",
                            str(self.path),
                            "--title",
                            "Edited",
                            "--apply",
                            "--backup-dir",
                            str(self.root / "backups"),
                        ]
                    )
                self.assertEqual(code, 1, stderr.getvalue())
                self.assertIn(reason, stderr.getvalue())
                writer.assert_not_called()
                self.assertEqual(self.path.read_bytes(), before)

    def test_book_level_edits_hold_protected_epub_even_with_other_formats(self):
        library = self.root / "library"
        shelf = library / "book"
        shelf.mkdir(parents=True)
        epub = shelf / "book.epub"
        make_epub(epub, marker="signatures.xml")
        azw = shelf / "book.azw3"
        azw.write_bytes(b"other format")
        db_path = build_library(
            library / "metadata.db",
            [
                dict(
                    book_id=1,
                    title="Book",
                    path="book",
                    formats=(
                        ("EPUB", "book", epub.stat().st_size),
                        ("AZW3", "book", azw.stat().st_size),
                    ),
                )
            ],
        )
        with contextlib.closing(sqlite3.connect(db_path)) as connection:
            connection.execute("INSERT INTO metadata_dirtied (book) VALUES (1)")
            connection.commit()

        for command in (
            ["run", "flush", "--db", str(db_path), "--format", "json"],
            ["reconcile", str(library), "--format", "azw3"],
        ):
            with (
                self.subTest(command=command),
                contextlib.redirect_stdout(io.StringIO()) as stdout,
                contextlib.redirect_stderr(io.StringIO()) as stderr,
                mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
                mock.patch(
                    "cquarry_cli.intake.reconcile_file_metadata.calibre_running",
                    return_value=False,
                ),
                mock.patch(
                    "cquarry_cli.intake.reconcile_file_metadata.shutil.which",
                    return_value="/tool",
                ),
                mock.patch(
                    "cquarry_cli.intake.reconcile_file_metadata.file_metadata",
                    return_value={"title": "Old"},
                ),
                mock.patch(
                    "cquarry_cli.intake.reconcile_file_metadata.embed_calibredb"
                ) as reconcile_writer,
                mock.patch("cquarry_cli.integrate.subprocess.run") as flush_writer,
            ):
                code = main(
                    [*command, "--apply", "--backup-dir", str(self.root / "backups")]
                )
                self.assertEqual(code, 1, stdout.getvalue() + stderr.getvalue())
                if command[0] == "run":
                    (held,) = json.loads(stdout.getvalue())["results"]["held"]
                    self.assertEqual(held["reason"], "signed_epub")
                    self.assertEqual(held["book_id"], 1)
                else:
                    self.assertIn("held [signed_epub]", stdout.getvalue())
                reconcile_writer.assert_not_called()
                flush_writer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
