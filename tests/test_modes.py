"""Regression tests for mode functions' interaction with CalibreDB's caches.

Reuses the Calibre-shaped schema from test_search. The author_sort values are
chosen so SQLite's BINARY ordering ('B' < 'a') differs from the catalog's
case-folded sort; a write_catalog that sorts the shared cache in place would
flip the cached order and fail the assertion.
"""

import base64
import contextlib
from importlib.metadata import version
from pathlib import Path
import csv
import io
import json
import os
import shutil
import shlex
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from cquarry.db import CalibreDB

from cquarry_cli.cli import main
from cquarry_cli.modes.audit import run_audit
from cquarry_cli.modes.catalog import write_all_wings, write_catalog

from _fixtures import SCHEMA as _SCHEMA, seed_book

_SCHEMA += """
CREATE TABLE conversion_options (book INT, format TEXT, data BLOB);
"""


class TestCatalogCacheIsolation(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="cquarry_test_")
        os.close(fd)
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        con.executemany(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [
                # BINARY order: 'Banks, A' < 'anders, Z'; folded order reverses.
                (
                    1,
                    "T1",
                    "T1",
                    "anders, Z",
                    "2024-01-01",
                    "2020-01-01",
                    0,
                    "2024-01-01",
                    1.0,
                    "p1",
                    "u1",
                ),
                (
                    2,
                    "T2",
                    "T2",
                    "Banks, A",
                    "2024-01-01",
                    "2020-01-01",
                    0,
                    "2024-01-01",
                    1.0,
                    "p2",
                    "u2",
                ),
            ],
        )
        con.commit()
        con.close()
        self.db = CalibreDB(self.db_path)

    def tearDown(self):
        self.db.close()
        os.unlink(self.db_path)

    def test_write_catalog_does_not_reorder_books_cache(self):
        before = [b["id"] for b in self.db.get_all_books()]
        self.assertEqual(before, [2, 1])  # SQL ORDER BY author_sort (BINARY)
        out = os.path.join(tempfile.gettempdir(), "cquarry_test_catalog.txt")
        try:
            write_catalog(self.db, out, quiet=True)
        finally:
            if os.path.exists(out):
                os.unlink(out)
        self.assertEqual([b["id"] for b in self.db.get_all_books()], before)

    def test_write_catalog_creates_a_missing_output_directory(self):
        # run_audit and run_export both makedirs first; write_catalog did not,
        # so --output reports/catalog.txt exited 1 on a FileNotFoundError.
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "reports", "nested", "catalog.txt")
            write_catalog(self.db, out, quiet=True)
            self.assertTrue(os.path.exists(out))


class TestWriteAllWingsFilenames(unittest.TestCase):
    """Wing names are sanitized to filenames, and sanitizing is lossy."""

    def setUp(self):
        # Dedicated library directory (the #93 directory-export guard
        # treats the db's parent as the library tree).
        self.lib_dir = tempfile.mkdtemp(prefix="cquarry_test_")
        self.db_path = os.path.join(self.lib_dir, "metadata.db")
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES "
            "(1,'T1','T1','A','2024-01-01','2020-01-01',0,'2024-01-01',1.0,'p1','u1')"
        )
        # Two wings whose names differ only in punctuation, plus one that
        # sanitizes away to nothing at all.
        con.execute(
            "INSERT INTO preferences (key, val) VALUES ('virtual_libraries', ?)",
            (
                json.dumps(
                    {
                        "Tabletop: RPG": "title:T1",
                        "Tabletop RPG": "title:T1",
                        "!!!": "title:T1",
                    }
                ),
            ),
        )
        con.commit()
        con.close()
        self.db = CalibreDB(self.db_path)

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.lib_dir)

    def test_colliding_wing_names_get_distinct_files(self):
        # "Tabletop: RPG" and "Tabletop RPG" both reduce to Tabletop_RPG, so one
        # wing's catalog used to silently overwrite the other's.
        with tempfile.TemporaryDirectory() as tmp:
            write_all_wings(self.db, tmp, quiet=True)
            files = sorted(os.listdir(tmp))
            self.assertEqual(len(files), 3, files)
            self.assertEqual(len(set(files)), 3, files)
            # a name that sanitizes to nothing still gets a usable filename
            self.assertNotIn("_Library.txt", files)


class TestWriteAllWingsFailures(unittest.TestCase):
    """3.41.0: a per-wing failure is dropped (any stale file goes with
    it), counted in the summary, and fails the sweep, instead of being
    swallowed behind \"All wings written\" at exit 0."""

    def setUp(self):
        # The db lives in a DEDICATED library directory (not loose in
        # /tmp): the #93 guard refuses any export directory inside the
        # library tree, so a db directly in /tmp would make all of /tmp
        # the library and refuse every fixture outdir.
        self.lib_dir = tempfile.mkdtemp(prefix="cquarry_test_")
        self.db_path = os.path.join(self.lib_dir, "metadata.db")
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES "
            "(1,'T1','T1','A','2024-01-01','2020-01-01',0,'2024-01-01',1.0,'p1','u1')"
        )
        con.execute(
            "INSERT INTO preferences (key, val) VALUES ('virtual_libraries', ?)",
            (json.dumps({"Wing One": "title:T1", "Wing Two": "title:T1"}),),
        )
        con.commit()
        con.close()
        self.db = CalibreDB(self.db_path)

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.lib_dir)

    def test_failed_wing_drops_stale_file_and_propagates(self):
        with tempfile.TemporaryDirectory() as tmp:
            stale = os.path.join(tmp, "Wing_One_Library.txt")
            with open(stale, "w") as f:
                f.write("stale content")
            with mock.patch(
                "cquarry_cli.modes.catalog.write_catalog", return_value=2
            ) as wc:
                rc = write_all_wings(self.db, tmp, quiet=True)
            self.assertEqual(rc, 1)
            self.assertEqual(wc.call_count, 2)  # every wing attempted
            self.assertFalse(os.path.exists(stale), "stale catalog must be dropped")
            self.assertEqual(os.listdir(tmp), [])

    def test_a_clean_sweep_still_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = write_all_wings(self.db, tmp, quiet=True)
            self.assertEqual(rc, 0)
            self.assertEqual(len(os.listdir(tmp)), 2)


class TestAuditCoverChecks(unittest.TestCase):
    """run_audit's cover column: absent, present-and-small, present-in-DB-only."""

    def _library(self, tmp, *, has_cover, write_cover):
        db_path = os.path.join(tmp, "metadata.db")
        con = sqlite3.connect(db_path)
        con.executescript(_SCHEMA)
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES "
            "(1,'T1','T1','A','2024-01-01','2020-01-01',?,'2024-01-01',1.0,'A/T1 (1)','u1')",
            (has_cover,),
        )
        con.commit()
        con.close()
        book_dir = os.path.join(tmp, "A", "T1 (1)")
        os.makedirs(book_dir)
        if write_cover:
            # 800x800 PNG header: large enough not to trip the low-res check.
            ihdr = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\r" + b"IHDR"
            ihdr += (800).to_bytes(4, "big") + (800).to_bytes(4, "big")
            with open(os.path.join(book_dir, "cover.jpg"), "wb") as f:
                f.write(ihdr)
        return db_path

    def _issues(self, db_path, tmp):
        db = CalibreDB(db_path)
        out = os.path.join(tmp, "audit.csv")
        try:
            run_audit(db, out, quiet=True)
        finally:
            db.close()
        with open(out, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        return [r["issues"] for r in rows if r["issue_type"] == "book"]

    def test_cover_file_missing_when_the_db_claims_one(self):
        # has_cover=1 with no file on disk used to be reported as clean.
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, has_cover=1, write_cover=False)
            self.assertIn("cover_file_missing", self._issues(db_path, tmp)[0])

    def test_present_cover_is_not_flagged_as_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, has_cover=1, write_cover=True)
            self.assertNotIn("cover_file_missing", self._issues(db_path, tmp)[0])

    def test_no_cover_still_reports_no_cover_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, has_cover=0, write_cover=False)
            issues = self._issues(db_path, tmp)[0]
            self.assertIn("no_cover", issues)
            self.assertNotIn("cover_file_missing", issues)

    @unittest.skipUnless(
        tuple(map(int, version("cquarry").split(".")[:3])) >= (2, 1, 1),
        "requires cquarry >= 2.1.1 for bounded JPEG cover dimensions",
    )
    def test_cli_reports_valid_jpeg_dimensions_and_skips_malformed_headers(self):
        # A complete 12x8 grayscale JPEG, plus a cover whose first image
        # ends before any frame. The latter must not borrow the next dimensions.
        jpeg = base64.b64decode(
            "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHBwgHBgoICAgLCgoLDhgQDg0NDh0VFhEYIx8lJCIf"
            "IiEmKzcvJik0KSEiMEExNDk7Pj4+JS5ESUM8SDc9Pjv/wAALCAAIAAwBAREA/8QAFQABAQAAAAAA"
            "AAAAAAAAAAAAAAf/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oACAEBAAA/ALMP/9k="
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = root / "library"
            library.mkdir()
            db_path = library / "metadata.db"
            covers = {1: jpeg, 2: bytes.fromhex("ffd8ffd9") + jpeg}
            with contextlib.closing(sqlite3.connect(db_path)) as con:
                con.executescript(_SCHEMA)
                for bid, payload in covers.items():
                    folder = f"Author/Book ({bid})"
                    seed_book(con, bid, f"Book {bid}", has_cover=1, path=folder)
                    cover_path = library / folder / "cover.jpg"
                    cover_path.parent.mkdir(parents=True)
                    cover_path.write_bytes(payload)
                con.commit()

            before = db_path.read_bytes()
            output = root / "audit.csv"
            code = main(
                ["--db", str(db_path), "--audit", "--quiet", "--output", str(output)]
            )
            self.assertEqual(code, 0)
            with output.open(newline="", encoding="utf-8") as stream:
                reader = csv.DictReader(stream)
                self.assertEqual(
                    reader.fieldnames, ["id", "title", "author", "issue_type", "issues"]
                )
                issues = {
                    row["id"]: row["issues"]
                    for row in reader
                    if row["issue_type"] == "book"
                }
            self.assertIn("low_res_cover(12x8)", issues["1"])
            self.assertNotIn("low_res_cover", issues["2"])
            self.assertEqual(db_path.read_bytes(), before)
            for bid, payload in covers.items():
                self.assertEqual(
                    (library / f"Author/Book ({bid})/cover.jpg").read_bytes(), payload
                )


class TestAuditConversionOverrides(unittest.TestCase):
    """run_audit's conversion_override rows (the promoted
    audit_conversion_overrides check, rendered the audit's way)."""

    def _library(self, tmp, *, overrides):
        db_path = os.path.join(tmp, "metadata.db")
        con = sqlite3.connect(db_path)
        con.executescript(_SCHEMA)
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES "
            "(1,'T1','T1','A','2024-01-01','2020-01-01',0,'2024-01-01',1.0,"
            "'A/T1 (1)','u1'),"
            "(2,'T2','T2','B','2024-01-01','2020-01-01',0,'2024-01-01',1.0,"
            "'A/T2 (2)','u2')"
        )
        for book, fmt, blob in overrides:
            con.execute(
                "INSERT INTO conversion_options (book, format, data) VALUES (?,?,?)",
                (book, fmt, blob),
            )
        con.commit()
        con.close()
        return db_path

    def _rows(self, db_path, tmp, **kw):
        db = CalibreDB(db_path)
        out = os.path.join(tmp, "audit.csv")
        try:
            run_audit(db, out, **kw)
        finally:
            db.close()
        with open(out, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def test_override_rows_carry_book_format_and_blob_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, overrides=[(1, "EPUB", b"\x80\x04pickle")])
            rows = [
                r
                for r in self._rows(db_path, tmp, quiet=True)
                if r["issue_type"] == "conversion_override"
            ]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["id"], "1")
            self.assertEqual(rows[0]["title"], "T1")
            self.assertEqual(rows[0]["author"], "A")
            self.assertIn("[EPUB]", rows[0]["issues"])
            self.assertIn("8 bytes", rows[0]["issues"])

    def test_a_library_without_overrides_reports_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, overrides=[])
            rows = [
                r
                for r in self._rows(db_path, tmp, quiet=True)
                if r["issue_type"] == "conversion_override"
            ]
            self.assertEqual(rows, [])

    def test_the_summary_names_the_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, overrides=[(2, "PDF", b"blobby")])
            db = CalibreDB(db_path)
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    run_audit(db, os.path.join(tmp, "audit.csv"))
            finally:
                db.close()
            out = buf.getvalue()
            self.assertIn("Manual conversion overrides: 1 book(s)", out)
            self.assertIn("#2 T2: [PDF] recipe blob 6 bytes", out)
            self.assertIn("conversion dialog", out)


_VALID_UUID = "c9bf9e57-1685-4c89-bafb-ff5af830be8a"


class TestAuditInvalidUuids(unittest.TestCase):
    """run_audit's invalid_uuid rows (3.41.0, the routed bindery item:
    bindery's 51 OPF-085 warnings are this class seen from the OPF
    side). cquarry 1.21's find_invalid_uuids, rendered the audit's way.
    False positives: none by construction -- a parseable UUID never
    flags; empty (the pre-uuid-column degrade) and hand-built garbage
    are reported as seen."""

    def _library(self, tmp, uuids):
        db_path = os.path.join(tmp, "metadata.db")
        con = sqlite3.connect(db_path)
        con.executescript(_SCHEMA)
        for bid, uuid in uuids.items():
            con.execute(
                "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
                "has_cover,last_modified,series_index,path,uuid) VALUES "
                f"({bid},'T{bid}','T{bid}','A','2024-01-01','2020-01-01',0,"
                f"'2024-01-01',1.0,'A/T{bid} ({bid})','{uuid}')"
            )
        con.commit()
        con.close()
        return db_path

    def _rows(self, db_path, tmp, issue_type):
        db = CalibreDB(db_path)
        out = os.path.join(tmp, "audit.csv")
        try:
            run_audit(db, out, quiet=True)
        finally:
            db.close()
        with open(out, newline="", encoding="utf-8") as f:
            return [r for r in csv.DictReader(f) if r["issue_type"] == issue_type]

    def test_garbage_and_empty_uuids_flag_with_their_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, {1: "garbage-not-a-uuid", 2: ""})
            rows = self._rows(db_path, tmp, "invalid_uuid")
            self.assertEqual([r["id"] for r in rows], ["1", "2"])
            self.assertIn("[garbage-not-a-uuid]", rows[0]["issues"])
            self.assertIn("[(empty)]", rows[1]["issues"])

    def test_a_parseable_uuid_never_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, {1: _VALID_UUID, 2: _VALID_UUID})
            self.assertEqual(self._rows(db_path, tmp, "invalid_uuid"), [])


class TestAuditSentinelPubdates(unittest.TestCase):
    """run_audit's sentinel_pubdate rows (3.41.0): cquarry 1.21's
    find_sentinel_pubdates, rendered the audit's way. False positive: a
    genuine year-1/101 publication date would be indistinguishable from
    Calibre's undefined-date sentinel; nobody has one."""

    def _library(self, tmp, pubdates):
        db_path = os.path.join(tmp, "metadata.db")
        con = sqlite3.connect(db_path)
        con.executescript(_SCHEMA)
        for bid, pubdate in pubdates.items():
            con.execute(
                "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
                "has_cover,last_modified,series_index,path,uuid) VALUES "
                f"({bid},'T{bid}','T{bid}','A','2024-01-01','{pubdate}',0,"
                f"'2024-01-01',1.0,'A/T{bid} ({bid})','{_VALID_UUID}')"
            )
        con.commit()
        con.close()
        return db_path

    def test_both_sentinel_shapes_flag_with_their_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, {1: "0101-01-01", 2: "0100-01-01"})
            db = CalibreDB(db_path)
            out = os.path.join(tmp, "audit.csv")
            try:
                run_audit(db, out, quiet=True)
            finally:
                db.close()
            with open(out, newline="", encoding="utf-8") as f:
                rows = [
                    r
                    for r in csv.DictReader(f)
                    if r["issue_type"] == "sentinel_pubdate"
                ]
            self.assertEqual([r["id"] for r in rows], ["1", "2"])
            self.assertIn("[0101-01-01]", rows[0]["issues"])
            self.assertIn("[0100-01-01]", rows[1]["issues"])

    def test_a_real_pubdate_never_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, {1: "1968-10-18"})
            db = CalibreDB(db_path)
            out = os.path.join(tmp, "audit.csv")
            try:
                run_audit(db, out, quiet=True)
            finally:
                db.close()
            with open(out, newline="", encoding="utf-8") as f:
                rows = [
                    r
                    for r in csv.DictReader(f)
                    if r["issue_type"] == "sentinel_pubdate"
                ]
            self.assertEqual(rows, [])


class TestAuditBadLanguages(unittest.TestCase):
    """run_audit's bad_language rows (3.41.0): cquarry 1.21's
    find_bad_language_codes, rendered the audit's way. False positive:
    none from the shape check -- exactly three ASCII lowercase letters,
    so a valid but rare ISO 639-2 code never flags; bare names and
    two-letter codes are the smell."""

    def _library(self, tmp, codes_by_book):
        db_path = os.path.join(tmp, "metadata.db")
        con = sqlite3.connect(db_path)
        con.executescript(_SCHEMA)
        lang_ids = {}
        for bid, codes in codes_by_book.items():
            con.execute(
                "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
                "has_cover,last_modified,series_index,path,uuid) VALUES "
                f"({bid},'T{bid}','T{bid}','A','2024-01-01','2020-01-01',0,"
                f"'2024-01-01',1.0,'A/T{bid} ({bid})','{_VALID_UUID}')"
            )
            for code in codes:
                if code not in lang_ids:
                    lang_ids[code] = len(lang_ids) + 1
                    con.execute(
                        "INSERT INTO languages (id,lang_code) VALUES (?,?)",
                        (lang_ids[code], code),
                    )
                con.execute(
                    "INSERT INTO books_languages_link (book,lang_code) VALUES (?,?)",
                    (bid, lang_ids[code]),
                )
        con.commit()
        con.close()
        return db_path

    def test_bare_name_and_two_letter_code_flag_with_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, {1: ["English"], 2: ["en"]})
            db = CalibreDB(db_path)
            out = os.path.join(tmp, "audit.csv")
            try:
                run_audit(db, out, quiet=True)
            finally:
                db.close()
            with open(out, newline="", encoding="utf-8") as f:
                rows = [
                    r for r in csv.DictReader(f) if r["issue_type"] == "bad_language"
                ]
            self.assertEqual([r["id"] for r in rows], ["1", "2"])
            self.assertIn("[English]", rows[0]["issues"])
            self.assertIn("[en]", rows[1]["issues"])

    def test_a_proper_iso_code_never_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, {1: ["eng", "gle"]})
            db = CalibreDB(db_path)
            out = os.path.join(tmp, "audit.csv")
            try:
                run_audit(db, out, quiet=True)
            finally:
                db.close()
            with open(out, newline="", encoding="utf-8") as f:
                rows = [
                    r for r in csv.DictReader(f) if r["issue_type"] == "bad_language"
                ]
            self.assertEqual(rows, [])


class TestHealthDigest(unittest.TestCase):
    """--health: the audit's finding counts in one short screen, exit 0
    always (a dashboard, not the CSV). Same derivation as --audit, so
    --restrict scopes the book-level classes identically."""

    def _library(self, tmp, *, uuids=None, tags_by_book=None):
        tags_by_book = tags_by_book or {}
        db_path = os.path.join(tmp, "metadata.db")
        con = sqlite3.connect(db_path)
        con.executescript(_SCHEMA)
        tag_ids = {}
        for bid, uuid in uuids.items():
            con.execute(
                "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
                "has_cover,last_modified,series_index,path,uuid) VALUES "
                f"({bid},'T{bid}','T{bid}','A','2024-01-01','0101-01-01',0,"
                f"'2024-01-01',1.0,'A/T{bid} ({bid})','{uuid}')"
            )
            for tag in tags_by_book.get(bid, []):
                if tag not in tag_ids:
                    tag_ids[tag] = len(tag_ids) + 1
                    con.execute(
                        "INSERT INTO tags (id,name) VALUES (?,?)", (tag_ids[tag], tag)
                    )
                con.execute(
                    "INSERT INTO books_tags_link (book,tag) VALUES (?,?)",
                    (bid, tag_ids[tag]),
                )
        con.commit()
        con.close()
        return db_path

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_digest_counts_every_class(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, uuids={1: "garbage", 2: _VALID_UUID})
            code, out, _ = self.run_cli("--health", "--db", db_path)
        self.assertEqual(code, 0)
        self.assertIn("Library health (2 books)", out)
        # Both fixture books carry the sentinel pubdate the builder writes.
        self.assertIn(
            "metadata quality     : 1 invalid uuid(s), 2 sentinel pubdate(s), 0 bad language value(s)",
            out,
        )
        # The fixture creates no book directories, so the tree audit sees them.
        self.assertIn("filesystem tree      : 2 finding(s)", out)
        self.assertIn("Full detail: --audit", out)

    def test_suggestions_are_opt_in_and_follow_the_book_scope(self):
        with tempfile.TemporaryDirectory(prefix="coffee and books ") as tmp:
            db_path = self._library(tmp, uuids={1: _VALID_UUID, 2: _VALID_UUID})
            args = ("--health", "--restrict", "id:2", "--db", db_path)
            before = Path(db_path).read_bytes()
            code, out, _ = self.run_cli(*args, "--format", "json")
            self.assertEqual(code, 0)
            plain = json.loads(out)
            self.assertNotIn("suggestions", plain)
            code, out, _ = self.run_cli(
                *args, "--format", "json", "--suggest", "--quiet"
            )
            self.assertEqual(code, 0)
            payload = json.loads(out)
            suggestions = payload.pop("suggestions")
            self.assertEqual(plain, payload)
            command = suggestions["coverless"]
            self.assertEqual(
                shlex.split(command),
                ["cquarry", "--db", db_path, "run", "cover-source", "--ids", "2"],
            )
            self.assertEqual(self.run_cli(*shlex.split(command)[1:])[0], 0)
            code, out, _ = self.run_cli(*args, "--suggest", "--quiet")
            self.assertEqual(code, 0)
            self.assertIn(command, out)
            self.assertEqual(Path(db_path).read_bytes(), before)

    def test_audit_refuses_output_before_collecting_issues(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(tmp, uuids={1: _VALID_UUID})
            before = Path(db_path).read_bytes()
            with mock.patch("cquarry_cli.modes.audit.collect_issues") as scan:
                self.assertEqual(
                    self.run_cli("--db", db_path, "--audit", "--output", db_path)[0], 2
                )
                scan.assert_not_called()
            self.assertEqual(Path(db_path).read_bytes(), before)

    def test_health_runs_twelve_checks_before_scoping_the_findings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = self._library(root, uuids={1: _VALID_UUID, 2: _VALID_UUID})
            (root / "A/T1 (1)").mkdir(parents=True)
            (root / "A/T2 (2)").mkdir()
            (root / "stray.tmp").touch()
            (root / "A/stray.tmp").touch()
            with contextlib.closing(sqlite3.connect(db_path)) as con, con:
                con.executemany(
                    "INSERT INTO data (book, format, name, uncompressed_size) VALUES (?, 'EPUB', ?, 5)",
                    [(1, "first"), (2, "second")],
                )
                con.execute("UPDATE books SET has_cover=1")
            request = (
                "--health",
                "--format",
                "json",
                "--restrict",
                "id:1",
                "--db",
                db_path,
            )
            code, out, err = self.run_cli(*request)
            self.assertEqual(code, 0, err)
            counts = json.loads(out)["filesystem_checks"]
            self.assertEqual(len(counts), 12)
            self.assertEqual(counts["missing_formats"], 1)
            self.assertEqual(counts["missing_covers"], 1)
            self.assertEqual(counts["extra_titles"], 0)
            self.assertEqual(counts["invalid_authors"], 1)
            self.assertEqual(counts["invalid_titles"], 1)
            code, out, err = self.run_cli(
                *request, "--ignore-names", "*.tmp", "--ignore-names", "*.epub"
            )
            self.assertEqual(code, 0, err)
            counts = json.loads(out)["filesystem_checks"]
            self.assertEqual(counts["missing_formats"], 0)
            self.assertEqual(counts["missing_covers"], 1)
            self.assertEqual(counts["invalid_authors"], 0)
            self.assertEqual(counts["invalid_titles"], 0)

    def test_restrict_scopes_the_book_classes(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._library(
                tmp,
                uuids={1: "garbage", 2: _VALID_UUID},
                tags_by_book={2: ["Curated"]},
            )
            code, out, _ = self.run_cli(
                "--health", "--restrict", "id:2", "--db", db_path
            )
        self.assertEqual(code, 0)
        self.assertIn("Library health (1 books)", out)
        # Book 1's garbage uuid is outside the restricted universe.
        self.assertIn("0 invalid uuid(s)", out)
        # The tree audit's library-shape classes stay global by design.
        self.assertIn("filesystem tree", out)


class TestCatalogMarkdown(unittest.TestCase):
    """fmt="md": the catalog's Markdown shape (--format md). Headings
    per author, bulleted books with bold titles, an hr + bold total;
    the plain text form is untouched."""

    def setUp(self):
        # Dedicated library directory, same reason as the wing-failure
        # class: the #93 directory-export guard treats the db's parent
        # as the library tree, and a db loose in /tmp would refuse
        # every fixture outdir inside it.
        self.lib_dir = tempfile.mkdtemp(prefix="cquarry_md_")
        self.db_path = os.path.join(self.lib_dir, "metadata.db")
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES "
            "(1,'Dune','Dune','Herbert, Frank','2024-01-01','2020-01-01',0,"
            "'2024-01-01',1.0,'p1','u1')"
        )
        con.execute(
            "INSERT INTO authors (id,name,sort) VALUES (1,'Frank Herbert','Herbert, Frank')"
        )
        con.execute("INSERT INTO books_authors_link (book,author) VALUES (1,1)")
        con.commit()
        con.close()
        self.db = CalibreDB(self.db_path)

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.lib_dir)

    def test_md_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "catalog.md")
            write_catalog(self.db, out, fmt="md", quiet=True)
            text = Path(out).read_text(encoding="utf-8")
        self.assertIn("# Calibre Library Export", text)
        self.assertIn("## Frank Herbert", text)
        self.assertIn("- **Dune**", text)
        self.assertIn("**Total:** 1 books", text)
        self.assertNotIn("  * ", text)
        self.assertNotIn("[Herbert, Frank]", text)

    def test_text_form_is_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "catalog.txt")
            write_catalog(self.db, out, quiet=True)
            text = Path(out).read_text(encoding="utf-8")
        self.assertIn("[Frank Herbert]", text)
        self.assertIn("  * Dune", text)
        self.assertIn("Total: 1 books", text)
        self.assertNotIn("# Calibre Library Export", text)

    def test_md_via_cli_format_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "catalog.md")
            out_io, err_io = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_io), contextlib.redirect_stderr(err_io):
                code = main(
                    [
                        "--catalog",
                        "--format",
                        "md",
                        "--db",
                        self.db_path,
                        "--output",
                        out,
                    ]
                )
            self.assertEqual(code, 0)
            self.assertIn("- **Dune**", Path(out).read_text(encoding="utf-8"))

    def test_wing_sweep_writes_md_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            con = sqlite3.connect(self.db_path)
            con.execute(
                "INSERT INTO preferences (key, val) VALUES ('virtual_libraries', ?)",
                (json.dumps({"Wing": "title:Dune"}),),
            )
            con.commit()
            con.close()
            rc = write_all_wings(self.db, tmp, quiet=True, fmt="md")
            self.assertEqual(rc, 0)
            self.assertEqual(os.listdir(tmp), ["Wing_Library.md"])
            self.assertIn(
                "- **Dune**",
                (Path(tmp) / "Wing_Library.md").read_text(encoding="utf-8"),
            )


class TestJsonOutputPaths(unittest.TestCase):
    """#102 part 2 + #95: --output works on the JSON paths (--recent,
    --health, --book) instead of being silently ignored, and
    --export forwards --show-author-details."""

    def setUp(self):
        self.lib_dir = tempfile.mkdtemp(prefix="cquarry_jsonout_")
        self.addCleanup(shutil.rmtree, self.lib_dir, True)
        self.db_path = os.path.join(self.lib_dir, "metadata.db")
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        con.execute(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES "
            "(1,'Dune','Dune','Herbert, Frank','2024-01-01','2020-01-01',0,"
            "'2024-01-02 00:00:00',1.0,'p1','u1')"
        )
        con.execute(
            "INSERT INTO authors (id,name,sort) VALUES (1,'Frank Herbert','Herbert, Frank')"
        )
        con.execute("INSERT INTO books_authors_link (book,author) VALUES (1,1)")
        con.commit()
        con.close()

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def _target(self):
        return os.path.join(self.lib_dir, "payload.json")

    def test_recent_json_output_writes_the_file(self):
        target = self._target()
        code, out, _ = self.run_main(
            "--recent",
            "5",
            "--format",
            "json",
            "--output",
            target,
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(target))
        self.assertEqual(
            json.loads(Path(target).read_text(encoding="utf-8"))[0]["title"], "Dune"
        )
        self.assertNotIn("Dune", out)  # stdout stays clean

    def test_health_json_output_writes_the_file(self):
        target = self._target()
        code, out, _ = self.run_main(
            "--health", "--format", "json", "--output", target, "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(target))
        self.assertIn(
            "library_uuid", json.loads(Path(target).read_text(encoding="utf-8"))
        )

    def test_book_json_output_writes_the_file(self):
        target = self._target()
        code, out, _ = self.run_main(
            "--book", "1", "--format", "json", "--output", target, "--db", self.db_path
        )
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(target))
        self.assertEqual(
            json.loads(Path(target).read_text(encoding="utf-8"))[0]["book"]["id"], 1
        )

    def test_export_forwards_show_author_details(self):
        # #95: run_export accepted author_details and implemented it;
        # the --export dispatch simply never forwarded the flag.
        code, _, err = self.run_main(
            "--export",
            "--format",
            "json",
            "--show-author-details",
            "--output",
            self._target(),
            "--db",
            self.db_path,
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(Path(self._target()).read_text(encoding="utf-8"))
        self.assertIn("author_sorts", payload[0])
        self.assertIn("author_links", payload[0])


def _cquarry_at_least(major: int, minor: int, patch: int) -> bool:
    import cquarry

    raw = getattr(cquarry, "__version__", None)
    if not raw:
        return False
    try:
        parts = tuple(int(p) for p in str(raw).split(".")[:3])
    except Exception:
        return False
    return parts >= (major, minor, patch)


@unittest.skipUnless(
    _cquarry_at_least(2, 18, 0),
    "needs cquarry >= 2.18.0 (detect_series_gap_runs)",
)
class TestSeriesGapRuns(unittest.TestCase):
    """The cquarry 2.18 gap-runs adoption (#283): the series report's
    missing-index output carries compact runs with no 1000-entry cap.
    The JSON rows keep ``missing_indices`` for existing consumers and
    add ``missing_runs``."""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="cquarry_runs_")
        os.close(fd)
        self.addCleanup(os.unlink, self.db_path)
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        con.execute("INSERT INTO series (id,name) VALUES (1,'Long')")
        for bid, idx in ((1, 1.0), (2, 3000.0)):
            con.execute(
                "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
                "has_cover,last_modified,series_index,path,uuid) VALUES "
                f"({bid},'T{bid}','T{bid}','A','2024-01-01','2020-01-01',0,"
                f"'2024-01-01',{idx},'p{bid}','u{bid}')"
            )
            con.execute(
                "INSERT INTO books_series_link (book,series) VALUES (?,1)", (bid,)
            )
        con.commit()
        con.close()

    def test_json_carries_runs_beside_the_capped_list(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--series", "--format", "json", "--db", self.db_path])
        self.assertEqual(rc, 0, err.getvalue())
        row = json.loads(out.getvalue())[0]
        self.assertEqual(row["missing_runs"], [[2, 2999]])
        # The capped list form keeps its historical shape (1000 entries).
        self.assertEqual(row["missing_indices"], list(range(2, 2 + 1000)))

    def test_text_renders_compact_runs(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--series", "--db", self.db_path])
        self.assertEqual(rc, 0, err.getvalue())
        text = out.getvalue()
        self.assertIn("missing: 2-2999", text)
        self.assertNotIn("2, 3, 4", text)


if __name__ == "__main__":
    unittest.main()
