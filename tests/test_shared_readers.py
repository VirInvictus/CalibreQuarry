"""The one EPUB package reader and the one hashing loop every read-only caller
shares (#508)."""

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from cquarry_cli import (
    acquisition,
    content_proof,
    db_ops_common,
    epub_archive,
    epubdates,
    streams,
)
from cquarry_cli.coverfind import declared_epub_cover
from cquarry_cli.intake import extract_stamp_evidence, stamp_epub
from cquarry_cli.modes.epub_quality import _spine_docs

_PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
_CONTAINER = (
    '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
    "<rootfiles>{}</rootfiles></container>"
)
_ROOTFILE = '<rootfile full-path="{}" media-type="application/oebps-package+xml"/>'
_OPF = (
    '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
    '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
    '<dc:identifier>9780140445688</dc:identifier><meta name="cover" content="art"/>'
    '</metadata><manifest><item id="art" href="my%20art.png" media-type="image/png"/>'
    '<item id="one" href="chapter%201.xhtml#top" media-type="application/xhtml+xml"/>'
    '</manifest><spine><itemref idref="one"/></spine></package>'
)


class TestPackageReaders(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def epub(self, *declared, opf_name="OEBPS/my book.opf", opf=_OPF, damage=None):
        path = self.root / "book.epub"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                epub_archive.CONTAINER_PATH,
                _CONTAINER.format("".join(map(_ROOTFILE.format, declared))),
            )
            archive.writestr(opf_name, opf)
            archive.writestr("OEBPS/my art.png", _PNG)
            archive.writestr("OEBPS/chapter 1.xhtml", "<p>The first page.</p>")
        if damage:
            with zipfile.ZipFile(path) as archive:
                info = archive.getinfo(damage)
            data = bytearray(path.read_bytes())
            start = info.header_offset + 30 + len(info.filename.encode())
            data[start : start + info.compress_size] = b"\xff" * info.compress_size
            path.write_bytes(data)
        return path

    def test_every_reader_follows_an_encoded_package_path(self):
        path = self.epub("OEBPS/my%20book.opf")
        self.assertEqual(_spine_docs(path), ["OEBPS/chapter 1.xhtml"])
        self.assertEqual(declared_epub_cover(str(path)), _PNG)
        self.assertEqual(epubdates.epub_parse_errors(path), [])
        self.assertIn("9780140445688", stamp_epub._opf_identifier_candidates(path))
        self.assertIn("first page", extract_stamp_evidence._epub_front(path)[0])

    def test_a_path_that_exists_as_written_is_not_decoded(self):
        path = self.epub("OEBPS/my%20book.opf", opf_name="OEBPS/my%20book.opf")
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(
                epub_archive.declared_package(archive), "OEBPS/my%20book.opf"
            )

    def test_readers_take_the_first_of_two_packages_and_writers_refuse(self):
        path = self.epub("OEBPS/my%20book.opf", "OEBPS/other.opf")
        self.assertEqual(_spine_docs(path), ["OEBPS/chapter 1.xhtml"])
        self.assertEqual(
            epub_archive.inspect_metadata_edit(path).code, "multiple_packages"
        )

    def test_damage_is_one_error_for_every_reader(self):
        name = "OEBPS/my book.opf"
        path = self.epub(name, damage=name)
        self.assertEqual(_spine_docs(path), [])
        self.assertIsNone(declared_epub_cover(str(path)))
        self.assertEqual([r[0] for r in epubdates.epub_parse_errors(path)], [name])
        for read in (
            stamp_epub._opf_identifier_candidates,
            extract_stamp_evidence._epub_front,
        ):
            with self.assertRaises(epub_archive.EpubInspectionError) as caught:
                read(path)
            self.assertEqual(caught.exception.code, "unreadable_member")

    def test_an_unknown_container_encoding_is_one_inspection_error(self):
        # #527: an XML declaration naming an encoding the parser does not
        # know used to raise a bare LookupError out of the write guard.
        path = self.root / "odd.epub"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(
                epub_archive.CONTAINER_PATH,
                '<?xml version="1.0" encoding="not-a-real-charset"?>'
                + _CONTAINER.format(_ROOTFILE.format("OEBPS/my book.opf")),
            )
            archive.writestr("OEBPS/my book.opf", _OPF)
        with zipfile.ZipFile(path) as archive:
            members = epub_archive.archive_members(archive)
            with self.assertRaises(epub_archive.EpubInspectionError) as caught:
                epub_archive.package_member(archive, members)
        self.assertEqual(caught.exception.code, "invalid_container")
        self.assertEqual(
            epub_archive.inspect_metadata_edit(path).code, "invalid_container"
        )

    def test_an_unknown_opf_encoding_is_reported_not_raised(self):
        # #527: the same declaration inside the package document rode a
        # raw ET.fromstring with no LookupError in the inspection tuple.
        path = self.root / "odd2.epub"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(
                epub_archive.CONTAINER_PATH,
                _CONTAINER.format(_ROOTFILE.format("OEBPS/my book.opf")),
            )
            archive.writestr(
                "OEBPS/my book.opf",
                '<?xml version="1.0" encoding="not-a-real-charset"?>' + _OPF,
            )
        self.assertEqual(
            epub_archive.inspect_metadata_edit(path).code, "unreadable_epub"
        )

    def test_an_oversized_package_is_not_read(self):
        path = self.epub("OEBPS/my book.opf")
        with mock.patch.object(epub_archive, "MAX_XML_BYTES", len(_OPF) - 1):
            self.assertEqual(_spine_docs(path), [])
            ((name, why),) = epubdates.epub_parse_errors(path)
            with self.assertRaises(epub_archive.EpubInspectionError):
                stamp_epub._opf_identifier_candidates(path)
        self.assertEqual(name, "OEBPS/my book.opf")
        self.assertIn("byte limit", why)

    def test_stamp_evidence_still_finds_an_undeclared_package(self):
        path = self.epub()
        self.assertIn("first page", extract_stamp_evidence._epub_front(path)[0])
        with zipfile.ZipFile(path) as archive:
            with self.assertRaises(epub_archive.EpubInspectionError) as caught:
                epub_archive.read_package(archive)
        self.assertEqual(caught.exception.code, "missing_package")


class TestHashing(unittest.TestCase):
    def test_every_hash_agrees_across_chunks(self):
        data = bytes(range(256)) * 40
        with tempfile.TemporaryDirectory() as tmp:
            path, copy = Path(tmp) / "a.bin", Path(tmp) / "b.bin"
            path.write_bytes(data)
            want = hashlib.sha256(data).hexdigest()
            with mock.patch.object(streams, "CHUNK_BYTES", 1000):
                self.assertEqual(streams.sha256_file(path), want)
                found = acquisition.fingerprint(path, copy_to=copy)
            self.assertEqual((found["sha256"], found["size"]), (want, len(data)))
            self.assertEqual(copy.read_bytes(), data)
            with zipfile.ZipFile(Path(tmp) / "a.zip", "w") as archive:
                archive.write(path, "a.bin")
                members = epub_archive.archive_members(archive)
                self.assertEqual(
                    content_proof._member_digests(archive, members), {"a.bin": want}
                )


class TestVerbJson(unittest.TestCase):
    def test_the_run_verbs_print_json_through_one_emitter(self):
        package = Path(db_ops_common.__file__).parent
        for name in ("db_files", "db_maintain", "db_annotations_notes", "run_config"):
            with self.subTest(name):
                source = (package / f"{name}.py").read_text(encoding="utf-8")
                self.assertNotRegex(source, r"print\(\s*json\.dumps")

    def test_the_emitter_keeps_names_readable(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            db_ops_common.emit_verb_json({"title": "Öst", "path": Path("a")})
        self.assertIn("Öst", out.getvalue())
        self.assertEqual(json.loads(out.getvalue()), {"title": "Öst", "path": "a"})


if __name__ == "__main__":
    unittest.main()
