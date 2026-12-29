"""End-to-end regression tests for v3.102.0 calibredb parity deepening (issue #104):

1. Search list parity (--sort-by, --desc, --limit, --offset, --fields, --count, --ids-only).
2. Browse facets (--facets) and tag-browser categories (--categories).
3. Extra data/ files (--book surface + run data-files) and selective trash restore/delete.
4. Virtual-library CRUD (--vl-add, --vl-delete, --vl-rename).
5. Filtered annotations (--user, --kind, --style, --sort-by-cfi, --format md/text)
   and FTS deepening (--fmt, --snippets).
6. Uniform --format json (+ --output) across all 13 newly JSON-capable read modes.
7. OPF-vs-DB drift, stored-vs-disk format verification, page metadata, --remove-entity,
   and --save-original / --restore-original on convert/polish.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _fixtures import SCHEMA, seed_book
from cquarry.db import CalibreDB

from cquarry_cli.cli import main
from cquarry_cli.modes.detail import opf_drift_compare
from cquarry_cli.plugins.gates import _PLAN_GATE
from cquarry_cli.restrict import RestrictedView


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = main(argv)
    return rc, out.getvalue(), err.getvalue()


def _make_library(root: Path, *, with_files: bool = False) -> Path:
    lib_dir = root / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    db_path = lib_dir / "metadata.db"
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)
    seed_book(
        con,
        1,
        "Dune",
        authors=["Frank Herbert"],
        tags=["Fic.SciFi", "ObsoleteTag"],
        series="Dune",
        series_index=1.0,
        publisher="Chilton",
        rating=10,
        timestamp="2025-01-15T10:00:00+00:00",
        pubdate="1965-08-01",
        identifiers={"isbn": "9780441172719"},
        formats=[
            ("EPUB", "Dune - Frank Herbert", 12),
            ("PDF", "Dune - Frank Herbert", 16),
        ],
        path="Frank Herbert/Dune (1)",
        uuid="11111111-1111-1111-1111-111111111111",
    )
    seed_book(
        con,
        2,
        "A Wizard of Earthsea",
        authors=["Ursula K. Le Guin"],
        tags=["Fic.Fantasy", "ObsoleteTag"],
        series="Earthsea",
        series_index=1.0,
        publisher="Parnassus",
        rating=8,
        timestamp="2025-02-20T10:00:00+00:00",
        pubdate="1968-11-01",
        identifiers={"isbn": "9780547773742"},
        formats=[("EPUB", "A Wizard of Earthsea - Ursula K. Le Guin", 20)],
        path="Ursula K. Le Guin/A Wizard of Earthsea (2)",
        uuid="22222222-2222-2222-2222-222222222222",
    )
    seed_book(
        con,
        3,
        "Neuromancer",
        authors=["William Gibson"],
        tags=["Fic.SciFi"],
        publisher="Ace",
        rating=6,
        timestamp="2024-11-05T10:00:00+00:00",
        pubdate="1984-07-01",
        formats=[("EPUB", "Neuromancer - William Gibson", 10)],
        path="William Gibson/Neuromancer (3)",
        uuid="33333333-3333-3333-3333-333333333333",
    )
    # Seed page metadata for book 1
    con.execute(
        "UPDATE books_pages_link SET pages=412, algorithm=1, format='EPUB', "
        "format_size=12, timestamp='2025-01-16T00:00:00+00:00' WHERE book=1"
    )
    # Seed reading position for book 1
    con.execute(
        "INSERT INTO last_read_positions (book, format, user, device, cfi, epoch, pos_frac) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (1, "EPUB", "bdkl", "Kindle", "epubcfi(/6/4!/4/2)", 1700000000, 0.5),
    )
    # Seed virtual library preference
    con.execute(
        "INSERT INTO preferences (key, val) VALUES (?, ?)",
        ("virtual_libraries", json.dumps({"SciFi": "tags:Fic.SciFi"})),
    )
    con.commit()
    con.close()

    if with_files:
        b1_dir = lib_dir / "Frank Herbert" / "Dune (1)"
        b1_dir.mkdir(parents=True, exist_ok=True)
        (b1_dir / "Dune - Frank Herbert.epub").write_bytes(b"123456789012")  # 12 bytes
        (b1_dir / "Dune - Frank Herbert.pdf").write_bytes(
            b"0123456789abcdef"
        )  # 16 bytes
        b2_dir = lib_dir / "Ursula K. Le Guin" / "A Wizard of Earthsea (2)"
        b2_dir.mkdir(parents=True, exist_ok=True)
        (b2_dir / "A Wizard of Earthsea - Ursula K. Le Guin.epub").write_bytes(
            b"x" * 20
        )
        b3_dir = lib_dir / "William Gibson" / "Neuromancer (3)"
        b3_dir.mkdir(parents=True, exist_ok=True)
        (b3_dir / "Neuromancer - William Gibson.epub").write_bytes(b"y" * 10)
    return db_path


def _seed_annotations(db_path: Path) -> None:
    con = sqlite3.connect(db_path)
    annots = [
        (
            1,
            "EPUB",
            "local",
            "viewer",
            "2025-03-01T12:00:00+00:00",
            "a-late",
            "highlight",
            json.dumps(
                {
                    "type": "highlight",
                    "uuid": "a-late",
                    "spine_index": 5,
                    "start_cfi": "/4/2/10",
                    "highlighted_text": "Fear is the mind-killer.",
                    "notes": "Litany",
                    "style": {"kind": "color", "which": "yellow"},
                    "timestamp": "2025-03-01T12:00:00+00:00",
                }
            ),
        ),
        (
            1,
            "EPUB",
            "local",
            "viewer",
            "2025-03-02T12:00:00+00:00",
            "a-early",
            "highlight",
            json.dumps(
                {
                    "type": "highlight",
                    "uuid": "a-early",
                    "spine_index": 2,
                    "start_cfi": "/2/4/2",
                    "highlighted_text": "A beginning is the time.",
                    "style": {"kind": "color", "which": "green"},
                    "timestamp": "2025-03-02T12:00:00+00:00",
                }
            ),
        ),
        (
            1,
            "EPUB",
            "kobo",
            "reader2",
            "2025-03-03T12:00:00+00:00",
            "a-bm",
            "bookmark",
            json.dumps(
                {
                    "type": "bookmark",
                    "uuid": "a-bm",
                    "spine_index": 1,
                    "title": "Chapter 1",
                    "timestamp": "2025-03-03T12:00:00+00:00",
                }
            ),
        ),
    ]
    con.executemany(
        "INSERT INTO annotations (book, format, user_type, user, timestamp, annot_id, annot_type, annot_data) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        annots,
    )
    con.commit()
    con.close()


def _seed_fts_sidecar(db_path: Path) -> None:
    sidecar = db_path.parent / "full-text-search.db"
    con = sqlite3.connect(sidecar)
    con.executescript(
        """
        CREATE TABLE books_text (
            id INTEGER PRIMARY KEY,
            book INTEGER NOT NULL,
            format TEXT NOT NULL,
            format_size INTEGER NOT NULL DEFAULT 0,
            format_hash TEXT NOT NULL DEFAULT '',
            searchable_text TEXT NOT NULL DEFAULT '',
            text_size INTEGER NOT NULL DEFAULT 0,
            text_hash TEXT NOT NULL DEFAULT '',
            err_msg TEXT NOT NULL DEFAULT '',
            timestamp TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE dirtied_formats (
            id INTEGER PRIMARY KEY,
            book INTEGER NOT NULL,
            format TEXT NOT NULL
        );
        """
    )
    text_epub = "In the deep desert of Arrakis, the spice melange extends life and consciousness."
    text_pdf = "Appendix excerpt mentioning spice trade routes across the Imperium."
    con.execute(
        "INSERT INTO books_text (book, format, format_size, searchable_text, text_size) "
        "VALUES (?, ?, ?, ?, ?)",
        (1, "EPUB", 12, text_epub, len(text_epub)),
    )
    con.execute(
        "INSERT INTO books_text (book, format, format_size, searchable_text, text_size) "
        "VALUES (?, ?, ?, ?, ?)",
        (1, "PDF", 16, text_pdf, len(text_pdf)),
    )
    con.commit()
    con.close()


class TestSearchListParity(unittest.TestCase):
    def test_empty_json_read_modes_and_text_id_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root)
            for flags in (
                ["--search", "tags:Empty-Set"],
                ["--book", "--untagged"],
                ["--export-annotations"],
            ):
                for output in (None, root / "empty.json"):
                    with self.subTest(flags=flags, output=output):
                        if output:
                            output.write_text("stale\n", encoding="utf-8")
                        args = [*flags, "--db", str(db_path), "--format", "json"]
                        if output:
                            args.extend(("--output", str(output)))
                        rc, out, err = _run_cli(args)
                        self.assertEqual(rc, 0, err)
                        self.assertEqual(
                            output.read_text(encoding="utf-8") if output else out,
                            "[]\n",
                        )
                        if output:
                            self.assertEqual(out, "")
                        self.assertTrue(err.strip())
            output = root / "empty.ids"
            output.write_text("stale\n", encoding="utf-8")
            rc, _, err = _run_cli(
                [
                    "--search",
                    "tags:Empty-Set",
                    "--ids-only",
                    "--output",
                    str(output),
                    "--db",
                    str(db_path),
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertEqual(output.read_bytes(), b"")

    def test_id_default_descending_and_unsupported_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            base = ["--search", "", "--db", str(db_path), "--quiet"]
            rc, out, err = _run_cli([*base, "--ids-only", "--desc"])
            self.assertEqual(rc, 0, err)
            self.assertEqual(out.splitlines(), ["3", "2", "1"])
            for flags in (
                ["--ids-only", "--format", "csv"],
                ["--count", "--format", "md"],
                ["--format", "ai", "--fields", "id"],
            ):
                with self.subTest(flags=flags):
                    rc, _, err = _run_cli([*base, *flags])
                    self.assertEqual(rc, 2, err)
                    self.assertIn("ERROR:", err)

    def test_search_supports_engine_sort_fields_and_series_index_ties(self):
        from cquarry.write import WritableCalibreDB

        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            with WritableCalibreDB(db_path) as db:
                db.set_series(1, "Fixture", 2)
                db.set_series(2, "Fixture", 1)
                db.create_custom_column("priority", "Priority", "int")
                db.set_custom_column(1, "priority", 4)
                db.set_custom_column(2, "priority", 2)
            base = [
                "--search",
                "",
                "--restrict",
                "id:1 or id:2",
                "--ids-only",
                "--db",
                str(db_path),
            ]
            for ordering in (
                "authors,publisher,tags,size,pages,formats,languages,uuid,last_modified,cover,comments,identifiers",
                "series",
                "#priority",
            ):
                with self.subTest(ordering=ordering):
                    rc, out, err = _run_cli([*base, "--sort-by", ordering])
                    self.assertEqual(rc, 0, err)
                    if ordering in ("series", "#priority"):
                        self.assertEqual(out.splitlines(), ["2", "1"])

    def test_wings_counts_follow_sidebar_order_and_restriction(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            with contextlib.closing(sqlite3.connect(db_path)) as con, con:
                con.executemany(
                    "INSERT OR REPLACE INTO preferences (key, val) VALUES (?, ?)",
                    [
                        ("virtual_libraries", json.dumps({"A": "id:1", "Z": "id:2"})),
                        ("virt_libs_order", json.dumps(["Z", "A"])),
                    ],
                )
            base = [
                "--wings",
                "--db",
                str(db_path),
                "--format",
                "json",
                "--restrict",
                "id:1",
            ]
            rc, out, err = _run_cli(base)
            self.assertEqual(rc, 0, err)
            self.assertEqual(
                [row["name"] for row in json.loads(out)["wings"]], ["A", "Z"]
            )
            rc, out, err = _run_cli([*base, "--counts"])
            self.assertEqual(rc, 0, err)
            data = json.loads(out)
            self.assertEqual(
                [(row["name"], row["book_count"]) for row in data["wings"]],
                [("Z", 0), ("A", 1)],
            )
            self.assertEqual(data["total_books"], 1)

    def test_search_markdown_streams_sorted_detail(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            with contextlib.closing(sqlite3.connect(db_path)) as con, con:
                con.execute(
                    "INSERT INTO custom_columns (id,label,name,datatype,normalized) "
                    "VALUES (1,'flag','Flag','int',0)"
                )
                con.execute("CREATE TABLE custom_column_1 (book INT, value INT)")
                con.execute("INSERT INTO custom_column_1 VALUES (3, 42)")
                con.execute(
                    "UPDATE authors SET sort = 'Gibson, William' WHERE name = 'William Gibson'"
                )
                con.execute(
                    "INSERT INTO books_plugin_data (book, name, val) VALUES (3, 'fixture', 'value')"
                )
            with contextlib.chdir(tmp):
                rc, out, err = _run_cli(
                    [
                        "--search",
                        "",
                        "--db",
                        str(db_path),
                        "--format",
                        "md",
                        "--sort-by=-id",
                        "--show-custom",
                        "Flag",
                        "--plugin-data",
                        "fixture",
                        "--show-author-details",
                    ]
                )
            self.assertFalse((Path(tmp) / "search_results.md").exists())
            self.assertEqual(rc, 0, err)
            self.assertIn("<Flag: 42>", out)
            self.assertIn("<fixture: value>", out)
            self.assertIn("Gibson, William", out)
            self.assertLess(out.index("Neuromancer"), out.index("Dune"))

    def test_librarything_search_composes_with_only_that_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root)
            base = ["--db", str(db_path), "--outdir", str(root / "export")]
            rc, _, err = _run_cli([*base, "--exportlt", "--search", "tags:Fic.Fantasy"])
            self.assertEqual(rc, 0, err)
            with (root / "export" / "librarything_main.csv").open() as rows:
                self.assertEqual(
                    [row[0] for row in list(csv.reader(rows))[1:]],
                    ["A Wizard of Earthsea"],
                )
            for flags in (["--exportlt", "--stats"], ["--search", "", "--catalog"]):
                rc, _, err = _run_cli([*base, *flags])
                self.assertEqual(rc, 2)
                self.assertIn("mutually exclusive", err)

    def test_wing_and_saved_search_sweeps_remove_stale_generated_catalogs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root)
            with contextlib.closing(sqlite3.connect(db_path)) as con, con:
                con.execute(
                    "INSERT INTO preferences (key,val) VALUES ('saved_searches',?)",
                    (json.dumps({"SF": "tags:Fic.SciFi"}),),
                )
                con.execute(
                    "INSERT INTO books_plugin_data (book, name, val) VALUES (1, 'fixture', 'value')"
                )
            for flag, filename in (
                ("--all-wings", "SciFi_Library.txt"),
                ("--all-saved-searches", "SF_SavedSearch.txt"),
            ):
                with self.subTest(flag=flag):
                    outdir = root / flag.removeprefix("--")
                    args = [
                        flag,
                        "--db",
                        str(db_path),
                        "--outdir",
                        str(outdir),
                        "--plugin-data",
                        "fixture",
                    ]
                    rc, _, err = _run_cli(args)
                    self.assertEqual(rc, 0, err)
                    output = outdir / filename
                    self.assertIn(
                        "<fixture: value>", output.read_text(encoding="utf-8")
                    )
                    rc, out, err = _run_cli([*args, "--restrict", "tags:Fic.Fantasy"])
                    self.assertEqual(rc, 0, err)
                    self.assertFalse(output.exists())
                    self.assertIn("0 of 1", out)
                    output.write_text("Hand-written report", encoding="utf-8")
                    rc, out, err = _run_cli([*args, "--restrict", "tags:Fic.Fantasy"])
                    self.assertEqual(rc, 0, err)
                    self.assertEqual(
                        output.read_text(encoding="utf-8"), "Hand-written report"
                    )
                    self.assertIn("0 of 1", out)

    def test_restricted_reads_keep_book_filters_and_id_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            _seed_fts_sidecar(db_path)
            with contextlib.closing(sqlite3.connect(db_path)) as con, con:
                con.executemany(
                    "INSERT INTO conversion_options (book, format, data) VALUES (?, 'EPUB', X'01')",
                    [(1,), (2,), (3,)],
                )
                con.executemany(
                    "INSERT INTO last_read_positions (book,format,user,device,cfi,epoch,pos_frac) "
                    "VALUES (?, ?, ?, 'fixture', '', ?, 0.5)",
                    [
                        (1, "PDF", "other", 4),
                        (2, "EPUB", "fixture", 5),
                        (3, "EPUB", "fixture", 6),
                    ],
                )
            with (
                contextlib.closing(
                    sqlite3.connect(db_path.parent / "full-text-search.db")
                ) as con,
                con,
            ):
                con.execute("INSERT INTO books_text (book,format) VALUES (2, 'EPUB')")
            with CalibreDB(str(db_path)) as db:
                view = RestrictedView(db, {1, 2})
                self.assertEqual(
                    [row["id"] for row in view.list_books(ids=[2, 3, 1], sort="ids")],
                    [2, 1],
                )
                for method in (
                    view.get_conversion_profiles,
                    view.get_last_read_positions,
                    view.get_text_extractions,
                ):
                    self.assertEqual({row["book"] for row in method(1)}, {1})
                    self.assertEqual(method(3), [])
                self.assertEqual(
                    [
                        row["book"]
                        for row in view.get_last_read_positions(
                            fmt="epub", user="fixture", order_by="epoch", limit=1
                        )
                    ],
                    [2],
                )
                self.assertEqual(
                    view.get_last_read_positions(1, fmt="EPUB", user="fixture"), []
                )

    def test_empty_catalog_and_set_verb_inputs_report_correct_statuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            base = ["--db", str(db_path)]
            output = Path(tmp) / "catalog.txt"
            output.write_text("STALE: a previous catalog's full text\n")
            rc, _, err = _run_cli(
                [
                    *base,
                    "--catalog",
                    "--restrict",
                    "tags:NoBooks",
                    "--output",
                    str(output),
                ]
            )
            # #316: a 0-match catalog replaces a stale --output with the
            # empty (header-only) catalog, the #204/#265 stale-output rule.
            self.assertEqual(rc, 0, err)
            self.assertTrue(output.exists())
            self.assertNotIn("STALE", output.read_text())
            self.assertIn("Calibre Library Export", output.read_text())
            # The refused destination: the database itself.
            rc, _, err = _run_cli(
                [
                    *base,
                    "--catalog",
                    "--restrict",
                    "tags:NoBooks",
                    "--output",
                    str(db_path),
                ]
            )
            self.assertEqual(rc, 2, err)
            self.assertIn("ERROR:", err)
            for flags in (
                ["--from-search", ""],
                ["--ids", "1", "--batch-set-cover", ""],
            ):
                rc, _, err = _run_cli([*base, *flags])
                self.assertEqual(rc, 2, err)
                self.assertIn("ERROR:", err)

    def test_null_ratings_and_quiet_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            with contextlib.closing(sqlite3.connect(db_path)) as con, con:
                # Calibre's own ratings table, unlike the engine's, allows NULL.
                con.executescript(
                    """
                    CREATE TEMP TABLE kept AS SELECT id, rating FROM ratings;
                    DROP TABLE ratings;
                    CREATE TABLE ratings (id INTEGER PRIMARY KEY, rating INTEGER,
                        link TEXT NOT NULL DEFAULT '');
                    INSERT INTO ratings (id, rating)
                        SELECT id, NULLIF(rating, 8) FROM kept;
                    """
                )
            base = ["--db", str(db_path)]
            rc, out, err = _run_cli([*base, "--entities", "ratings"])
            self.assertEqual(rc, 0, err)
            self.assertIn("(unnamed)", out)
            for flag, data, framing in (
                ("--wings", "SciFi:", "Virtual Libraries"),
                ("--identifierless", "Neuromancer", "book(s) without identifiers"),
                ("--format-stats", "EPUB", "TOTAL"),
            ):
                with self.subTest(flag=flag):
                    rc, out, err = _run_cli([*base, flag, "--quiet"])
                    self.assertEqual(rc, 0, err)
                    self.assertIn(data, out)
                    self.assertNotIn(framing, out)

    def test_mixed_sort_directions_override_desc_on_ties(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            with contextlib.closing(sqlite3.connect(db_path)) as con, con:
                con.execute(
                    "UPDATE books_ratings_link SET rating = "
                    "(SELECT rating FROM books_ratings_link WHERE book = 2) "
                    "WHERE book = 3"
                )
            rc, out, err = _run_cli(
                [
                    "--search",
                    "",
                    "--sort-by=-rating,+id",
                    "--desc",
                    "--ids-only",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertEqual(json.loads(out), [1, 2, 3])

    def test_search_exact_language_and_literal_identifier_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            with contextlib.closing(sqlite3.connect(db_path)) as con, con:
                con.execute("INSERT INTO languages (id, lang_code) VALUES (1, 'jpn')")
                con.execute(
                    "INSERT INTO books_languages_link (book, lang_code, item_order) "
                    "VALUES (1, 1, 0)"
                )
                con.executemany(
                    "INSERT INTO identifiers (book, type, val) VALUES (?, 'custom', ?)",
                    [(1, "true"), (2, "false"), (3, "other")],
                )
            cases = {
                "languages:=ja": [1],
                "identifiers:custom:=true": [1],
                "identifiers:custom:=false": [2],
                "identifiers:custom:true": [1, 2, 3],
            }
            for query, expected in cases.items():
                with self.subTest(query=query):
                    rc, out, err = _run_cli(
                        [
                            "--search",
                            query,
                            "--ids-only",
                            "--format",
                            "json",
                            "--db",
                            str(db_path),
                            "--quiet",
                        ]
                    )
                    self.assertEqual(rc, 0, err)
                    self.assertEqual(json.loads(out), expected)

    def test_calibre_9_21_search_shapes(self):
        # Issue #238: three shapes a probe against a stale cquarry 1.29
        # once reported as divergences from Calibre 9.21. Each is pinned
        # to what calibredb 9.21 itself answers (verified live
        # 2026-12-18 on a scratch calibredb library; the CLI and calibredb
        # agreed on every probed shape): a bare ``=`` before a boolean-
        # literal identifier value matches nothing (``:=`` is the literal
        # match), an inline case group in a quoted regex sees the original
        # case, and ``~.`` is the regex for "any character", so it matches
        # every titled book rather than being a special case.
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            with contextlib.closing(sqlite3.connect(db_path)) as con, con:
                con.execute("UPDATE books SET title = 'beta reader' WHERE id = 1")
                con.execute("UPDATE books SET title = 'Beta Reader' WHERE id = 2")
                con.execute("UPDATE books SET title = 'Gamma' WHERE id = 3")
                con.executemany(
                    "INSERT INTO identifiers (book, type, val) VALUES (?, 'custom', ?)",
                    [(1, "true"), (2, "false"), (3, "other")],
                )
            cases = {
                "identifiers:custom:=true": [1],
                "identifiers:custom=true": [],
                'title:"~(?-i:beta)"': [1],
                'title:"~(?-i:Beta)"': [2],
                "title:~.": [1, 2, 3],
            }
            for query, expected in cases.items():
                with self.subTest(query=query):
                    rc, out, err = _run_cli(
                        [
                            "--search",
                            query,
                            "--ids-only",
                            "--format",
                            "json",
                            "--db",
                            str(db_path),
                            "--quiet",
                        ]
                    )
                    self.assertEqual(rc, 0, err)
                    self.assertEqual(json.loads(out), expected)

    def test_sort_desc_limit_offset_and_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            rc, out, err = _run_cli(
                [
                    "--search",
                    "",
                    "--sort-by",
                    "rating",
                    "--desc",
                    "--offset",
                    "1",
                    "--limit",
                    "1",
                    "--fields",
                    "id,title,rating",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            rows = json.loads(out)
            self.assertEqual(len(rows), 1)
            self.assertEqual(
                rows[0], {"id": 2, "title": "A Wizard of Earthsea", "rating": 4.0}
            )

            # CSV field projection
            rc, out, err = _run_cli(
                [
                    "--search",
                    "tags:Fic.SciFi",
                    "--sort-by",
                    "id",
                    "--fields",
                    "id,title",
                    "--format",
                    "csv",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            parsed = list(csv.DictReader(io.StringIO(out)))
            self.assertEqual(
                parsed,
                [
                    {"id": "1", "title": "Dune"},
                    {"id": "3", "title": "Neuromancer"},
                ],
            )

            # Plain text field projection
            rc, out, err = _run_cli(
                [
                    "--search",
                    "id:1",
                    "--fields",
                    "id,title",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertIn("id=1 | title=Dune", out)

    def test_count_ids_only_and_validation_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            rc, out, err = _run_cli(
                ["--search", "tags:Fic.SciFi", "--count", "--db", str(db_path)]
            )
            self.assertEqual(rc, 0, err)
            self.assertEqual(out.strip(), "2")

            rc, out, err = _run_cli(
                [
                    "--search",
                    "tags:Fic.SciFi",
                    "--count",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertEqual(json.loads(out), {"query": "tags:Fic.SciFi", "count": 2})

            rc, out, err = _run_cli(
                [
                    "--search",
                    "tags:Fic.SciFi",
                    "--ids-only",
                    "--desc",
                    "--db",
                    str(db_path),
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertEqual(out.splitlines(), ["3", "1"])

            rc, out, err = _run_cli(
                [
                    "--restrict",
                    "tags:Fic.SciFi",
                    "--search",
                    "",
                    "--ids-only",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertEqual(json.loads(out), [1, 3])

            # Mutual exclusivity / bad sort / bad field -> exit 2
            for bad_args in (
                ["--search", "", "--count", "--ids-only"],
                ["--search", "", "--sort-by", "no_such_field"],
                ["--search", "", "--fields", "id,bogus"],
                ["--search", "", "--limit", "-1"],
            ):
                rc, _, err = _run_cli([*bad_args, "--db", str(db_path)])
                self.assertEqual(rc, 2, bad_args)


class TestFacetsAndCategories(unittest.TestCase):
    def test_facets_text_json_csv_and_restrict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root)

            # Bare --facets JSON narrowed with --facet-fields
            rc, out, err = _run_cli(
                [
                    "--facets",
                    "--facet-fields",
                    "tags,authors",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            data = json.loads(out)
            self.assertEqual(data["matched_books"], 3)
            self.assertIn("tags", data["facets"])
            self.assertIn("authors", data["facets"])
            tag_counts = {row["value"]: row["count"] for row in data["facets"]["tags"]}
            self.assertEqual(tag_counts["Fic.SciFi"], 2)

            # Scoped via --restrict and exported as CSV
            csv_out = root / "facets.csv"
            rc, _, err = _run_cli(
                [
                    "--restrict",
                    "tags:Fic.SciFi",
                    "--facets",
                    "--facet-fields",
                    "authors",
                    "--format",
                    "csv",
                    "--output",
                    str(csv_out),
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            with csv_out.open(encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            authors = {r["value"] for r in rows}
            self.assertEqual(authors, {"Frank Herbert", "William Gibson"})

            # Plain text with query
            rc, out, err = _run_cli(
                ["--facets", "tags:Fic.Fantasy", "--db", str(db_path)]
            )
            self.assertEqual(rc, 0, err)
            self.assertIn("1 books", out)

    def test_categories_sort_modes_and_restrict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root)

            rc, out, err = _run_cli(
                [
                    "--categories",
                    "--category-sort",
                    "popularity",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            data = json.loads(out)
            self.assertIn("tags", data)
            self.assertGreaterEqual(data["tags"][0]["count"], data["tags"][-1]["count"])

            # Sort by rating + --restrict
            rc, out, err = _run_cli(
                [
                    "--restrict",
                    "tags:Fic.SciFi",
                    "--categories",
                    "--category-sort",
                    "rating",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            data = json.loads(out)
            author_names = [n["name"] for n in data["authors"]]
            self.assertEqual(author_names, ["Frank Herbert", "William Gibson"])

            # CSV export
            csv_out = root / "cats.csv"
            rc, _, err = _run_cli(
                [
                    "--categories",
                    "--format",
                    "csv",
                    "--output",
                    str(csv_out),
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertTrue(csv_out.is_file())


class TestDataFilesAndTrashLifecycle(unittest.TestCase):
    def test_data_file_conflicts_emit_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root, with_files=True)
            source = root / "attachment.txt"
            source.write_text("fixture", encoding="utf-8")
            common = [
                "run",
                "data-files",
                "--db",
                str(db_path),
                "--book",
                "1",
                "--apply",
                "--format",
                "json",
            ]
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                self.assertEqual(_run_cli([*common, "--add", str(source)])[0], 0)
                for args, action in (
                    (["--add", str(source)], "add"),
                    (["--rename", "missing.txt", "renamed.txt"], "rename"),
                ):
                    with self.subTest(action=action):
                        rc, out, _ = _run_cli([*common, *args])
                        self.assertEqual(rc, 1)
                        payload = json.loads(out)
                        self.assertEqual(payload["plan"]["action"], action)
                        self.assertEqual(payload["result"], "failed")
                        self.assertTrue(payload["detail"])

    def test_get_streams_outside_the_library_and_auto_rename_preserves_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root, with_files=True)
            source = root / "attachment.bin"
            data = bytes(range(256)) * 500
            source.write_bytes(data)
            base = [
                "run",
                "data-files",
                "--db",
                str(db_path),
                "--book",
                "1",
                "--format",
                "json",
            ]
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                self.assertEqual(
                    _run_cli([*base, "--add", str(source), "--apply"])[0], 0
                )
                source.write_bytes(b"other")
                rc, out, err = _run_cli(
                    [*base, "--add", str(source), "--auto-rename", "--apply"]
                )
            self.assertEqual(rc, 0, err)
            self.assertEqual(
                json.loads(out)["relpath"], "merge conflict/attachment.bin"
            )

            before = db_path.read_bytes()
            args = [*base, "--get", "attachment.bin", "--output"]
            inside = db_path.parent / "forbidden.bin"
            self.assertEqual(_run_cli([*args, str(inside)])[0], 2)
            self.assertFalse(inside.exists())
            output = root / "copies" / "result.bin"
            with mock.patch("cquarry.write.WritableCalibreDB") as writer:
                rc, out, err = _run_cli([*args, str(output)])
                writer.assert_not_called()
            self.assertEqual(rc, 0, err)
            self.assertEqual(output.read_bytes(), data)
            self.assertEqual(_run_cli([*args, str(output)])[0], 2)
            rc, _, err = _run_cli(
                [
                    *base,
                    "--get",
                    "merge conflict/attachment.bin",
                    "--output",
                    str(output),
                    "--replace",
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertEqual(output.read_bytes(), b"other")
            self.assertEqual(db_path.read_bytes(), before)

            race = root / "copies" / "concurrent.bin"
            original_copy = CalibreDB.copy_data_file_to

            def concurrent_copy(db, *args, **kwargs):
                result = original_copy(db, *args, **kwargs)
                race.write_bytes(b"other exporter won")
                return result

            with mock.patch.object(CalibreDB, "copy_data_file_to", new=concurrent_copy):
                self.assertEqual(_run_cli([*args, str(race)])[0], 2)
            self.assertEqual(race.read_bytes(), b"other exporter won")
            self.assertFalse(list(race.parent.glob(".cquarry-*.tmp")))

    def test_run_data_files_lifecycle_and_book_surface(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root, with_files=True)
            src_file = root / "map.txt"
            src_file.write_text("Arrakis map notes", encoding="utf-8")

            # Missing --book exits 2
            rc, _, err = _run_cli(["run", "data-files", "--db", str(db_path)])
            self.assertEqual(rc, 2)

            # Empty list
            rc, out, err = _run_cli(
                [
                    "run",
                    "data-files",
                    "--book",
                    "1",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertEqual(json.loads(out)["data_files"], [])

            # Add dry run does not write
            rc, out, err = _run_cli(
                [
                    "run",
                    "data-files",
                    "--book",
                    "1",
                    "--add",
                    str(src_file),
                    "--relpath",
                    "maps/arrakis.txt",
                    "--db",
                    str(db_path),
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertIn("Dry run", out)
            book_data = db_path.parent / "Frank Herbert" / "Dune (1)" / "data"
            self.assertFalse(book_data.exists())

            # Add --apply writes file (no backup-dir required, closed-Calibre checked)
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, out, err = _run_cli(
                    [
                        "run",
                        "data-files",
                        "--book",
                        "1",
                        "--add",
                        str(src_file),
                        "--relpath",
                        "maps/arrakis.txt",
                        "--apply",
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 0, err)
            self.assertTrue((book_data / "maps" / "arrakis.txt").is_file())

            # Conflict without --replace fails exit 1; with --replace succeeds
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, _, _ = _run_cli(
                    [
                        "run",
                        "data-files",
                        "--book",
                        "1",
                        "--add",
                        str(src_file),
                        "--relpath",
                        "maps/arrakis.txt",
                        "--apply",
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 1)

            # Unsafe traversal relpath refused exit 2
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, _, _ = _run_cli(
                    [
                        "run",
                        "data-files",
                        "--book",
                        "1",
                        "--add",
                        str(src_file),
                        "--relpath",
                        "../escape.txt",
                        "--apply",
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 2)

            # --book 1 --format json surfaces data_files
            rc, out, err = _run_cli(
                ["--book", "1", "--format", "json", "--db", str(db_path), "--quiet"]
            )
            self.assertEqual(rc, 0, err)
            dossier = json.loads(out)[0]
            self.assertEqual(
                [d["relpath"] for d in dossier["data_files"]],
                ["maps/arrakis.txt"],
            )

            # Rename --apply
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, _, err = _run_cli(
                    [
                        "run",
                        "data-files",
                        "--book",
                        "1",
                        "--rename",
                        "maps/arrakis.txt",
                        "maps/dune.txt",
                        "--apply",
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 0, err)
            self.assertTrue((book_data / "maps" / "dune.txt").is_file())

            # Remove --apply
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, _, err = _run_cli(
                    [
                        "run",
                        "data-files",
                        "--book",
                        "1",
                        "--remove",
                        "maps/dune.txt",
                        "--apply",
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 0, err)
            self.assertFalse((book_data / "maps" / "dune.txt").exists())

    def test_run_trash_restore_book_format_and_selective_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root, with_files=True)
            backup_dir = root / "backups"
            backup_dir.mkdir()

            # Stage a trashed book (id 99) with valid metadata.opf + epub
            trash_book = db_path.parent / ".caltrash" / "b" / "99"
            trash_book.mkdir(parents=True)
            (trash_book / "metadata.opf").write_text(
                '<?xml version="1.0" encoding="utf-8"?>'
                '<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="uuid_id" version="2.0">'
                '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">'
                '<dc:identifier opf:scheme="uuid" id="uuid_id">99999999-9999-9999-9999-999999999999</dc:identifier>'
                "<dc:title>Restored Chronicle</dc:title>"
                '<dc:creator opf:role="aut">Jane Doe</dc:creator>'
                "<dc:subject>Fic.SciFi</dc:subject>"
                "</metadata></package>",
                encoding="utf-8",
            )
            (trash_book / "Restored Chronicle - Jane Doe.epub").write_bytes(b"epubdata")

            # Stage a trashed format for book 3 (MOBI) and another trashed entry to selectively delete (id 88)
            trash_fmt = db_path.parent / ".caltrash" / "f" / "3"
            trash_fmt.mkdir(parents=True)
            (trash_fmt / "mobi").write_bytes(b"mobidata")
            (trash_fmt / "metadata.json").write_text("{}", encoding="utf-8")

            trash_del = db_path.parent / ".caltrash" / "b" / "88"
            trash_del.mkdir(parents=True)
            (trash_del / "orphan.epub").write_bytes(b"gone")

            # Restore --apply WITHOUT --backup-dir exits 2
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, _, err = _run_cli(
                    ["run", "trash", "--restore", "99", "--apply", "--db", str(db_path)]
                )
            self.assertEqual(rc, 2)
            self.assertIn("--backup-dir", err)

            # Dry run restore lists plan without modifying DB
            rc, out, err = _run_cli(
                [
                    "run",
                    "trash",
                    "--restore",
                    "99",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertEqual(
                json.loads(out)["plan"]["items"][0]["action"], "restore_book"
            )

            # Restore book 99 --apply --backup-dir
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, out, err = _run_cli(
                    [
                        "run",
                        "trash",
                        "--restore",
                        "99",
                        "--apply",
                        "--backup-dir",
                        str(backup_dir),
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 0, err)
            with CalibreDB(str(db_path)) as db:
                restored = db.get_book(99)
                self.assertIsNotNone(restored)
                self.assertEqual(restored["title"], "Restored Chronicle")
                self.assertIn("EPUB", restored["formats"])

            # Restore format MOBI on book 3 --apply --backup-dir
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, out, err = _run_cli(
                    [
                        "run",
                        "trash",
                        "--restore",
                        "3",
                        "--formats",
                        "MOBI",
                        "--apply",
                        "--backup-dir",
                        str(backup_dir),
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 0, err)
            with CalibreDB(str(db_path)) as db:
                self.assertIn("MOBI", db.get_book(3)["formats"])

            # Selective --delete 88 (pure filesystem, no --backup-dir)
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, out, err = _run_cli(
                    ["run", "trash", "--delete", "88", "--apply", "--db", str(db_path)]
                )
            self.assertEqual(rc, 0, err)
            self.assertFalse(trash_del.exists())


class TestVirtualLibraryCrud(unittest.TestCase):
    def test_vl_add_rename_delete_and_rails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root)
            backup_dir = root / "backups"
            backup_dir.mkdir()

            # Dry run leaves preferences untouched
            rc, out, err = _run_cli(
                ["--vl-add", "Fantasy", "tags:Fic.Fantasy", "--db", str(db_path)]
            )
            self.assertEqual(rc, 0, err)
            with CalibreDB(str(db_path)) as db:
                self.assertNotIn("Fantasy", db.get_virtual_libraries())

            # Apply adds VL
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, _, err = _run_cli(
                    [
                        "--vl-add",
                        "Fantasy",
                        "tags:Fic.Fantasy",
                        "--apply",
                        "--backup-dir",
                        str(backup_dir),
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 0, err)
            with CalibreDB(str(db_path)) as db:
                self.assertEqual(
                    db.get_virtual_libraries()["Fantasy"], "tags:Fic.Fantasy"
                )

            # Rename refuses colliding target (exit 1 at apply, matching saved-search-rename)
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, _, _ = _run_cli(
                    [
                        "--vl-rename",
                        "Fantasy",
                        "SciFi",
                        "--apply",
                        "--backup-dir",
                        str(backup_dir),
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 1)

            # Rename to fresh name succeeds
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, _, err = _run_cli(
                    [
                        "--vl-rename",
                        "Fantasy",
                        "Mythic",
                        "--apply",
                        "--backup-dir",
                        str(backup_dir),
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 0, err)
            with CalibreDB(str(db_path)) as db:
                vls = db.get_virtual_libraries()
                self.assertNotIn("Fantasy", vls)
                self.assertEqual(vls["Mythic"], "tags:Fic.Fantasy")

            # Delete removes VL
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, _, err = _run_cli(
                    [
                        "--vl-delete",
                        "Mythic",
                        "--apply",
                        "--backup-dir",
                        str(backup_dir),
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 0, err)
            with CalibreDB(str(db_path)) as db:
                self.assertNotIn("Mythic", db.get_virtual_libraries())

            # Mixing with book write verb refused (exit 2)
            rc, _, _ = _run_cli(
                [
                    "--vl-add",
                    "Bad",
                    "tags:x",
                    "--set-title",
                    "1",
                    "Nope",
                    "--db",
                    str(db_path),
                ]
            )
            self.assertEqual(rc, 2)

            # The migrated wrapper (issue #186 slice D): a bad expression
            # fails the DRY RUN at the door (exit 1, the parser's cause,
            # no traceback), the apply revalidates against the candidate
            # table, and --vl-replace overwrites an existing name.
            rc, _, err = _run_cli(
                ["--vl-add", "Broken", "title:((((", "--db", str(db_path)]
            )
            self.assertEqual(rc, 1)
            self.assertIn("does not compile", err)
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, _, err = _run_cli(
                    [
                        "--vl-add",
                        "Fantasy",
                        "tags:drill",
                        "--apply",
                        "--backup-dir",
                        str(backup_dir),
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 0, err)
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, _, err = _run_cli(
                    [
                        "--vl-add",
                        "Fantasy",
                        "title:x",
                        "--apply",
                        "--backup-dir",
                        str(backup_dir),
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 1)
            self.assertIn("already exists", err)
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, _, err = _run_cli(
                    [
                        "--vl-add",
                        "Fantasy",
                        "title:x",
                        "--vl-replace",
                        "--apply",
                        "--backup-dir",
                        str(backup_dir),
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 0, err)
            with CalibreDB(str(db_path)) as db:
                self.assertEqual(db.get_virtual_libraries()["Fantasy"], "title:x")
            rc, _, err = _run_cli(["--vl-replace", "--db", str(db_path)])
            self.assertEqual(rc, 2)
            self.assertIn("modifier of --vl-add", err)


class TestAnnotationsAndFtsDeepening(unittest.TestCase):
    def test_fts_snippet_preserves_offsets_after_compatibility_expansion(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            _seed_fts_sidecar(db_path)
            text = "ﬃ" * 100 + " marker"
            with (
                contextlib.closing(
                    sqlite3.connect(db_path.parent / "full-text-search.db")
                ) as con,
                con,
            ):
                con.execute(
                    "UPDATE books_text SET searchable_text=? WHERE format='EPUB'",
                    (text,),
                )
            rc, out, err = _run_cli(
                [
                    "--fts",
                    "marker",
                    "--snippets",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertIn("marker", json.loads(out)[0]["snippets"]["EPUB"])

    def test_annotations_filtering_cfi_sort_and_markdown_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            _seed_annotations(db_path)

            # CFI sort orders spine_index 2 before spine_index 5
            rc, out, err = _run_cli(
                [
                    "--export-annotations",
                    "--id",
                    "1",
                    "--user",
                    "local:viewer",
                    "--kind",
                    "highlight",
                    "--sort-by-cfi",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            data = json.loads(out)
            ids = [a["annot_id"] for a in data[0]["annotations"]]
            self.assertEqual(ids, ["a-early", "a-late"])

            # Style filter (color name) narrows to yellow highlight only
            rc, out, err = _run_cli(
                [
                    "--export-annotations",
                    "--style",
                    "yellow",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            data = json.loads(out)
            self.assertEqual(
                [a["annot_id"] for a in data[0]["annotations"]], ["a-late"]
            )

            # Markdown and plain text export
            rc, md_out, err = _run_cli(
                [
                    "--export-annotations",
                    "--id",
                    "1",
                    "--user",
                    "local:viewer",
                    "--format",
                    "md",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertIn("Fear is the mind-killer.", md_out)

            rc, txt_out, err = _run_cli(
                [
                    "--export-annotations",
                    "--id",
                    "1",
                    "--kind",
                    "highlight",
                    "--format",
                    "text",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertIn("Fear is the mind-killer.", txt_out)

            for fmt in ("md", "text"):
                rc, rendered, err = _run_cli(
                    [
                        "--export-annotations",
                        "--id",
                        "1",
                        "--sort-by-cfi",
                        "--format",
                        fmt,
                        "--db",
                        str(db_path),
                    ]
                )
                self.assertEqual(rc, 0, err)
                self.assertLess(
                    rendered.index("A beginning is the time."),
                    rendered.index("Fear is the mind-killer."),
                )

    def test_fts_fmt_filter_and_snippets(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            _seed_fts_sidecar(db_path)

            rc, out, err = _run_cli(
                [
                    "--fts",
                    "spice",
                    "--fmt",
                    "EPUB",
                    "--snippets",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            rows = json.loads(out)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["formats"], ["EPUB"])
            self.assertIn("spice melange", rows[0]["snippets"]["EPUB"])

            # Plain text with snippets
            rc, out, err = _run_cli(
                [
                    "--fts",
                    "spice",
                    "--fmt",
                    "PDF",
                    "--snippets",
                    "--db",
                    str(db_path),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertIn("[PDF]", out)
            self.assertIn("spice trade routes", out)


class TestUniformReadModeJson(unittest.TestCase):
    def test_all_newly_json_capable_modes_emit_valid_json_stdout_and_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root)
            _seed_fts_sidecar(db_path)

            cases = [
                ["--stats"],
                ["--format-stats"],
                ["--tags"],
                ["--series"],
                ["--wings"],
                ["--entities", "authors"],
                ["--reading-progress"],
                ["--columns"],
                ["--info"],
                ["--trash"],
                ["--identifierless"],
                ["--fts-status"],
                ["--analytics", "author"],
                ["--analytics", "pace", "--pace-granularity", "year"],
                ["--analytics", "tags"],
                ["--analytics", "genres"],
                ["--analytics", "overlap"],
                ["--analytics", "reading"],
            ]
            for idx, flags in enumerate(cases):
                with self.subTest(flags=flags):
                    rc, out, err = _run_cli(
                        [*flags, "--format", "json", "--db", str(db_path), "--quiet"]
                    )
                    self.assertEqual(rc, 0, f"{flags}: {err}")
                    parsed = json.loads(out)
                    self.assertIsNotNone(parsed)

                    target = root / f"mode_{idx}.json"
                    rc, _, err = _run_cli(
                        [
                            *flags,
                            "--format",
                            "json",
                            "--output",
                            str(target),
                            "--db",
                            str(db_path),
                            "--quiet",
                        ]
                    )
                    self.assertEqual(rc, 0, f"{flags} --output: {err}")
                    self.assertEqual(
                        json.loads(target.read_text(encoding="utf-8")), parsed
                    )


class TestDriftVerificationRemoveEntityAndOriginals(unittest.TestCase):
    def test_diagnostics_only_sidecars_never_count_as_opf_drift(self):
        # #334's scope line: the engine's `unrecognized` diagnostics row
        # stays in detail --opf and the restore report; the audit lane
        # (and the --health count over it) drops it, so a sidecar that
        # MATCHES the database but carries an unconsumed tag (a
        # contributor, a translator creator) is not a finding.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root / "diag", with_files=True)
            b1_dir = db_path.parent / "Frank Herbert" / "Dune (1)"
            (b1_dir / "metadata.opf").write_text(
                '<?xml version="1.0" encoding="utf-8"?>'
                '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" '
                'xmlns:opf="http://www.idpf.org/2007/opf">'
                '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                "<dc:title>Dune</dc:title>"
                "<dc:creator>Frank Herbert</dc:creator>"
                "<dc:publisher>Chilton</dc:publisher>"
                "<dc:contributor>Someone</dc:contributor>"
                '<dc:creator opf:role="trl">Translator</dc:creator>'
                "</metadata></package>",
                encoding="utf-8",
            )
            rc, out, err = _run_cli(
                ["--health", "--format", "json", "--db", str(db_path), "--quiet"]
            )
            self.assertEqual(rc, 0, err)
            health = json.loads(out)
            self.assertEqual(
                health["opf_drift"], 0, "diagnostics-only sidecars counted as drift"
            )

    def test_opf_drift_format_size_drift_and_page_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # First verify synthetic metadata-only DB produces ZERO false positives
            synth_db = _make_library(root / "synth", with_files=False)
            rc, out, err = _run_cli(
                ["--health", "--format", "json", "--db", str(synth_db), "--quiet"]
            )
            self.assertEqual(rc, 0, err)
            health = json.loads(out)
            self.assertEqual(health["opf_drift"], 0)
            self.assertEqual(health["format_size_drift"], 0)

            # Now seed a real on-disk library with drifted OPF + drifted EPUB size
            db_path = _make_library(root / "real", with_files=True)
            b1_dir = db_path.parent / "Frank Herbert" / "Dune (1)"
            # Mutate EPUB size on disk (DB says 12 bytes, disk now has 25 bytes)
            (b1_dir / "Dune - Frank Herbert.epub").write_bytes(b"a" * 25)
            # Write stale metadata.opf whose title differs from DB ("Old Dune")
            (b1_dir / "metadata.opf").write_text(
                '<?xml version="1.0" encoding="utf-8"?>'
                '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
                '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                "<dc:title>Old Dune</dc:title>"
                "<dc:creator>Frank Herbert</dc:creator>"
                "</metadata></package>",
                encoding="utf-8",
            )

            # --book 1 --format json exposes opf_drift, format_verification, page_metadata
            rc, out, err = _run_cli(
                ["--book", "1", "--format", "json", "--db", str(db_path), "--quiet"]
            )
            self.assertEqual(rc, 0, err)
            dossier = json.loads(out)[0]
            self.assertEqual(dossier["page_metadata"]["pages"], 412)
            drift_fields = {d["field"] for d in dossier["opf_drift"]}
            self.assertIn("title", drift_fields)
            self.assertFalse(dossier["format_verification"]["EPUB"]["size_matches"])
            self.assertEqual(dossier["format_verification"]["EPUB"]["disk_size"], 25)
            self.assertTrue(dossier["format_verification"]["EPUB"]["sha256"])
            self.assertTrue(dossier["format_verification"]["PDF"]["size_matches"])

            # Plain text --book 1 renders page metadata, OPF drift, and size drift
            rc, txt_out, err = _run_cli(["--book", "1", "--db", str(db_path)])
            self.assertEqual(rc, 0, err)
            self.assertIn("Page metadata:", txt_out)
            self.assertIn("OPF drift", txt_out)
            self.assertIn("size drift", txt_out)

            # --health --format json & --audit surface both drifts
            rc, out, err = _run_cli(
                ["--health", "--format", "json", "--db", str(db_path), "--quiet"]
            )
            self.assertEqual(rc, 0, err)
            health = json.loads(out)
            self.assertEqual(health["opf_drift"], 1)
            self.assertEqual(health["format_size_drift"], 1)

            rc, health_text, err = _run_cli(
                ["--health", "--fail-on-findings", "--db", str(db_path)]
            )
            self.assertEqual(rc, 1, err)
            self.assertRegex(health_text, r"OPF drift\s*:\s*1")
            self.assertRegex(health_text, r"Format size drift\s*:\s*1")
            audit_csv = root / "audit.csv"
            rc, audit_text, err = _run_cli(
                ["--audit", "--output", str(audit_csv), "--db", str(db_path)]
            )
            self.assertEqual(rc, 0, err)
            self.assertIn("opf_drift [title", audit_text)
            self.assertIn("format_size_drift [EPUB", audit_text)
            with audit_csv.open(encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            types = {r["issue_type"] for r in rows}
            self.assertIn("opf_drift", types)
            self.assertIn("format_size_drift", types)

    def test_remove_entity_cli_and_plangate(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, out, err = _run_cli(
                    ["--remove-entity", "tags", "ObsoleteTag", "--db", str(db_path)]
                )
            self.assertEqual(rc, 0, err)
            with CalibreDB(str(db_path)) as db:
                self.assertNotIn("ObsoleteTag", db.get_all_tags())
                self.assertNotIn("ObsoleteTag", db.get_book(1)["tags"])
                self.assertNotIn("ObsoleteTag", db.get_book(2)["tags"])

            # PlanGate exposes plan_remove_entity returning a (label, fn) WriteAction
            label, fn = _PLAN_GATE.plan_remove_entity("tags", "Fic.SciFi")
            self.assertIn("remove", label.lower())
            self.assertTrue(callable(fn))

    def test_polish_save_and_restore_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root, with_files=True)
            backup_dir = root / "backups"
            backup_dir.mkdir()
            b1_dir = db_path.parent / "Frank Herbert" / "Dune (1)"
            epub_path = b1_dir / "Dune - Frank Herbert.epub"

            # Dry run --save-original appears in plan
            rc, out, err = _run_cli(
                [
                    "run",
                    "polish",
                    "--ids",
                    "1",
                    "--polish-ops",
                    "smarten",
                    "--save-original",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                ]
            )
            self.assertEqual(rc, 0, err)
            plan = json.loads(out)["plan"][0]
            self.assertTrue(plan["save_original"])

            # Apply --save-original snapshots ORIGINAL_EPUB before mocked polish edits EPUB
            def _fake_polish(cmd, **_kwargs):
                Path(cmd[-1]).write_bytes(b"POLISHED-EPUB-BYTES")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with (
                mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
                mock.patch(
                    "cquarry_cli.integrate.shutil.which",
                    return_value="/usr/bin/ebook-polish",
                ),
                mock.patch(
                    "cquarry_cli.integrate.subprocess.run", side_effect=_fake_polish
                ),
            ):
                rc, _, err = _run_cli(
                    [
                        "run",
                        "polish",
                        "--ids",
                        "1",
                        "--polish-ops",
                        "smarten",
                        "--save-original",
                        "--apply",
                        "--backup-dir",
                        str(backup_dir),
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 0, err)
            self.assertEqual(epub_path.read_bytes(), b"POLISHED-EPUB-BYTES")
            self.assertTrue((b1_dir / "Dune - Frank Herbert.original_epub").is_file())
            self.assertEqual(
                (b1_dir / "Dune - Frank Herbert.original_epub").read_bytes(),
                b"123456789012",
            )

            # Now --restore-original restores the original bytes over the polished EPUB
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc, _, err = _run_cli(
                    [
                        "run",
                        "polish",
                        "--ids",
                        "1",
                        "--restore-original",
                        "--apply",
                        "--backup-dir",
                        str(backup_dir),
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 0, err)
            self.assertEqual(epub_path.read_bytes(), b"123456789012")
            self.assertFalse((b1_dir / "Dune - Frank Herbert.original_epub").exists())

    def test_convert_save_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root, with_files=True)
            backup_dir = root / "backups"
            backup_dir.mkdir()
            b2_dir = db_path.parent / "Ursula K. Le Guin" / "A Wizard of Earthsea (2)"

            # Dry run includes save_original
            rc, out, err = _run_cli(
                [
                    "run",
                    "convert",
                    "--ids",
                    "2",
                    "--to",
                    "AZW3",
                    "--save-original",
                    "--format",
                    "json",
                    "--db",
                    str(db_path),
                ]
            )
            self.assertEqual(rc, 0, err)
            self.assertTrue(json.loads(out)["plan"][0]["save_original"])

            def _fake_convert(cmd, **_kwargs):
                Path(cmd[2]).write_bytes(b"AZW3-CONTENT")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with (
                mock.patch("cquarry_cli.guards.calibre_running", return_value=False),
                mock.patch(
                    "cquarry_cli.integrate.shutil.which",
                    return_value="/usr/bin/ebook-convert",
                ),
                mock.patch(
                    "cquarry_cli.integrate.subprocess.run", side_effect=_fake_convert
                ),
            ):
                rc, _, err = _run_cli(
                    [
                        "run",
                        "convert",
                        "--ids",
                        "2",
                        "--to",
                        "AZW3",
                        "--save-original",
                        "--apply",
                        "--backup-dir",
                        str(backup_dir),
                        "--db",
                        str(db_path),
                    ]
                )
            self.assertEqual(rc, 0, err)
            self.assertTrue(
                (
                    b2_dir / "A Wizard of Earthsea - Ursula K. Le Guin.original_epub"
                ).is_file()
            )
            with CalibreDB(str(db_path)) as db:
                fmts = db.get_book(2)["formats"]
                self.assertIn("AZW3", fmts)
                self.assertIn("ORIGINAL_EPUB", fmts)


class TestOpfDriftBulkPath(unittest.TestCase):
    """The catalogue-integrity lane reads sidecar paths in bulk (#248):
    one backup_path_index() query feeds the whole audit and no
    read_backup call runs per book, with the drift rows unchanged."""

    _STALE_OPF = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title>Old Dune</dc:title>"
        "<dc:creator>Frank Herbert</dc:creator>"
        "</metadata></package>"
    )

    def test_health_lane_never_calls_read_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root / "real", with_files=True)
            b1_dir = db_path.parent / "Frank Herbert" / "Dune (1)"
            (b1_dir / "metadata.opf").write_text(self._STALE_OPF, encoding="utf-8")

            calls = {"read_backup": 0}
            real_read_backup = CalibreDB.read_backup

            def counting(db, book_id):
                calls["read_backup"] += 1
                return real_read_backup(db, book_id)

            with mock.patch.object(CalibreDB, "read_backup", counting):
                rc, out, err = _run_cli(
                    ["--health", "--format", "json", "--db", str(db_path), "--quiet"]
                )
            self.assertEqual(rc, 0, err)
            self.assertEqual(json.loads(out)["opf_drift"], 1)
            self.assertEqual(calls["read_backup"], 0)

    def test_opf_drift_compare_takes_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp))
            with CalibreDB(str(db_path)) as db:
                book = db.get_book(1)
            drift = opf_drift_compare(self._STALE_OPF.encode("utf-8"), book)
            self.assertEqual({d["field"] for d in drift}, {"title", "publisher"})
            self.assertEqual(opf_drift_compare(None, book), [])


class TestSelectiveChecks331(unittest.TestCase):
    """#331's gating pins: a requested family runs, an unrequested
    collector stays cold, unknown names refuse at the door, and the
    JSON names what ran."""

    def _health(self, db_path, *extra):
        import contextlib
        import io

        from cquarry_cli.cli import main

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = main(["--health", "--format", "json", "--db", str(db_path), *extra])
        # rc==2 refusals write nothing on stdout; the caller decides
        return rc, out.getvalue(), err.getvalue()

    def test_unknown_check_name_exits_two_naming_the_valid_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp) / "lib", with_files=False)
            rc, _, err = self._health(db_path, "--check", "bogus")
            self.assertEqual(rc, 2, err)
            self.assertIn("unknown check name", err)
            self.assertIn("opf_drift", err)

    def test_selective_run_carries_checks_run_and_skips_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = _make_library(root / "lib", with_files=True)
            rc, raw, err = self._health(db_path, "--check", "duplicate")
            self.assertEqual(rc, 0, err)
            health = json.loads(raw)
            self.assertEqual(health["checks_run"], ["duplicate"])
            # the unrequested families read as checked-nothing (None),
            # never as zero-findings
            self.assertEqual(health["books"], 3)  # a total, not a finding (#345)
            self.assertIsNone(health["opf_drift"])

    def test_full_run_lists_every_family(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = _make_library(Path(tmp) / "lib", with_files=False)
            rc, raw, _ = self._health(db_path)
            self.assertEqual(rc, 0)
            health = json.loads(raw)
            from cquarry_cli.modes.audit import CHECK_CATALOG

            self.assertEqual(health["checks_run"], sorted(CHECK_CATALOG))


if __name__ == "__main__":
    unittest.main()
