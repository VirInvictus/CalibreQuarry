"""Tests for reconcile_file_metadata.py: normalisation, parsing, the
per-format field diff, the post-embed EPUB passes, and main()'s wiring.
The installed command shares the same helpers as Phase 3."""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import sqlite3
import pathlib
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from xml.etree import ElementTree as ET

from _fixtures import SCHEMA as _FIXTURE_SCHEMA

from cquarry.db import CalibreDB
from cquarry_cli import epubdates as epd
from cquarry_cli.intake import reconcile_file_metadata as rfm
from cquarry_cli.intake import validate_metadata as val


def db_record(**over):
    base = {
        "id": 1,
        "title": "The Hobbit",
        "authors": ["J.R.R. Tolkien"],
        "series": "Middle-earth",
        "series_index": "1",
        "publisher": "Allen & Unwin",
        "pubdate": "1937-09-21 00:00:00+00:00",
        "languages": ["eng"],
        "tags": ["Fic.Fantasy.Classic"],
        "identifiers": {"isbn": "9780000000001"},
        "comments": "<p>A hobbit's tale.</p>",
        "formats": {},
    }
    base.update(over)
    return base


def file_meta(**over):
    base = {
        "title": "The Hobbit",
        "author(s)": "J.R.R. Tolkien [Tolkien, J.R.R.]",
        "series": "Middle-earth #1",
        "publisher": "Allen & Unwin",
        "published": "1937-09-21T00:00:00+00:00",
        "languages": "eng",
        "tags": "Fic.Fantasy.Classic",
        "identifiers": "isbn:9780000000001",
        "comments": "A hobbit's tale.",
    }
    base.update(over)
    return base


class TestNormalisation(unittest.TestCase):
    def test_norm_date_strips_time_and_sentinel(self):
        self.assertEqual(rfm.norm_date("2017-05-25T00:00:00+00:00"), "2017-05-25")
        self.assertEqual(rfm.norm_date("2017-05-25 00:00:00+00:00"), "2017-05-25")
        self.assertEqual(rfm.norm_date("0101-01-01 00:00:00+00:00"), "")
        # 5.13.2 (#439): the older sentinel is unset too.
        self.assertEqual(rfm.norm_date("0100-01-01 00:00:00+00:00"), "")
        self.assertEqual(rfm.canonical_date_target("0100-01-01 00:00:00+00:00"), "")
        self.assertEqual(rfm.norm_date("0100-01-02"), "0100-01-02")
        self.assertEqual(rfm.norm_date(None), "")
        self.assertEqual(rfm.norm_date("not a date"), "")

    def test_norm_comment_ignores_html_and_case(self):
        self.assertEqual(
            rfm.norm_comment("<p>Hello   World</p>"), rfm.norm_comment("hello world")
        )

    def test_comment_entities_compare_as_visible_text(self):
        self.assertEqual(
            rfm.norm_comment("<p>Cats &amp; Dogs &mdash; Vol.&nbsp;1</p>"),
            rfm.norm_comment("Cats & Dogs — Vol. 1"),
        )

    def test_norm_set(self):
        self.assertEqual(rfm.norm_set(["A", " a ", ""]), frozenset({"a"}))


class TestParsing(unittest.TestCase):
    def test_pdf_xmp_list_values_and_clears(self):
        response = SimpleNamespace(
            returncode=0,
            stdout='[{"Author":["First Writer","Second Writer"],"Publisher":["A Press"]}]',
        )
        with mock.patch.object(rfm.subprocess, "run", return_value=response) as run:
            meta = rfm.read_pdf_meta(Path("fixture.pdf"))
            self.assertEqual(meta["author(s)"], "First Writer & Second Writer")
            self.assertEqual(meta["publisher"], "A Press")
            rfm._run_exiftool(
                db_record(publisher=None, pubdate=None, tags=[]), Path("fixture.pdf")
            )
        args = run.call_args.args[0]
        for tag in ("XMP-dc:Publisher", "XMP-dc:Date", "Keywords", "XMP-dc:Subject"):
            self.assertIn(f"-{tag}=", args)

    def test_parse_series(self):
        self.assertEqual(rfm.parse_series("Card Mage #1"), ("card mage", "1"))
        self.assertEqual(rfm.parse_series("Foo #2.0"), ("foo", "2"))
        self.assertEqual(rfm.parse_series("Bar #0.5"), ("bar", "0.5"))
        self.assertEqual(rfm.parse_series(""), ("", ""))
        self.assertEqual(rfm.parse_series("No Index"), ("no index", ""))

    def test_parse_identifiers(self):
        self.assertEqual(
            rfm.parse_identifiers("isbn:9780123456789, amazon:B0ABC"),
            {"isbn": "9780123456789", "amazon": "b0abc"},
        )
        self.assertEqual(rfm.parse_identifiers(None), {})

    def test_parse_identifiers_keeps_spaces_inside_a_value(self):
        # A Library of Congress call number contains spaces. Splitting on
        # whitespace truncated it at the first space, so the file never matched
        # the database and the book stayed permanently "drifted".
        self.assertEqual(
            rfm.parse_identifiers(
                "google:95-xBXd4vn8C, isbn:9781591841661, lcc:BF637.S4 G63 2007"
            ),
            {
                "google": "95-xbxd4vn8c",
                "isbn": "9781591841661",
                "lcc": "bf637.s4 g63 2007",
            },
        )
        # A lone trailing value with no colon must not become a bogus entry.
        self.assertEqual(
            rfm.parse_identifiers("lcc:QA76.6 .C662 2009"),
            {"lcc": "qa76.6 .c662 2009"},
        )

    def test_djvused_unescape(self):
        # djvused prints non-ASCII as octal byte escapes; decode to UTF-8.
        self.assertEqual(rfm.djvused_unescape("Gr\\303\\266tschel"), "Grötschel")
        self.assertEqual(
            rfm.djvused_unescape("L\\303\\241szl\\303\\263 Lov\\303\\241sz"),
            "László Lovász",
        )
        self.assertEqual(rfm.djvused_unescape("Plain ASCII"), "Plain ASCII")

    def test_djvused_distinguishes_literal_and_octal_backslashes(self):
        self.assertEqual(rfm.djvused_unescape(r"\\303\\266"), r"\303\266")
        self.assertEqual(
            rfm.djvused_unescape(r"\"Héllo\" Gr\303\266tschel"), '"Héllo" Grötschel'
        )

    def test_comments_end_at_the_next_ebook_meta_label(self):
        # Issue #237: Calibre 9.21 prints the embedded custom columns AFTER
        # the Comments section, so "Comments is the last line" stopped
        # holding and every book with a custom value read as comment drift.
        # A field line is label.ljust(20) + ": "; a longer label is
        # unpadded, and an empty value leaves the bare label.
        text = (
            "Title               : beta reader\n"
            "Identifiers         : isbn:9780000000001\n"
            "Comments            : <p>Every weekday &amp; after dusk.</p>\n"
            "Second prose line of the blurb.\n"
            "Audience            : Brandon\n"
            "Reading Progress Notes Column: some value\n"
            "First Read          :\n"
        )
        fields = rfm.parse_ebook_meta(text, include_comments=True)
        self.assertEqual(
            fields["comments"],
            "<p>Every weekday &amp; after dusk.</p> Second prose line of the blurb.",
        )
        self.assertEqual(fields["title"], "beta reader")
        self.assertEqual(fields["identifiers"], "isbn:9780000000001")
        self.assertNotIn(
            "comments",
            rfm.diff_fields(
                db_record(
                    comments="<p>Every weekday &amp; after dusk.</p>"
                    "<p>Second prose line of the blurb.</p>"
                ),
                file_meta(comments=fields["comments"]),
                "EPUB",
            ),
        )

    def test_comment_prose_colons_stay_prose(self):
        # A blurb line with "word: text" inside the first 20 columns is
        # prose, not a field line (a label's colon sits at column 20+).
        text = (
            "Comments            : <p>Praise: a masterpiece.</p>\n"
            "Note: the colon here is well before column twenty.\n"
        )
        fields = rfm.parse_ebook_meta(text, include_comments=True)
        self.assertEqual(
            fields["comments"],
            "<p>Praise: a masterpiece.</p> "
            "Note: the colon here is well before column twenty.",
        )

    def test_comments_as_the_last_section_read_whole(self):
        # The pre-9.21 shape (Comments last) is unchanged: every following
        # line belongs to the comment.
        text = (
            "Title               : The Hobbit\n"
            "Comments            : A hobbit's tale.\n"
            "Continued on the next line.\n"
        )
        fields = rfm.parse_ebook_meta(text, include_comments=True)
        self.assertEqual(
            fields["comments"], "A hobbit's tale. Continued on the next line."
        )
        self.assertEqual(rfm.parse_ebook_meta(text), {"title": "The Hobbit"})

    def test_reconcile_tool_operands_are_files_even_with_leading_dash(self):
        path = Path("-library/book.file")
        with mock.patch.object(
            rfm.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=0, stdout="[{}]", stderr=""),
        ) as run:
            rfm.read_djvu_meta(path)
            rfm.read_ebook_meta(path)
            rfm.read_pdf_meta(path)
            rfm.embed_djvu({"title": "Example", "authors": []}, path)
            rfm._run_exiftool(
                {
                    "title": "Example",
                    "authors": [],
                    "tags": [],
                    "publisher": "",
                    "pubdate": "",
                },
                path,
            )
        self.assertEqual(run.call_count, 5)
        for call in run.call_args_list:
            self.assertIn(str(path.absolute()), call.args[0])
            self.assertNotIn(str(path), call.args[0])

    def test_parse_id_list(self):
        self.assertEqual(rfm.parse_id_list("6688,6690"), {6688, 6690})
        self.assertEqual(rfm.parse_id_list("1, 2 3"), {1, 2, 3})
        self.assertIsNone(rfm.parse_id_list("6688,foo"))

    def test_ids_from_flags_accumulates_repeated_flags(self):
        # Issue #75: `--id 12311 --id 12312` used to leave only 12312 (the
        # argparse default overwrote the earlier flag), so reconcile
        # processed one book in silence. The append action joins the
        # flags; the old comma-separated spelling keeps working.
        self.assertEqual(rfm.ids_from_flags(["12311", "12312"]), {12311, 12312})
        self.assertEqual(rfm.ids_from_flags(["6688,6690"]), {6688, 6690})
        self.assertEqual(rfm.ids_from_flags(["6688", "6690, 6691"]), {6688, 6690, 6691})
        self.assertIsNone(rfm.ids_from_flags(["6688", "foo"]))
        self.assertIsNone(rfm.ids_from_flags(None))
        # A wrapper's empty variable (`--id ""`) reads as no filter, the
        # pre-append reading of the empty string (review finding).
        self.assertIsNone(rfm.ids_from_flags([""]))

    def test_is_repairable_pdf_error(self):
        # A broken cross-reference table is qpdf-repairable; unrelated failures
        # (e.g. permissions) are not, so --repair-pdf should leave them alone.
        self.assertTrue(rfm.is_repairable_pdf_error("Error: Invalid xref table"))
        self.assertTrue(rfm.is_repairable_pdf_error("warning: file is damaged"))
        self.assertFalse(rfm.is_repairable_pdf_error("Error: Permission denied"))
        self.assertFalse(rfm.is_repairable_pdf_error(""))

    def test_embed_djvu_meta_is_explicit_utf8(self):
        # #536: the .meta tempfile wrote in the locale encoding, so an
        # LC_ALL=C process died on the first non-ASCII title. The write
        # is explicit UTF-8 now, whatever the process locale is.
        captured = {}

        def fake_run(argv, **kwargs):
            meta = argv[3].split('"', 2)[1]
            captured["bytes"] = pathlib.Path(meta).read_bytes()
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with mock.patch.object(rfm.subprocess, "run", side_effect=fake_run):
            failures = []
            ok = rfm.embed_djvu(
                {"id": 1, "title": "Vägen", "authors": ["Émilie"]},
                pathlib.Path("/x/d.djvu"),
                failures,
            )
        self.assertTrue(ok, failures)
        self.assertEqual(failures, [])
        self.assertIn('Title\t"Vägen"', captured["bytes"].decode("utf-8"))
        self.assertIn('Author\t"Émilie"', captured["bytes"].decode("utf-8"))


class TestDiff(unittest.TestCase):
    def test_in_sync_epub_has_no_drift(self):
        self.assertEqual(rfm.diff_fields(db_record(), file_meta(), "EPUB"), [])

    def test_title_drift(self):
        self.assertEqual(
            rfm.diff_fields(
                db_record(), file_meta(title="The Hobbit, Revised"), "EPUB"
            ),
            ["title"],
        )

    def test_author_sort_suffix_and_separators_ignored(self):
        # "[sort]" stripped, "&" split: still a match -> no drift.
        db = db_record(authors=["Neil Gaiman", "Terry Pratchett"])
        fm = file_meta(author_s="Neil Gaiman & Terry Pratchett [Gaiman, Neil]")
        fm["author(s)"] = fm.pop("author_s")
        self.assertNotIn("authors", rfm.diff_fields(db, fm, "EPUB"))

    def test_author_comma_is_part_of_the_name(self):
        # Regression: splitting on commas turned "Martin Luther King, Jr."
        # into two bogus authors, so the book reported as drifted forever,
        # even immediately after a successful re-embed.
        db = db_record(authors=["Martin Luther King, Jr."])
        fm = file_meta()
        fm["author(s)"] = "Martin Luther King, Jr."
        self.assertNotIn("authors", rfm.diff_fields(db, fm, "EPUB"))

    def test_author_semicolon_separator(self):
        # exiftool writes multi-author PDFs as "A & B"; ebook-meta can also
        # surface "A; B; C". Both separators must split to the same set.
        db = db_record(authors=["Brian Goetz", "Tim Peierls", "Joshua Bloch"])
        fm = file_meta()
        fm["author(s)"] = "Brian Goetz; Tim Peierls; Joshua Bloch"
        self.assertNotIn("authors", rfm.diff_fields(db, fm, "EPUB"))

    def test_pubdate_compares_date_only(self):
        self.assertEqual(
            rfm.diff_fields(db_record(), file_meta(published="1937-09-21"), "EPUB"), []
        )

    def test_identifier_drift_on_wrong_value(self):
        self.assertIn(
            "identifiers",
            rfm.diff_fields(
                db_record(), file_meta(identifiers="isbn:9789999999999"), "EPUB"
            ),
        )

    def test_identifier_missing_from_file_is_drift(self):
        # DB has an isbn the file lacks entirely.
        self.assertIn(
            "identifiers",
            rfm.diff_fields(db_record(), file_meta(identifiers="goodreads:1"), "EPUB"),
        )

    def test_extra_file_identifiers_are_not_drift(self):
        # File carries the curated isbn plus its own urn:uuid and an ean; the
        # curated id is present and both extras are FILE_ONLY_IDENTIFIERS
        # (the recorded legitimate extras), so no drift.
        fm = file_meta(
            identifiers="uri:urn:uuid:abc, ean:4057664648839, isbn:9780000000001"
        )
        self.assertNotIn("identifiers", rfm.diff_fields(db_record(), fm, "EPUB"))

    def test_deleted_db_identifier_still_in_file_is_drift(self):
        # Issue #11, the live class: the DB identifier was cleared but the
        # OPF still carries it (a deletion only queues OPF resync; reconcile
        # is the tool that embeds). DB-is-source-of-truth runs both
        # directions, and embed_metadata regenerates the OPF wholesale, so
        # this is drift --apply can close -- never a silent "in sync".
        db = db_record(identifiers={})
        fm = file_meta(identifiers="isbn:9780000000001, lcc:mlcm 2024/43047 (b)")
        self.assertIn("identifiers", rfm.diff_fields(db, fm, "EPUB"))

    def test_file_side_tracked_type_extra_is_drift(self):
        # A file-side identifier of an ordinary tracked type (not uri/ean)
        # that the DB lacks counts in the removal direction too; --apply
        # regenerates the OPF without it and the read-back converges.
        fm = file_meta(identifiers="isbn:9780000000001, goodreads:12345")
        self.assertIn("identifiers", rfm.diff_fields(db_record(), fm, "EPUB"))

    def test_comment_html_insensitive(self):
        # File stores plain text, DB stores HTML of the same blurb -> no drift.
        self.assertNotIn("comments", rfm.diff_fields(db_record(), file_meta(), "EPUB"))

    def test_comment_truncated_by_ebook_meta_is_not_drift(self):
        # ebook-meta truncates long comments; a prefix of the DB text is fine.
        fm = file_meta()
        fm["comments"] = "A hobbit's"  # prefix of "A hobbit's tale."
        self.assertNotIn("comments", rfm.diff_fields(db_record(), fm, "EPUB"))

    def test_comment_empty_or_divergent_is_drift(self):
        fm = file_meta()
        fm["comments"] = ""
        self.assertIn("comments", rfm.diff_fields(db_record(), fm, "EPUB"))
        fm["comments"] = "A completely different blurb"
        self.assertIn("comments", rfm.diff_fields(db_record(), fm, "EPUB"))

    def test_pdf_ignores_tags_series_comments_and_pubdate(self):
        # PDF compares title/author/publisher only. Tags, series, comments, and
        # pubdate (timezone-fuzzy in PDF XMP) must not be reported for PDF.
        fm = file_meta(
            tags="Totally.Different.Tag", series="Other #9", published="1999-01-01"
        )
        fm["comments"] = "completely different blurb"
        self.assertEqual(rfm.diff_fields(db_record(), fm, "PDF"), [])

    def test_pdf_publisher_drift_caught(self):
        self.assertEqual(
            rfm.diff_fields(db_record(), file_meta(publisher="Wrong House"), "PDF"),
            ["publisher"],
        )

    def test_pdf_title_drift_still_caught(self):
        self.assertEqual(
            rfm.diff_fields(db_record(), file_meta(title="Wrong"), "PDF"), ["title"]
        )

    def test_djvu_only_title_and_author(self):
        # publisher drift ignored for DJVU; title drift caught.
        fm = file_meta(title="Wrong", publisher="Other")
        self.assertEqual(rfm.diff_fields(db_record(), fm, "DJVU"), ["title"])

    def test_missing_file_field_counts_as_drift(self):
        fm = file_meta()
        del fm["series"]
        self.assertIn("series", rfm.diff_fields(db_record(), fm, "EPUB"))


class TestPdfRepairCleanup(unittest.TestCase):
    """embed_pdf must delete the `.~qpdf-orig` backup that `qpdf --replace-input`
    leaves behind, so these full-size copies do not pile up in the library tree."""

    def _run(self, exiftool_results, qpdf_returncode, make_backup=True):
        with tempfile.TemporaryDirectory() as d:
            pdf = Path(d) / "book.pdf"
            pdf.write_bytes(b"%PDF-1.4\n")
            backup = pdf.with_name(pdf.name + ".~qpdf-orig")
            if make_backup:
                backup.write_bytes(b"old broken copy")
            with (
                mock.patch.object(rfm, "_run_exiftool", side_effect=exiftool_results),
                mock.patch.object(rfm.shutil, "which", return_value="/test/qpdf"),
                mock.patch.object(
                    rfm.subprocess,
                    "run",
                    return_value=SimpleNamespace(
                        returncode=qpdf_returncode, stdout="4", stderr=""
                    ),
                ),
            ):
                ok = rfm.embed_pdf({"id": 1}, pdf, repair=True)
            return ok, backup.exists()

    def test_page_count_change_restores_original_and_removes_qpdf_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "book.pdf"
            original = b"%PDF-1.4 original fixture"
            pdf.write_bytes(original)
            duplicate = pdf.with_name(pdf.name + ".~qpdf-orig")

            def qpdf(args, **_kwargs):
                if "--show-npages" in args:
                    pages = "2" if pdf.read_bytes() == original else "3"
                    return SimpleNamespace(returncode=0, stdout=pages, stderr="")
                duplicate.write_bytes(original)
                pdf.write_bytes(b"%PDF-1.4 modified fixture")
                return SimpleNamespace(returncode=3, stdout="", stderr="warnings")

            with (
                mock.patch.object(rfm.shutil, "which", return_value="/usr/bin/qpdf"),
                mock.patch.object(rfm.subprocess, "run", side_effect=qpdf),
                mock.patch.object(
                    rfm,
                    "_run_exiftool",
                    return_value=SimpleNamespace(
                        returncode=1, stderr="Error: Invalid xref table"
                    ),
                ) as writer,
            ):
                self.assertFalse(rfm.embed_pdf({"id": 1}, pdf, repair=True))
            writer.assert_called_once()
            self.assertEqual(pdf.read_bytes(), original)
            self.assertFalse(duplicate.exists())

    def test_backup_removed_after_successful_repair(self):
        results = [
            SimpleNamespace(returncode=1, stderr="Error: Invalid xref table"),
            SimpleNamespace(returncode=0, stderr=""),  # retry after qpdf succeeds
        ]
        ok, backup_exists = self._run(results, qpdf_returncode=0)
        self.assertTrue(ok)
        self.assertFalse(backup_exists)

    def test_missing_backup_does_not_raise(self):
        # qpdf may not leave a backup (or it was already gone); unlink must no-op.
        results = [
            SimpleNamespace(returncode=1, stderr="warning: file is damaged"),
            SimpleNamespace(returncode=0, stderr=""),
        ]
        ok, _ = self._run(results, qpdf_returncode=3, make_backup=False)
        self.assertTrue(ok)


class TestVerifyEmbedded(unittest.TestCase):
    """The post-embed read-back (the #9177 class): embed_metadata exited 0
    while the EPUB kept its own dc:date, so the file stayed drifted forever
    with nothing on the record. verify_embedded re-diffs every claimed file."""

    def test_in_sync_after_embed_has_no_residual(self):
        with mock.patch.object(rfm, "file_metadata", return_value=file_meta()) as fm:
            residuals = rfm.verify_embedded([(db_record(), Path("/x/a.epub"), "EPUB")])
        self.assertEqual(residuals, [])
        fm.assert_called_once_with(Path("/x/a.epub"), "EPUB")

    def test_pubdate_still_old_is_a_residual(self):
        # The live shape: the writer reported success, the file kept its
        # original EPUB3 dc:date, the pubdate still differs.
        with mock.patch.object(
            rfm, "file_metadata", return_value=file_meta(published="2010-10-25")
        ):
            residuals = rfm.verify_embedded([(db_record(), Path("/x/a.epub"), "EPUB")])
        self.assertEqual(len(residuals), 1)
        bid, title, fmt, drift = residuals[0]
        self.assertEqual(bid, 1)
        self.assertEqual(fmt, "EPUB")
        self.assertEqual(drift, ["pubdate"])

    def test_unreadable_read_back_is_a_residual(self):
        # Silence must not stand in for a file nobody could re-read.
        with mock.patch.object(rfm, "file_metadata", return_value=None):
            residuals = rfm.verify_embedded([(db_record(), Path("/x/a.epub"), "EPUB")])
        self.assertEqual(len(residuals), 1)
        self.assertEqual(residuals[0][3], ["<unreadable after embed>"])


class TestVerifyWiring(unittest.TestCase):
    """main()'s verify-after-embed wiring: the function tests pin
    verify_embedded's branches; these drive main() past a mocked rc-0
    embed whose read-back still (or no longer) drifts, which is the
    #9177 shape the whole feature exists for."""

    def setUp(self):
        # These wiring tests use placeholder format bytes and mock all writers.
        self.enterContext(
            mock.patch.object(rfm, "inspect_metadata_edit", return_value=None)
        )
        state = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"XDG_STATE_HOME": state}))

    def _library(self, tmp, fmt="EPUB"):
        root = pathlib.Path(tmp)
        con = sqlite3.connect(root / "metadata.db")
        con.executescript(
            """
            CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT, sort TEXT,
                author_sort TEXT, timestamp TEXT, pubdate TEXT, series_index REAL,
                path TEXT, uuid TEXT, last_modified TEXT, has_cover INTEGER);
            CREATE TABLE ratings (id INTEGER PRIMARY KEY, rating INTEGER);
            CREATE TABLE books_ratings_link (id INTEGER PRIMARY KEY, book INT, rating INT);
            CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT, sort TEXT, link TEXT);
            CREATE TABLE books_authors_link (id INTEGER PRIMARY KEY, book INT, author INT);
            CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE books_tags_link (id INTEGER PRIMARY KEY, book INT, tag INT);
            CREATE TABLE languages (id INTEGER PRIMARY KEY, lang_code TEXT);
            CREATE TABLE books_languages_link (id INTEGER PRIMARY KEY, book INT, lang_code INT, item_order INT);
            CREATE TABLE publishers (id INTEGER PRIMARY KEY, name TEXT, sort TEXT);
            CREATE TABLE books_publishers_link (id INTEGER PRIMARY KEY, book INT, publisher INT);
            CREATE TABLE series (id INTEGER PRIMARY KEY, name TEXT, sort TEXT);
            CREATE TABLE books_series_link (id INTEGER PRIMARY KEY, book INT, series INT);
            CREATE TABLE identifiers (id INTEGER PRIMARY KEY, book INT, type TEXT, val TEXT);
            CREATE TABLE comments (id INTEGER PRIMARY KEY, book INT, text TEXT);
            CREATE TABLE data (id INTEGER PRIMARY KEY, book INT, format TEXT, name TEXT,
                uncompressed_size INT);
            """
        )
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "series_index,path,uuid) VALUES (1,'The Hobbit','Hobbit, The','T',"
            "'2024-01-01','1937-09-21 00:00:00+00:00',1.0,'a/b','u1')"
        )
        con.execute("INSERT INTO authors (id,name) VALUES (1,'J.R.R. Tolkien')")
        con.execute("INSERT INTO books_authors_link (book,author) VALUES (1,1)")
        con.execute("INSERT INTO languages (id,lang_code) VALUES (1,'eng')")
        con.execute(
            "INSERT INTO books_languages_link (book,lang_code,item_order) VALUES (1,1,0)"
        )
        # Match the module-level file_meta() helper's tag and isbn, so its
        # default dict reads as fully in-sync against this fixture.
        con.execute("INSERT INTO tags (id,name) VALUES (1,'Fic.Fantasy.Classic')")
        con.execute("INSERT INTO books_tags_link (book,tag) VALUES (1,1)")
        con.execute(
            "INSERT INTO identifiers (book,type,val) VALUES (1,'isbn','9780000000001')"
        )
        con.execute("INSERT INTO series (id,name) VALUES (1,'Middle-earth')")
        con.execute("INSERT INTO books_series_link (book,series) VALUES (1,1)")
        con.execute("INSERT INTO publishers (id,name) VALUES (1,'Allen & Unwin')")
        con.execute("INSERT INTO books_publishers_link (book,publisher) VALUES (1,1)")
        con.execute(
            "INSERT INTO comments (book,text) VALUES (1,'<p>A hobbit''s tale.</p>')"
        )
        con.execute(
            "INSERT INTO data (book,format,name,uncompressed_size) "
            f"VALUES (1,'{fmt}','The Hobbit',4)"
        )
        con.commit()
        con.close()
        book_dir = root / "a" / "b"
        book_dir.mkdir(parents=True)
        (book_dir / f"The Hobbit.{fmt.lower()}").write_bytes(b"book")
        return root

    def _run_main(
        self,
        tmp,
        read_backs,
        normalize_result=True,
        idents_result=True,
        ncx_result=True,
        scar_rows=None,
        apply=True,
        fmt="EPUB",
    ):
        root = self._library(tmp, fmt=fmt)
        argv = [
            "reconcile_file_metadata.py",
            str(root),
        ]
        if apply:
            argv.append("--apply")
        out = io.StringIO()
        err = io.StringIO()

        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.object(rfm, "shutil") as _sh,
            mock.patch.object(rfm, "file_metadata", side_effect=read_backs),
            mock.patch.object(rfm, "embed_calibredb", return_value=True) as embed,
            mock.patch.object(
                rfm,
                "normalize_epub",
                return_value=epd.EpubNormalization(
                    normalize_result, idents_result, ncx_result
                ),
            ) as norm,
            mock.patch.object(rfm, "epub_parse_errors", return_value=scar_rows or []),
            mock.patch.object(rfm, "calibre_running", return_value=False),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            rc = rfm.main()
        return rc, out.getvalue(), embed.call_count, norm, err.getvalue()

    def test_azw3_embed_normalizes_and_verifies_the_sibling_epub(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "library"
            root.mkdir()
            self._library(root, fmt="AZW3")
            epub = root / "a" / "b" / "The Hobbit.epub"
            epub.write_bytes(b"book")
            with contextlib.closing(sqlite3.connect(root / "metadata.db")) as con:
                con.execute(
                    "INSERT INTO data (book,format,name,uncompressed_size) VALUES (1,'EPUB','The Hobbit',4)"
                )
                con.commit()
            with (
                mock.patch.object(rfm.shutil, "which", return_value="/test/tool"),
                mock.patch.object(rfm, "calibre_running", return_value=False),
                mock.patch.object(rfm, "embed_calibredb", return_value=True),
                mock.patch.object(
                    rfm,
                    "file_metadata",
                    side_effect=[file_meta(title="Old"), file_meta(), file_meta()],
                ) as read,
                mock.patch.object(
                    rfm,
                    "normalize_epub",
                    return_value=epd.EpubNormalization(True, True, True),
                ) as norm,
                mock.patch.object(rfm, "epub_parse_errors", return_value=[]) as scars,
            ):
                rc = rfm.main(
                    [
                        str(root),
                        "--apply",
                        "--format",
                        "AZW3",
                        "--backup-dir",
                        str(Path(tmp) / "backup"),
                    ]
                )
            self.assertEqual(rc, 0)
            for call in (norm, scars):
                call.assert_called_once()
                self.assertEqual(call.call_args.args[0].name, epub.name)
            # The cleanup edits a copy; the check reads the library's file.
            self.assertFalse(norm.call_args.args[0].is_relative_to(root))
            self.assertEqual(scars.call_args.args[0], epub)
            self.assertIn(mock.call(epub, "EPUB"), read.call_args_list)

    def test_a_failed_embed_leaves_the_library_file_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "library"
            root.mkdir()
            self._library(root)
            (book,) = root.rglob("*.epub")
            before = book.read_bytes()

            def embed(_ids, library, failures):
                self.assertFalse(library.is_relative_to(root))
                next(library.rglob("*.epub")).write_bytes(b"half written")
                failures.append("calibredb timed out")
                return False

            with (
                mock.patch.object(rfm.shutil, "which", return_value="/test/tool"),
                mock.patch.object(rfm, "calibre_running", return_value=False),
                mock.patch.object(rfm, "embed_calibredb", side_effect=embed),
                mock.patch.object(
                    rfm, "file_metadata", return_value=file_meta(title="Old")
                ),
                mock.patch.object(rfm, "normalize_epub") as normalize,
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                argv = [str(root), "--apply", "--backup-dir", str(Path(tmp) / "b")]
                self.assertEqual(rfm.main(argv), 1)
            self.assertEqual(book.read_bytes(), before)
            normalize.assert_not_called()
            self.assertIn("failed [writer_failed]: calibredb timed out", out.getvalue())

    def test_apply_checks_backup_and_live_calibre_before_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._library(tmp)
            with (
                mock.patch.object(rfm.shutil, "which", return_value="/test/tool"),
                mock.patch.object(rfm, "calibre_running", return_value=True) as live,
                mock.patch.object(rfm, "file_metadata") as read,
            ):
                self.assertEqual(
                    rfm.main(
                        [str(root), "--apply", "--backup-dir", str(root / "backup")]
                    ),
                    2,
                )
                live.assert_not_called()
                self.assertEqual(rfm.main([str(root), "--apply"]), 1)
                from cquarry_cli.guards import CalibreProbeFailure

                live.return_value = CalibreProbeFailure("fixture pgrep failure")
                with contextlib.redirect_stderr(io.StringIO()) as error:
                    self.assertEqual(rfm.main([str(root), "--apply"]), 1)
                self.assertIn("fixture pgrep failure", error.getvalue())
            read.assert_not_called()

    def test_nonpositive_samples_are_usage_errors_before_scanning(self):
        for value in ("0", "-1"):
            with (
                self.subTest(value=value),
                mock.patch.object(rfm, "file_metadata") as read,
                contextlib.redirect_stderr(io.StringIO()) as stderr,
            ):
                self.assertEqual(rfm.main(["--sample", value]), 2)
                self.assertIn("--sample expects a positive number", stderr.getvalue())
                read.assert_not_called()

    def test_in_sync_read_back_is_done(self):
        # First read (the drift scan) sees the old date; the post-embed
        # read-back sees the corrected one: a clean DONE, exit 0.
        drifted = file_meta(published="2010-10-25")
        fixed = file_meta()
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, embeds, norm, err = self._run_main(tmp, [drifted, fixed])
        self.assertEqual(rc, 0, out + err)
        self.assertIn("DONE", out)
        self.assertIn("verified by read-back", out)
        self.assertEqual(embeds, 1)
        norm.assert_called_once()

    def test_apply_syncs_final_size_even_after_a_partial_writer_failure(self):
        for fmt, writer_ok in (("EPUB", True), ("PDF", False)):
            with self.subTest(fmt=fmt), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "library"
                root.mkdir()
                self._library(root, fmt=fmt)
                db_path = root / "metadata.db"
                path = root / "a" / "b" / f"The Hobbit.{fmt.lower()}"
                state = Path(tmp) / "state"

                def rewrite(*args, **kwargs):
                    path.write_bytes(b"partially or fully rewritten book")
                    return writer_ok

                writer = "embed_calibredb" if fmt == "EPUB" else "embed_pdf"
                with (
                    mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(state)}),
                    mock.patch.object(
                        sys, "argv", [rfm.__name__, str(root), "--apply"]
                    ),
                    mock.patch.object(rfm.shutil, "which", return_value="/test/tool"),
                    mock.patch.object(rfm, "calibre_running", return_value=False),
                    mock.patch.object(
                        rfm,
                        "file_metadata",
                        side_effect=[file_meta(title="Old"), file_meta()],
                    ),
                    mock.patch.object(rfm, writer, side_effect=rewrite),
                    mock.patch.object(
                        rfm,
                        "normalize_epub",
                        return_value=epd.EpubNormalization(True, True, True),
                    ),
                    contextlib.redirect_stdout(io.StringIO()),
                    contextlib.redirect_stderr(io.StringIO()) as err,
                ):
                    rc = rfm.main()
                self.assertEqual(rc, 0 if writer_ok else 1, err.getvalue())
                with contextlib.closing(sqlite3.connect(db_path)) as con:
                    self.assertEqual(
                        con.execute("SELECT uncompressed_size FROM data").fetchone()[0],
                        path.stat().st_size,
                    )
                [backup] = state.rglob("metadata-*.db")
                with contextlib.closing(sqlite3.connect(backup)) as con:
                    self.assertEqual(
                        con.execute("SELECT uncompressed_size FROM data").fetchone()[0],
                        4,
                    )

    def test_identifier_pass_targets_the_db_identifier_set(self):
        # The identifier pass rides the same post-embed seam with the
        # book's curated identifier dict and its uuid (the uuid feeds the
        # stale unique-identifier rewrite; see TestEpubIdentifierNormalization).
        drifted = file_meta(published="2010-10-25")
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, _, norm, err = self._run_main(tmp, [drifted, file_meta()])
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(norm.call_args.args[0].name, "The Hobbit.epub")
        self.assertEqual(
            norm.call_args.kwargs["identifiers"], {"isbn": "9780000000001"}
        )
        self.assertEqual(norm.call_args.kwargs["uuid"], "u1")

    def test_still_drifted_read_back_is_a_residual_and_fails(self):
        # The #9177 shape: embed_metadata exits 0, the EPUB keeps its own
        # dc:date. The read-back catches it; the run fails with a RESIDUAL.
        drifted = file_meta(published="2010-10-25")
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, embeds, norm, err = self._run_main(
                tmp, [drifted, file_meta(published="2010-10-25")]
            )
        self.assertEqual(rc, 1, out + err)
        self.assertIn("RESIDUAL", out)
        self.assertIn("pubdate", out)
        self.assertEqual(embeds, 1)

    # --- the azw3/mobi format-limited class (issue #62) -----------------

    _ASIN_DRIFT = file_meta(identifiers="asin:B0000000001")

    def test_format_limited_predicate(self):
        # azw3/mobi over exactly the writer-uncarryable fields; anything
        # else (a real field on azw3, or identifiers on EPUB) is drift.
        self.assertTrue(rfm.format_limited("AZW3", ["identifiers"]))
        self.assertTrue(rfm.format_limited("MOBI", ["identifiers", "series"]))
        self.assertFalse(rfm.format_limited("AZW3", ["identifiers", "title"]))
        self.assertFalse(rfm.format_limited("EPUB", ["identifiers"]))

    def test_azw3_identifier_residual_is_format_limited_not_a_failure(self):
        # An AZW3 file with identifier-only drift needs a report entry and
        # no embed, sibling normalization, or database backup.
        drifted = dict(self._ASIN_DRIFT)
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(rfm, "make_backup") as backup:
                rc, out, embeds, norm, err = self._run_main(
                    tmp, [drifted], apply=True, fmt="AZW3"
                )
            backup.assert_not_called()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(embeds, 0)
        norm.assert_not_called()
        self.assertIn("FORMAT-LIMITED (1)", out)
        self.assertNotIn("RESIDUAL", out)
        self.assertIn("DONE", out)
        self.assertIn("1 file(s) format-limited", out)
        self.assertNotIn("COMPLETED WITH ERRORS", out)

    def test_azw3_only_dry_run_is_not_actionable(self):
        # The dry-run advice is honest for the same class: no "run again
        # with --apply" over drift no --apply can close; the run exits 0.
        drifted = dict(self._ASIN_DRIFT)
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, _embeds, _norm, err = self._run_main(
                tmp, [drifted], apply=False, fmt="AZW3"
            )
        self.assertEqual(rc, 0, out + err)
        self.assertIn("format-limited", out)
        self.assertIn("Nothing actionable", out)
        self.assertNotIn("Run again with", out)

    def test_epub_residual_and_azw3_format_limited_split(self):
        # One pass over both classes: the EPUB's real residual still fails
        # the run while the azw3's permanent drift rides the named block.
        # The fixture gains a second book (AZW3) beside book 1 (EPUB).
        with tempfile.TemporaryDirectory() as tmp:
            root = self._library(pathlib.Path(tmp))
            con = sqlite3.connect(root / "metadata.db")
            # Book 2 mirrors book 1's curated rows (same title, series,
            # tags, publisher, comments, isbn) in the AZW3 format, so the
            # ONLY field its drifted file differs on is identifiers --
            # exactly the issue-#62 live shape.
            con.execute(
                "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
                "series_index,path,uuid) VALUES (2,'The Hobbit','Hobbit, The','T',"
                "'2024-01-01','1937-09-21 00:00:00+00:00',1.0,'a/c','u2')"
            )
            con.execute("INSERT INTO authors (id,name) VALUES (2,'J.R.R. Tolkien')")
            con.execute("INSERT INTO books_authors_link (book,author) VALUES (2,2)")
            con.execute(
                "INSERT INTO books_languages_link (book,lang_code,item_order)"
                " VALUES (2,1,0)"
            )
            con.execute("INSERT INTO books_series_link (book,series) VALUES (2,1)")
            con.execute("INSERT INTO books_tags_link (book,tag) VALUES (2,1)")
            con.execute(
                "INSERT INTO books_publishers_link (book,publisher) VALUES (2,1)"
            )
            con.execute(
                "INSERT INTO comments (book,text) VALUES (2,'<p>A hobbit''s tale.</p>')"
            )
            con.execute(
                "INSERT INTO identifiers (book,type,val) VALUES (2,'isbn',"
                "'9780000000001')"
            )
            con.execute(
                "INSERT INTO data (book,format,name,uncompressed_size) "
                "VALUES (2,'AZW3','Second Book',4)"
            )
            con.commit()
            con.close()
            second_dir = root / "a" / "c"
            second_dir.mkdir(parents=True)
            (second_dir / "Second Book.azw3").write_bytes(b"book")
            epub_drift = file_meta(published="2010-10-25")
            azw3_drift = dict(self._ASIN_DRIFT)
            argv = ["reconcile_file_metadata.py", str(root), "--apply"]
            out = io.StringIO()
            err = io.StringIO()
            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(rfm, "shutil"),
                mock.patch.object(
                    rfm,
                    "file_metadata",
                    side_effect=[epub_drift, azw3_drift, epub_drift, azw3_drift],
                ),
                mock.patch.object(rfm, "embed_calibredb", return_value=True),
                mock.patch.object(
                    rfm,
                    "normalize_epub",
                    return_value=epd.EpubNormalization(True, True, True),
                ),
                mock.patch.object(rfm, "epub_parse_errors", return_value=[]),
                mock.patch.object(rfm, "calibre_running", return_value=False),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                rc = rfm.main()
            out_text = out.getvalue()
            self.assertEqual(rc, 1, out_text + err.getvalue())
            self.assertIn("RESIDUAL (1)", out_text)
            self.assertIn("FORMAT-LIMITED (1)", out_text)
            self.assertIn("1 file(s) still drifted on read-back", out_text)

    def test_normalization_targets_the_db_pubdate_at_utc_midnight(self):
        # The dc:date pass runs once per embedded EPUB with the database
        # pubdate reduced to its date at UTC midnight as a full ISO instant
        # (the canonical element value; see TestEpub3DateRoundTripLive for
        # why it is not date-only).
        drifted = file_meta(published="2010-10-25")
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, embeds, norm, err = self._run_main(tmp, [drifted, file_meta()])
        self.assertEqual(rc, 0, out + err)
        args = norm.call_args.args
        self.assertEqual(args[0].name, "The Hobbit.epub")
        self.assertEqual(norm.call_args.kwargs["date_target"], "1937-09-21T00:00:00Z")

    def test_refused_normalization_on_in_sync_file_is_a_note(self):
        # Issue #20's secondary nit: the read-back re-diff arbiters a
        # normalization refusal. This file verifies in sync, so the refusal
        # is a NOTE (no drift remains for the pass to close), the failure
        # count stays empty, and the run is DONE at exit 0.
        drifted = file_meta(published="2010-10-25")
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, _, _, err = self._run_main(
                tmp, [drifted, file_meta()], normalize_result=False
            )
        self.assertEqual(rc, 0, out + err)
        self.assertIn("NOTES (1)", out)
        self.assertIn("dc:date normalization failed (already in sync)", out)
        self.assertIn("refused on file(s) the read-back found in sync", out)
        self.assertNotIn("FAILURES", out)
        self.assertNotIn("COMPLETED WITH ERRORS", out)

    def test_refused_normalization_on_residual_file_fails(self):
        # The refusal rides a file the read-back still finds drifted: it
        # stays a failure, reaches the stdout FAILURES block (issue #6's
        # durable record -- the inline line rides stderr), and fails the
        # run with the count in the summary.
        drifted = file_meta(published="2010-10-25")
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, _, _, err = self._run_main(
                tmp, [drifted, drifted], normalize_result=False
            )
        self.assertEqual(rc, 1, out + err)
        self.assertIn("dc:date normalization failed", err)
        self.assertIn("FAILURES (1)", out)
        self.assertIn("#1 [EPUB] The Hobbit.epub: dc:date normalization failed", out)
        self.assertIn("COMPLETED WITH ERRORS: 1 failed operation(s)", out)

    def test_refused_identifier_normalization_fails_on_a_residual_file(self):
        # Issue #11's reopen: the identifier pass is on the same contract
        # as the dc:date pass, both halves of it -- on a file the read-back
        # still finds drifted, the refusal is a named failure on both
        # streams and the run fails.
        drifted = file_meta(published="2010-10-25")
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, _, _, err = self._run_main(
                tmp, [drifted, drifted], idents_result=False
            )
        self.assertEqual(rc, 1, out + err)
        self.assertIn("identifier normalization failed", err)
        self.assertIn("FAILURES (1)", out)
        self.assertIn("#1 [EPUB] The Hobbit.epub: identifier normalization failed", out)

    def test_refused_identifier_normalization_on_in_sync_file_is_a_note(self):
        # The other half of the arbitration: the embed already brought the
        # identifiers in sync, so a refused identifier pass is a note, not
        # a failure (issue #20's secondary nit).
        drifted = file_meta(published="2010-10-25")
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, _, _, err = self._run_main(
                tmp, [drifted, file_meta()], idents_result=False
            )
        self.assertEqual(rc, 0, out + err)
        self.assertIn("identifier normalization failed (already in sync)", out)
        self.assertNotIn("FAILURES", out)

    def test_reconcile_normalizes_each_embedded_epub_once(self):
        drifted = file_meta(published="2010-10-25")
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, _, norm, err = self._run_main(tmp, [drifted, file_meta()])
        self.assertEqual(rc, 0, out + err)
        norm.assert_called_once()
        self.assertIn("syncing NCX dtb:uid in 1 EPUB file(s)", out)

    def test_refused_ncx_sync_on_in_sync_file_is_a_note(self):
        # The arbitration covers all three passes: an in-sync read-back
        # demotes a refused NCX sync to a note.
        drifted = file_meta(published="2010-10-25")
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, _, _, err = self._run_main(
                tmp, [drifted, file_meta()], ncx_result=False
            )
        self.assertEqual(rc, 0, out + err)
        self.assertIn("NCX dtb:uid sync failed (already in sync)", out)
        self.assertNotIn("FAILURES", out)

    def test_refused_ncx_sync_on_residual_file_fails(self):
        drifted = file_meta(published="2010-10-25")
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, _, _, err = self._run_main(
                tmp, [drifted, drifted], ncx_result=False
            )
        self.assertEqual(rc, 1, out + err)
        self.assertIn("NCX dtb:uid sync failed", err)
        self.assertIn("FAILURES (1)", out)
        self.assertIn("#1 [EPUB] The Hobbit.epub: NCX dtb:uid sync failed", out)

    def test_scarred_embed_is_reported_and_fails_with_the_followup_command(self):
        # The structural half of the verify (issue #37): a file whose OPF
        # no parser accepts -- the unbound-prefix embed scar, invisible to
        # the field read-back -- is a SCARS row, fails the run, and prints
        # the exact scoped bindery follow-up under the block.
        drifted = file_meta(published="2010-10-25")
        scar = [("OEBPS/content.opf", "unbound prefix: line 6, column 4")]
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, _, _, err = self._run_main(
                tmp, [drifted, file_meta()], scar_rows=scar
            )
        self.assertEqual(rc, 1, out + err)
        self.assertIn("SCARS (1 file(s), 1 document(s))", out)
        self.assertIn("#1 [EPUB] The Hobbit.epub", out)
        self.assertIn("OEBPS/content.opf: unbound prefix: line 6, column 4", out)
        self.assertIn("Follow-up", out)
        self.assertIn("--id 1 --fix-unbound-prefix", out)
        self.assertIn("bindery-cli#22", out)
        self.assertIn(
            "1 file(s) structurally scarred (unparseable OPF/NCX, follow-up above)",
            out,
        )

    def test_clean_scan_prints_no_scars_block(self):
        drifted = file_meta(published="2010-10-25")
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, _, _, err = self._run_main(tmp, [drifted, file_meta()])
        self.assertEqual(rc, 0, out + err)
        self.assertNotIn("SCARS", out)
        self.assertNotIn("bindery", out)

    def test_pdf_failure_reaches_a_stdout_failures_block(self):
        # Issue #6 again, through the exiftool seam: a failed write must
        # reach the stdout FAILURES block with its book id, not only the
        # stderr line.
        failure = SimpleNamespace(returncode=1, stderr="Error: Permission denied")
        drifted = file_meta(title="Wrong")
        root = self._library(tempfile.mkdtemp(), fmt="PDF")
        argv = ["reconcile_file_metadata.py", str(root), "--apply"]
        out, err = io.StringIO(), io.StringIO()
        try:
            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(rfm, "shutil"),
                mock.patch.object(rfm, "file_metadata", side_effect=[drifted, drifted]),
                mock.patch.object(rfm, "_run_exiftool", return_value=failure),
                mock.patch.object(rfm, "calibre_running", return_value=False),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                rc = rfm.main()
        finally:
            shutil.rmtree(root, ignore_errors=True)
        text = out.getvalue()
        self.assertEqual(rc, 1, text + err.getvalue())
        self.assertIn("FAILURES (1)", text)
        self.assertIn(
            "#1 [PDF] The Hobbit.pdf: failed [writer_failed]: exiftool failed", text
        )
        self.assertIn(
            "COMPLETED WITH ERRORS: 1 failed operation(s) (listed above).", text
        )

    def test_bulk_inputs_use_the_engine_collections(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._library(tmp)
            with (
                CalibreDB(root / "metadata.db") as db,
                mock.patch.object(
                    db,
                    "get_formats",
                    side_effect=AssertionError("unexpected per-book query"),
                ),
            ):
                (rec,) = rfm.load_records(db, rfm.build_parser().parse_args([]))
        self.assertEqual(rec["comments"], "<p>A hobbit's tale.</p>")
        self.assertEqual(rec["series_index"], "1")
        self.assertEqual(rec["formats"]["EPUB"], root / "a" / "b" / "The Hobbit.epub")

    def test_force_is_hidden_and_warns(self):
        from cquarry_cli.helpcli import topic_json

        self.assertNotIn("--force", rfm.build_parser().format_help())
        model = json.loads(topic_json())
        self.assertNotIn("--force", str(model["intake"]["reconcile"]["flags"]))
        with tempfile.TemporaryDirectory() as tmp:
            root = self._library(tmp)
            with (
                mock.patch.object(rfm.shutil, "which", return_value="/test/tool"),
                mock.patch.object(rfm, "file_metadata", return_value=file_meta()),
                contextlib.redirect_stderr(io.StringIO()) as error,
            ):
                self.assertEqual(rfm.main([str(root), "--force"]), 0)
                self.assertIn("reconcile --force is deprecated", error.getvalue())

    def test_db_identifier_values_collapse_whitespace_runs(self):
        # Issue #31's residual, the actual flagged pair: the stored LC call
        # number keeps its double space and calibre embeds it verbatim, but
        # the file side of diff_fields parses ebook-meta's line through
        # parse_identifiers, which collapses runs. db_record must hand the
        # diff the same collapsed form, or the book reads identifiers drift
        # forever and no --apply can close it.
        with tempfile.TemporaryDirectory() as tmp:
            root = self._library(tmp)
            con = sqlite3.connect(root / "metadata.db")
            con.execute(
                "INSERT INTO identifiers (book,type,val) "
                "VALUES (1,'lcc','PR6045.Y64 C48  1992')"
            )
            con.commit()
            con.close()
            with CalibreDB(root / "metadata.db") as db:
                (rec,) = rfm.load_records(db, rfm.build_parser().parse_args([]))
        self.assertEqual(rec["identifiers"]["lcc"], "pr6045.y64 c48 1992")
        self.assertEqual(rec["identifiers"]["isbn"], "9780000000001")


class TestCalibreRunningGuard(unittest.TestCase):
    """Issue #65: this script's calibre_running probe was the one
    calibre_running() the 2026-10 standardization missed -- an exact-name
    `-x calibre` can never match the calibre-parallel job workers, whose
    comm truncates to "calibre-paralle", so --apply under-refused while a
    worker touched the DB. The anchored prefix is the fetch_library_codes
    shape; these tests pin the same two properties its guard class pins:
    names only, never command lines, and the prefix that reaches the
    workers."""

    def test_probe_is_name_only_never_args(self):
        with mock.patch.object(
            rfm.subprocess, "run", return_value=mock.Mock(returncode=1)
        ) as run:
            self.assertFalse(rfm.calibre_running())
        argv = run.call_args.args[0]
        self.assertEqual(argv[0], "pgrep")
        self.assertNotIn("-f", argv)

    def test_probe_pattern_reaches_the_parallel_workers(self):
        with mock.patch.object(
            rfm.subprocess, "run", return_value=mock.Mock(returncode=0)
        ) as run:
            self.assertTrue(rfm.calibre_running())
        self.assertTrue(run.call_args.args[0][-1].startswith("^calibre"))


class TestEmbedFailureCollection(unittest.TestCase):
    """Issue #6: every embed seam appends its failure line to the caller's
    list (embed_calibredb names the chunk's id span), so the summary's
    FAILURES block can never be empty when the run failed. The wiring tests
    above pin the stdout block; these pin the appends at the seams."""

    def test_calibredb_chunk_failure_is_collected_with_id_span(self):
        failures: list[str] = []
        with mock.patch.object(
            rfm.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=1, stderr="boom"),
        ):
            ok = rfm.embed_calibredb([7], pathlib.Path("/lib"), failures)
        self.assertFalse(ok)
        self.assertEqual(len(failures), 1)
        self.assertIn("#7", failures[0])
        self.assertIn("boom", failures[0])

    def test_calibredb_timeout_is_collected(self):
        failures: list[str] = []

        def hang(*args, **kwargs):
            raise rfm.subprocess.TimeoutExpired(cmd="calibredb", timeout=1)

        with mock.patch.object(rfm.subprocess, "run", side_effect=hang):
            ok = rfm.embed_calibredb([1, 2], pathlib.Path("/lib"), failures)
        self.assertFalse(ok)
        self.assertEqual(len(failures), 1)
        self.assertIn("timed out", failures[0])

    def test_djvu_failure_is_collected_with_book_id(self):
        failures: list[str] = []
        db = {"id": 3, "title": "T", "authors": ["A"]}
        with mock.patch.object(
            rfm.subprocess,
            "run",
            return_value=SimpleNamespace(returncode=1, stderr="nope"),
        ):
            ok = rfm.embed_djvu(db, pathlib.Path("/x/d.djvu"), failures)
        self.assertFalse(ok)
        self.assertEqual(len(failures), 1)
        self.assertIn("#3 [DJVU]", failures[0])


class TestEpubDateNormalization(unittest.TestCase):
    """The post-embed dc:date pass (issue #3, the #9177/#9635 live class).
    calibredb's EPUB2 writer rewrites only the earliest dc:date and leaves
    every other one standing, while calibre's EPUB2 reader reports the
    minimum: a file carrying a fetch-era run-clock value plus the publisher
    original read back as permanent pubdate drift that re-embedding never
    converged. The pass forces the OPF to exactly one canonical dc:date.
    The functions live in cquarry_cli.epubdates (run flush shares them);
    the script re-exports what it uses."""

    def test_script_reexports_are_the_module_objects(self):
        # Single source: the script must not carry a fork of the surgery.
        self.assertIs(rfm.norm_date, epd.norm_date)
        self.assertIs(rfm.canonical_date_target, epd.canonical_date_target)
        self.assertIs(rfm.normalize_epub, epd.normalize_epub)
        self.assertIs(rfm.epub_parse_errors, epd.epub_parse_errors)
        # The two-directional diff and the identifier pass must exempt the
        # same file-side types, or one of them lies.
        self.assertIs(rfm.FILE_ONLY_IDENTIFIERS, epd.FILE_ONLY_IDENTIFIERS)

    LIVE_OPF = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<package version="2.0" xmlns="http://www.idpf.org/2007/opf" '
        'unique-identifier="BookId">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:opf="http://www.idpf.org/2007/opf">\n'
        "    <dc:title>The Great Change</dc:title>\n"
        '    <dc:creator opf:role="aut">Joe Abercrombie</dc:creator>\n'
        "    <dc:publisher>Subterranean Press</dc:publisher>\n"
        "    <dc:date>2023-09-28T07:00:00+00:00</dc:date>\n"
        "    <dc:date>2023-09-28T00:00:00+00:00</dc:date>\n"
        '    <dc:date opf:event="modification">2023-06-06</dc:date>\n'
        '    <dc:identifier id="BookId" opf:scheme="ISBN">9780857661349'
        "</dc:identifier>\n"
        '    <meta name="cover" content="cover-image"/>\n'
        "  </metadata>\n"
        "  <manifest>\n"
        '    <item id="cover-image" href="cover.jpg" media-type="image/jpeg"/>\n'
        "  </manifest>\n"
        "</package>\n"
    )

    CONTAINER_XML = (
        '<?xml version="1.0"?>\n'
        '<container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/>\n'
        "  </rootfiles>\n"
        "</container>\n"
    )

    def dates_in(self, opf_text):
        return re.findall(r"<dc:date[^>]*>[^<]*</dc:date>", opf_text)

    def test_live_three_date_shape_collapses_to_one(self):
        out = epd.canonical_dc_dates(self.LIVE_OPF, "2023-09-28")
        self.assertIsNotNone(out)
        self.assertEqual(self.dates_in(out), ["<dc:date>2023-09-28</dc:date>"])
        # the canonical element sits where the publisher's first date sat,
        # on its own line at the same indentation
        self.assertIn(
            "    <dc:publisher>Subterranean Press</dc:publisher>\n"
            "    <dc:date>2023-09-28</dc:date>\n"
            "    <dc:identifier",
            out,
        )
        # nothing outside the date set moved
        for keep in (
            "<dc:title>The Great Change</dc:title>",
            '<meta name="cover" content="cover-image"/>',
            '<item id="cover-image" href="cover.jpg" media-type="image/jpeg"/>',
            "</package>\n",
        ):
            self.assertIn(keep, out)

    def test_already_canonical_file_is_byte_identical(self):
        opf = self.LIVE_OPF.replace(
            "    <dc:date>2023-09-28T07:00:00+00:00</dc:date>\n"
            "    <dc:date>2023-09-28T00:00:00+00:00</dc:date>\n"
            '    <dc:date opf:event="modification">2023-06-06</dc:date>\n',
            "    <dc:date>2023-09-28</dc:date>\n",
        )
        self.assertEqual(epd.canonical_dc_dates(opf, "2023-09-28"), opf)

    def test_second_pass_is_idempotent(self):
        once = epd.canonical_dc_dates(self.LIVE_OPF, "2023-09-28")
        self.assertEqual(epd.canonical_dc_dates(once, "2023-09-28"), once)

    def test_missing_target_removes_every_date(self):
        # '' is the unset/sentinel DB pubdate: the canonical shape is no
        # dc:date at all, matching how diff_fields compares.
        out = epd.canonical_dc_dates(self.LIVE_OPF, "")
        self.assertIsNotNone(out)
        self.assertEqual(self.dates_in(out), [])
        self.assertIn("<dc:publisher>Subterranean Press</dc:publisher>", out)
        self.assertIn("<dc:identifier", out)

    def test_no_dates_inserts_after_publisher(self):
        opf = self.LIVE_OPF
        opf = re.sub(r"    <dc:date[^>]*>[^<]*</dc:date>\n", "", opf)
        out = epd.canonical_dc_dates(opf, "2023-09-28")
        self.assertIsNotNone(out)
        self.assertIn(
            "    <dc:publisher>Subterranean Press</dc:publisher>\n"
            "    <dc:date>2023-09-28</dc:date>",
            out,
        )

    def test_insertion_without_dc_binding_is_refused(self):
        opf = self.LIVE_OPF.replace(' xmlns:dc="http://purl.org/dc/elements/1.1/"', "")
        opf = re.sub(r"    <dc:date[^>]*>[^<]*</dc:date>\n", "", opf)
        self.assertIsNone(epd.canonical_dc_dates(opf, "2023-09-28"))

    def test_dc_binding_on_package_root_is_in_scope(self):
        # Issue #16's sibling in the date pass: the same default-ns shape
        # needing a date INSERTION (no dc:date in the file, a database
        # pubdate waiting). The dc binding on <package> is in scope for the
        # block; 3.63.x looked for the literal binding inside the metadata
        # block only and refused.
        opf = self.LIVE_OPF.replace(' xmlns:dc="http://purl.org/dc/elements/1.1/"', "")
        opf = opf.replace(
            '<package version="2.0" xmlns="http://www.idpf.org/2007/opf" ',
            '<package version="2.0" xmlns="http://www.idpf.org/2007/opf" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" ',
        )
        opf = re.sub(r"    <dc:date[^>]*>[^<]*</dc:date>\n", "", opf)
        out = epd.canonical_dc_dates(opf, "2023-09-28")
        self.assertIsNotNone(out)
        self.assertEqual(self.dates_in(out), ["<dc:date>2023-09-28</dc:date>"])

    def test_no_metadata_block_is_refused(self):
        self.assertIsNone(epd.canonical_dc_dates("<html><body/></html>", "2023-09-28"))

    def test_epub3_dcterms_modified_survives(self):
        opf = self.LIVE_OPF.replace(
            '    <meta name="cover" content="cover-image"/>\n',
            '    <meta name="cover" content="cover-image"/>\n'
            '    <meta property="dcterms:modified">2023-07-01T00:00:00Z</meta>\n',
        )
        out = epd.canonical_dc_dates(opf, "2023-09-28")
        self.assertIn(
            '<meta property="dcterms:modified">2023-07-01T00:00:00Z</meta>', out
        )

    def _build_epub(self, root, opf_text):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("mimetype", "application/epub+zip")
            z.writestr("META-INF/container.xml", self.CONTAINER_XML)
            z.writestr("OEBPS/content.opf", opf_text)
        path = pathlib.Path(root) / "book.epub"
        path.write_bytes(buf.getvalue())
        return path

    def test_zip_rewrite_preserves_other_entries_and_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.LIVE_OPF)
            before = zipfile.ZipFile(path)
            other = {
                n: before.read(n) for n in before.namelist() if n != "OEBPS/content.opf"
            }
            before.close()
            self.assertTrue(epd.normalize_epub_dates(path, "2023-09-28"))
            after = zipfile.ZipFile(path)
            self.assertEqual(after.namelist()[0], "mimetype")
            self.assertEqual(after.namelist(), list(other) + ["OEBPS/content.opf"])
            self.assertEqual(
                self.dates_in(after.read("OEBPS/content.opf").decode()),
                ["<dc:date>2023-09-28</dc:date>"],
            )
            for name, payload in other.items():
                self.assertEqual(after.read(name), payload)
            after.close()

    def test_canonical_zip_is_not_rewritten(self):
        opf = self.LIVE_OPF.replace(
            "    <dc:date>2023-09-28T07:00:00+00:00</dc:date>\n"
            "    <dc:date>2023-09-28T00:00:00+00:00</dc:date>\n"
            '    <dc:date opf:event="modification">2023-06-06</dc:date>\n',
            "    <dc:date>2023-09-28</dc:date>\n",
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, opf)
            raw = path.read_bytes()
            self.assertTrue(epd.normalize_epub_dates(path, "2023-09-28"))
            self.assertEqual(path.read_bytes(), raw)

    def test_unopenable_file_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "book.epub"
            path.write_bytes(b"epub")
            self.assertFalse(epd.normalize_epub_dates(path, "2023-09-28"))

    def test_zip_without_container_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "book.epub"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("mimetype", "application/epub+zip")
            self.assertFalse(epd.normalize_epub_dates(path, "2023-09-28"))


class TestEpubIdentifierNormalization(unittest.TestCase):
    """The post-embed identifier pass (issue #11's reopen). The 3.63.0 read
    side was right — a file-side identifier type the DB lacks IS drift — but
    the writer does not converge: calibre's embed writer preserves the
    package's unique-identifier dc:identifier element VERBATIM (only its
    text is reused, and only when the element's own scheme names a database
    type) and never removes scheme-less elements, so a deleted type in
    either shape survives every re-embed and the read-back oscillates. The
    pass (cquarry_cli.epubdates, shared with run flush) rewrites the OPF's
    identifier set to the database's by the same rule the diff applies.
    Fixtures model the live drill shapes verified on calibre 9.16."""

    UUID = "11111111-2222-3333-4444-555555555555"
    DB_IDS = {"isbn": "9780000000002"}

    # The exact post-embed shape the drill produced: the DB deleted asin,
    # the embed kept the stale package element, kept the scheme-less
    # urn:isbn element, and appended calibre + ISBN elements.
    REOPEN_OPF = (
        "<?xml version='1.0'  encoding='UTF-8'?>\n"
        '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" '
        'unique-identifier="BookId">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:opf="http://www.idpf.org/2007/opf">\n'
        "    <dc:title>The Reopened Book</dc:title>\n"
        '    <dc:creator opf:role="aut" opf:file-as="Author, Probe">Probe Author'
        "</dc:creator>\n"
        '    <dc:identifier id="BookId" opf:scheme="asin">B00STALEID1'
        "</dc:identifier>\n"
        "    <dc:identifier>urn:isbn:9780000000002</dc:identifier>\n"
        "    <dc:date>2023-09-28T00:00:00Z</dc:date>\n"
        "    <dc:language>en</dc:language>\n"
        '    <dc:identifier opf:scheme="calibre">56bd79d5-4c4f-4c11-a6fe-563289987a98'
        "</dc:identifier>\n"
        '    <dc:identifier opf:scheme="ISBN">9780000000002</dc:identifier>\n'
        '    <meta name="calibre:title_sort" content="The Reopened Book"/>\n'
        "  </metadata>\n"
        "  <manifest>\n"
        '    <item id="cover-image" href="cover.jpg" media-type="image/jpeg"/>\n'
        "  </manifest>\n"
        "</package>\n"
    )

    # A producer-shaped file: dashed isbn in the package slot, a publisher
    # ean the DB does not track, a dead mobi-asin, and database types the
    # file lacks entirely.
    PRODUCER_OPF = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<package version="2.0" xmlns="http://www.idpf.org/2007/opf" '
        'unique-identifier="BookId">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:opf="http://www.idpf.org/2007/opf">\n'
        "    <dc:title>Producer Book</dc:title>\n"
        '    <dc:identifier id="BookId" opf:scheme="ISBN">978-0-000-000000-2'
        "</dc:identifier>\n"
        '    <dc:identifier opf:scheme="ean">4057664648839</dc:identifier>\n'
        '    <dc:identifier opf:scheme="mobi-asin">DEADBEEF</dc:identifier>\n'
        "  </metadata>\n"
        "</package>\n"
    )
    PRODUCER_DB = {
        "isbn": "9780000000002",
        "goodreads": "999",
        "uri": "urn:uuid:aaa",
        "lcc": "bf637.s4 g63 2007",
    }

    # Issue #16's live class: EPUB 3's default-namespace alternate form.
    # The OPF namespace is the DEFAULT on <package> (no xmlns:opf prefix
    # anywhere) and dc is bound on <package>, not inside <metadata>; the
    # package slot is the producer's scheme-less url element. Both 3.63.3
    # refusals fired on this shape: the slot rewrite could not name
    # opf:scheme, and the insertion precondition looked for the dc binding
    # inside the metadata block only.
    DEFAULT_NS_OPF = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<package xmlns="http://www.idpf.org/2007/opf" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" version="3.0" '
        'unique-identifier="pub-id">\n'
        "  <metadata>\n"
        "    <dc:title>Default Namespace Book</dc:title>\n"
        "    <dc:creator>Probe Author</dc:creator>\n"
        "    <dc:language>en</dc:language>\n"
        '    <dc:identifier id="pub-id">'
        "https://standardebooks.org/ebooks/the-book</dc:identifier>\n"
        "    <dc:date>2020-01-01T00:00:00Z</dc:date>\n"
        "  </metadata>\n"
        "  <manifest>\n"
        '    <item id="cover-image" href="cover.jpg" media-type="image/jpeg"/>\n'
        "  </manifest>\n"
        "</package>\n"
    )

    CONTAINER_XML = (
        '<?xml version="1.0"?>\n'
        '<container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/>\n'
        "  </rootfiles>\n"
        "</container>\n"
    )

    def idents_in(self, opf_text):
        return re.findall(
            r"<dc:identifier\b[^>]*>.*?</dc:identifier\s*>|<dc:identifier\b[^>]*/>",
            opf_text,
            re.DOTALL,
        )

    def read_like_calibre(self, opf_text):
        """The Identifiers line ebook-meta would surface, derived the way
        calibre 9.18's OPF reader reads them (probe-verified 2026-11-30
        for issue #78): scheme'd types (calibre/uuid never surface), an
        isbn element's urn:isbn: prefix stripped, and -- on a version="3"
        package only, where the reader parses them -- a scheme-less
        element visible when its text carries a scheme prefix (the
        urn:isbn: form or any token:value colon form; a bare value
        surfaces nothing). The EPUB 2 reader parses no colon prefixes
        from scheme-less elements, so the gate matches it."""
        epub3 = re.search(r'version\s*=\s*"3', opf_text) is not None
        out = []
        for span in self.idents_in(opf_text):
            opening = span[: span.index(">") + 1]
            m = re.search(r"([\w.-]*:)?scheme\s*=\s*\"([^\"]*)\"", opening)
            body = re.search(r">(.*)</dc:identifier\s*>", span, re.DOTALL)
            text = body.group(1) if body else ""
            typ = val = None
            if m:
                typ = m.group(2).lower()
                if typ in ("calibre", "uuid"):
                    continue
                val = text
                if typ == "isbn" and val.lower().startswith("urn:isbn:"):
                    val = val[len("urn:isbn:") :]
            else:
                low = text.lower()
                urn_m = re.fullmatch(r"urn:([^:]+):(.+)", low)
                colon_m = re.fullmatch(r"([a-z][\w-]*):(.+)", low) if epub3 else None
                if urn_m:
                    typ, val = urn_m.group(1), urn_m.group(2)
                elif colon_m:
                    typ, val = colon_m.group(1), colon_m.group(2)
                else:
                    continue
            out.append(f"{typ}:{val}")
        return ", ".join(out)

    def test_reopen_shape_converges(self):
        out = epd.canonical_dc_identifiers(self.REOPEN_OPF, self.DB_IDS, self.UUID)
        self.assertIsNotNone(out)
        spans = self.idents_in(out)
        # The stale package element rewritten IN PLACE: id attribute and
        # position stay, scheme/text become the book uuid under the
        # writer's own invisible scheme, so unique-identifier still resolves.
        self.assertIn(
            '<dc:identifier id="BookId" opf:scheme="calibre">'
            f"{self.UUID}</dc:identifier>",
            spans[0],
        )
        self.assertNotIn("asin", out)
        # The scheme-less urn:isbn element goes: calibre's reader validates
        # scheme-less isbn values through check_isbn, so such an element can
        # read back a different value than it stores; the entry is carried
        # by the writer's scheme'd ISBN element instead, which round-trips
        # raw. The writer's own calibre element stays.
        self.assertEqual(len(spans), 3)
        self.assertIn('opf:scheme="calibre">56bd79d5', spans[1])
        self.assertEqual(
            spans[2], '<dc:identifier opf:scheme="ISBN">9780000000002</dc:identifier>'
        )

    def test_schemeless_urn_isbn_with_valid_check_digit_still_converges(self):
        # The scheme-less satisfier removal must not strand the isbn when
        # the writer's scheme'd element is absent (a producer file that was
        # never embedded): the entry is inserted fresh in scheme'd form.
        opf = self.REOPEN_OPF.replace(
            '    <dc:identifier opf:scheme="calibre">56bd79d5-4c4f-4c11-a6fe-563289987a98</dc:identifier>\n',
            "",
        ).replace(
            '    <dc:identifier opf:scheme="ISBN">9780000000002</dc:identifier>\n',
            "",
        )
        out = epd.canonical_dc_identifiers(opf, self.DB_IDS, self.UUID)
        self.assertIsNotNone(out)
        self.assertEqual(self.read_like_calibre(out), "isbn:9780000000002")
        self.assertIn(
            '<dc:identifier opf:scheme="isbn">9780000000002</dc:identifier>', out
        )

    # Issue #31's live shape (book #10842): the package slot wears the
    # writer's `uuid` scheme and carries a FOREIGN books-uuid, and the
    # writer's own calibre element stands beside it carrying the real one.
    FOREIGN_UUID_SLOT_OPF = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<package version="2.0" xmlns="http://www.idpf.org/2007/opf" '
        'unique-identifier="uuid_id">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:opf="http://www.idpf.org/2007/opf">\n'
        "    <dc:title>The Foreign Slot Book</dc:title>\n"
        '    <dc:identifier id="uuid_id" opf:scheme="uuid">'
        "b92b24ac-fc69-4cb7-8930-84037f0f9a7c</dc:identifier>\n"
        '    <dc:identifier opf:scheme="calibre">'
        "d6f9ab80-884b-45b1-8774-157904d9849a</dc:identifier>\n"
        '    <dc:identifier opf:scheme="ISBN">9780241950043</dc:identifier>\n'
        "  </metadata>\n"
        "</package>\n"
    )
    BOOK_UUID = "d6f9ab80-884b-45b1-8774-157904d9849a"
    FOREIGN_DB = {"isbn": "9780241950043"}

    def test_foreign_uuid_typed_package_slot_is_rewritten(self):
        # Issue #31: the writer-scheme keep used to fire before the package
        # slot rewrite, so a slot typed `uuid` carrying a foreign books-uuid
        # stood forever. The slot is rewritten in place to the book uuid
        # under the writer's own scheme; the correct calibre element beside
        # it stays, and the read seam sees only the ISBN either way.
        out = epd.canonical_dc_identifiers(
            self.FOREIGN_UUID_SLOT_OPF, self.FOREIGN_DB, self.BOOK_UUID
        )
        self.assertIsNotNone(out)
        spans = self.idents_in(out)
        self.assertEqual(
            spans[0],
            '<dc:identifier id="uuid_id" opf:scheme="calibre">'
            f"{self.BOOK_UUID}</dc:identifier>",
        )
        self.assertNotIn("b92b24ac", out)
        self.assertEqual(self.read_like_calibre(out), "isbn:9780241950043")

    def test_stale_calibre_typed_slot_and_correct_uuid_typed_slot_flip(self):
        # The two other slot classes the reordered chain now catches: a slot
        # typed `calibre` carrying a foreign uuid kept forever under the
        # writer-scheme keep, and a slot typed `uuid` carrying the book's OWN
        # uuid was byte-stable forever; both converge to the canonical
        # calibre:<books.uuid> form now, once, and the value rides along.
        calibre_typed = self.FOREIGN_UUID_SLOT_OPF.replace(
            '<dc:identifier id="uuid_id" opf:scheme="uuid">'
            "b92b24ac-fc69-4cb7-8930-84037f0f9a7c</dc:identifier>",
            '<dc:identifier id="uuid_id" opf:scheme="calibre">'
            "b92b24ac-fc69-4cb7-8930-84037f0f9a7c</dc:identifier>",
        )
        uuid_typed = self.FOREIGN_UUID_SLOT_OPF.replace(
            "b92b24ac-fc69-4cb7-8930-84037f0f9a7c", self.BOOK_UUID
        )
        for opf in (calibre_typed, uuid_typed):
            out = epd.canonical_dc_identifiers(opf, self.FOREIGN_DB, self.BOOK_UUID)
            self.assertIsNotNone(out)
            self.assertIn(
                '<dc:identifier id="uuid_id" opf:scheme="calibre">'
                f"{self.BOOK_UUID}</dc:identifier>",
                out,
            )
            self.assertEqual(
                epd.canonical_dc_identifiers(out, self.FOREIGN_DB, self.BOOK_UUID),
                out,
            )

    def test_rewritten_foreign_slot_pass_is_idempotent(self):
        once = epd.canonical_dc_identifiers(
            self.FOREIGN_UUID_SLOT_OPF, self.FOREIGN_DB, self.BOOK_UUID
        )
        self.assertEqual(
            epd.canonical_dc_identifiers(once, self.FOREIGN_DB, self.BOOK_UUID), once
        )

    def test_already_canonical_slot_is_not_rebuilt(self):
        # A slot born in the canonical calibre:<uuid> form keeps without the
        # pass even assembling a rewrite: the file comes back byte-identical.
        canonical = self.FOREIGN_UUID_SLOT_OPF.replace(
            '<dc:identifier id="uuid_id" opf:scheme="uuid">'
            "b92b24ac-fc69-4cb7-8930-84037f0f9a7c</dc:identifier>",
            f'<dc:identifier id="uuid_id" opf:scheme="calibre">{self.BOOK_UUID}'
            "</dc:identifier>",
        )
        self.assertEqual(
            epd.canonical_dc_identifiers(canonical, self.FOREIGN_DB, self.BOOK_UUID),
            canonical,
        )

    def test_package_slot_without_a_book_uuid_keeps_or_refuses_by_scheme(self):
        # No books.uuid to rewrite the slot to: a writer-scheme slot keeps
        # standing (the read seam never surfaces it), while any other stale
        # slot still refuses the pass rather than be removed and dangle the
        # unique-identifier reference.
        opf = self.REOPEN_OPF.replace(
            '<dc:identifier id="BookId" opf:scheme="asin">B00STALEID1</dc:identifier>',
            '<dc:identifier id="BookId" opf:scheme="uuid">b92b24ac</dc:identifier>',
        )
        out = epd.canonical_dc_identifiers(opf, self.DB_IDS, "")
        self.assertIsNotNone(out)
        self.assertIn("b92b24ac", out)
        self.assertIsNone(
            epd.canonical_dc_identifiers(self.REOPEN_OPF, self.DB_IDS, "")
        )

    def test_multi_space_db_value_matches_verbatim_file_element(self):
        # The issue-#31 diff half end to end: the stored lcc keeps its double
        # space, the embed writes it verbatim, and the comparison forms the
        # writer builds (_norm_ident) collapse the run on both sides, so the
        # stored spelling survives the pass untouched and the diff reads the
        # file in sync — the script's db_record hands diff_fields the same
        # collapsed form the file side parses out of ebook-meta's line.
        opf = self.REOPEN_OPF.replace(
            '<dc:identifier opf:scheme="ISBN">9780000000002</dc:identifier>',
            '<dc:identifier opf:scheme="LCC">PR6045.Y64 C48  1992</dc:identifier>',
        )
        db = {"lcc": "pr6045.y64 c48 1992"}
        out = epd.canonical_dc_identifiers(opf, db, self.UUID)
        self.assertIsNotNone(out)
        self.assertIn(
            '<dc:identifier opf:scheme="LCC">PR6045.Y64 C48  1992</dc:identifier>', out
        )
        fm = file_meta(identifiers=self.read_like_calibre(out))
        self.assertNotIn(
            "identifiers", rfm.diff_fields(db_record(identifiers=db), fm, "EPUB")
        )

    def test_diff_judges_the_pass_output_in_sync(self):
        out = epd.canonical_dc_identifiers(self.REOPEN_OPF, self.DB_IDS, self.UUID)
        fm = file_meta(identifiers=self.read_like_calibre(out))
        self.assertNotIn(
            "identifiers",
            rfm.diff_fields(db_record(identifiers=self.DB_IDS), fm, "EPUB"),
        )
        # And the pre-pass shape is exactly the drift that never converged:
        fm = file_meta(identifiers=self.read_like_calibre(self.REOPEN_OPF))
        self.assertIn(
            "identifiers",
            rfm.diff_fields(db_record(identifiers=self.DB_IDS), fm, "EPUB"),
        )

    def test_second_pass_is_idempotent(self):
        once = epd.canonical_dc_identifiers(self.REOPEN_OPF, self.DB_IDS, self.UUID)
        self.assertEqual(
            epd.canonical_dc_identifiers(once, self.DB_IDS, self.UUID), once
        )

    def test_producer_shape_is_sorted_and_completed(self):
        out = epd.canonical_dc_identifiers(self.PRODUCER_OPF, self.PRODUCER_DB, "uu-1")
        self.assertIsNotNone(out)
        # The dashed producer isbn in the package slot does not equal the
        # DB value: the slot is rewritten to the invisible uuid form, the
        # publisher ean (file-only) stays, the dead mobi-asin goes, and the
        # missing DB entries are inserted after the last identifier.
        self.assertIn(
            '<dc:identifier id="BookId" opf:scheme="calibre">uu-1</dc:identifier>',
            out,
        )
        self.assertNotIn("mobi-asin", out)
        self.assertIn(
            '<dc:identifier opf:scheme="ean">4057664648839</dc:identifier>', out
        )
        self.assertIn(
            '    <dc:identifier opf:scheme="isbn">9780000000002</dc:identifier>\n'
            '    <dc:identifier opf:scheme="goodreads">999</dc:identifier>\n'
            '    <dc:identifier opf:scheme="uri">urn:uuid:aaa</dc:identifier>\n'
            '    <dc:identifier opf:scheme="lcc">bf637.s4 g63 2007</dc:identifier>\n'
            "  </metadata>",
            out,
        )
        fm = file_meta(identifiers=self.read_like_calibre(out))
        self.assertNotIn(
            "identifiers",
            rfm.diff_fields(db_record(identifiers=self.PRODUCER_DB), fm, "EPUB"),
        )

    def test_matching_package_element_stays_untouched(self):
        # The 3.63.0-era shape: the package element already names a DB entry
        # with the right value (the embed reused its text), so the pass must
        # not churn its spelling; only genuine junk is removed.
        opf = self.REOPEN_OPF.replace(
            '<dc:identifier id="BookId" opf:scheme="asin">B00STALEID1'
            "</dc:identifier>\n",
            '<dc:identifier id="BookId" opf:scheme="ISBN">9780000000002'
            "</dc:identifier>\n",
        )
        out = epd.canonical_dc_identifiers(opf, self.DB_IDS, self.UUID)
        self.assertIn(
            '<dc:identifier id="BookId" opf:scheme="ISBN">9780000000002'
            "</dc:identifier>",
            out,
        )
        # The scheme-less urn:isbn duplicate of a satisfied entry goes.
        self.assertEqual(self.read_like_calibre(out), "isbn:9780000000002")

    def test_wrong_valued_file_type_is_replaced(self):
        # A tracked type with a stale value (book re-imported under a new
        # uuid) is drift in BOTH directions and must converge to the DB's.
        opf = self.REOPEN_OPF.replace(
            '<dc:identifier opf:scheme="ISBN">9780000000002</dc:identifier>\n',
            '<dc:identifier opf:scheme="uri">urn:uuid:OLD</dc:identifier>\n',
        )
        db = {"isbn": "9780000000002", "uri": "urn:uuid:new"}
        out = epd.canonical_dc_identifiers(opf, db, self.UUID)
        self.assertIsNotNone(out)
        self.assertNotIn("urn:uuid:OLD", out)
        self.assertIn(
            '<dc:identifier opf:scheme="uri">urn:uuid:new</dc:identifier>', out
        )

    def test_empty_database_clears_every_visible_identifier(self):
        out = epd.canonical_dc_identifiers(self.REOPEN_OPF, {}, self.UUID)
        self.assertIsNotNone(out)
        # Only the rewritten package slot, the file-only extras, and the
        # writer's own scheme survive a book with no identifiers at all.
        self.assertEqual(self.read_like_calibre(out), "")
        self.assertIn(f'opf:scheme="calibre">{self.UUID}<', out)
        self.assertIn("56bd79d5-4c4f-4c11-a6fe-563289987a98", out)

    def test_file_only_extras_stay_when_the_db_lacks_them(self):
        opf = self.REOPEN_OPF.replace(
            "    <dc:date>2023-09-28T00:00:00Z</dc:date>\n",
            "    <dc:date>2023-09-28T00:00:00Z</dc:date>\n"
            '    <dc:identifier opf:scheme="ean">4057664648839</dc:identifier>\n'
            '    <dc:identifier opf:scheme="uri">urn:uuid:fileonly</dc:identifier>\n',
        )
        out = epd.canonical_dc_identifiers(opf, self.DB_IDS, self.UUID)
        self.assertIsNotNone(out)
        self.assertIn("4057664648839", out)
        self.assertIn("urn:uuid:fileonly", out)

    # Issue #78's shape: an EPUB 3 package wearing the opf:scheme
    # attributes the embed-era surgery used to write -- EPUBCheck
    # RSC-005s every one of them (4 errors per book across Batch 29's
    # 20 EPUB 3 books). On version="3" packages the surgery must spell
    # identifiers as value prefixes instead.
    EPUB3_OPF = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<package xmlns="http://www.idpf.org/2007/opf" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:opf="http://www.idpf.org/2007/opf" version="3.0" '
        'unique-identifier="pub-id">\n'
        "  <metadata>\n"
        "    <dc:title>EPUB3 Book</dc:title>\n"
        "    <dc:language>en</dc:language>\n"
        '    <dc:identifier id="pub-id" opf:scheme="calibre">'
        f"{UUID}</dc:identifier>\n"
        '    <dc:identifier opf:scheme="isbn">9780000000002</dc:identifier>\n'
        '    <dc:identifier opf:scheme="ddc">641.5/636</dc:identifier>\n'
        "  </metadata>\n"
        "  <manifest>\n"
        '    <item id="cover-image" href="cover.jpg" media-type="image/jpeg"/>\n'
        "  </manifest>\n"
        "</package>\n"
    )
    EPUB3_DB = {"isbn": "9780000000002", "ddc": "641.5/636"}

    def test_epub3_attr_form_migrates_to_prefix_forms(self):
        out = epd.canonical_dc_identifiers(self.EPUB3_OPF, self.EPUB3_DB, self.UUID)
        self.assertIsNotNone(out)
        # No scheme attribute survives anywhere in the surgery's output:
        # every one is illegal on an EPUB 3 dc:identifier (RSC-005).
        self.assertNotIn("opf:scheme", out)
        # The slot: scheme-less, the book uuid, id and position kept.
        self.assertIn(f'<dc:identifier id="pub-id">{self.UUID}</dc:identifier>', out)
        # The database entries: the prefix spellings calibre's reader
        # parses back (probe-verified; the urn:isbn: form is the spec's).
        self.assertIn("<dc:identifier>urn:isbn:9780000000002</dc:identifier>", out)
        self.assertIn("<dc:identifier>ddc:641.5/636</dc:identifier>", out)
        self.assertEqual(
            self.read_like_calibre(out), "isbn:9780000000002, ddc:641.5/636"
        )
        # Converged: the next pass is byte-identical.
        self.assertEqual(
            epd.canonical_dc_identifiers(out, self.EPUB3_DB, self.UUID), out
        )

    def test_epub3_insertions_are_prefix_form_too(self):
        opf = self.EPUB3_OPF.replace(
            '    <dc:identifier opf:scheme="ddc">641.5/636</dc:identifier>\n', ""
        )
        out = epd.canonical_dc_identifiers(opf, self.EPUB3_DB, self.UUID)
        self.assertIsNotNone(out)
        self.assertNotIn("opf:scheme", out)
        self.assertIn("<dc:identifier>ddc:641.5/636</dc:identifier>", out)
        self.assertEqual(
            epd.canonical_dc_identifiers(out, self.EPUB3_DB, self.UUID), out
        )

    def test_epub2_still_writes_scheme_attributes(self):
        # The EPUB 3 change must not touch the EPUB 2 contract: the
        # attr-form surgery is EPUB 2-valid and is what calibre's own
        # EPUB2 writer speaks.
        out = epd.canonical_dc_identifiers(self.REOPEN_OPF, self.DB_IDS, self.UUID)
        self.assertIsNotNone(out)
        self.assertIn(
            '<dc:identifier id="BookId" opf:scheme="calibre">'
            f"{self.UUID}</dc:identifier>",
            out,
        )
        self.assertIn(
            '<dc:identifier opf:scheme="ISBN">9780000000002</dc:identifier>', out
        )

    def test_epub3_writer_scheme_extras_are_removed(self):
        # A non-slot calibre-typed element cannot keep its attribute on
        # EPUB 3, and prefix-spelling it would make it visible to the
        # read seam (the writer's schemes are invisible by design). The
        # uuid survives in the slot; the extra goes, once, and the pass
        # converges.
        opf = self.EPUB3_OPF.replace(
            '    <dc:identifier opf:scheme="isbn">9780000000002</dc:identifier>\n',
            '    <dc:identifier opf:scheme="isbn">9780000000002</dc:identifier>\n'
            '    <dc:identifier opf:scheme="calibre">'
            "d6f9ab80-884b-45b1-8774-157904d9849a</dc:identifier>\n",
        )
        out = epd.canonical_dc_identifiers(opf, self.EPUB3_DB, self.UUID)
        self.assertIsNotNone(out)
        self.assertNotIn("d6f9ab80", out)
        self.assertEqual(
            epd.canonical_dc_identifiers(out, self.EPUB3_DB, self.UUID), out
        )

    def test_already_canonical_file_is_byte_identical(self):
        once = epd.canonical_dc_identifiers(self.REOPEN_OPF, self.DB_IDS, self.UUID)
        self.assertEqual(
            epd.canonical_dc_identifiers(once, self.DB_IDS, self.UUID), once
        )

    def test_no_metadata_block_is_refused(self):
        self.assertIsNone(
            epd.canonical_dc_identifiers("<html><body/></html>", self.DB_IDS, self.UUID)
        )

    def test_insertion_without_dc_binding_is_refused(self):
        opf = self.PRODUCER_OPF.replace(
            ' xmlns:dc="http://purl.org/dc/elements/1.1/"', ""
        )
        self.assertIsNone(epd.canonical_dc_identifiers(opf, self.PRODUCER_DB, "uu-1"))

    def test_insertion_without_opf_prefix_synthesizes_the_binding(self):
        # The 3.63.3 pass refused here (issue #16). The surgery needs the
        # OPF prefix only to NAME the scheme attribute it adds, and a
        # declaration on the <metadata> opening tag names it without
        # touching anything outside the block.
        opf = self.PRODUCER_OPF.replace(' xmlns:opf="http://www.idpf.org/2007/opf"', "")
        out = epd.canonical_dc_identifiers(opf, self.PRODUCER_DB, "uu-1")
        self.assertIsNotNone(out)
        self.assertIn('xmlns:opf="http://www.idpf.org/2007/opf"', out)
        self.assertIn(
            '<dc:identifier opf:scheme="isbn">9780000000002</dc:identifier>', out
        )
        fm = file_meta(identifiers=self.read_like_calibre(out))
        self.assertNotIn(
            "identifiers",
            rfm.diff_fields(db_record(identifiers=self.PRODUCER_DB), fm, "EPUB"),
        )
        # The synthesized binding is found by the next pass: byte-stable.
        self.assertEqual(
            epd.canonical_dc_identifiers(out, self.PRODUCER_DB, "uu-1"), out
        )

    def test_dc_binding_on_package_root_is_in_scope(self):
        # A default-namespace package binds dc on <package>, an ancestor of
        # the block, and by XML rules the prefix is in scope inside it. The
        # 3.63.3 check looked for the literal binding in the block only and
        # refused; the check now reads the whole document head too.
        opf = self.PRODUCER_OPF.replace(
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:opf="http://www.idpf.org/2007/opf">',
            '<metadata xmlns:opf="http://www.idpf.org/2007/opf">',
        ).replace(
            '<package version="2.0" xmlns="http://www.idpf.org/2007/opf" ',
            '<package version="2.0" xmlns="http://www.idpf.org/2007/opf" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" ',
        )
        out = epd.canonical_dc_identifiers(opf, self.PRODUCER_DB, "uu-1")
        self.assertIsNotNone(out)
        self.assertIn(
            '<dc:identifier opf:scheme="isbn">9780000000002</dc:identifier>', out
        )
        # The OPF prefix stays bound where the file put it: no synthesis
        # was needed, so the metadata tag comes out exactly as it went in.
        self.assertIn('<metadata xmlns:opf="http://www.idpf.org/2007/opf">', out)

    def test_default_ns_epub3_converges(self):
        # The live class end to end. It refused outright in 3.63.3; since
        # 3.63.5 the surgery synthesized the OPF binding it needed for the
        # attr-form elements; since 3.96.4's issue-#78 contract an EPUB 3
        # package takes the prefix spellings, which need NO OPF prefix at
        # all: the slot goes scheme-less, the entries insert as value
        # prefixes, and nothing is synthesized.
        out = epd.canonical_dc_identifiers(self.DEFAULT_NS_OPF, self.DB_IDS, self.UUID)
        self.assertIsNotNone(out)
        self.assertNotIn("opf:scheme", out)
        self.assertNotIn('xmlns:opf="http://www.idpf.org/2007/opf">', out)
        spans = self.idents_in(out)
        self.assertEqual(len(spans), 2)
        self.assertIn(
            f'<dc:identifier id="pub-id">{self.UUID}</dc:identifier>', spans[0]
        )
        self.assertEqual(
            spans[1], "<dc:identifier>urn:isbn:9780000000002</dc:identifier>"
        )
        fm = file_meta(identifiers=self.read_like_calibre(out))
        self.assertNotIn(
            "identifiers",
            rfm.diff_fields(db_record(identifiers=self.DB_IDS), fm, "EPUB"),
        )
        self.assertEqual(epd.canonical_dc_identifiers(out, self.DB_IDS, self.UUID), out)

    def test_default_ns_epub2_still_synthesizes(self):
        # The EPUB 2 twin of the issue-#16 shape: the slot rewrite still
        # needs the OPF prefix for the scheme attribute it adds, and the
        # synthesized binding on <metadata> keeps the pass alive there
        # (the 3.63.5 contract, preserved under the EPUB 3 switch).
        opf = self.DEFAULT_NS_OPF.replace('version="3.0"', 'version="2.0"')
        out = epd.canonical_dc_identifiers(opf, self.DB_IDS, self.UUID)
        self.assertIsNotNone(out)
        self.assertIn('<metadata xmlns:opf="http://www.idpf.org/2007/opf">', out)
        self.assertIn(
            '<dc:identifier id="pub-id" opf:scheme="calibre">'
            f"{self.UUID}</dc:identifier>",
            out,
        )

    def test_epub3_slot_rewrite_alone_needs_no_prefix(self):
        # The EPUB 3 sharpening of the old synthesis edge: a file whose
        # only needed change is the slot rewrite names no OPF prefix at
        # all -- the EPUB 3 slot form is scheme-less, so there is nothing
        # to synthesize.
        out = epd.canonical_dc_identifiers(self.DEFAULT_NS_OPF, {}, self.UUID)
        self.assertIsNotNone(out)
        self.assertNotIn("opf:scheme", out)
        self.assertIn(f'<dc:identifier id="pub-id">{self.UUID}</dc:identifier>', out)
        self.assertEqual(self.read_like_calibre(out), "")

    def test_removal_only_needs_no_bindings(self):
        # A file that only needs removals must not be refused for lacking
        # the bindings: the surgery names no new elements there. (No opf
        # prefix bound, a junk scheme'd type to drop, and both DB entries
        # already in the file: the package slot plus the writer's element.)
        opf = self.REOPEN_OPF.replace(
            '    <dc:identifier opf:scheme="ISBN">9780000000002</dc:identifier>\n',
            '    <dc:identifier opf:scheme="ISBN">9780000000002</dc:identifier>\n'
            '    <dc:identifier opf:scheme="junkid">J123</dc:identifier>\n',
        ).replace(' xmlns:opf="http://www.idpf.org/2007/opf"', "")
        db = {"asin": "B00STALEID1", "isbn": "9780000000002"}
        out = epd.canonical_dc_identifiers(opf, db, self.UUID)
        self.assertIsNotNone(out)
        # The junk type and the scheme-less urn:isbn element go (nothing
        # scheme-less satisfies an entry), and the reader-visible set is
        # exactly the database's.
        self.assertEqual(
            self.read_like_calibre(out), "asin:B00STALEID1, isbn:9780000000002"
        )
        self.assertNotIn("junkid", out)
        # Removals name no new element: no binding is synthesized, the
        # metadata tag comes out without one.
        self.assertNotIn("xmlns:opf", out)

    def test_db_row_typed_calibre_is_satisfied_not_grown(self):
        # The code-reviewer bug class: a database identifier row whose TYPE
        # is calibre or uuid (a legal identifiers-table shape) collides with
        # the writer's own scheme. The pass must let a matching element
        # satisfy it and never insert a fresh duplicate of an invisible type
        # on every pass.
        db = {
            "isbn": "9780000000002",
            "calibre": "56bd79d5-4c4f-4c11-a6fe-563289987a98",
        }
        once = epd.canonical_dc_identifiers(self.REOPEN_OPF, db, self.UUID)
        self.assertIsNotNone(once)
        # The writer's own calibre element carries the same uuid the DB row
        # stores, so it satisfies the row: no fresh lowercase-scheme'd
        # element inserted, byte-stable.
        self.assertEqual(once.count('opf:scheme="calibre"'), 2)  # pkg + writer
        self.assertEqual(epd.canonical_dc_identifiers(once, db, self.UUID), once)
        # A mismatched calibre row converges in ONE insertion and stays
        # byte-identical after: bounded, never growing.
        db2 = {"isbn": "9780000000002", "calibre": "other-value"}
        first = epd.canonical_dc_identifiers(self.REOPEN_OPF, db2, self.UUID)
        self.assertEqual(first.count('opf:scheme="calibre">other-value<'), 1)
        self.assertEqual(epd.canonical_dc_identifiers(first, db2, self.UUID), first)

    def test_dashed_database_isbn_converges(self):
        # The diff compares raw stored values, and a scheme'd element
        # round-trips its value untouched, so a dashed curated isbn is
        # carried by a dashed element: the scheme-less urn:isbn spelling
        # (which the reader dash-strips through check_isbn) must not be
        # kept as its satisfier.
        db = {"isbn": "978-0-000-000000-2"}
        opf = self.REOPEN_OPF.replace(
            '<dc:identifier id="BookId" opf:scheme="asin">B00STALEID1</dc:identifier>\n',
            '<dc:identifier id="BookId" opf:scheme="isbn">'
            "978-0-000-000000-2</dc:identifier>\n",
        )
        out = epd.canonical_dc_identifiers(opf, db, self.UUID)
        self.assertIsNotNone(out)
        self.assertNotIn("urn:isbn:", out)
        self.assertEqual(self.read_like_calibre(out), "isbn:978-0-000-000000-2")
        fm = file_meta(identifiers=self.read_like_calibre(out))
        self.assertNotIn(
            "identifiers", rfm.diff_fields(db_record(identifiers=db), fm, "EPUB")
        )

    def test_package_rewrite_without_uuid_is_refused(self):
        self.assertIsNone(
            epd.canonical_dc_identifiers(self.REOPEN_OPF, self.DB_IDS, "")
        )

    def test_dangling_unique_identifier_proceeds_by_classification(self):
        # A package attribute naming an id no element carries guards
        # nothing; the pass still cleans the set instead of crashing.
        opf = self.REOPEN_OPF.replace(
            'unique-identifier="BookId"', 'unique-identifier="ghost"'
        )
        out = epd.canonical_dc_identifiers(opf, self.DB_IDS, self.UUID)
        self.assertIsNotNone(out)
        self.assertNotIn("asin", out)

    def _build_epub(self, root, opf_text):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("mimetype", "application/epub+zip")
            z.writestr("META-INF/container.xml", self.CONTAINER_XML)
            z.writestr("OEBPS/content.opf", opf_text)
        path = pathlib.Path(root) / "book.epub"
        path.write_bytes(buf.getvalue())
        return path

    def test_zip_rewrite_preserves_other_entries_and_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.REOPEN_OPF)
            before = zipfile.ZipFile(path)
            other = {
                n: before.read(n) for n in before.namelist() if n != "OEBPS/content.opf"
            }
            before.close()
            self.assertTrue(
                epd.normalize_epub_identifiers(path, self.DB_IDS, self.UUID)
            )
            after = zipfile.ZipFile(path)
            self.assertEqual(after.namelist()[0], "mimetype")
            self.assertEqual(after.namelist(), list(other) + ["OEBPS/content.opf"])
            self.assertNotIn("asin", after.read("OEBPS/content.opf").decode())
            for name, payload in other.items():
                self.assertEqual(after.read(name), payload)
            after.close()

    def test_canonical_zip_is_not_rewritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(
                tmp,
                epd.canonical_dc_identifiers(self.REOPEN_OPF, self.DB_IDS, self.UUID),
            )
            raw = path.read_bytes()
            self.assertTrue(
                epd.normalize_epub_identifiers(path, self.DB_IDS, self.UUID)
            )
            self.assertEqual(path.read_bytes(), raw)


class TestEpubNcxNormalization(unittest.TestCase):
    """The post-embed NCX dtb:uid pass (issue #37). Calibre's embed writer
    updates the OPF's unique-identifier element and never the EPUB2 NCX's
    dtb:uid meta, so every embedded EPUB with a producer uid there (an
    ISBN, an old uuid) fails epubcheck NCX-001 from that day on; 1,133
    books took that scar on one structural apply. The pass reads the OPF's
    unique-identifier element and rewrites every dtb:uid meta to it.
    Fixtures model the live embed-scar specimen (bindery-cli
    testing_facility/error-surgery-2026-10-24/embed-scar/): a prefixed
    ncx:meta element set and an OPF whose slot carries the calibre uuid."""

    UID = "0ec9a2d6-9fff-4a2a-9f6c-66f98a2b7d3e"

    NCX_OPF = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<package version="2.0" xmlns="http://www.idpf.org/2007/opf" '
        'unique-identifier="BookId">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:opf="http://www.idpf.org/2007/opf">\n'
        "    <dc:title>The Great Change</dc:title>\n"
        "    <dc:publisher>Subterranean Press</dc:publisher>\n"
        '    <dc:identifier id="BookId" opf:scheme="calibre">'
        + UID
        + "</dc:identifier>\n"
        '    <meta name="cover" content="cover-image"/>\n'
        "  </metadata>\n"
        "  <manifest>\n"
        '    <item id="cover-image" href="cover.jpg" media-type="image/jpeg"/>\n'
        '    <item id="ncx" href="toc.ncx" '
        'media-type="application/x-dtbncx+xml"/>\n'
        "  </manifest>\n"
        '  <spine toc="ncx">\n'
        '    <itemref idref="cover-image"/>\n'
        "  </spine>\n"
        "</package>\n"
    )

    NCX_TEXT = (
        '<?xml version="1.0" encoding="utf-8" standalone="no"?>\n'
        '<ncx:ncx xmlns:ncx="http://www.daisy.org/z3986/2005/ncx/" '
        'version="2005-1">\n'
        "  <ncx:head>\n"
        '    <ncx:meta name="cover" content="cover"/>\n'
        '    <ncx:meta name="dtb:uid" content="isbn:9781449388386"/>\n'
        '    <ncx:meta name="dtb:depth" content="-1"/>\n'
        "  </ncx:head>\n"
        "  <ncx:docTitle>\n"
        "    <ncx:text>The Great Change</ncx:text>\n"
        "  </ncx:docTitle>\n"
        "  <ncx:navMap>\n"
        '    <ncx:navPoint id="n1" playOrder="1">\n'
        "      <ncx:navLabel><ncx:text>One</ncx:text></ncx:navLabel>\n"
        '      <ncx:content src="c01.html"/>\n'
        "    </ncx:navPoint>\n"
        "  </ncx:navMap>\n"
        "</ncx:ncx>\n"
    )

    CONTAINER_XML = (
        '<?xml version="1.0"?>\n'
        '<container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/>\n'
        "  </rootfiles>\n"
        "</container>\n"
    )

    def _build_epub(self, root, opf_text, ncx_text=..., ncx_name="OEBPS/toc.ncx"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("mimetype", "application/epub+zip")
            z.writestr("META-INF/container.xml", self.CONTAINER_XML)
            z.writestr("OEBPS/content.opf", opf_text)
            if ncx_text is not ...:
                z.writestr(ncx_name, ncx_text)
            z.writestr("OEBPS/c01.html", "<html><body>x</body></html>")
        path = pathlib.Path(root) / "book.epub"
        path.write_bytes(buf.getvalue())
        return path

    def dtb_uid(self, ncx_bytes):
        return re.search(
            r"name=\"dtb:uid\" content=\"([^\"]*)\"", ncx_bytes.decode()
        ).group(1)

    def test_archive_with_duplicate_members_remains_byte_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.NCX_OPF, self.NCX_TEXT)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with zipfile.ZipFile(path, "a") as archive:
                    archive.writestr("OEBPS/content.opf", self.NCX_OPF)
                    archive.writestr(
                        "OEBPS/c01.html", "<html><body>second</body></html>"
                    )
            original = path.read_bytes()
            result = epd.normalize_epub(
                path, date_target="2026-12-16", identifiers={}, uuid="book-uuid"
            )
            self.assertEqual(result, epd.EpubNormalization(False, False, False))
            self.assertEqual(path.read_bytes(), original)

    def test_ncx_sync_updates_active_meta_and_preserves_the_comment(self):
        comment = '<!-- <ncx:meta name="dtb:uid" content="old-comment"/> -->'
        ncx = self.NCX_TEXT.replace("  <ncx:head>", "  <ncx:head>\n" + comment)
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.NCX_OPF, ncx)
            self.assertTrue(epd.normalize_epub_ncx(path))
            with zipfile.ZipFile(path) as archive:
                updated = archive.read("OEBPS/toc.ncx")
                self.assertIn(comment.encode(), updated)
                self.assertEqual(
                    self.dtb_uid(updated.replace(comment.encode(), b"")),
                    epd._opf_unique_identifier_value(self.NCX_OPF),
                )

    def test_combined_normalization_matches_three_passes_with_one_rewrite(self):
        date = "2026-12-13T00:00:00Z"
        ids = {"isbn": "9780306406157"}
        uuid = "new-calibre-uuid"
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.NCX_OPF, self.NCX_TEXT)
            path.chmod(0o640)
            sequential = path.with_name("sequential.epub")
            shutil.copy2(path, sequential)
            self.assertTrue(epd.normalize_epub_dates(sequential, date))
            self.assertTrue(epd.normalize_epub_identifiers(sequential, ids, uuid))
            self.assertTrue(epd.normalize_epub_ncx(sequential))

            with (
                mock.patch.object(
                    epd, "_read_archive", wraps=epd._read_archive
                ) as read,
                mock.patch.object(
                    epd, "_rewrite_archive", wraps=epd._rewrite_archive
                ) as rewrite,
            ):
                result = epd.normalize_epub(
                    path, date_target=date, identifiers=ids, uuid=uuid
                )
                self.assertEqual(result, epd.EpubNormalization(True, True, True))
                read.assert_called_once_with(path)
                rewrite.assert_called_once()
                self.assertEqual(path.stat().st_mode & 0o777, 0o640)
                self.assertEqual(path.read_bytes(), sequential.read_bytes())
                with zipfile.ZipFile(path) as z:
                    self.assertEqual(z.namelist()[0], "mimetype")
                    self.assertEqual(
                        z.getinfo("mimetype").compress_type, zipfile.ZIP_STORED
                    )
                    self.assertEqual(
                        z.read("OEBPS/c01.html"), b"<html><body>x</body></html>"
                    )
                    self.assertEqual(self.dtb_uid(z.read("OEBPS/toc.ncx")), uuid)
                rewrite.reset_mock()
                self.assertEqual(
                    epd.normalize_epub(
                        path, date_target=date, identifiers=ids, uuid=uuid
                    ),
                    result,
                )
                rewrite.assert_not_called()
                self.assertEqual(path.read_bytes(), sequential.read_bytes())

    def test_combined_normalization_keeps_completed_edits_on_later_refusal(self):
        date = "2026-12-13T00:00:00Z"
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.NCX_OPF, self.NCX_TEXT)
            with mock.patch.object(epd, "canonical_dc_identifiers", return_value=None):
                result = epd.normalize_epub(
                    path,
                    date_target=date,
                    identifiers={},
                    uuid="new-uuid",
                    stop_on_failure=True,
                )
            self.assertEqual(result, epd.EpubNormalization(True, False, False))
            with zipfile.ZipFile(path) as z:
                self.assertIn(date.encode(), z.read("OEBPS/content.opf"))
                self.assertEqual(z.read("OEBPS/toc.ncx").decode(), self.NCX_TEXT)

    def test_combined_normalization_leaves_archive_when_replace_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.NCX_OPF, self.NCX_TEXT)
            original = path.read_bytes()
            with mock.patch.object(epd.os, "replace", side_effect=OSError("blocked")):
                result = epd.normalize_epub(
                    path,
                    date_target="2026-12-13T00:00:00Z",
                    identifiers={},
                    uuid="new-uuid",
                )
            self.assertEqual(result, epd.EpubNormalization(False, False, False))
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_stale_dtb_uid_syncs_to_the_opf_identifier(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.NCX_OPF, self.NCX_TEXT)
            self.assertTrue(epd.normalize_epub_ncx(path))
            with zipfile.ZipFile(path) as z:
                self.assertEqual(self.dtb_uid(z.read("OEBPS/toc.ncx")), self.UID)

    def test_sibling_meta_elements_and_other_entries_are_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.NCX_OPF, self.NCX_TEXT)
            before = zipfile.ZipFile(path)
            other = {
                n: before.read(n) for n in before.namelist() if n != "OEBPS/toc.ncx"
            }
            before.close()
            self.assertTrue(epd.normalize_epub_ncx(path))
            after = zipfile.ZipFile(path)
            ncx = after.read("OEBPS/toc.ncx").decode()
            self.assertIn('name="cover" content="cover"/>', ncx)
            self.assertIn('name="dtb:depth" content="-1"/>', ncx)
            for name, payload in other.items():
                self.assertEqual(after.read(name), payload)
            after.close()

    def test_already_synced_file_is_byte_identical(self):
        synced = self.NCX_TEXT.replace(
            'content="isbn:9781449388386"', f'content="{self.UID}"'
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.NCX_OPF, synced)
            raw = path.read_bytes()
            self.assertTrue(epd.normalize_epub_ncx(path))
            self.assertEqual(path.read_bytes(), raw)

    def test_attr_order_swap_and_bare_meta_name_still_sync(self):
        swapped = self.NCX_TEXT.replace(
            '<ncx:meta name="dtb:uid" content="isbn:9781449388386"/>',
            "<ncx:meta content='isbn:9781449388386' name='dtb:uid'/>",
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.NCX_OPF, swapped)
            self.assertTrue(epd.normalize_epub_ncx(path))
            with zipfile.ZipFile(path) as z:
                # only the content VALUE is rewritten; the element's own
                # attribute order and quote spellings survive it
                ncx = z.read("OEBPS/toc.ncx").decode()
        self.assertIn(f'content="{self.UID}"', ncx)
        self.assertIn("name='dtb:uid'", ncx)

    def test_entity_in_the_identifier_round_trips(self):
        opf = self.NCX_OPF.replace(self.UID, "editions a&amp;b")
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, opf, self.NCX_TEXT)
            self.assertTrue(epd.normalize_epub_ncx(path))
            with zipfile.ZipFile(path) as z:
                # the attribute carries the escaped form, so it parses back
                # to the same string the OPF element parses to
                self.assertEqual(
                    self.dtb_uid(z.read("OEBPS/toc.ncx")), "editions a&amp;b"
                )

    def test_spine_toc_attribute_picks_the_ncx(self):
        opf = self.NCX_OPF.replace(
            '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
            '<item id="old" href="old.ncx" '
            'media-type="application/x-dtbncx+xml"/>\n'
            '    <item id="ncx" href="toc.ncx" '
            'media-type="application/x-dtbncx+xml"/>',
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, opf, self.NCX_TEXT, ncx_name="OEBPS/toc.ncx")
            with zipfile.ZipFile(path, "a") as z:
                z.writestr("OEBPS/old.ncx", self.NCX_TEXT)
            self.assertTrue(epd.normalize_epub_ncx(path))
            with zipfile.ZipFile(path) as z:
                self.assertEqual(self.dtb_uid(z.read("OEBPS/toc.ncx")), self.UID)
                # the non-spine NCX keeps the producer uid
                self.assertEqual(
                    self.dtb_uid(z.read("OEBPS/old.ncx")), "isbn:9781449388386"
                )

    def test_no_ncx_in_the_manifest_is_a_noop(self):
        # An EPUB3 nav-only package: nothing can mismatch.
        opf = re.sub(r"\n *<item id=\"ncx\"[^>]*/>", "", self.NCX_OPF)
        opf = opf.replace('<spine toc="ncx">', "<spine>")
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, opf, self.NCX_TEXT)
            raw = path.read_bytes()
            self.assertTrue(epd.normalize_epub_ncx(path))
            self.assertEqual(path.read_bytes(), raw)

    def test_ncx_declared_but_absent_is_a_noop(self):
        # The manifest names an entry the archive does not carry: a
        # producer defect the pass leaves alone (nothing to sync).
        opf = self.NCX_OPF.replace('href="toc.ncx"', 'href="absent.ncx"')
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, opf, self.NCX_TEXT)
            raw = path.read_bytes()
            self.assertTrue(epd.normalize_epub_ncx(path))
            self.assertEqual(path.read_bytes(), raw)

    def test_ncx_without_a_dtb_uid_meta_is_a_noop(self):
        ncx = self.NCX_TEXT.replace(
            '    <ncx:meta name="dtb:uid" content="isbn:9781449388386"/>\n', ""
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.NCX_OPF, ncx)
            raw = path.read_bytes()
            self.assertTrue(epd.normalize_epub_ncx(path))
            self.assertEqual(path.read_bytes(), raw)

    def test_dtb_uid_without_a_content_attribute_is_left_standing(self):
        # A bare dtb:uid cannot mismatch epubcheck's comparison, and
        # splicing a fresh attribute into an opening tag the regex may
        # have misread is the one splice the surgery cannot name safely:
        # it is skipped, and a lone bare meta makes the whole pass a
        # byte-identical no-op.
        bare = self.NCX_TEXT.replace(
            '    <ncx:meta name="dtb:uid" content="isbn:9781449388386"/>\n',
            '    <ncx:meta name="dtb:uid"/>\n',
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.NCX_OPF, bare)
            raw = path.read_bytes()
            self.assertTrue(epd.normalize_epub_ncx(path))
            self.assertEqual(path.read_bytes(), raw)

    def test_bare_dtb_uid_stands_while_a_content_bearing_one_syncs(self):
        mixed = self.NCX_TEXT.replace(
            '    <ncx:meta name="dtb:uid" content="isbn:9781449388386"/>\n',
            '    <ncx:meta name="dtb:uid"/>\n'
            '    <ncx:meta name="dtb:uid" content="isbn:9781449388386"/>\n',
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.NCX_OPF, mixed)
            self.assertTrue(epd.normalize_epub_ncx(path))
            with zipfile.ZipFile(path) as z:
                ncx = z.read("OEBPS/toc.ncx").decode()
        self.assertIn('content="' + self.UID + '"', ncx)
        self.assertIn('<ncx:meta name="dtb:uid"/>', ncx)

    def test_dangling_unique_identifier_is_a_noop(self):
        # The OPF-030 shape: unique-identifier names an id no element
        # carries. The scar is the OPF's own (producer-borne; the embed
        # preserves the slot verbatim), and there is no value to sync to.
        opf = self.NCX_OPF.replace(
            f'<dc:identifier id="BookId" opf:scheme="calibre">{self.UID}'
            "</dc:identifier>\n",
            "",
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, opf, self.NCX_TEXT)
            raw = path.read_bytes()
            self.assertTrue(epd.normalize_epub_ncx(path))
            self.assertEqual(path.read_bytes(), raw)

    def test_unopenable_file_and_no_container_fail_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "book.epub"
            path.write_bytes(b"epub")
            self.assertFalse(epd.normalize_epub_ncx(path))
            path2 = pathlib.Path(tmp) / "book2.epub"
            with zipfile.ZipFile(path2, "w") as z:
                z.writestr("mimetype", "application/epub+zip")
            self.assertFalse(epd.normalize_epub_ncx(path2))


class TestEpubParseScars(unittest.TestCase):
    def test_prefixed_package_and_single_quoted_dc_binding(self):
        opf = (
            '<opf:package xmlns:opf="http://www.idpf.org/2007/opf" version="3.0" '
            "xmlns:dc='http://purl.org/dc/elements/1.1/' unique-identifier='uid'>"
            "<opf:metadata><dc:title>Fixture</dc:title><dc:identifier id='uid'>"
            "urn:uuid:11111111-1111-1111-1111-111111111111</dc:identifier></opf:metadata>"
            "<opf:manifest><opf:item id='ncx' href='toc.ncx' "
            "media-type='application/x-dtbncx+xml'/></opf:manifest>"
            "<opf:spine toc='ncx'/></opf:package>"
        )
        self.assertTrue(epd._is_epub3_package(opf))
        dated = epd.canonical_dc_dates(opf, "2020-01-01T00:00:00Z")
        self.assertIn("<dc:date>2020-01-01T00:00:00Z</dc:date>", dated)
        normalized = epd.canonical_dc_identifiers(
            opf, {"isbn": "9780441172719"}, "11111111-1111-1111-1111-111111111111"
        )
        self.assertIn("urn:isbn:9780441172719", normalized)
        self.assertNotIn("opf:scheme", normalized)
        self.assertEqual(
            epd._ncx_entry_name(opf, "OPS/book.opf", {"OPS/toc.ncx"}), "OPS/toc.ncx"
        )

    """The structural half of the post-embed verify (issue #37): a file can
    converge the field diff while staying unparseable (calibre 9.7.0's
    writer scarred 27 previously-clean books with unbound ns0/dc:date XML
    prefixes), and no field diff ever reads the NCX. The scanner parses the
    OPF and the NCX strictly and rows every refusal."""

    def _build_epub(self, root, entries):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name, payload in entries.items():
                z.writestr(name, payload)
        path = pathlib.Path(root) / "book.epub"
        path.write_bytes(buf.getvalue())
        return path

    def test_unbound_attribute_prefix_on_the_opf_is_reported(self):
        # The live ns0 shape (bindery-cli#9): the package slot carries
        # ns0:scheme with no binding anywhere, exactly what a strict parser
        # refuses and what the metadata diff never sees.
        opf = TestEpubNcxNormalization.NCX_OPF.replace(
            'opf:scheme="calibre"', 'ns0:scheme="calibre"'
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(
                tmp,
                {
                    "META-INF/container.xml": (TestEpubNcxNormalization.CONTAINER_XML),
                    "OEBPS/content.opf": opf,
                },
            )
            errors = epd.epub_parse_errors(path)
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0][0], "OEBPS/content.opf")
        self.assertIn("unbound prefix", errors[0][1])

    def test_unbound_prefix_on_the_ncx_is_reported(self):
        ncx = TestEpubNcxNormalization.NCX_TEXT.replace(
            'xmlns:ncx="http://www.daisy.org/z3986/2005/ncx/" ', ""
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(
                tmp,
                {
                    "META-INF/container.xml": (TestEpubNcxNormalization.CONTAINER_XML),
                    "OEBPS/content.opf": TestEpubNcxNormalization.NCX_OPF,
                    "OEBPS/toc.ncx": ncx,
                },
            )
            errors = epd.epub_parse_errors(path)
        self.assertEqual([e[0] for e in errors], ["OEBPS/toc.ncx"])
        self.assertIn("unbound prefix", errors[0][1])

    def test_clean_book_scans_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(
                tmp,
                {
                    "META-INF/container.xml": (TestEpubNcxNormalization.CONTAINER_XML),
                    "OEBPS/content.opf": TestEpubNcxNormalization.NCX_OPF,
                    "OEBPS/toc.ncx": TestEpubNcxNormalization.NCX_TEXT,
                },
            )
            self.assertEqual(epd.epub_parse_errors(path), [])

    def test_single_quoted_rootfile_is_shared_by_scan_and_rewriters(self):
        specimen = TestEpubNcxNormalization
        container = specimen.CONTAINER_XML.replace(
            'full-path="OEBPS/content.opf"', "full-path='OEBPS/content.opf'"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(
                tmp,
                {
                    "META-INF/container.xml": container,
                    "OEBPS/content.opf": specimen.NCX_OPF,
                    "OEBPS/toc.ncx": specimen.NCX_TEXT,
                },
            )
            self.assertEqual(epd.epub_parse_errors(path), [])
            self.assertTrue(epd.normalize_epub_dates(path, "2001-02-03"))
            self.assertTrue(epd.normalize_epub_identifiers(path, {}, "updated"))
            self.assertTrue(epd.normalize_epub_ncx(path))

    def test_prefixed_metadata_accepts_date_and_identifier_insertion(self):
        opf = (
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/">'
            '<opf:metadata xmlns:opf="http://www.idpf.org/2007/opf">'
            "<dc:title>Sample</dc:title></opf:metadata></package>"
        )
        dated = epd.canonical_dc_dates(opf, "2001-02-03")
        self.assertIsNotNone(dated)
        rewritten = epd.canonical_dc_identifiers(dated, {"isbn": "9780000000001"}, "")
        self.assertIsNotNone(rewritten)
        self.assertIn("<dc:date>2001-02-03</dc:date>", rewritten)
        self.assertIn(
            '<dc:identifier opf:scheme="isbn">9780000000001</dc:identifier>', rewritten
        )
        self.assertEqual(
            epd.canonical_dc_identifiers(rewritten, {"isbn": "9780000000001"}, ""),
            rewritten,
        )

    def test_not_a_zip_scans_empty(self):
        # An unreadable file is the read-back's residual, not a scar row:
        # the scanner never double-reports.
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "book.epub"
            path.write_bytes(b"epub")
            self.assertEqual(epd.epub_parse_errors(path), [])

    def test_container_without_a_rootfile_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(
                tmp,
                {"META-INF/container.xml": "<?xml version='1.0'?>\n<container/>"},
            )
            errors = epd.epub_parse_errors(path)
        self.assertEqual(errors, [("META-INF/container.xml", "no rootfile entry")])

    def test_container_absent_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, {"OEBPS/content.opf": "<package/>"})
            errors = epd.epub_parse_errors(path)
        self.assertEqual(
            errors, [("META-INF/container.xml", "absent from the archive")]
        )

    def test_opf_entry_absent_from_the_archive_is_reported(self):
        container = TestEpubNcxNormalization.CONTAINER_XML.replace(
            "OEBPS/content.opf", "OEBPS/gone.opf"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(
                tmp,
                {
                    "META-INF/container.xml": container,
                    "OEBPS/content.opf": TestEpubNcxNormalization.NCX_OPF,
                },
            )
            errors = epd.epub_parse_errors(path)
        self.assertEqual(errors, [("OEBPS/gone.opf", "absent from the archive")])

    def test_self_closing_date_keeps_following_metadata(self):
        opf = (
            '<package xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<metadata><dc:date/><dc:creator>Author</dc:creator>"
            "<dc:date>2000-01-01</dc:date></metadata></package>"
        )
        out = epd.canonical_dc_dates(opf, "2026-12-16")
        metadata = ET.fromstring(out).find("metadata")
        self.assertEqual(metadata.find("{*}creator").text, "Author")
        self.assertEqual(
            [date.text for date in metadata.findall("{*}date")], ["2026-12-16"]
        )

    def test_scheme_like_attribute_is_preserved(self):
        opf = (
            '<package xmlns:dc="http://purl.org/dc/elements/1.1/" version="3.0"'
            ' data-unique-identifier="other-id" unique-identifier="pub-id">'
            '<metadata><dc:identifier data-id="other-id" id="pub-id" data-scheme="untouched">'
            "old-id</dc:identifier></metadata></package>"
        )
        out = epd.canonical_dc_identifiers(opf, {}, "book-uuid")
        identifier = ET.fromstring(out).find("./metadata/{*}identifier")
        self.assertEqual(
            identifier.attrib,
            {"data-id": "other-id", "id": "pub-id", "data-scheme": "untouched"},
        )
        self.assertEqual(identifier.text, "book-uuid")

    def test_opening_a_self_closing_identifier_preserves_attribute_values(self):
        opf = (
            '<package xmlns:dc="http://purl.org/dc/elements/1.1/" version="3.0"'
            ' unique-identifier="pub-id">'
            '<metadata><dc:identifier id="pub-id" data-note="A />  B"/></metadata>'
            "</package>"
        )
        out = epd.canonical_dc_identifiers(opf, {}, "book-uuid")
        identifier = ET.fromstring(out).find("./metadata/{*}identifier")
        self.assertEqual(identifier.get("data-note"), "A />  B")
        self.assertEqual(identifier.text, "book-uuid")

    def test_epub2_scheme_attribute_escapes_quotes(self):
        opf = (
            '<package xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0">'
            "<metadata><dc:title>Title</dc:title></metadata></package>"
        )
        scheme = 'producer"scheme'
        out = epd.canonical_dc_identifiers(opf, {scheme: "value"}, "")
        identifier = ET.fromstring(out).find("./metadata/{*}identifier")
        self.assertEqual(
            identifier.attrib["{http://www.idpf.org/2007/opf}scheme"], scheme
        )
        self.assertEqual(epd.canonical_dc_identifiers(out, {scheme: "value"}, ""), out)

    def test_comments_do_not_supply_identifier_or_date_spans(self):
        comment = (
            "<!-- <dc:date>1900-01-01</dc:date>"
            '<dc:identifier id="pub-id">comment</dc:identifier> -->'
        )
        opf = (
            '<package xmlns:dc="http://purl.org/dc/elements/1.1/" version="3.0"'
            ' unique-identifier="pub-id"><metadata>'
            + comment
            + "<dc:date>2000-01-01</dc:date>"
            '<dc:identifier id="pub-id">old-id</dc:identifier></metadata></package>'
        )
        dated = epd.canonical_dc_dates(opf, "2026-12-16")
        out = epd.canonical_dc_identifiers(dated, {}, "book-uuid")
        self.assertIn(comment, out)
        metadata = ET.fromstring(out).find("metadata")
        self.assertEqual(metadata.find("{*}date").text, "2026-12-16")
        self.assertEqual(metadata.find("{*}identifier").text, "book-uuid")


class TestCanonicalDateTarget(unittest.TestCase):
    """The caller-facing policy over canonical_dc_dates's generic target:
    the database pubdate's date at UTC midnight as a full ISO instant."""

    def test_full_iso_utc_midnight_from_any_db_shape(self):
        self.assertEqual(
            epd.canonical_date_target("2020-10-01 07:00:00+00:00"),
            "2020-10-01T00:00:00Z",
        )
        self.assertEqual(
            epd.canonical_date_target("2020-10-01T23:15:00-04:00"),
            "2020-10-01T00:00:00Z",
        )
        self.assertEqual(
            epd.canonical_date_target("2020-10-01"), "2020-10-01T00:00:00Z"
        )

    def test_sentinel_and_garbage_stay_empty(self):
        self.assertEqual(epd.canonical_date_target("0101-01-01 00:00:00+00:00"), "")
        self.assertEqual(epd.canonical_date_target(None), "")
        self.assertEqual(epd.canonical_date_target("not a date"), "")


@unittest.skipUnless(shutil.which("ebook-meta"), "ebook-meta not on PATH")
class TestEpub3DateRoundTripLive(unittest.TestCase):
    """Issue #4, the five-book live class. calibre's EPUB3 reader nudges a
    date-only dc:date off month boundaries (fix_only_date: day 1 becomes
    day 2, a month's last day is pulled back one), so the 3.56.0 date-only
    canonical read back as the NEXT day through ebook-meta for every day-1
    pubdate and the read-back re-diff never converged (2020-10-01 in the
    file read 2020-10-02T00:00:00+00:00). The canonical target is a full
    ISO instant, which round-trips exactly; pinned against the real
    ebook-meta, which CI (no calibre) skips."""

    DAY_ONE_OPF = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<package version="3.0" xmlns="http://www.idpf.org/2007/opf" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" unique-identifier="uid">\n'
        "  <metadata>\n"
        '    <dc:identifier id="uid">urn:uuid:date-probe</dc:identifier>\n'
        "    <dc:title>Day One Probe</dc:title>\n"
        "    <dc:creator>Probe Author</dc:creator>\n"
        "    <dc:language>en</dc:language>\n"
        "    <dc:date>2020-10-01</dc:date>\n"
        '    <meta property="dcterms:modified">2020-10-01T23:59:59Z</meta>\n'
        "  </metadata>\n"
        '  <manifest><item id="c1" href="c1.xhtml" '
        'media-type="application/xhtml+xml"/></manifest>\n'
        '  <spine><itemref idref="c1"/></spine>\n'
        "</package>\n"
    )

    CONTAINER_XML = (
        '<?xml version="1.0"?>\n'
        '<container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/>\n'
        "  </rootfiles>\n"
        "</container>\n"
    )

    def _build_epub(self, root, opf_text):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("mimetype", "application/epub+zip")
            z.writestr("META-INF/container.xml", self.CONTAINER_XML)
            z.writestr("OEBPS/content.opf", opf_text)
        path = pathlib.Path(root) / "book.epub"
        path.write_bytes(buf.getvalue())
        return path

    def test_day_one_pubdate_survives_the_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.DAY_ONE_OPF)
            target = epd.canonical_date_target("2020-10-01 07:00:00+00:00")
            self.assertEqual(target, "2020-10-01T00:00:00Z")
            self.assertTrue(epd.normalize_epub_dates(path, target))
            fm = rfm.read_ebook_meta(path)
            self.assertIsNotNone(fm)
            # calibre renders the instant in UTC with a +00:00 suffix; the
            # date part must be the curated day, not the reader-nudged next
            # day the date-only form produced.
            self.assertTrue(
                fm.get("published", "").startswith("2020-10-01"),
                f"day-1 pubdate read back as {fm.get('published')!r} "
                "(the issue #4 class)",
            )
            self.assertEqual(rfm.norm_date(fm.get("published")), "2020-10-01")

    def test_second_normalize_pass_is_byte_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build_epub(tmp, self.DAY_ONE_OPF)
            target = epd.canonical_date_target("2020-10-01 00:00:00+00:00")
            self.assertTrue(epd.normalize_epub_dates(path, target))
            raw = path.read_bytes()
            self.assertTrue(epd.normalize_epub_dates(path, target))
            self.assertEqual(path.read_bytes(), raw)


@unittest.skipUnless(shutil.which("ebook-meta"), "ebook-meta not on PATH")
class TestEpubIdentifierReadBackLive(unittest.TestCase):
    """Issue #11's reopen, judged by the real reader. The reopened class was
    observed through ebook-meta: after an embed that cannot converge, the
    deleted type still surfaced in the Identifiers line and the diff flagged
    the book forever. The pass output must read back through the actual
    ebook-meta as exactly the database set, and the read-back diff must
    agree. CI (no calibre) skips this; the sandboxed fixtures above carry
    the same shapes."""

    def test_reopen_shape_reads_back_as_the_database_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = TestEpubIdentifierNormalization()._build_epub(
                tmp, TestEpubIdentifierNormalization.REOPEN_OPF
            )
            self.assertTrue(
                epd.normalize_epub_identifiers(
                    path,
                    TestEpubIdentifierNormalization.DB_IDS,
                    TestEpubIdentifierNormalization.UUID,
                )
            )
            fm = rfm.read_ebook_meta(path)
            self.assertIsNotNone(fm)
            self.assertEqual(
                rfm.parse_identifiers(fm.get("identifiers")),
                TestEpubIdentifierNormalization.DB_IDS,
            )
            self.assertNotIn(
                "identifiers",
                rfm.diff_fields(
                    db_record(identifiers=TestEpubIdentifierNormalization.DB_IDS),
                    fm,
                    "EPUB",
                ),
            )

    def test_default_ns_shape_reads_back_as_the_database_set(self):
        # Issue #16's class judged by the real reader: the synthesized
        # binding on <metadata> and the rewritten package slot parse, and
        # the file reads back as exactly the database set.
        cls = TestEpubIdentifierNormalization
        with tempfile.TemporaryDirectory() as tmp:
            path = cls()._build_epub(tmp, cls.DEFAULT_NS_OPF)
            self.assertTrue(epd.normalize_epub_identifiers(path, cls.DB_IDS, cls.UUID))
            fm = rfm.read_ebook_meta(path)
            self.assertIsNotNone(fm)
            self.assertEqual(
                rfm.parse_identifiers(fm.get("identifiers")),
                cls.DB_IDS,
            )
            self.assertNotIn(
                "identifiers",
                rfm.diff_fields(db_record(identifiers=cls.DB_IDS), fm, "EPUB"),
            )

    def test_epub3_prefix_form_reads_back_as_the_database_set(self):
        # Issue #78's class judged by the real reader (probe-verified
        # 2026-11-30 against calibre 9.18): on a version="3.0" package
        # the prefix spellings parse, the scheme-less slot reads as
        # nothing, and the file reads back as exactly the database set.
        cls = TestEpubIdentifierNormalization
        with tempfile.TemporaryDirectory() as tmp:
            path = cls()._build_epub(tmp, cls.DEFAULT_NS_OPF)
            self.assertTrue(epd.normalize_epub_identifiers(path, cls.DB_IDS, cls.UUID))
            fm = rfm.read_ebook_meta(path)
            self.assertIsNotNone(fm)
            self.assertEqual(
                rfm.parse_identifiers(fm.get("identifiers")),
                cls.DB_IDS,
            )
            self.assertNotIn(
                "identifiers",
                rfm.diff_fields(db_record(identifiers=cls.DB_IDS), fm, "EPUB"),
            )


@unittest.skipUnless(shutil.which("ebook-meta"), "ebook-meta not on PATH")
class TestCommentsReadBackLive(unittest.TestCase):
    """Issue #237 judged by the real reader: an EPUB carrying an embedded
    custom column (which Calibre 9.21 prints after the Comments section)
    reads back with the comment alone, and the read-back diff agrees. CI
    (no calibre) skips this; the parser tests above carry the text shape."""

    # One text custom column in the shape Calibre's embed writer stores.
    USER_METADATA = json.dumps(
        {
            "#audience": {
                "#extra#": None,
                "#value#": "Brandon",
                "category_sort": "value",
                "colnum": 1,
                "column": "value",
                "datatype": "text",
                "display": {},
                "is_category": True,
                "is_csp": False,
                "is_custom": True,
                "is_editable": True,
                "is_multiple": None,
                "is_multiple2": {},
                "kind": "field",
                "label": "audience",
                "link_column": "value",
                "name": "Audience",
                "rec_index": 24,
                "search_terms": ["#audience"],
                "table": "custom_column_1",
            }
        },
        indent=1,
    )

    OPF = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        # The package prefix maps calibre:user_metadata; without it the
        # reader ignores the embedded column and the probe proves nothing.
        '<package version="3.0" xmlns="http://www.idpf.org/2007/opf" '
        'xmlns:opf="http://www.idpf.org/2007/opf" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" unique-identifier="uid" '
        'prefix="calibre: https://calibre-ebook.com">\n'
        "  <metadata>\n"
        '    <dc:identifier id="uid">urn:uuid:comments-probe</dc:identifier>\n'
        "    <dc:title>The Hobbit</dc:title>\n"
        "    <dc:creator>J.R.R. Tolkien</dc:creator>\n"
        "    <dc:language>en</dc:language>\n"
        "    <dc:description>&lt;p&gt;A hobbit's tale.&lt;/p&gt;</dc:description>\n"
        '    <meta property="dcterms:modified">2020-10-01T23:59:59Z</meta>\n'
        '    <opf:meta property="calibre:user_metadata">'
        + USER_METADATA
        + "</opf:meta>\n"
        "  </metadata>\n"
        '  <manifest><item id="c1" href="c1.xhtml" '
        'media-type="application/xhtml+xml"/></manifest>\n'
        '  <spine><itemref idref="c1"/></spine>\n'
        "</package>\n"
    )

    def test_embedded_custom_columns_do_not_read_as_comment_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = TestEpub3DateRoundTripLive()._build_epub(tmp, self.OPF)
            fm = rfm.read_ebook_meta(path)
            self.assertIsNotNone(fm)
            self.assertEqual(fm.get("comments"), "<p>A hobbit's tale.</p>")
            self.assertNotIn("comments", rfm.diff_fields(db_record(), fm, "EPUB"))


@unittest.skipUnless(shutil.which("epubcheck"), "epubcheck not on PATH")
class TestEpub3EpubCheckLive(unittest.TestCase):
    """Issue #78 judged by the real checker: the pre-fix shape (the
    embed-era opf:scheme attributes on a version="3.0" package) fails
    EPUBCheck RSC-005, and the normalized file passes clean. The fixture
    is a complete EPUB 3 (nav, dcterms:modified) so the only pre-fix
    errors are the RSC-005s the surgery owns. CI (no epubcheck) skips
    this."""

    OPF = (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<package xmlns="http://www.idpf.org/2007/opf" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:opf="http://www.idpf.org/2007/opf" version="3.0" '
        'unique-identifier="pub-id" xml:lang="en">\n'
        "  <metadata>\n"
        "    <dc:title>Epub3 Check Book</dc:title>\n"
        "    <dc:language>en</dc:language>\n"
        '    <dc:identifier id="pub-id" opf:scheme="calibre">'
        f"{TestEpubIdentifierNormalization.UUID}</dc:identifier>\n"
        '    <dc:identifier opf:scheme="isbn">9780000000002</dc:identifier>\n'
        '    <dc:identifier opf:scheme="lcc">bf637.s4 g63 2007</dc:identifier>\n'
        '    <meta property="dcterms:modified">2026-11-30T00:00:00Z</meta>\n'
        "  </metadata>\n"
        "  <manifest>\n"
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml"'
        ' properties="nav"/>\n'
        '    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>\n'
        "  </manifest>\n"
        "  <spine>\n"
        '    <itemref idref="nav"/>\n'
        '    <itemref idref="ch1"/>\n'
        "  </spine>\n"
        "</package>\n"
    )
    NAV = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml"'
        ' xmlns:epub="http://www.idpf.org/2007/ops"><head><title>nav</title></head>\n'
        '<body><nav epub:type="toc"><ol><li><a href="ch1.xhtml">One</a></li>'
        "</ol></nav></body></html>\n"
    )
    CH1 = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>One</title></head>'
        "<body><p>hello</p></body></html>\n"
    )

    def _build(self, root):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("mimetype", "application/epub+zip")
            z.writestr(
                "META-INF/container.xml",
                TestEpubIdentifierNormalization.CONTAINER_XML,
            )
            z.writestr("OEBPS/content.opf", self.OPF)
            z.writestr("OEBPS/nav.xhtml", self.NAV)
            z.writestr("OEBPS/ch1.xhtml", self.CH1)
        path = pathlib.Path(root) / "book.epub"
        path.write_bytes(buf.getvalue())
        return path

    def test_normalized_epub3_passes_epubcheck(self):
        try:
            version = subprocess.run(
                ["epubcheck", "--version"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            self.skipTest(f"epubcheck unavailable: {e}")
        if version.returncode:
            self.skipTest(f"epubcheck unavailable: {version.stderr.strip()}")
        cls = TestEpubIdentifierNormalization
        with tempfile.TemporaryDirectory() as tmp:
            path = self._build(tmp)
            pre = subprocess.run(
                ["epubcheck", str(path)],
                capture_output=True,
                text=True,
                errors="replace",
            )
            self.assertIn("RSC-005", pre.stdout + pre.stderr)
            self.assertTrue(epd.normalize_epub_identifiers(path, cls.DB_IDS, cls.UUID))
            post = subprocess.run(
                ["epubcheck", str(path)],
                capture_output=True,
                text=True,
                errors="replace",
            )
            self.assertEqual(post.returncode, 0, post.stdout + post.stderr)


class TestPipedAuthorUnpipe(unittest.TestCase):
    """#88: a piped-stored author row reads as its display comma form
    everywhere the scripts write or diff it; the literal pipe never
    reaches exiftool, the DJVU embed, or the drift diff."""

    def _db_with_piped_author(self, tmp):
        con = sqlite3.connect(tmp / "metadata.db")
        con.row_factory = sqlite3.Row
        con.executescript(_FIXTURE_SCHEMA)
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES "
            "(1,'A Book','A Book','King, Jr. & Other, Ann','2024-01-01',"
            "'2024-01-01',0,'2024-01-02 00:00:00',1.0,'p1','u1')"
        )
        con.execute(
            "INSERT INTO authors (id,name,sort) VALUES (1,'Martin Luther King| Jr.','King, Jr.')"
        )
        con.execute(
            "INSERT INTO authors (id,name,sort) VALUES (2,'Other, Ann','Other, Ann')"
        )
        con.execute("INSERT INTO books_authors_link (id,book,author) VALUES (1,1,1)")
        con.execute("INSERT INTO books_authors_link (id,book,author) VALUES (2,1,2)")
        con.commit()
        return con

    def test_db_record_unpipes_authors(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="cquarry_rec_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self._db_with_piped_author(tmp).close()
        with CalibreDB(tmp / "metadata.db") as db:
            (rec,) = rfm.load_records(db, rfm.build_parser().parse_args([]))
        self.assertEqual(rec["authors"], ["Martin Luther King, Jr.", "Other, Ann"])

    def test_validate_sanity_accepts_the_unpiped_shape(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="cquarry_val_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        con = self._db_with_piped_author(tmp)
        try:
            # The legit inverted sort for the UNPIPED names warns about
            # nothing; the raw pipe used to flag as a shape that matched
            # nothing (and the parts order follows the link ids).
            report = val.Reporter()
            val.check_author_sort_sanity(con.cursor(), report)
        finally:
            con.close()
        self.assertEqual(
            [w for w in report.warnings if "King" in w[1]],
            [],
        )


if __name__ == "__main__":
    unittest.main()
