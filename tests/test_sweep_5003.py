"""Issue pins for 5.0.3: stamps keep covers and originals, and the intake,
plugin and batch verbs handle partial failures (#342, #356, #357, #358,
#360, #366, #368)."""

import argparse
import contextlib
import io
import json
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock

from _fixtures import build_library

from cquarry_cli import content_proof, integrate, manifest, run
from cquarry_cli.cli import main
from cquarry_cli.epubdates import EpubNormalization
from cquarry_cli.intake import stamp_epub, stamp_intake, stamp_pdf
from cquarry_cli.intake.common import parse_ebook_meta
from cquarry_cli.plugins import gates
from cquarry_cli.plugins.store import registry_path
from cquarry_cli.run_phases import phase1, phase2


def _done(code=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr=stderr)


def _png(width, height):
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    pixels = zlib.compress((b"\0" + b"\x40\x20\x60" * width) * height)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", pixels)
        + chunk(b"IEND", b"")
    )


def _cover_epub(path, cover):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        archive.writestr(
            "META-INF/container.xml",
            '<container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            '<rootfile full-path="OPS/book.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        archive.writestr(
            "OPS/book.opf",
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" '
            'unique-identifier="id">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:title>Real Title</dc:title><dc:creator>Real Author</dc:creator>"
            '<dc:identifier id="id">fixture</dc:identifier>'
            '<dc:language>en</dc:language><meta name="cover" content="cover"/>'
            '</metadata><manifest><item id="cover" href="cover.png" '
            'media-type="image/png"/><item id="c" href="c.xhtml" '
            'media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="c"/></spine></package>',
        )
        archive.writestr("OPS/cover.png", cover)
        archive.writestr(
            "OPS/c.xhtml",
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>C</title>'
            "</head><body><p>Fixture text.</p></body></html>",
        )


def _members(path):
    with zipfile.ZipFile(path) as archive:
        return {info.filename: archive.read(info) for info in archive.infolist()}


class _TempCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([str(arg) for arg in argv])
        return code, out.getvalue(), err.getvalue()


class TestManifestLocation(_TempCase):
    """#342."""

    def test_location_follows_the_library_layout(self):
        agents = str(self.root / ".agents" / "manifests")
        legacy = self.root / ".claude" / "manifests"
        self.assertEqual(manifest.manifests_dir(str(self.root)), agents)
        (self.root / ".claude").mkdir()
        self.assertEqual(manifest.manifests_dir(str(self.root)), agents)
        legacy.mkdir()
        self.assertEqual(manifest.manifests_dir(str(self.root)), str(legacy))
        (self.root / ".agents").mkdir()
        self.assertEqual(manifest.manifests_dir(str(self.root)), agents)

    def test_phase1_does_not_recreate_a_removed_claude_tree(self):
        library = self.root / "library"
        (library / ".agents").mkdir(parents=True)
        build_library(library / "metadata.db")
        downloads = self.root / "downloads"
        downloads.mkdir()
        _cover_epub(downloads / "Author - Title.epub", b"cover")
        with (
            mock.patch("cquarry_cli.run._screen_duplicates", return_value=set()),
            mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
            mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
            mock.patch("cquarry_cli.run._stamps_from_embedded", return_value={}),
        ):
            code = run.run_phase1(
                str(downloads), str(library / "metadata.db"), quiet=True
            )
        self.assertEqual(code, 0)
        self.assertEqual(
            len(list((library / ".agents" / "manifests").glob("*-batch.json"))), 1
        )
        self.assertFalse((library / ".claude").exists())


class TestPluginHost(_TempCase):
    """#356."""

    def test_backup_dir_is_validated_before_the_calibre_probe(self):
        db = build_library(self.root / "metadata.db")
        for backup in (str(self.root / "bak"), "   "):
            with (
                self.subTest(backup=backup),
                mock.patch("cquarry_cli.guards.calibre_running") as probe,
                self.assertRaises(ValueError),
            ):
                gates.WriteGate().apply(str(db), [], backup_dir=backup)
            probe.assert_not_called()

    def test_text_fetch_refuses_an_oversized_response(self):
        context = mock.Mock(plugin_name="p", capabilities=("network",))
        response = mock.MagicMock()
        read = response.__enter__.return_value.read
        read.side_effect = lambda size=-1: b"x" * (size if size > 0 else 50)
        log = gates._NetworkLog(context)
        with mock.patch("cquarry_cli.httpfetch.open_http", return_value=response):
            with self.assertRaisesRegex(ValueError, "exceeded 8 bytes"):
                log.fetch("https://example.invalid/x", max_bytes=8)
            with self.assertRaisesRegex(ValueError, "exceeded"):
                log.fetch("https://example.invalid/x")
        with self.assertRaisesRegex(ValueError, "positive"):
            log.fetch("https://example.invalid/x", max_bytes=0)


class TestPluginRunLibrary(_TempCase):
    """#356: a library directory resolves to its metadata.db."""

    def setUp(self):
        super().setUp()
        for name in (
            "CQUARRY_PLUGIN_HOME",
            "XDG_CONFIG_HOME",
            "XDG_CACHE_HOME",
            "XDG_DATA_HOME",
            "HOME",
        ):
            self.enterContext(
                mock.patch.dict("os.environ", {name: str(self.root / name)})
            )
        self.assertTrue(registry_path().is_relative_to(self.root))
        example = Path(__file__).parent / "example_echo"
        self.assertEqual(self.cli("plugin", "add", example)[0], 0)
        self.library = self.root / "library"
        self.library.mkdir()
        build_library(self.library / "metadata.db")

    def test_directory_and_missing_library(self):
        for argv in (
            ("--db", self.library, "plugin", "run", "example_echo", "hello"),
            ("plugin", "run", "--library", self.library, "example_echo", "hello"),
        ):
            with self.subTest(argv=argv):
                code, out, err = self.cli(*argv)
                self.assertEqual(code, 0, err)
                self.assertIn("0 book(s)", out)
        code, _out, err = self.cli(
            "plugin", "run", "--library", self.root / "gone", "example_echo", "hello"
        )
        self.assertEqual(code, 2)
        self.assertIn("Database not found", err)


class TestStampInputs(_TempCase):
    """#357."""

    def test_numeric_tags_survive_the_exiftool_read(self):
        reply = '[{"SourceFile": "x", "PDF:Title": 1984, "XMP-dc:Title": 2.50}]'
        with mock.patch.object(
            stamp_pdf, "_run_exiftool", return_value=_done(0, reply)
        ):
            tags = stamp_pdf._exiftool_arbitration_readback(Path("x.pdf"))
            self.assertEqual(tags["title"], ["1984", "2.50"])
            self.assertEqual(
                stamp_pdf._arbitrate_with_exiftool(
                    Path("x.pdf"), ["title"], "1984", [], "", ""
                ),
                [],
            )

    def test_isbn_prefix_spellings(self):
        for raw in (
            "isbn:9780306406157",
            "ISBN:978-0-306-40615-7",
            "urn:isbn:9780306406157",
            "9780306406157",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(stamp_intake._isbn_stamp([raw]), ("9780306406157", ""))

    def test_leading_hyphens_stay_values(self):
        for args in (
            stamp_epub._build_ebook_meta_args("-T", ["-A"], "-P", "9780306406157"),
            stamp_pdf._erase_ebook_meta_args("-T", ["-A"], "-P"),
        ):
            self.assertEqual(
                [a for a in args if a.startswith("--") and "=" not in a], []
            )
            self.assertIn("--title=-T", args)

    def test_a_blank_option_is_a_usage_error(self):
        # 5.13.2 (#442)
        for tool, name in (("pdf", "a.pdf"), ("epub", "a.epub")):
            target = self.root / name
            target.write_bytes(b"original")
            for flag in ("--title", "--author", "--publisher", "--isbn"):
                with self.subTest(tool=tool, flag=flag):
                    code, _out, err = self.cli(
                        *("stamp", tool, target, flag, "   ", "--apply"),
                        *("--backup-dir", self.root / "backup"),
                    )
                    self.assertEqual(code, 2)
                    self.assertIn(f"{flag} is blank", err)
                    self.assertFalse((self.root / "backup").exists())
                    self.assertEqual(target.read_bytes(), b"original")

    def test_a_failed_check_restores_the_original(self):
        # 5.13.2 (#442): both tools exit 0, but the stamp didn't hold.
        with (
            mock.patch.object(stamp_pdf, "_read_ebook_meta", return_value={}),
            mock.patch.object(stamp_pdf, "_verify", return_value=["title"]),
            mock.patch.object(
                stamp_pdf, "_arbitrate_with_exiftool", return_value=["title"]
            ),
        ):
            self._failed_stamp([_done(0)])
        self.assertEqual((self.root / "backup.pdf").read_bytes(), b"original")

    def _failed_stamp(self, exiftool, erase=None, sort=False):
        pdf, backup = self.root / "a.pdf", self.root / "backup.pdf"
        backup.write_bytes(b"original")
        pdf.write_bytes(b"original")

        def rebuild(path, _backup):
            path.write_bytes(b"rebuilt")
            return 1

        def write(_args):
            pdf.write_bytes(b"modified")
            return exiftool.pop(0)

        args = argparse.Namespace(title="T", author=["A"], publisher="", isbn="")
        with (
            mock.patch.object(stamp_pdf, "_run_exiftool", side_effect=write),
            mock.patch.object(stamp_pdf, "_is_parse_crash", return_value=True),
            mock.patch.object(stamp_pdf, "_crash_detail", return_value="crash"),
            mock.patch.object(stamp_pdf, "_rebuild_in_place", side_effect=rebuild),
            mock.patch.object(stamp_pdf, "_has_calibre_authorsort", return_value=sort),
            mock.patch.object(stamp_pdf, "_run_ebook_meta", return_value=erase),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertFalse(stamp_pdf._stamp_one(pdf, backup, args))
        self.assertEqual(pdf.read_bytes(), b"original")

    def test_failed_retry_restores_the_original(self):
        self._failed_stamp([_done(1), _done(1)])

    def test_failed_author_sort_erase_restores_the_original(self):
        self._failed_stamp([_done(0)], erase=_done(1), sort=True)


class TestCoverPreserved(_TempCase):
    """#366: a metadata stamp changes the OPF and nothing else."""

    def setUp(self):
        super().setUp()
        self.epub = self.root / "in" / "book.epub"
        self.epub.parent.mkdir()
        self.backups = self.root / "backups"

    def _stamp(self, title):
        return self.cli(
            "stamp", "epub", self.epub, "--title", title, "--author", "Real Author",
            "--apply", "--backup-dir", self.backups,
        )  # fmt: skip

    def _check(self, before, title):
        after = _members(self.epub)
        self.assertEqual(list(after), list(before))
        changed = {name for name in after if after[name] != before[name]}
        self.assertLessEqual(changed, {"OPS/book.opf"})
        self.assertIn(title, after["OPS/book.opf"].decode())
        self.assertIn('href="cover.png"', after["OPS/book.opf"].decode())
        with zipfile.ZipFile(self.epub) as archive:
            first = archive.infolist()[0]
            self.assertEqual(first.filename, "mimetype")
            self.assertEqual(first.compress_type, zipfile.ZIP_STORED)

    def test_recompressed_cover_is_restored(self):
        _cover_epub(self.epub, b"the original cover")
        before = _members(self.epub)

        def writer(args):
            path = Path(args[-1])
            members = _members(path)
            members["OPS/cover.png"] = b"smaller"
            members["OPS/book.opf"] = members["OPS/book.opf"].replace(
                b"Real Title", b"New Title"
            )
            with zipfile.ZipFile(path, "w") as archive:
                for name, data in members.items():
                    archive.writestr(name, data)
            return _done()

        with (
            mock.patch.object(stamp_epub, "_check_tools", return_value=None),
            mock.patch.object(stamp_epub, "_run_ebook_meta", side_effect=writer),
            mock.patch.object(
                stamp_epub,
                "_read_ebook_meta",
                return_value={"title": "New Title", "author(s)": "Real Author"},
            ),
        ):
            code, out, err = self._stamp("New Title")
        self.assertEqual(code, 0, out + err)
        self._check(before, "New Title")

    def test_failed_restore_leaves_the_input_untouched(self):
        _cover_epub(self.epub, b"cover")
        before = self.epub.read_bytes()
        with (
            mock.patch.object(stamp_epub, "_check_tools", return_value=None),
            mock.patch.object(stamp_epub, "_run_ebook_meta", return_value=_done()),
            mock.patch.object(stamp_epub, "restore_resources", return_value=False),
        ):
            code, _out, err = self._stamp("New Title")
        self.assertEqual(code, 1)
        self.assertIn("could not restore", err)
        self.assertEqual(self.epub.read_bytes(), before)

    @unittest.skipUnless(shutil.which("ebook-meta"), "needs Calibre's ebook-meta")
    def test_real_writer_keeps_a_large_cover(self):
        _cover_epub(self.epub, _png(1600, 2400))
        before = _members(self.epub)
        for title in ("Real Title", "New Title"):
            with self.subTest(title=title):
                code, out, err = self._stamp(title)
                self.assertEqual(code, 0, out + err)
                self._check(before, title)


class TestBatchVerbs(_TempCase):
    """#358."""

    def setUp(self):
        super().setUp()
        self.library = self.root / "library"
        books = []
        for number in (1, 2):
            folder = self.library / f"A/Book {number} ({number})"
            folder.mkdir(parents=True)
            (folder / "book.epub").write_bytes(b"book")
            books.append(
                dict(
                    book_id=number,
                    title=f"Book {number}",
                    path=f"A/Book {number} ({number})",
                    formats=(("EPUB", "book", 1),),
                )
            )
        self.db = build_library(self.library / "metadata.db", books)
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def _apply(self, *argv):
        return self.cli(
            "run", *argv, "--apply", "--backup-dir", self.root / "bak", "--db", self.db
        )

    def test_flush_timeout_still_normalizes_earlier_chunks(self):
        with contextlib.closing(sqlite3.connect(self.db)) as con:
            con.execute(
                "CREATE TABLE IF NOT EXISTS metadata_dirtied "
                "(id INTEGER PRIMARY KEY, book INTEGER NOT NULL)"
            )
            con.executemany(
                "INSERT INTO metadata_dirtied (book) VALUES (?)", [(1,), (2,)]
            )
            con.commit()
        with (
            mock.patch("cquarry_cli.integrate.shutil.which", return_value="/x"),
            mock.patch.object(integrate, "inspect_metadata_edit", return_value=None),
            mock.patch.object(
                integrate.subprocess,
                "run",
                side_effect=[_done(), subprocess.TimeoutExpired("calibredb", 1800)],
            ),
            mock.patch.object(
                integrate,
                "normalize_epub",
                side_effect=lambda path, **kw: (
                    path.write_bytes(b"normalized archive")
                    and EpubNormalization(True, True, True)
                ),
            ) as normalize,
            mock.patch.object(
                content_proof, "prove", return_value={"same": False, "cover": []}
            ),
            mock.patch.object(integrate, "_flush_read_back", return_value=[]),
        ):
            code, _out, err = self._apply("flush", "--chunk", "1")
        self.assertEqual(code, 1)
        self.assertIn("timed out", err)
        self.assertEqual(normalize.call_count, 1)
        with contextlib.closing(sqlite3.connect(self.db)) as con:
            sizes = [
                row[0]
                for row in con.execute(
                    "SELECT uncompressed_size FROM data ORDER BY book"
                )
            ]
        self.assertEqual(sorted(sizes), [1, 18])

    def test_one_bad_book_does_not_end_the_batch(self):
        writer = "cquarry_cli.integrate.WritableCalibreDB."

        def polish(cmd, **_kw):
            Path(cmd[-1]).write_bytes(b"polished")
            return _done()

        cover = self.root / "cover.png"
        cover.write_bytes(_png(2, 2))
        for argv, method in (
            (("polish", "--polish-ops", "smarten"), "replace_format_file"),
            (("cover", "--cover", str(cover)), "set_cover"),
            (("cover", "--remove-cover"), "remove_cover"),
        ):
            for error in (ValueError("bad book"), OSError("bad book")):
                with (
                    self.subTest(method=method, error=error),
                    mock.patch("cquarry_cli.integrate.shutil.which", return_value="/x"),
                    mock.patch.object(integrate.subprocess, "run", side_effect=polish),
                    mock.patch(writer + method, side_effect=[error, True]),
                ):
                    code, out, err = self._apply(
                        *argv, "--ids", "1,2", "--format", "json"
                    )
                    self.assertEqual(code, 1, err)
                    report = json.loads(out)
                    self.assertEqual(
                        [row["result"] for row in report["results"]],
                        ["failed", "applied"],
                    )
                    self.assertEqual((report["applied"], report["failed"]), (1, 1))
                    self.assertIn("bad book", report["results"][0]["detail"])


class TestManifestShapes(unittest.TestCase):
    """#360."""

    def test_wrong_inner_types_are_reported(self):
        def fresh():
            data = manifest.new_manifest("/downloads")
            manifest.add_file(data, manifest.new_file_entry("/downloads/a.epub"))
            return data

        def spoil(**changes):
            data = fresh()
            data["files"][0].update(changes)
            return data

        lossy = fresh()["files"][0]["lossy"]
        mixed = fresh()
        mixed["approved_for_import"] = ["/downloads/a.epub", 7, None]
        for data, needle in (
            (spoil(path=["a"]), "path"),
            (spoil(stamps=[]), "stamps must be an object"),
            (spoil(lossy={**lossy, "repairs": ["x"]}), "lossy repairs"),
            (mixed, "approved_for_import paths must be strings"),
        ):
            for pairing in (True, False):
                with self.subTest(needle=needle, pairing=pairing):
                    errors = manifest.validate(data, check_approval_pairing=pairing)
                    self.assertTrue(any(needle in e for e in errors), errors)

    def test_missing_fetch_tool_is_a_failed_lookup(self):
        with mock.patch.object(run, "_run", side_effect=FileNotFoundError("gone")):
            self.assertEqual(phase2._fetch_metadata("9780306406157", "/x"), "failed")

    def test_phase1_stamp_passes_values_as_values(self):
        seen = []

        def capture(tool, argv):
            seen.append(stamp_pdf.build_parser().parse_args(argv))
            return _done()

        with (
            mock.patch.object(
                run,
                "_stamps_from_filename",
                return_value={"title": "-Title", "authors": ["-Author", "B"]},
            ),
            mock.patch.object(run, "capture", side_effect=capture),
        ):
            stamped = phase1._drive_stamp(["-odd.pdf"], "/backups")
        self.assertEqual(stamped, ["-odd.pdf"])
        self.assertEqual(seen[0].title, "-Title")
        self.assertEqual(seen[0].author, ["-Author", "B"])
        self.assertEqual(seen[0].files, [str(Path("-odd.pdf").absolute())])


class TestCommentBoundaries(unittest.TestCase):
    """#368."""

    def _comments(self, *lines):
        return parse_ebook_meta("\n".join(lines), include_comments=True)["comments"]

    def test_html_paragraph_with_a_colon_stays_in_the_comment(self):
        paragraph = "<p>This is a sufficiently long paragraph: some more prose.</p>"
        self.assertEqual(
            self._comments(
                "Comments            : <div>",
                paragraph,
                "A bare line inside the element: still prose.",
                "</div>",
                "Status              : To Read",
            ),
            f"<div> {paragraph} A bare line inside the element: still prose. </div>",
        )

    def test_labels_end_the_comment(self):
        for label in (
            "Status              : To Read",
            "Exactly Twenty Chars: value",
            "Reading Progress Notes Column: some value",
            "Reading Progress Notes Column:",
        ):
            with self.subTest(label=label):
                self.assertEqual(
                    self._comments("Comments            : <p>Blurb.</p>", label),
                    "<p>Blurb.</p>",
                )

    def test_padded_label_ends_even_unclosed_markup(self):
        self.assertEqual(
            self._comments(
                "Comments            : <p>Cut off here",
                "Status              : To Read",
            ),
            "<p>Cut off here",
        )

    def test_void_elements_do_not_hold_the_comment_open(self):
        self.assertEqual(
            self._comments(
                "Comments            : <p>One.<br>Two.</p><hr/>",
                "Reading Progress Notes Column: some value",
            ),
            "<p>One.<br>Two.</p><hr/>",
        )

    def test_second_colon_in_a_prose_line_is_not_a_label(self):
        line = "Note: the second colon sits past column twenty: still prose."
        self.assertEqual(
            self._comments("Comments            : Blurb.", line), f"Blurb. {line}"
        )


if __name__ == "__main__":
    unittest.main()
