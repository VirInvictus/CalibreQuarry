"""Issue pins for 5.24.2: ids and flags a command can't use are refused, and
files it can't read are reported (#494, #497, #498, #500, #502)."""

import contextlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from _fixtures import build_library

from cquarry_cli import epub_archive, epubdates
from cquarry_cli.cli import main

_CONTAINER = (
    '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
    '<rootfiles><rootfile full-path="{}" '
    'media-type="application/oebps-package+xml"/></rootfiles></container>'
)
_OPF = (
    '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
    '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">{}</metadata>'
    '<manifest><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
    '</manifest><spine toc="ncx"/></package>'
)


class _Case(unittest.TestCase):
    def setUp(self):
        self.library = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.library / "metadata.db"
        build_library(
            self.db,
            [
                {"book_id": 1, "title": "One", "authors": ("Le Guin| Ursula K.",)},
                {"book_id": 2, "title": "Two", "authors": ("Bob",)},
            ],
        )
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(["--db", str(self.db), *argv])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()


class TestQualityReport(_Case):
    def test_text_shows_only_the_window(self):
        code, out, _err = self.cli("--epub-quality", "--epub-quality-limit", "1")
        self.assertEqual(code, 0)
        self.assertIn("rows 1-1 of 2", out)
        self.assertEqual(out.count(": non-epub"), 1)

    def test_piped_authors_keep_their_surname(self):
        _code, out, _err = self.cli("--epub-quality", "--id", "1", "--format", "json")
        self.assertEqual(
            [b["authors"] for b in json.loads(out)["books"]], [["Le Guin, Ursula K."]]
        )

    def test_a_plan_needs_a_book_id(self):
        for value in ("abc", "", "0"):
            code, _out, err = self.cli("--epub-quality", f"--epub-quality-plan={value}")
            self.assertEqual(code, 2)
            self.assertIn("--epub-quality-plan takes one book id", err)

    def test_a_plan_takes_no_id(self):
        code, _out, err = self.cli(
            "--epub-quality", "--epub-quality-plan", "1", "--id", "2"
        )
        self.assertEqual(code, 2)
        self.assertIn("Remove --id", err)


class TestIdModifier(_Case):
    def test_id_scopes_the_quality_report(self):
        code, out, _err = self.cli("--epub-quality", "--id", "2")
        self.assertEqual(code, 0)
        self.assertIn("[2] Two", out)
        self.assertNotIn("One", out)

    def test_an_unknown_id_is_not_an_empty_report(self):
        code, out, err = self.cli("--epub-quality", "--id", "99")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("book 99 is not in this library", err)

    def test_modes_that_ignored_id_refuse_it(self):
        for mode in ("--stats", "--tags", "--recent=5", "--search=true"):
            with self.subTest(mode):
                code, out, err = self.cli(mode, "--id", "1")
                self.assertEqual((code, out), (2, ""))
                self.assertIn("--id is a modifier of --export-annotations", err)

    def test_the_machine_contract_names_its_owners(self):
        from cquarry_cli.cli import build_parser, read_mode_contracts

        owners = {
            contract["flag"]
            for contract in read_mode_contracts(build_parser()).values()
            if any(m["flag"] == "--id" for m in contract["modifiers"])
        }
        self.assertEqual(
            owners, {"--export-annotations", "--search-annotations", "--epub-quality"}
        )


class TestAnnotationUser(_Case):
    def test_a_user_name_may_hold_a_colon(self):
        with mock.patch(
            "cquarry.db.CalibreDB.get_annotations_filtered", return_value=[]
        ) as read:
            code, _out, err = self.cli("--export-annotations", "--user=local:alice:bob")
        self.assertEqual(code, 0, err)
        self.assertEqual(read.call_args.kwargs["user"], "alice:bob")
        self.assertEqual(read.call_args.kwargs["user_type"], "local")

    def test_a_real_conflict_is_still_refused(self):
        code, _out, err = self.cli(
            "--export-annotations", "--user-type", "web", "--user", "local:alice"
        )
        self.assertEqual(code, 2)
        self.assertIn("disagrees", err)


class TestCommandPrefix(_Case):
    def test_a_dashed_value_does_not_hide_the_command(self):
        code, out, err = self.cli("--set-title", "1", "-Title", "run", "status")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("Remove --set-title", err)

    def test_reconcile_takes_no_json_prefix(self):
        code, _out, err = self.cli(
            "--format", "json", "reconcile", str(self.db), "--id", "1"
        )
        self.assertEqual(code, 2)
        self.assertIn("Remove --format", err)

    def test_help_after_a_verb_is_about_that_verb(self):
        for argv, page in (
            (("run", "add", "--help", "book.epub"), "run add"),
            (("run", "phase1", "--help", "phase2"), "run phase1"),
            (("run", "--help", "phase2"), "run phase2"),
            (("run", "-h", "phase2", "--help"), "run phase2"),
        ):
            with self.subTest(argv):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(main(list(argv)), 0)
                self.assertTrue(out.getvalue().startswith(page), out.getvalue()[:80])


class TestDamagedArchives(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def _epub(self, *, opf_path="OEBPS/content.opf", damage=None):
        path = self.root / "book.epub"
        members = {
            "META-INF/container.xml": _CONTAINER.format(opf_path),
            "OEBPS/content.opf": _OPF.format("<dc:title>A</dc:title>"),
            "OEBPS/toc.ncx": '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"/>',
        }
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, text in members.items():
                archive.writestr(name, text)
        if damage:
            with zipfile.ZipFile(path) as archive:
                info = archive.getinfo(damage)
            data = bytearray(path.read_bytes())
            start = info.header_offset + 30 + len(info.filename.encode())
            data[start : start + info.compress_size] = b"\xff" * info.compress_size
            path.write_bytes(data)
        return path

    def test_each_damaged_document_is_reported(self):
        for name in ("META-INF/container.xml", "OEBPS/content.opf", "OEBPS/toc.ncx"):
            with self.subTest(name):
                errors = epubdates.epub_parse_errors(self._epub(damage=name))
                self.assertEqual([row[0] for row in errors], [name])
                self.assertIn("can't be read", errors[0][1])

    def test_an_encoded_package_path_is_followed(self):
        path = self._epub(opf_path="OEBPS%2Fcontent.opf")
        self.assertEqual(epubdates.epub_parse_errors(path), [])

    def test_a_file_that_is_no_archive_is_not_reported_twice(self):
        path = self.root / "junk.epub"
        path.write_bytes(b"junk")
        self.assertEqual(epubdates.epub_parse_errors(path), [])

    def test_the_xml_limit_holds_against_a_false_size(self):
        path = self.root / "big.epub"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("big.xml", b" " * 4096)
        with (
            zipfile.ZipFile(path) as archive,
            mock.patch.object(epub_archive, "MAX_XML_BYTES", 1024),
        ):
            member = archive.getinfo("big.xml")
            member.file_size = 10
            # zipfile stops at the declared size too, so the stream stands in
            # for one that doesn't.
            with (
                mock.patch.object(
                    archive, "open", return_value=io.BytesIO(b" " * 4096)
                ),
                self.assertRaises(epub_archive.EpubInspectionError) as caught,
            ):
                epub_archive.read_xml(archive, member)
        self.assertEqual(caught.exception.code, "xml_limit")

    def test_the_spine_reader_survives_damage(self):
        from cquarry_cli.modes.epub_quality import _spine_docs

        for name in ("META-INF/container.xml", "OEBPS/content.opf"):
            self.assertEqual(_spine_docs(self._epub(damage=name)), [])

    def test_a_database_identifier_is_plain_text(self):
        opf = _OPF.format(
            '<dc:identifier xmlns:opf="http://www.idpf.org/2007/opf" '
            'opf:scheme="URI">x</dc:identifier>'
        )
        out = epubdates.canonical_dc_identifiers(opf, {"custom": "a&amp;b"}, "u-1")
        self.assertIn(">a&amp;amp;b</dc:identifier>", out)
        # The file now holds that value, so the next pass changes nothing.
        self.assertEqual(
            epubdates.canonical_dc_identifiers(out, {"custom": "a&amp;b"}, "u-1"), out
        )


if __name__ == "__main__":
    unittest.main()
