"""Staged file writes (#386): copies are edited, compared, then installed.

The writers are stand-ins, so the suite runs without Calibre. Real Calibre
output is covered by the class at the end when the tools are installed."""

import contextlib
import hashlib
import io
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from _fixtures import build_library
from cquarry.db import CalibreDB

from cquarry_cli import content_proof, guards, integrate, stagedwrite
from cquarry_cli.cli import main
from cquarry_cli.content_proof import Unproven, prove
from cquarry_cli.stagedwrite import StagedWrite

OPF = """<package xmlns="http://www.idpf.org/2007/opf" version="2.0"
 unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="id">{uid}</dc:identifier><dc:title>{title}</dc:title>{meta}
</metadata><manifest><item id="a" href="a.xhtml" media-type="application/xhtml+xml"/>
<item id="b" href="b.xhtml" media-type="application/xhtml+xml"/>
<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>{items}
</manifest><spine toc="ncx">{spine}</spine></package>"""
SPINE = '<itemref idref="a"/><itemref idref="b"/>'
COVER_ITEM = '<item id="cover" href="cover.jpg" media-type="image/jpeg"/>'
COVER_META = '<meta name="cover" content="cover"/>'
NCX = """<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><head>
<meta name="dtb:uid" content="{uid}"/></head><navMap><navPoint id="n1">
<navLabel><text>{label}</text></navLabel><content src="a.xhtml"/></navPoint>
</navMap></ncx>"""


def jpeg(width, height, tail=b"pixels"):
    frame = struct.pack(">BHHB", 8, height, width, 0)
    return b"\xff\xd8\xff\xc0" + struct.pack(">H", len(frame) + 2) + frame + tail


def epub(path, *, title="Old", uid="old-id", label="One", spine=SPINE, **extra):
    members = {"a.xhtml": b"<p>First chapter</p>", "b.xhtml": b"<p>Second</p>"}
    cover = extra.pop("cover", None)
    members |= extra.pop("members", {})
    if cover is not None:
        members["cover.jpg"] = cover
    declared = cover is not None
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            '<container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            '<rootfile full-path="book.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        archive.writestr(
            "book.opf",
            OPF.format(
                uid=uid,
                title=title,
                spine=spine,
                items=(COVER_ITEM if declared else "") + extra.pop("items", ""),
                meta=COVER_META if declared else "",
            ),
        )
        archive.writestr("toc.ncx", NCX.format(uid=uid, label=label))
        for name, data in members.items():
            if data is not None:
                archive.writestr(name, data)
    return path


def mobi(path, *, title=b"Old", text=b"text record", cover=b"", layout=1):
    """A minimal database: header record, one text record, one image."""
    exth = [(100, b"Author"), (121, struct.pack(">I", layout)), (201, b"\0" * 4)]
    exth.append((503, title))
    block = b"".join(struct.pack(">II", k, len(v) + 8) + v for k, v in exth)
    block = b"EXTH" + struct.pack(">II", len(block) + 12, len(exth)) + block
    header = bytearray(232)
    header[16:20] = b"MOBI"
    header[20:24] = struct.pack(">I", 216)
    header[84:92] = struct.pack(">II", 232 + len(block), len(title))
    header[108:112] = struct.pack(">I", 2)
    header[128:132] = struct.pack(">I", 0x40)
    records = [bytes(header) + block + title, text, cover or jpeg(600, 800)]
    data = bytearray(78)
    data[60:68] = b"BOOKMOBI"
    data[76:78] = struct.pack(">H", len(records))
    at = 78 + 8 * len(records)
    for n, record in enumerate(records):
        data += struct.pack(">II", at, n)
        at += len(record)
    path.write_bytes(bytes(data) + b"".join(records))
    return path


def djvu(path, *, page=b"image", annotation=None):
    def chunk(name, data):
        return name + struct.pack(">I", len(data)) + data + b"\0" * (len(data) & 1)

    forms = b""
    if annotation is not None:
        forms += chunk(b"FORM", b"DJVI" + chunk(b"ANTa", annotation))
        page_extra = chunk(b"INCL", b"shared_anno.iff")
    else:
        page_extra = b""
    forms += chunk(b"FORM", b"DJVU" + page_extra + chunk(b"BG44", page))
    body = b"DJVM" + chunk(b"DIRM", b"%d" % len(forms)) + forms
    path.write_bytes(b"AT&T" + chunk(b"FORM", body))
    return path


class Folder(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def refused(self, code, first, second, fmt):
        with self.assertRaises(Unproven) as caught:
            prove(first, second, fmt)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        return str(caught.exception)


class TestEpubProof(Folder):
    def pair(self, before=None, after=None):
        return (
            epub(self.root / "before.epub", **(before or {})),
            epub(self.root / "after.epub", **(after or {})),
        )

    def test_metadata_and_the_ncx_book_id_may_change(self):
        evidence = prove(*self.pair(None, {"title": "New", "uid": "new-id"}), "EPUB")
        self.assertFalse(evidence["same"])
        self.assertEqual(evidence["cover"], [])

    def test_a_repacked_archive_is_the_same_content(self):
        self.assertTrue(prove(*self.pair(), "EPUB")["same"])

    def test_reading_content_changes_are_refused(self):
        cases = {
            "chapter": {"members": {"a.xhtml": b"<p>First chapte</p>"}},
            "lost chapter": {"members": {"b.xhtml": None}},
            "extra file": {"members": {"tracker.js": b"x"}},
            "contents label": {"label": "Two"},
            "reading order": {"spine": '<itemref idref="b"/><itemref idref="a"/>'},
            "skipped chapter": {
                "spine": '<itemref idref="a"/><itemref idref="b" linear="no"/>'
            },
            "manifest": {"items": '<item id="x" href="a.xhtml" media-type="t/x"/>'},
        }
        for name, after in cases.items():
            with self.subTest(name):
                self.refused("content_changed", *self.pair(None, after), "EPUB")

    def test_a_missing_cover_may_be_added_and_is_reported(self):
        evidence = prove(*self.pair(None, {"cover": jpeg(600, 800)}), "EPUB")
        self.assertEqual(evidence["cover"], ["cover.jpg"])

    def test_an_unreadable_file_is_refused(self):
        first, second = self.pair()
        second.write_bytes(second.read_bytes()[:200])
        self.refused("unreadable", first, second, "EPUB")


class TestOtherProofs(Folder):
    def test_mobi_metadata_may_change_but_text_and_layout_may_not(self):
        first = mobi(self.root / "a.azw3")
        for change, code in (
            ({"title": b"A much longer title"}, None),
            ({"text": b"text recorc"}, "content_changed"),
            ({"layout": 9}, "content_changed"),
        ):
            with self.subTest(change):
                second = mobi(self.root / "b.azw3", **change)
                if code:
                    self.refused(code, first, second, "AZW3")
                else:
                    self.assertEqual(prove(first, second, "AZW3")["cover"], [])

    def test_mobi_cover_change_is_reported(self):
        first = mobi(self.root / "a.mobi")
        second = mobi(self.root / "b.mobi", cover=jpeg(300, 400))
        self.assertEqual(prove(first, second, "MOBI")["cover"], ["record 2"])

    def test_zip_formats_allow_only_their_metadata_member(self):
        def docx(name, core, body):
            path = self.root / name
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("docProps/core.xml", core)
                archive.writestr("word/document.xml", body)
            return path

        first = docx("a.docx", "old", "body")
        prove(first, docx("b.docx", "new", "body"), "DOCX")
        self.refused("content_changed", first, docx("c.docx", "old", "bod"), "DOCX")

    def test_djvu_metadata_may_change_but_pages_and_links_may_not(self):
        listed = {}
        self.enterContext(
            mock.patch.object(
                content_proof, "_djvu_annotations", side_effect=lambda p: listed[p]
            )
        )
        first = djvu(self.root / "a.djvu")
        second = djvu(self.root / "b.djvu", annotation=b"(metadata)")
        listed[first] = b"select; remove-ant\n"
        added = (
            b'select; remove-ant\n# -----\nselect "shared_anno.iff"\nset-ant\n'
            b'(metadata\n\t(Author "A \\"B\\" (C)")\n\t(Title "T") )\n\n.\n'
        )
        listed[second] = added
        prove(first, second, "DJVU")
        listed[second] = added + b'(maparea "http://example.com" "" (rect 1 1 2 2))\n'
        self.refused("content_changed", first, second, "DJVU")
        listed[second] = added
        djvu(second, page=b"imagf", annotation=b"(metadata)")
        self.refused("content_changed", first, second, "DJVU")

    def test_a_pdf_without_evidence_is_refused(self):
        report = {"result": "unproven", "limits": ["qpdf is not installed"]}
        with mock.patch("cquarry_cli.intake.compare_pdf.compare", return_value=report):
            detail = self.refused("comparison_unavailable", "a", "b", "PDF")
        self.assertIn("qpdf is not installed", detail)

    def test_formats_without_a_comparison_are_refused(self):
        self.refused("unsupported_format", "a", "b", "FB2")


class TestCovers(unittest.TestCase):
    def test_image_sizes(self):
        png = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", 30, 40)
        self.assertEqual(content_proof.image_size(png), (30, 40))
        self.assertEqual(
            content_proof.image_size(b"GIF89a" + b"\x1e\0\x28\0"), (30, 40)
        )
        self.assertEqual(content_proof.image_size(jpeg(30, 40)), (30, 40))
        padded = b"\xff\xd8\xff\xe0\0\x04ab" + jpeg(30, 40)[2:]
        self.assertEqual(content_proof.image_size(padded), (30, 40))
        self.assertIsNone(content_proof.image_size(b"not an image"))

    def test_regressions(self):
        big, small = jpeg(1200, 1600), jpeg(300, 400)
        self.assertTrue(content_proof.cover_regressed(big, small, small))
        self.assertFalse(content_proof.cover_regressed(small, big, big))
        # The library cover is the file's own: the writer only recompressed it.
        self.assertTrue(content_proof.cover_regressed(big, jpeg(1200, 1600, b"q"), big))
        self.assertTrue(content_proof.cover_regressed(b"?", big, big))


class Library(Folder):
    """Two books: 1 has an EPUB and an AZW3, 2 has an EPUB."""

    def setUp(self):
        super().setUp()
        self.library = self.root / "library"
        self.backups = self.root / "backups"
        self.db_path = self.library / "metadata.db"
        self.epub = self.library / "one" / "One.epub"
        self.azw3 = self.library / "one" / "One.azw3"
        self.other = self.library / "two" / "Two.epub"
        for path in (self.epub, self.other):
            path.parent.mkdir(parents=True)
            epub(path)
        mobi(self.azw3)
        build_library(
            self.db_path,
            [
                {
                    "book_id": 1,
                    "title": "New",
                    "path": "one",
                    "formats": (("EPUB", "One", 1), ("AZW3", "One", 1)),
                },
                {
                    "book_id": 2,
                    "title": "Two",
                    "path": "two",
                    "formats": (("EPUB", "Two", 1),),
                },
            ],
        )
        self.enterContext(
            mock.patch.object(guards, "calibre_running", return_value=False)
        )
        self.before = {p: p.read_bytes() for p in (self.epub, self.azw3, self.other)}
        self.seen = []

    def embed(self, run, targets=None, **options):
        with (
            CalibreDB(str(self.db_path)) as db,
            StagedWrite(db, self.backups, "test") as staged,
        ):
            staged.embed(targets or {1: {"EPUB": self.epub}}, run, **options)
        return staged

    def writer(self, change=None, result=None):
        """A writer that retitles every staged EPUB, or applies ``change``."""

        def run(ids, library):
            self.seen.append((ids, library))
            for path in library.rglob("*.epub"):
                (change or (lambda p: epub(p, title="New")))(path)
            return result

        return run

    def size(self, book_id=1, fmt="EPUB"):
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            return con.execute(
                "SELECT uncompressed_size FROM data WHERE book=? AND format=?",
                (book_id, fmt),
            ).fetchone()[0]

    def assert_untouched(self, *paths):
        for path in paths or self.before:
            self.assertEqual(path.read_bytes(), self.before[path], path)


class TestStagedWrite(Library):
    def test_a_proven_edit_is_installed_and_the_original_kept(self):
        staged = self.embed(self.writer())
        (outcome,) = staged.outcomes
        self.assertEqual(outcome.result, "changed", outcome.detail)
        self.assertIn(b"New", zipfile.ZipFile(self.epub).read("book.opf"))
        self.assertEqual(self.size(), self.epub.stat().st_size)
        self.assertEqual(Path(outcome.original).read_bytes(), self.before[self.epub])
        self.assert_untouched(self.azw3, self.other)
        ids, library = self.seen[0]
        self.assertEqual(ids, [1])
        self.assertFalse(library.is_relative_to(self.library))
        receipt = json.loads(staged.receipt.read_text())
        self.assertEqual(receipt["schema"], stagedwrite.SCHEMA)
        (row,) = receipt["files"]
        self.assertEqual(row["before"]["size"], len(self.before[self.epub]))
        self.assertEqual(row["after"]["size"], self.epub.stat().st_size)
        self.assertEqual(
            sorted(p.name for p in staged.directory.iterdir()), ["1", "receipt.json"]
        )

    def test_a_failed_writer_changes_nothing_even_after_writing_output(self):
        staged = self.embed(self.writer(result="calibredb timed out"))
        (outcome,) = staged.outcomes
        self.assertEqual((outcome.result, outcome.code), ("failed", "writer_failed"))
        self.assert_untouched()
        self.assertEqual(self.size(), 1)
        self.assertIsNone(outcome.original)

    def test_a_size_capped_backup_dir_refuses_before_staging(self):
        # Issue #547: a tmpfs backup directory hit EDQUOT mid-batch and
        # the run presented as unrelated writer tracebacks. The preflight
        # refuses with the named shortfall before any copy is staged.
        fake = mock.Mock()
        fake.f_bavail = 1
        fake.f_frsize = 4096
        with mock.patch("os.statvfs", return_value=fake):
            with self.assertRaises(stagedwrite.StagingSpaceError) as caught:
                self.embed(self.writer())
        self.assertIn("cannot hold this batch", str(caught.exception))
        self.assertIn("bytes free", str(caught.exception))
        self.assertIn("--backup-dir", str(caught.exception))
        self.assert_untouched()

    def test_a_quota_refused_copy_names_the_filesystem(self):
        # The per-copy companion (#547): Errno 122/ENOSPC gets the
        # backup_fs_full class with the free space, not a bare copy
        # error.
        import errno

        def quota(src, dst):
            raise OSError(errno.EDQUOT, "Disk quota exceeded")

        with mock.patch("cquarry_cli.stagedwrite.shutil.copyfile", side_effect=quota):
            staged = self.embed(self.writer())
        (outcome,) = staged.outcomes
        self.assertEqual((outcome.result, outcome.code), ("failed", "staging_failed"))
        self.assertTrue(outcome.detail.startswith("backup_fs_full"), outcome.detail)
        self.assertIn("Disk quota exceeded", outcome.detail)
        self.assert_untouched()

    def test_one_failed_group_does_not_lose_the_others(self):
        def run(ids, library):
            problem = self.writer()(ids, library)
            return "timed out" if ids == [2] else problem

        staged = self.embed(
            run, {1: {"EPUB": self.epub}, 2: {"EPUB": self.other}}, chunk=1
        )
        self.assertEqual([o.result for o in staged.outcomes], ["changed", "failed"])
        self.assert_untouched(self.other)

    def test_lost_content_is_held(self):
        staged = self.embed(
            self.writer(lambda p: epub(p, title="New", members={"b.xhtml": None}))
        )
        (outcome,) = staged.outcomes
        self.assertEqual((outcome.result, outcome.code), ("held", "content_changed"))
        self.assertIn("b.xhtml", outcome.line())
        self.assert_untouched()

    def test_a_worse_cover_is_put_back_and_a_better_one_kept(self):
        big, small = jpeg(1200, 1600), jpeg(300, 400)
        for own, new, wins in ((big, small, big), (small, big, big)):
            with self.subTest(own=len(own), new=len(new)):
                epub(self.epub, cover=own)
                (self.epub.parent / "cover.jpg").write_bytes(new)
                staged = self.embed(
                    self.writer(lambda p: epub(p, title="New", cover=new))
                )
                (outcome,) = staged.outcomes
                self.assertEqual(outcome.result, "changed", outcome.detail)
                self.assertEqual(bool(outcome.cover), own is big)
                with zipfile.ZipFile(self.epub) as archive:
                    self.assertEqual(archive.read("cover.jpg"), wins)
                    self.assertIn(b"New", archive.read("book.opf"))

    def test_a_worse_mobi_cover_is_put_back(self):
        big = jpeg(1200, 1600)
        mobi(self.azw3, cover=big)
        (self.azw3.parent / "cover.jpg").write_bytes(jpeg(300, 400))

        def run(_ids, library):
            shrunk = jpeg(300, 400).ljust(len(big), b"\0")
            mobi(next(library.rglob("*.azw3")), title=b"New title", cover=shrunk)

        (outcome,) = self.embed(run, {1: {"AZW3": self.azw3}}).outcomes
        self.assertEqual(outcome.result, "changed", outcome.detail)
        self.assertTrue(outcome.cover)
        data = self.azw3.read_bytes()
        self.assertTrue(data.endswith(big))
        self.assertIn(b"New title", data)

    def test_a_database_failure_leaves_the_file_as_it_was(self):
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            con.execute(
                "CREATE TRIGGER broken BEFORE INSERT ON data BEGIN "
                "SELECT RAISE(ABORT, 'disk trouble'); END"
            )
            con.commit()
        (outcome,) = self.embed(self.writer()).outcomes
        self.assertEqual((outcome.result, outcome.code), ("failed", "install_failed"))
        self.assertIn("disk trouble", outcome.detail)
        self.assert_untouched()
        self.assertEqual(self.size(), 1)

    def test_a_file_changed_during_the_run_is_not_overwritten(self):
        def run(ids, library):
            self.writer()(ids, library)
            self.epub.write_bytes(b"someone else's edit")

        (outcome,) = self.embed(run).outcomes
        self.assertEqual(
            (outcome.result, outcome.code), ("failed", "changed_since_staging")
        )
        self.assertEqual(self.epub.read_bytes(), b"someone else's edit")
        self.assertEqual(Path(outcome.original).read_bytes(), self.before[self.epub])

    def test_opening_calibre_stops_the_rest_of_the_run(self):
        targets = {1: {"EPUB": self.epub}, 2: {"EPUB": self.other}}
        with mock.patch.object(guards, "calibre_running", return_value=True):
            staged = self.embed(self.writer(), targets, chunk=1)
        self.assertEqual([o.code for o in staged.outcomes], ["stopped", "stopped"])
        self.assertEqual(len(self.seen), 1)
        self.assert_untouched()

    def test_an_unchanged_copy_installs_nothing(self):
        staged = self.embed(self.writer(lambda p: epub(p)))
        (outcome,) = staged.outcomes
        self.assertEqual(outcome.result, "unchanged")
        self.assert_untouched()
        self.assertEqual(self.size(), 1)

    def test_a_missing_file_fails_alone(self):
        self.other.unlink()
        staged = self.embed(
            self.writer(), {2: {"EPUB": self.other}, 1: {"EPUB": self.epub}}
        )
        self.assertEqual([o.result for o in staged.outcomes], ["failed", "changed"])

    def test_single_file_writers_use_the_same_path(self):
        with (
            CalibreDB(str(self.db_path)) as db,
            StagedWrite(db, self.backups, "test") as staged,
        ):
            good = staged.edit(
                1, "EPUB", self.epub, lambda p: epub(p, title="New") and None
            )
            bad = staged.edit(2, "EPUB", self.other, lambda _p: "tool failed")
        self.assertEqual((good.result, bad.result), ("changed", "failed"))
        self.assert_untouched(self.other)


class TestFlush(Library):
    def setUp(self):
        super().setUp()
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            con.execute("INSERT INTO metadata_dirtied (book) VALUES (1)")
            con.commit()
        self.enterContext(
            mock.patch.object(integrate.shutil, "which", return_value="/x")
        )
        self.enterContext(
            mock.patch.object(integrate, "_flush_read_back", return_value=[])
        )

    def flush(self, *argv, apply=True):
        def calibredb(cmd, **_kwargs):
            library = Path(cmd[cmd.index("--library") + 1])
            self.writer()([], library)
            for path in library.rglob("*.azw3"):
                mobi(path, title=b"New")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        out, err = io.StringIO(), io.StringIO()
        extra = ["--apply", "--backup-dir", str(self.backups)] if apply else []
        with (
            mock.patch.object(integrate.subprocess, "run", side_effect=calibredb),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = main(["run", "flush", "--db", str(self.db_path), *extra, *argv])
        return code, out.getvalue(), err.getvalue()

    def test_every_format_gets_a_result_and_the_queue_is_kept(self):
        code, out, err = self.flush("--format", "json")
        self.assertEqual(code, 0, err)
        result = json.loads(out)["results"]
        self.assertEqual(
            {(f["format"], f["result"]) for f in result["files"]},
            {("EPUB", "changed"), ("AZW3", "changed")},
        )
        self.assertEqual((result["flushed"], result["queue_remaining"]), (1, 1))
        self.assertTrue(Path(result["receipt"]).is_file())
        self.assert_untouched(self.other)

    def test_an_unsupported_format_is_held_and_fails_the_run(self):
        fb2 = self.library / "one" / "One.fb2"
        fb2.write_bytes(b"<FictionBook/>")
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            con.execute(
                "INSERT INTO data (book, format, name, uncompressed_size) "
                "VALUES (1, 'FB2', 'One', 14)"
            )
            con.commit()
        code, out, err = self.flush("--format", "json")
        self.assertEqual(code, 1)
        result = json.loads(out)["results"]
        (held,) = result["held"]
        self.assertEqual(
            (held["format"], held["reason"]), ("FB2", "unsupported_format")
        )
        self.assertEqual(result["flushed"], 0)
        self.assertEqual(fb2.read_bytes(), b"<FictionBook/>")

    def test_the_dry_run_lists_files_covers_and_queues(self):
        (self.library / "one" / "cover.jpg").write_bytes(jpeg(3, 4))
        code, out, _err = self.flush("--format", "json", apply=False)
        self.assertEqual(code, 0)
        plan = json.loads(out)["plan"]
        self.assertEqual(
            {f["path"] for f in plan["files"]}, {str(self.epub), str(self.azw3)}
        )
        self.assertEqual(len(plan["covers_read"]), 1)
        self.assertIn("full_text", plan["queues_added"])
        self.assert_untouched()
        self.assertFalse(self.backups.exists())
        code, out, _err = self.flush(apply=False)
        self.assertIn(str(self.azw3), out)
        self.assertIn("reads 1 cover.jpg", out)

    def test_a_missing_file_is_reported_and_the_rest_continue(self):
        self.azw3.unlink()
        code, out, _err = self.flush("--format", "json", apply=False)
        self.assertEqual(code, 0)
        (row,) = [f for f in json.loads(out)["plan"]["files"] if f["format"] == "AZW3"]
        self.assertEqual((row["size"], row["reason"]), (None, "missing_file"))
        code, out, _err = self.flush("--format", "json")
        self.assertEqual(code, 1)
        self.assertEqual(
            [(f["format"], f["result"]) for f in json.loads(out)["results"]["files"]],
            [("AZW3", "held"), ("EPUB", "changed")],
        )

    def test_a_failed_embed_still_prints_json(self):
        # #444: scripts read the outcome from stdout, also on failure.
        with mock.patch.object(
            integrate, "normalize_epub", return_value=mock.Mock(dates=False)
        ):
            code, out, err = self.flush("--format", "json", "--quiet")
        self.assertEqual(code, 1)
        result = json.loads(out)["results"]
        self.assertEqual(result["flushed"], 0)
        (failed,) = [f for f in result["files"] if f["format"] == "EPUB"]
        self.assertEqual(failed["result"], "failed")
        self.assertIn("dc:date normalization failed", failed["detail"])
        self.assertIn("ERROR", err)

    def test_quiet_leaves_only_errors(self):
        # 5.14.0 (#444)
        self.assertEqual(self.flush("--quiet", apply=False), (0, "", ""))
        self.assertEqual(self.flush("--quiet"), (0, "", ""))
        self.assertEqual(self.flush("--quiet", "--ids", "2"), (0, "", ""))

    def test_no_backup_directory_is_refused_before_any_work(self):
        with (
            mock.patch.object(integrate.subprocess, "run") as run,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            code = main(["run", "flush", "--db", str(self.db_path), "--apply"])
        self.assertEqual(code, 2)
        self.assertIn("--backup-dir", err.getvalue())
        run.assert_not_called()


class TestRecovery(Library):
    """A process that dies mid-install, and the way back."""

    CRASH = (
        "import sys; from cquarry.write import WritableCalibreDB\n"
        "with WritableCalibreDB(sys.argv[1]) as db:\n"
        "    db.replace_format_file(1, 'EPUB', sys.argv[2])\n"
    )

    def crash(self, point="journal_installed"):
        # Another size than the original: after a same-size swap the row can't show
        # which file was committed, and cquarry 3.6 asks for a decision.
        candidate = epub(self.root / "new.epub", title="A newer title")
        done = subprocess.run(
            [sys.executable, "-c", self.CRASH, str(self.db_path), str(candidate)],
            env={**os.environ, "CQUARRY_TEST_CRASH_AFTER": point},
            capture_output=True,
        )
        self.assertEqual(done.returncode, 97, done.stderr)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["run", "recover", "--db", str(self.db_path), *argv])
        return code, out.getvalue(), err.getvalue()

    def test_a_pending_journal_fails_the_file_and_names_the_command(self):
        self.crash("journal_intent")
        (outcome,) = self.embed(self.writer()).outcomes
        self.assertEqual((outcome.result, outcome.code), ("failed", "recovery_pending"))
        self.assertIn("cquarry run recover", outcome.detail)
        self.assert_untouched()

    def test_every_write_door_names_the_command(self):
        self.crash()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = main(
                ["--db", str(self.db_path), "--remove-book", "1", "--confirm-remove"]
            )
        self.assertEqual(code, 1)
        self.assertIn("cquarry run recover", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def crash_in(self, code, point):
        done = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; from cquarry.write import WritableCalibreDB\n"
                f"with WritableCalibreDB(sys.argv[1]) as db: {code}",
                str(self.db_path),
            ],
            env={**os.environ, "CQUARRY_TEST_CRASH_AFTER": point},
            capture_output=True,
        )
        self.assertEqual(done.returncode, 97, done.stderr)

    def test_quiet_recovery_leaves_the_exit_code(self):
        self.crash()
        self.assertEqual(self.run_cli("--quiet"), (1, "", ""))
        code, out, err = self.run_cli("--quiet", "--format", "json")
        self.assertEqual((code, err), (1, ""))
        self.assertEqual(len(json.loads(out)["interrupted"]), 1)
        apply = ("--apply", "--backup-dir", str(self.backups), "--quiet")
        self.assertEqual(self.run_cli(*apply)[:2], (0, ""))

    def test_a_committed_move_is_finished(self):
        # 5.14.0 (#459): cquarry 3.5 journals file work after the commit too.
        self.crash_in("db.update_title(1, 'Renamed')", "queue_relayout_0")
        self.assertTrue(self.epub.exists())
        code, out, _err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("--apply finishes any file work left", out)
        code, out, err = self.run_cli("--apply", "--backup-dir", str(self.backups))
        self.assertEqual(code, 0, out + err)
        self.assertFalse(self.epub.exists())
        with CalibreDB(str(self.db_path)) as db:
            path = Path(db.get_formats(1)["EPUB"]["path"])
        self.assertIn("Renamed", path.name)
        self.assertEqual(path.read_bytes(), self.before[self.epub])

    def test_other_write_doors_name_the_command_too(self):
        # 5.14.0 (#459): these doors ended in a traceback or a bare message.
        self.crash_in("db.update_title(1, 'Renamed')", "queue_relayout_0")
        cover = self.root / "cover.jpg"
        cover.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 64)
        backup = ("--backup-dir", str(self.backups), "--apply")
        for argv in (
            ("cover", "--ids", "1", "--cover", str(cover)),
            ("trash", "--restore", "1"),
        ):
            with self.subTest(verb=argv[0]):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = main(["run", *argv, "--db", str(self.db_path), *backup])
                self.assertEqual(code, 1)
                text = out.getvalue() + err.getvalue()
                self.assertIn("cquarry run recover", text)
                self.assertIn("--acknowledge", text)
                self.assertNotIn("recover_interrupted()", text)

    def test_recover_lists_then_restores_the_earlier_file(self):
        self.crash()
        self.assertNotEqual(self.epub.read_bytes(), self.before[self.epub])
        code, out, _err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("one/One.epub", out)
        self.assertIn("puts the earlier file back", out)
        self.assertNotEqual(self.epub.read_bytes(), self.before[self.epub])
        self.assertEqual(self.run_cli("--apply")[0], 2)
        code, out, err = self.run_cli("--apply", "--backup-dir", str(self.backups))
        self.assertEqual(code, 0, out + err)
        self.assert_untouched()
        self.assertEqual(self.run_cli()[:2], (0, "No interrupted writes.\n"))

    def test_the_restoration_receipt_names_the_restored_file(self):
        # #492: through the verb, the engine reports both directions alike.
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            con.execute("INSERT INTO library_id (uuid) VALUES ('lib-uuid')")
            con.commit()
        self.crash()
        store = self.root / "ledger.jsonl"
        code, out, err = self.run_cli(
            "--apply",
            "--backup-dir",
            str(self.backups),
            "--preservation-store",
            str(store),
        )
        self.assertEqual(code, 0, out + err)
        receipt = json.loads(store.read_text())
        content = self.before[self.epub]
        (restored,) = receipt["objects"]
        self.assertEqual(
            (receipt["outcome"], receipt["facts"]["verdict"]),
            ("completed", "converged_before"),
        )
        self.assertEqual(
            (restored["digest"], restored["size"]),
            (hashlib.sha256(content).hexdigest(), len(content)),
        )

    def test_a_record_that_fits_neither_state_waits_for_a_decision(self):
        self.crash()
        self.epub.write_bytes(b"edited by hand")
        apply = ("--apply", "--backup-dir", str(self.backups), "--format", "json")
        code, out, _err = self.run_cli(*apply)
        self.assertEqual(code, 1)
        (tx,) = json.loads(out)["still_interrupted"]
        self.assertEqual(self.run_cli("--acknowledge", "nope")[0], 2)
        code, out, _err = self.run_cli("--acknowledge", tx, *apply)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.epub.read_bytes(), b"edited by hand")


@unittest.skipUnless(
    shutil.which("calibredb") and shutil.which("ebook-meta"), "needs Calibre"
)
class TestInstalledCalibre(Folder):
    def test_flush_embeds_through_the_real_writer(self):
        config = self.root / "config"
        config.mkdir()
        self.enterContext(
            mock.patch.dict(os.environ, {"CALIBRE_CONFIG_DIRECTORY": str(config)})
        )
        library = self.root / "library"
        library.mkdir()
        source = epub(self.root / "s.epub", title="Old", cover=jpeg(600, 800))
        for command in (
            ["add", "--with-library", str(library), str(source)],
            ["set_metadata", "--with-library", str(library), "1", "-f", "title:Fresh"],
        ):
            subprocess.run(
                ["calibredb", *command], check=True, capture_output=True, timeout=120
            )
        with (
            mock.patch.object(guards, "calibre_running", return_value=False),
            contextlib.redirect_stdout(io.StringIO()) as out,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            code = main(
                ["run", "flush", "--db", str(library / "metadata.db"), "--apply"]
                + ["--backup-dir", str(self.root / "backups"), "--format", "json"]
            )
        self.assertEqual(code, 0, err.getvalue())
        (row,) = json.loads(out.getvalue())["results"]["files"]
        self.assertEqual(row["result"], "changed")
        (book,) = library.rglob("*.epub")
        with zipfile.ZipFile(book) as archive:
            self.assertIn(b"Fresh", archive.read("book.opf"))
            self.assertEqual(archive.read("a.xhtml"), b"<p>First chapter</p>")


if __name__ == "__main__":
    unittest.main()
