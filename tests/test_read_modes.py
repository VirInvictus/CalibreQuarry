"""Smoke tests for the v3.21 read modes: --book detail, --entities,
--reading-progress, --columns, and --info.

Each mode is exercised both directly (output assertions against a temp
Calibre-shaped database) and through cli.main() for exit-code plumbing.
Unknown-book ids must fail cleanly with exit 1, never a traceback.
"""

import csv
import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from cquarry.db import CalibreDB

from cquarry_cli.cli import main
from cquarry_cli.modes.detail import _show_formats, opf_drift_for_book, show_book
from cquarry_cli.modes.display import show_entities, show_reading_progress
from cquarry_cli.modes.info import show_columns, show_info

from _fixtures import SCHEMA as _SCHEMA

# The fixture's #read column is direct-storage (bool: no value-table +
# link pair); cquarry probes for the link table and reads (book, value).
_SCHEMA += """
CREATE TABLE custom_column_1 (id INTEGER PRIMARY KEY, book INT, value TEXT);
"""


def _build(db_path):
    con = sqlite3.connect(db_path)
    con.executescript(_SCHEMA)
    con.execute(
        "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
        "has_cover,last_modified,series_index,path,uuid) VALUES "
        "(1,'Dune','Dune','Herbert, Frank','2024-01-01','2024-01-01',0,"
        "'2024-01-02 00:00:00',1.0,'herbert/dune','uuid-1')"
    )
    con.execute(
        "INSERT INTO authors (id,name,sort,link) VALUES "
        "(1,'Herbert, Frank','Herbert, Frank','https://example.com/frank')"
    )
    con.execute("INSERT INTO books_authors_link (book,author) VALUES (1,1)")
    con.execute("INSERT INTO tags (id,name) VALUES (1,'Fic.SciFi')")
    con.execute("INSERT INTO books_tags_link (book,tag) VALUES (1,1)")
    con.execute("INSERT INTO ratings (id,rating) VALUES (1,8)")
    con.execute("INSERT INTO books_ratings_link (book,rating) VALUES (1,1)")
    con.execute("INSERT INTO publishers (id,name) VALUES (1,'Ace')")
    con.execute("INSERT INTO books_publishers_link (book,publisher) VALUES (1,1)")
    con.execute("INSERT INTO languages (id,lang_code) VALUES (1,'eng')")
    con.execute("INSERT INTO books_languages_link (book,lang_code) VALUES (1,1)")
    con.execute(
        "INSERT INTO data (book,format,name,uncompressed_size) "
        "VALUES (1,'EPUB','Dune',2048)"
    )
    con.execute(
        "INSERT INTO identifiers (book,type,val) VALUES (1,'isbn','9780441172719')"
    )
    con.execute(
        "INSERT INTO comments (book,text) VALUES (1,'<p>A <b>desert</b> planet.</p>')"
    )
    con.execute(
        "INSERT INTO annotations (book,format,user_type,user,timestamp,"
        "annot_id,annot_type,annot_data) VALUES "
        "(1,'EPUB','user','reader','2025-05-01T10:00:00','a1','highlight',"
        '\'{"text": "the spice must flow"}\')'
    )
    con.execute(
        "INSERT INTO last_read_positions (book,format,user,device,cfi,epoch,"
        "pos_frac) VALUES (1,'EPUB','reader','Kobo','/body/12',1735689600,0.42)"
    )
    con.execute(
        "INSERT INTO preferences (key,val) VALUES ('grouped_search_terms',?)",
        (json.dumps({"mygroup": ["tags", "series"]}),),
    )
    con.execute(
        "INSERT INTO preferences (key,val) VALUES ('user_categories',?)",
        (json.dumps({"Favourites": [["Dune", "books"]]}),),
    )
    con.execute(
        "INSERT INTO custom_columns (id,label,name,datatype,normalized) "
        "VALUES (1,'read','Read','bool',0)"
    )
    con.execute("INSERT INTO custom_column_1 (book,value) VALUES (1,'1')")
    con.commit()
    con.close()


class TestCompiledSearchAndAuditRules(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = root
        self.db_path = str(root / "metadata.db")
        _build(self.db_path)
        with closing(sqlite3.connect(self.db_path)) as con, con:
            con.execute(
                "INSERT INTO books (id,title,sort,author_sort,path) VALUES "
                "(2,'Dune: Illustrated','Dune Illustrated','Herbert, Frank','herbert/illustrated'),"
                "(3,'Dune','Dune','Herbert, Frank','herbert/other')"
            )
            con.execute(
                "INSERT INTO books_authors_link (book,author) VALUES (2,1),(3,1)"
            )
            con.execute(
                "INSERT INTO identifiers (book,type,val) VALUES (2,'isbn','978-0-441-17271-9')"
            )
            con.execute("UPDATE data SET uncompressed_size=4 WHERE book=1")
            con.execute(
                "INSERT INTO data (book,format,name,uncompressed_size) VALUES (2,'EPUB','Illustrated',4)"
            )
        for rel in ("herbert/dune/Dune.epub", "herbert/illustrated/Illustrated.epub"):
            path = root / rel
            path.parent.mkdir(parents=True)
            path.write_bytes(b"BOOK")

    def _cli(self, *args):
        with (
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()) as err,
        ):
            rc = main(["--db", self.db_path, *args])
        return rc, out.getvalue(), err.getvalue()

    def _audit(self, *args):
        report = self.root / "audit.csv"
        rc, _, err = self._cli("--audit", "--output", str(report), "--quiet", *args)
        self.assertEqual(rc, 0, err)
        with report.open(newline="") as stream:
            return [
                row
                for row in csv.DictReader(stream)
                if row["issue_type"] == "duplicate"
            ]

    def test_malformed_queries_fail_before_reading_book_ids(self):
        for args, message in (
            (("--search", 'vl:"Missing shelf"'), "search query"),
            (("--stats", "--restrict", 'vl:"Missing shelf"'), "--restrict expression"),
            (("--facets", 'vl:"Missing shelf"'), "facet query"),
        ):
            with (
                self.subTest(args=args),
                mock.patch.object(CalibreDB, "_get_all_book_ids") as read_ids,
                mock.patch.object(CalibreDB, "get_all_books") as hydrate,
            ):
                rc, _, err = self._cli(*args)
                self.assertEqual(rc, 1, err)
                self.assertIn(message, err)
                read_ids.assert_not_called()
                hydrate.assert_not_called()

    def test_compiled_query_respects_restriction_for_negation(self):
        rc, out, err = self._cli(
            "--restrict", "id:1", "--search", "not id:2", "--ids-only"
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.splitlines(), ["1"])

    def test_duplicate_keys_are_opt_in_and_share_the_csv_columns(self):
        self.assertEqual(
            self._audit(),
            [
                {
                    "id": "1, 3",
                    "title": "dune",
                    "author": "herbert, frank",
                    "issue_type": "duplicate",
                    "issues": "duplicate_books",
                }
            ],
        )
        rows = self._audit(
            "--duplicate-key",
            "isbn",
            "--duplicate-key",
            "format_hash",
            "--duplicate-key",
            "fuzzy_title_author",
        )
        self.assertEqual(len(rows), 3, rows)
        for row, key, ids in zip(
            rows,
            ("isbn", "format_hash", "fuzzy_title_author"),
            ("1, 2", "1, 2", "1, 2, 3"),
            strict=True,
        ):
            self.assertEqual(row["id"], ids)
            self.assertIn(f"({key}:", row["issues"])
            self.assertIn("canonical #1", row["issues"])
        self.assertEqual(
            self._audit("--duplicate-key", "isbn", "--restrict", "id:2"), []
        )

    def test_duplicate_key_requires_audit(self):
        rc, _, err = self._cli("--health", "--duplicate-key", "isbn")
        self.assertEqual(rc, 2)
        self.assertIn("modifier of --audit", err)


class _TempDBCase(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="cquarry_read_")
        os.close(fd)
        _build(self.db_path)
        self.db = CalibreDB(self.db_path)

    def tearDown(self):
        self.db.close()
        os.unlink(self.db_path)

    def _capture(self, fn, *args, **kwargs):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = fn(*args, **kwargs)
        return result, out.getvalue(), err.getvalue()


class TestBookDetail(_TempDBCase):
    def test_opf_drift_ignores_translator_alongside_an_author(self):
        opf = (
            '<package xmlns:dc="http://purl.org/dc/elements/1.1/"'
            ' xmlns:opf="http://www.idpf.org/2007/opf"><metadata>'
            '<dc:creator opf:role="aut">Herbert, Frank</dc:creator>'
            '<dc:creator opf:role="trl">Translator</dc:creator><dc:publisher>Ace</dc:publisher></metadata></package>'
        )
        with mock.patch.object(self.db, "read_backup", return_value=opf.encode()):
            drift = opf_drift_for_book(self.db, self.db.get_book(1))
        # A translator alongside an author is not FIELD drift: no
        # compared field disagrees. The engine's lossless diagnostics
        # (#334, cquarry 2.20.0) legitimately report the unconsumed
        # creator role as an `unrecognized` row, so only that row may
        # appear.
        self.assertEqual(
            [d for d in drift if d["field"] != "unrecognized"],
            [],
        )

    def test_opf_drift_flags_a_copied_sidecar_stamp(self):
        # #283 item 4's read-side mirror (the bindery sweep's fold): a
        # sidecar whose Calibre book id names another book is drift,
        # before any content comparison.
        opf = (
            '<package xmlns:dc="http://purl.org/dc/elements/1.1/"'
            ' xmlns:opf="http://www.idpf.org/2007/opf"><metadata>'
            '<dc:identifier opf:scheme="calibre">99</dc:identifier>'
            "<dc:publisher>Ace</dc:publisher></metadata></package>"
        )
        with mock.patch.object(self.db, "read_backup", return_value=opf.encode()):
            drift = opf_drift_for_book(self.db, self.db.get_book(1))
        self.assertEqual(drift, [{"field": "calibre_id", "db": "1", "opf": "99"}])

    def test_report_formats_with_a_missing_catalogued_path(self):
        formats = {"EPUB": {"name": "Dune", "path": None}}
        _, out, _ = self._capture(_show_formats, {"formats": formats})
        self.assertIn("file missing on disk", out)

    def test_full_record_sections(self):
        found, out, _ = self._capture(show_book, self.db, 1)
        self.assertTrue(found)
        for needle in (
            "Dune",
            "Herbert, Frank",
            "isbn: 9780441172719",
            "EPUB",
            "Fic.SciFi",
            "A desert planet.",  # HTML stripped
            "Kobo",
            "42%",
            "Identifiers:",
            "Reading progress:",
            "Read (#read): 1",
        ):
            self.assertIn(needle, out)
        self.assertNotIn("<p>", out)
        self.assertNotIn("<b>", out)

    def test_annotation_summary(self):
        _, out, _ = self._capture(show_book, self.db, 1)
        self.assertIn("Annotations (1):", out)
        self.assertIn("highlight", out)
        self.assertIn("the spice must flow", out)

    def test_unknown_id_reports_and_returns_false(self):
        found, out, err = self._capture(show_book, self.db, 999)
        self.assertFalse(found)
        self.assertIn("no book with id 999", err)

    def test_cli_exit_codes(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--book", "1", "--db", self.db_path])
        self.assertEqual(rc, 0)
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--book", "999", "--db", self.db_path])
        self.assertEqual(rc, 1)


class TestBookBatchForms(_TempDBCase):
    """v3.26.0: --book takes comma-separated ids and an --untagged selector
    (the phase-3 entry state: show every untagged book's dossier)."""

    def _add_book(self, book_id, title, tagged=False):
        con = sqlite3.connect(self.db_path)
        try:
            con.execute(
                "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
                "has_cover,last_modified,series_index,path,uuid) VALUES "
                "(?,?,?,?,'2024-01-01','2024-01-01',0,'2024-01-02 00:00:00',1.0,?,?)",
                (book_id, title, title, "X", f"x/{book_id}", f"uuid-{book_id}"),
            )
            if tagged:
                con.execute(
                    "INSERT INTO books_tags_link (book,tag) VALUES (?,1)", (book_id,)
                )
            con.commit()
        finally:
            con.close()

    def _main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main([*argv, "--db", self.db_path])
        return rc, out.getvalue(), err.getvalue()

    def test_comma_list_renders_each_book(self):
        self._add_book(2, "Specific Heat")
        rc, out, _ = self._main("--book", "1,2")
        self.assertEqual(rc, 0)
        self.assertIn("Dune", out)
        self.assertIn("Specific Heat", out)

    def test_comma_list_unknown_id_renders_the_rest_and_fails(self):
        rc, out, err = self._main("--book", "1,999")
        self.assertEqual(rc, 1)
        self.assertIn("Dune", out)
        self.assertIn("no book with id 999", err)

    def test_untagged_selector_renders_only_untagged(self):
        self._add_book(2, "Untagged Book")
        self._add_book(3, "Another Tagged", tagged=True)
        rc, out, _ = self._main("--book", "--untagged")
        self.assertEqual(rc, 0)
        self.assertIn("Untagged Book", out)
        self.assertNotIn("Dune", out)
        self.assertNotIn("Another Tagged", out)

    def test_untagged_selector_clean_when_fully_tagged(self):
        rc, out, _ = self._main("--book", "--untagged")
        self.assertEqual(rc, 0)
        self.assertIn("No untagged books", out)

    def test_untagged_with_ids_is_a_usage_error(self):
        rc, _, _ = self._main("--book", "1", "--untagged")
        self.assertEqual(rc, 2)

    def test_bare_book_flag_without_selector_is_a_usage_error(self):
        rc, _, err = self._main("--book")
        self.assertEqual(rc, 2)
        self.assertIn("--book needs at least one id", err)

    def test_show_custom_accepts_label_form(self):
        # cquarry 1.9's dual resolution reaches the CLI through
        # load_custom_column: the #label form and the display name both work.
        with tempfile.TemporaryDirectory() as td:
            out_path = os.path.join(td, "catalog.txt")
            rc, _, _ = self._main(
                "--catalog", "--show-custom", "#read", "--output", out_path
            )
            self.assertEqual(rc, 0)
            with open(out_path, encoding="utf-8") as fh:
                catalog = fh.read()
        self.assertIn("#read", catalog)
        # The historical display-name form resolves to the same column.
        with tempfile.TemporaryDirectory() as td:
            out_path = os.path.join(td, "catalog.txt")
            rc, _, _ = self._main(
                "--catalog", "--show-custom", "Read", "--output", out_path
            )
            self.assertEqual(rc, 0)
            with open(out_path, encoding="utf-8") as fh:
                catalog = fh.read()
        self.assertIn("Read", catalog)


class TestEntitiesAndProgress(_TempDBCase):
    def test_entities_authors_with_sort_and_link(self):
        _, out, _ = self._capture(show_entities, self.db, "authors")
        self.assertIn("Herbert, Frank", out)
        self.assertIn("https://example.com/frank", out)

    def test_entities_ratings_render_stars(self):
        _, out, _ = self._capture(show_entities, self.db, "ratings")
        self.assertIn("4.0", out)

    def test_entities_unknown_kind_raises(self):
        with self.assertRaises(ValueError):
            self._capture(show_entities, self.db, "goblins")

    def test_reading_progress_keeps_rows_with_corrupt_timestamps(self):
        positions = [{"book": 1, "epoch": "invalid"}, {"book": 1, "epoch": 1}]
        with mock.patch.object(
            self.db, "get_last_read_positions", return_value=positions
        ):
            _, out, _ = self._capture(show_reading_progress, self.db)
        self.assertIn("[invalid?]", out)
        self.assertEqual(out.count("Herbert, Frank: Dune"), 2)

    def test_reading_progress(self):
        _, out, _ = self._capture(show_reading_progress, self.db)
        self.assertIn("Dune", out)
        self.assertIn("Kobo", out)
        self.assertIn("42.0%", out)


class TestInfoAndColumns(_TempDBCase):
    def test_info_sections(self):
        _, out, _ = self._capture(show_info, self.db)
        for needle in (
            "Identity:",
            "Saved searches (0):",
            "User categories (1):",
            "@Favourites",
            "Grouped search terms (1):",
            "mygroup: tags, series",
            "Sync queues:",
        ):
            self.assertIn(needle, out)

    def test_columns_lists_schema(self):
        _, out, _ = self._capture(show_columns, self.db)
        self.assertIn("#read", out)
        self.assertIn("bool", out)
        self.assertIn("editable", out)

    def test_cli_info_and_columns_exit_zero(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--info", "--db", self.db_path])
        self.assertEqual(rc, 0)
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--columns", "--db", self.db_path])
        self.assertEqual(rc, 0)


class TestReadSurfaceExitCodes(_TempDBCase):
    """The :780 normalization: search parse failures and unknown wings
    used to exit 0 (the search one leaving nothing, the catalog one
    leaving a stale file); exportlt's self-check verdict was discarded."""

    def test_bad_search_expression_exits_one(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--search", "(((", "--db", self.db_path])
        self.assertEqual(rc, 1)
        self.assertIn("could not parse the search query", err.getvalue())

    def test_unknown_wing_exits_two(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--catalog", "--wing", "NoSuchWing", "--db", self.db_path])
        self.assertEqual(rc, 2)
        self.assertIn("Unknown virtual library: 'NoSuchWing'", err.getvalue())

    def test_unknown_export_format_exits_two(self):
        # md is a legal --format for catalogs (3.42.0), but --export only
        # serializes json/csv/ai. The refusal used to print "Unknown
        # format" and exit 0, reporting success while writing nothing.
        out = self.db_path + ".export.json"
        rc, _, err = self._capture(
            main,
            ["--export", "--format", "md", "--output", out, "--db", self.db_path],
        )
        self.assertEqual(rc, 2)
        self.assertIn("Unknown format", err)
        self.assertFalse(os.path.exists(out))

    def test_bad_show_custom_exits_one(self):
        # The sibling silent exit-0: an unknown column was reported and
        # then discarded with a success code (run_search_export's shape).
        out = self.db_path + ".export.json"
        rc, _, err = self._capture(
            main,
            [
                "--export",
                "--show-custom",
                "#nope",
                "--output",
                out,
                "--db",
                self.db_path,
            ],
        )
        self.assertEqual(rc, 1)
        self.assertFalse(os.path.exists(out))

    def test_implicit_wing_catalog_honors_format_md(self):
        # The no-mode fallback used to call write_catalog without fmt, so
        # `--wing W --format md` silently rendered plain text while the
        # documented `--catalog --wing W --format md` rendered Markdown.
        con = sqlite3.connect(self.db_path)
        con.execute(
            "INSERT INTO preferences (key,val) VALUES ('virtual_libraries',?)",
            (json.dumps({"Wing": "tags:Fic.SciFi"}),),
        )
        con.commit()
        con.close()
        out = self.db_path + ".wing.md"
        self.addCleanup(lambda: os.path.exists(out) and os.unlink(out))
        rc, _, _ = self._capture(
            main,
            [
                "--wing",
                "Wing",
                "--format",
                "md",
                "--output",
                out,
                "--db",
                self.db_path,
            ],
        )
        self.assertEqual(rc, 0)
        with open(out, encoding="utf-8") as f:
            self.assertEqual(f.read(2), "# ")

    def test_exportlt_self_check_fails_the_verb(self):
        from cquarry_cli.modes import librarything

        write = librarything.write_batches

        def damaged(*args):
            paths = write(*args)
            for path in paths:
                with open(path, "ab") as stream:
                    stream.write(b"\r\n")
            return paths

        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(librarything, "write_batches", damaged),
        ):
            library = Path(tmp) / "library"
            library.mkdir()
            db_path = shutil.copy(self.db_path, library / "metadata.db")
            rc, out, err = self._capture(
                main,
                ["--exportlt", "--outdir", f"{tmp}/out", "--db", str(db_path)],
            )
        self.assertEqual(rc, 1)
        self.assertIn("SELF-CHECK FAILED, do not upload:", err)
        self.assertIn("CRLF line endings", err)
        self.assertNotIn("Upload order", out)

    def test_negative_recent_is_refused(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--recent", "-3", "--db", self.db_path])
        self.assertEqual(rc, 2)
        self.assertIn("--recent needs a positive count, got -3", err.getvalue())

    def test_recent_format_json_emits_slim_rows(self):
        # Issue #59: a list mode and a natural script target; --format
        # json emits the same rows the pretty listing shows,
        # machine-shaped.
        with CalibreDB(self.db_path) as db:
            total = len(db.get_all_books())
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                ["--recent", str(total + 5), "--format", "json", "--db", self.db_path]
            )
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())
        rows = json.loads(out.getvalue())
        self.assertEqual(len(rows), total)
        for row in rows:
            self.assertEqual(
                sorted(row),
                sorted(
                    [
                        "id",
                        "title",
                        "authors",
                        "added",
                        "rating",
                        "tags",
                        "series",
                        "series_index",
                    ]
                ),
            )
        added = [row["added"] for row in rows]
        self.assertEqual(added, sorted(added, reverse=True))

    def test_recent_refuses_non_json_format(self):
        # The --health guard's shape: a refused flag, never a silent one.
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--recent", "2", "--format", "csv", "--db", self.db_path])
        self.assertEqual(rc, 2)
        self.assertIn("--recent supports --format json only", err.getvalue())
        self.assertEqual(out.getvalue(), "")

    def test_corrupt_epoch_does_not_kill_reading_progress(self):
        # A milliseconds-valued epoch used to traceback the whole listing.
        con = sqlite3.connect(self.db_path)
        con.execute(
            "UPDATE last_read_positions SET epoch = 1725888000000 WHERE book = 1"
        )
        con.commit()
        con.close()
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--reading-progress", "--db", self.db_path])
        self.assertEqual(rc, 0)
        self.assertIn("1725888000000.0?", out.getvalue())


class TestOutputGuard(_TempDBCase):
    """The read surface's last mile (the sweep's P0): a report aimed at
    metadata.db used to replace the database at exit 0. Every writer now
    refuses the database and its sidecars, before anything is opened."""

    def _db_bytes(self):
        with open(self.db_path, "rb") as f:
            return f.read()

    def _refused(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main([*argv, "--db", self.db_path])
        self.assertEqual(rc, 2)
        self.assertIn("refusing", err.getvalue())
        self.assertEqual(self._db_bytes(), self._sentinel)
        self.assertFalse(os.path.exists(self.db_path + ".cquarry-tmp"))

    def setUp(self):
        super().setUp()
        self._sentinel = self._db_bytes()

    def test_export_over_the_database_is_refused(self):
        # The sweep's proven attack, verbatim.
        self._refused(["--export", "--format", "json", "--output", self.db_path])

    def test_audit_catalog_and_annotations_refuse_the_database(self):
        self._refused(["--audit", "--output", self.db_path])
        self._refused(["--catalog", "--output", self.db_path])
        self._refused(["--export-annotations", "--output", self.db_path])

    def test_sidecars_are_refused_too(self):
        self._refused(
            ["--export", "--format", "csv", "--output", self.db_path + "-wal"]
        )
        self._refused(
            ["--export", "--format", "csv", "--output", self.db_path + "-journal"]
        )

    def test_exportlt_refuses_the_library_root_and_the_database(self):
        # The directory exporters also sweep and write beside the library
        # files; the root and the db path are both out of bounds.
        lib_root = os.path.dirname(self.db_path)
        self._refused(["--exportlt", "--outdir", lib_root])
        self._refused(["--exportlt", "--outdir", self.db_path])

    def test_empty_text_reports_validate_and_replace_file_output(self):
        empty_reports = [
            (["--search", "title:=Not found"], fmt) for fmt in ("csv", "ai", "md")
        ] + [
            (["--export-annotations", "--user", "missing"], fmt)
            for fmt in ("md", "text")
        ]
        for args, fmt in empty_reports:
            with self.subTest(args=args, fmt=fmt):
                self._refused([*args, "--format", fmt, "--output", self.db_path])
                with tempfile.TemporaryDirectory() as directory:
                    target = os.path.join(directory, "report")
                    with open(target, "w") as f:
                        f.write("stale")
                    code, out, err = self._capture(
                        main,
                        [
                            "--db",
                            self.db_path,
                            *args,
                            "--format",
                            fmt,
                            "--output",
                            target,
                        ],
                    )
                    self.assertEqual(code, 0, err)
                    with open(target) as f:
                        content = f.read()
                    if fmt == "csv":
                        self.assertEqual(len(content.splitlines()), 1)
                        self.assertIn("title", content)
                    else:
                        self.assertEqual(content, "")

    def test_corrupt_database_is_reported_as_a_single_runtime_error(self):
        with tempfile.NamedTemporaryFile() as f:
            f.write(b"not a sqlite catalogue")
            f.flush()
            code, _, err = self._capture(main, ["--db", f.name, "--stats"])
        self.assertEqual(code, 1)
        self.assertIn("ERROR:", err)
        self.assertEqual(len(err.splitlines()), 1)

    def test_closed_output_pipe_is_a_clean_exit(self):
        class ClosedPipe(io.StringIO):
            def write(self, value):
                raise BrokenPipeError

        with redirect_stdout(ClosedPipe()):
            self.assertEqual(main(["--db", self.db_path, "--stats"]), 0)

    def test_invalid_projection_and_empty_facets_report_usage(self):
        for args, hint in (
            (["--search", "", "--format", "md", "--fields", "id,title"], "--fields"),
            (["--facets", "--facet-fields", ",,,"], "--facet-fields"),
        ):
            with self.subTest(args=args):
                code, _, err = self._capture(main, ["--db", self.db_path, *args])
                self.assertEqual(code, 2)
                self.assertIn(hint, err)

    def test_blank_annotation_user_is_unfiltered(self):
        command = ["--db", self.db_path, "--export-annotations"]
        expected, default_report, _ = self._capture(main, command)
        result, report, _ = self._capture(main, [*command, "--user", " "])
        self.assertEqual(result, expected)
        self.assertTrue(json.loads(default_report))
        self.assertEqual(report, default_report)

    def test_catalog_defaults_to_markdown_filename(self):
        from contextlib import chdir

        with tempfile.TemporaryDirectory() as directory, chdir(directory):
            code, _, err = self._capture(
                main, ["--db", self.db_path, "--catalog", "--format", "md"]
            )
            self.assertEqual(code, 0, err)
            self.assertTrue(os.path.isfile("catalog.md"))

    def test_normal_outputs_still_write(self):
        out, err = io.StringIO(), io.StringIO()
        export_path = self.db_path + ".report.json"
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--export",
                    "--format",
                    "json",
                    "--output",
                    export_path,
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(export_path))
        self.assertFalse(os.path.exists(export_path + ".cquarry-tmp"))
        os.unlink(export_path)
        self.assertEqual(self._db_bytes(), self._sentinel)


class TestExportltRowShape(unittest.TestCase):
    """The 2026-09-20 test-gap audit's item 4: --exportlt's happy path
    (the actual CSV row shape) had no coverage; only the self-check
    failure verdict and the output-guard refusals were tested. LibraryThing's
    importer takes a FIXED eleven-column template, so the rows are pinned
    cell-exact: ISBN-10 folds to 13, the sentinel pubdate yields an empty
    year, rating halves to stars, date-read truncates to the date, pages
    <= 0 stay empty, translator credits split into one tag per name, and
    a Read book lands in its own file (read/unread is a property of the
    LT import batch, not of a row)."""

    def setUp(self):
        # Dedicated library directory (the #93 directory-export guard
        # treats the db's parent as the library tree); the outdir is a
        # SIBLING of it, exactly the production shape.
        self.lib_dir = tempfile.mkdtemp(prefix="cquarry_lt_")
        self.db_path = os.path.join(self.lib_dir, "metadata.db")
        self.outdir = self.lib_dir + ".lt"
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        # Direct-storage custom columns (no link table): the read path
        # probes for the link table and falls back to (book, value).
        for cid, label, name in (
            (2, "reading_status", "Reading Status"),
            (3, "translators", "Translators"),
            (4, "date_read", "Date Read"),
        ):
            con.execute(
                "INSERT INTO custom_columns (id,label,name,datatype,is_multiple,"
                "normalized) VALUES (?,?,?,?,?,0)",
                (cid, label, name, "text", 1 if label == "translators" else 0),
            )
            con.execute(
                f"CREATE TABLE custom_column_{cid} "
                "(id INTEGER PRIMARY KEY, book INT, value TEXT)"
            )
        rows = [
            (
                1,
                "Read Classic",
                "Herbert, Frank",
                "1965-08-01",
                8,
                "Ace",
                "9780441172719",
            ),
            (2, "Translator Novel", "Aaa, Translator", "0101-01-01", None, None, None),
            (3, "Negative Pages", "Zzz, Author", "1990-05-01", 10, "Deep Press", None),
        ]
        for bid, title, sort, pubdate, rating, publisher, isbn in rows:
            con.execute(
                "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
                "has_cover,last_modified,series_index,path,uuid) VALUES "
                f"({bid},'{title}','{title}','{sort}','2024-01-01','{pubdate}',0,"
                f"'2024-01-02 00:00:00',1.0,'a/t{bid}','uuid-{bid}')"
            )
            if rating:
                con.execute(
                    "INSERT INTO ratings (id,rating) VALUES (?,?)", (rating, rating)
                )
                con.execute(
                    "INSERT INTO books_ratings_link (book,rating) VALUES (?,?)",
                    (bid, rating),
                )
            if publisher:
                row = con.execute(
                    "SELECT id FROM publishers WHERE name = ?", (publisher,)
                ).fetchone()
                if row:
                    pid = row[0]
                else:
                    cur = con.execute(
                        "INSERT INTO publishers (name) VALUES (?)", (publisher,)
                    )
                    pid = cur.lastrowid
                con.execute(
                    "INSERT INTO books_publishers_link (book,publisher) VALUES (?,?)",
                    (bid, pid),
                )
        con.execute(
            "INSERT INTO identifiers (book,type,val) VALUES (1,'isbn','0441172717')"
        )
        con.execute("INSERT INTO tags (id,name) VALUES (1,'Fic.SciFi')")
        con.execute("INSERT INTO books_tags_link (book,tag) VALUES (1,1)")
        con.execute("UPDATE books_pages_link SET pages=412 WHERE book=1")
        con.execute("INSERT INTO custom_column_2 (book,value) VALUES (1,'Read')")
        con.execute(
            "INSERT INTO custom_column_3 (book,value) VALUES "
            "(2,'Trevor Le Gassick, Salma Khadra Jayyusi')"
        )
        con.execute(
            "INSERT INTO custom_column_4 (book,value) VALUES (1,'2025-06-01T10:00:00')"
        )
        con.commit()
        con.close()

    def tearDown(self):
        import shutil

        shutil.rmtree(self.lib_dir)
        shutil.rmtree(self.outdir)

    def test_all_read_library_has_no_empty_main_batch(self):
        from contextlib import closing

        with closing(sqlite3.connect(self.db_path)) as con, con:
            con.execute(
                "INSERT INTO custom_column_2 (book, value) "
                "SELECT id, 'Read' FROM books WHERE id != 1"
            )
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--exportlt", "--outdir", self.outdir, "--db", self.db_path])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertEqual(os.listdir(self.outdir), ["librarything_read.csv"])

    def test_happy_path_rows_match_the_lt_template(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--exportlt", "--outdir", self.outdir, "--db", self.db_path])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertEqual(
            sorted(os.listdir(self.outdir)),
            ["librarything_main.csv", "librarything_read.csv"],
        )
        with open(
            os.path.join(self.outdir, "librarything_read.csv"),
            encoding="utf-8",
            newline="",
        ) as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(
            rows,
            [
                [
                    "'TITLE'",
                    "'AUTHOR (last, first)'",
                    "'DATE'",
                    "'ISBN'",
                    "'PUBLICATION INFO'",
                    "'TAGS'",
                    "'RATING'",
                    "'REVIEW'",
                    "'DATE READ'",
                    "'PAGE COUNT'",
                    "'CALL NUMBER'",
                ],
                [
                    "Read Classic",
                    "Herbert, Frank",
                    "1965",
                    "9780441172719",  # ISBN-10 0441172717 folded to 13
                    "Ace",
                    "Fic.SciFi",
                    "4",  # stored 8 halves to 4 stars
                    "",  # REVIEW deliberately empty
                    "2025-06-01",  # the datetime truncates to the date
                    "412",
                    "",
                ],
            ],
        )
        with open(
            os.path.join(self.outdir, "librarything_main.csv"),
            encoding="utf-8",
            newline="",
        ) as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(
            rows[1:],  # rows[0] is the same header, asserted above
            [
                [
                    "Translator Novel",
                    "Aaa, Translator",
                    "",  # the 0101 sentinel yields no year
                    "",  # no ISBN stays blank (verbatim import)
                    "",
                    "translator:Trevor Le Gassick, translator:Salma Khadra Jayyusi",
                    "",
                    "",
                    "",
                    "",  # no pages row
                    "",
                ],
                [
                    "Negative Pages",
                    "Zzz, Author",
                    "1990",
                    "",
                    "Deep Press",
                    "",
                    "5",
                    "",
                    "",
                    "",  # -2 pages is junk and stays empty
                    "",
                ],
            ],
        )


class TestRepeatableShowCustom(_TempDBCase):
    """Issue #239: --show-custom is repeatable. The single-string argparse
    default silently kept only the last flag, so a two-column read-back
    needed two calls."""

    def setUp(self):
        super().setUp()
        # A second direct-storage column and a second book whose two
        # values differ from book 1's, so a swapped or merged column shows.
        with closing(sqlite3.connect(self.db_path)) as con, con:
            con.execute(
                "INSERT INTO custom_columns (id,label,name,datatype,normalized) "
                "VALUES (2,'signed','Signed','bool',0)"
            )
            con.execute(
                "CREATE TABLE custom_column_2 "
                "(id INTEGER PRIMARY KEY, book INT, value TEXT)"
            )
            con.execute("INSERT INTO custom_column_2 (book,value) VALUES (1,'1')")
            con.execute(
                "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
                "has_cover,last_modified,series_index,path,uuid) VALUES "
                "(2,'Emma','Emma','Austen, Jane','2024-02-01','2024-02-01',0,"
                "'2024-02-02 00:00:00',1.0,'austen/emma','uuid-2')"
            )

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main([*argv, "--db", self.db_path, "--quiet"])
        return rc, out.getvalue(), err.getvalue()

    def test_search_json_carries_every_repeated_column(self):
        rc, out, err = self._run(
            "--search",
            "id:>=1",
            "--format",
            "json",
            "--show-custom",
            "#read",
            "--show-custom",
            "#signed",
        )
        self.assertEqual(rc, 0, err)
        rows = {row["id"]: row for row in json.loads(out)}
        # Book 1 has both values; book 2 has neither: per column, per book.
        self.assertEqual(rows[1]["#read"], rows[1]["#signed"])
        self.assertTrue(rows[1]["#read"])
        self.assertFalse(rows[2]["#read"])
        self.assertFalse(rows[2]["#signed"])

    def test_single_column_json_shape_is_unchanged(self):
        # One flag is still one keyed column, the pre-repeatable shape.
        rc, out, err = self._run(
            "--search", "id:1", "--format", "json", "--show-custom", "#read"
        )
        self.assertEqual(rc, 0, err)
        (row,) = json.loads(out)
        self.assertIn("#read", row)
        self.assertNotIn("#signed", row)

    def test_csv_header_and_fields_follow_flag_order(self):
        rc, out, err = self._run(
            "--search",
            "id:1",
            "--format",
            "csv",
            "--fields",
            "id,#signed,#read",
            "--show-custom",
            "#read",
            "--show-custom",
            "#signed",
        )
        self.assertEqual(rc, 0, err)
        (header, _row) = list(csv.reader(io.StringIO(out)))
        self.assertEqual(header, ["id", "#signed", "#read"])

    def test_catalog_and_text_listing_show_each_segment(self):
        with tempfile.TemporaryDirectory() as td:
            catalog = os.path.join(td, "catalog.txt")
            rc, _, err = self._run(
                "--catalog",
                "--show-custom",
                "#signed",
                "--show-custom",
                "#read",
                "--output",
                catalog,
            )
            self.assertEqual(rc, 0, err)
            with open(catalog, encoding="utf-8") as fh:
                body = fh.read()
        self.assertLess(body.index("<#signed:"), body.index("<#read:"))
        rc, out, err = self._run(
            "--search",
            "id:1",
            "--show-custom",
            "#read",
            "--show-custom",
            "#signed",
        )
        self.assertEqual(rc, 0, err)
        self.assertLess(out.index("<#read:"), out.index("<#signed:"))

    def test_unknown_repeated_column_fails_the_whole_read(self):
        # One bad column among the repeats is the single-column contract:
        # named on stderr, exit 1, and no output file left standing.
        with tempfile.TemporaryDirectory() as td:
            out_path = os.path.join(td, "export.json")
            rc, _, err = self._run(
                "--export",
                "--output",
                out_path,
                "--show-custom",
                "#read",
                "--show-custom",
                "#nope",
            )
            self.assertEqual(rc, 1)
            self.assertIn("#nope", err)
            self.assertFalse(os.path.exists(out_path))

    def _add_genres_column(self):
        # A multi-valued (normalized, is_multiple) column: the engine hands
        # its values back as one native list per book.
        with closing(sqlite3.connect(self.db_path)) as con, con:
            con.execute(
                "INSERT INTO custom_columns (id,label,name,datatype,is_multiple,"
                "normalized) VALUES (3,'genres','Genres','text',1,1)"
            )
            con.execute(
                "CREATE TABLE custom_column_3 (id INTEGER PRIMARY KEY, "
                "value TEXT NOT NULL COLLATE NOCASE, UNIQUE(value))"
            )
            con.execute(
                "CREATE TABLE books_custom_column_3_link "
                "(id INTEGER PRIMARY KEY, book INTEGER NOT NULL, "
                "value INTEGER NOT NULL, UNIQUE(book, value))"
            )
            con.executemany(
                "INSERT INTO custom_column_3 (id, value) VALUES (?, ?)",
                [(1, "Essays"), (2, "Letters")],
            )
            con.executemany(
                "INSERT INTO books_custom_column_3_link (book, value) VALUES (1, ?)",
                [(1,), (2,)],
            )

    def test_text_listing_joins_a_multi_valued_column(self):
        # The default --search listing used to print the Python list repr of
        # a multi-valued column; it now uses the catalog and AI comma form.
        self._add_genres_column()
        rc, out, err = self._run("--search", "id:1", "--show-custom", "#genres")
        self.assertEqual(rc, 0, err)
        self.assertIn("<#genres: Essays, Letters>", out)
        self.assertNotIn("['Essays'", out)

    def test_whitespace_only_column_name_is_still_refused(self):
        # "" is the omitted spelling (the TUI passes it for a cancelled
        # prompt); a whitespace-only name failed loudly under the
        # single-flag loader and still does.
        rc, _, err = self._run("--search", "id:1", "--show-custom", " ")
        self.assertEqual(rc, 1)
        self.assertIn("ERROR", err)
        rc, _, err = self._run("--search", "id:1", "--show-custom", "")
        self.assertEqual(rc, 0, err)


class TestSearchCommentsField(_TempDBCase):
    """Issue #235: ``--fields comments`` is the opt-in read of the stored
    comments payload for drafting and verification consumers."""

    #: Stored HTML: an entity, a paragraph break, and collapsed whitespace.
    HTML = "<p>First &amp; foremost.</p><p>Second   line.</p>"

    def setUp(self):
        super().setUp()
        with closing(sqlite3.connect(self.db_path)) as con, con:
            con.execute(
                "INSERT OR REPLACE INTO comments (book, text) VALUES (1, ?)",
                (self.HTML,),
            )
            # A second book with no comments row.
            con.execute(
                "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
                "has_cover,last_modified,series_index,path,uuid) VALUES "
                "(2,'Emma','Emma','Austen, Jane','2024-02-01','2024-02-01',0,"
                "'2024-02-02 00:00:00',1.0,'austen/emma','uuid-2')"
            )

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main([*argv, "--db", self.db_path, "--quiet"])
        return rc, out.getvalue(), err.getvalue()

    def test_json_and_csv_carry_the_stored_html(self):
        rc, out, err = self._run(
            "--search", "id:1", "--format", "json", "--fields", "id,comments"
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out), [{"id": 1, "comments": self.HTML}])
        rc, out, err = self._run(
            "--search", "id:1", "--format", "csv", "--fields", "id,comments"
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(
            list(csv.reader(io.StringIO(out))), [["id", "comments"], ["1", self.HTML]]
        )

    def test_text_listing_prints_one_line_of_plain_text(self):
        rc, out, err = self._run("--search", "id:1", "--fields", "id,comments")
        self.assertEqual(rc, 0, err)
        self.assertIn("comments=First & foremost. Second line.", out)
        self.assertNotIn("<p>", out)
        listing = [line for line in out.splitlines() if line.startswith("  * ")]
        self.assertEqual(len(listing), 1)

    def test_a_book_without_comments_reads_empty(self):
        rc, out, err = self._run(
            "--search", "id:2", "--format", "json", "--fields", "id,comments"
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out), [{"id": 2, "comments": ""}])

    def test_default_shapes_do_not_carry_comments(self):
        rc, out, err = self._run("--search", "id:1", "--format", "json")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("comments", json.loads(out)[0])

    def test_comments_table_is_read_only_when_selected(self):
        from cquarry_cli.modes.export import run_search_export

        with (
            CalibreDB(self.db_path) as db,
            mock.patch.object(db, "get_comments", wraps=db.get_comments) as bulk,
        ):
            rc = run_search_export(
                db, "id:1", fmt="json", fields="id,title", quiet=True
            )
            self.assertEqual(rc, 0)
            bulk.assert_not_called()
            rc = run_search_export(
                db, "id:1", fmt="json", fields="id,comments", quiet=True
            )
            self.assertEqual(rc, 0)
            self.assertEqual(bulk.call_count, 1)


class TestSearchOutput(_TempDBCase):
    """Search modifiers still apply to Markdown and to empty results (#443)."""

    def _search(self, query, *args):
        return self._capture(main, ["--db", self.db_path, "--search", query, *args])

    def test_markdown_id_prefix_is_opt_in(self):
        for flags, prefix in (([], ""), (["--show-id"], "[1] ")):
            with self.subTest(flags=flags):
                rc, out, err = self._search("id:1", "--format", "md", *flags)
                self.assertEqual(rc, 0, err)
                self.assertIn(f"- {prefix}**Dune**", out)

    def test_empty_csv_has_the_same_header_on_stdout_and_disk(self):
        for fields in ([], ["--fields", "id,title"]):
            with (
                self.subTest(fields=fields),
                tempfile.TemporaryDirectory() as directory,
            ):
                target = Path(directory) / "empty.csv"
                args = ["title:zzznomatch", "--format", "csv", *fields]
                rc, out, err = self._search(*args)
                self.assertEqual(rc, 0, err)
                rc, _, err = self._search(*args, "--output", str(target))
                self.assertEqual(rc, 0, err)
                rows = list(csv.reader(io.StringIO(out)))
                self.assertEqual(len(rows), 1)
                self.assertEqual(
                    rows, list(csv.reader(target.read_text().splitlines()))
                )
                if fields:
                    self.assertEqual(rows, [["id", "title"]])

    def test_empty_search_rejects_unknown_column_before_opening_output(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "empty.csv"
            rc, _, err = self._search(
                "title:zzznomatch",
                "--format",
                "csv",
                "--show-custom",
                "nonexistent",
                "--output",
                str(target),
            )
            self.assertEqual(rc, 1, err)
            self.assertIn("nonexistent", err)
            self.assertFalse(target.exists())

    def test_empty_json_and_text_keep_their_output(self):
        rc, out, err = self._search("title:zzznomatch", "--format", "json")
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out), [])
        rc, out, err = self._search("title:zzznomatch")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "")
        self.assertIn("No books matched", err)


class TestRecentShowId(_TempDBCase):
    """Issue #234: --show-id is a listing modifier the --recent dispatch
    dropped, so a top-id confirmation needed a --search fallback."""

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main([*argv, "--db", self.db_path])
        return rc, out.getvalue(), err.getvalue()

    def test_show_id_prefixes_the_recent_listing(self):
        rc, out, err = self._run("--recent", "5", "--show-id")
        self.assertEqual(rc, 0, err)
        self.assertRegex(out, r"\[\d{4}-\d\d-\d\d\] \[1\] .*Dune")

    def test_the_listing_without_the_flag_has_no_id_prefix(self):
        rc, out, err = self._run("--recent", "5")
        self.assertEqual(rc, 0, err)
        self.assertIn("Dune", out)
        self.assertNotIn("[1]", out)


class TestRecentContentModifiers(_TempDBCase):
    """#278: --recent renders the content modifiers it already accepts.
    --show-tags rides the catalog semantics (the whole tag block instead
    of the rating stars), --show-custom rides the search listing's
    suffix shape and carries the column onto the JSON rows."""

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main([*argv, "--db", self.db_path])
        return rc, out.getvalue(), err.getvalue()

    def test_show_tags_renders_the_whole_tag_block(self):
        rc, out, err = self._run("--recent", "5", "--show-tags")
        self.assertEqual(rc, 0, err)
        self.assertIn("[Fic.SciFi]", out)
        # Tags instead of ratings: the tagged row carries no stars.
        self.assertNotIn("\u2605", out)

    def test_the_default_listing_keeps_first_tag_and_stars(self):
        rc, out, err = self._run("--recent", "5")
        self.assertEqual(rc, 0, err)
        self.assertIn("(Fic.SciFi)", out)
        self.assertIn("\u2605", out)

    def test_show_custom_renders_the_search_suffix(self):
        rc, out, err = self._run("--recent", "5", "--show-custom", "#read")
        self.assertEqual(rc, 0, err)
        self.assertIn(" <#read: 1>", out)

    def test_show_custom_json_rows_carry_the_column(self):
        rc, out, err = self._run(
            "--recent", "5", "--show-custom", "#read", "--format", "json"
        )
        self.assertEqual(rc, 0, err)
        rows = json.loads(out)
        self.assertIn("#read", rows[0])

    def test_unknown_column_exits_one(self):
        rc, out, err = self._run("--recent", "5", "--show-custom", "no_such_col")
        self.assertEqual(rc, 1)
        self.assertIn("ERROR", err)


if __name__ == "__main__":
    unittest.main()
