"""Tests for Phase 16's set-oriented writes: one target source (--ids,
--from-search, --from-untagged, --from-manifest), id-less --batch-* verbs,
dry-run by default, the manifest-only rating carve-out, and honest
per-verb reporting.

Every write runs against a temp database built with stdlib only; the
Calibre-closed pgrep guard is stubbed so the suite never depends on
whether the real Calibre happens to be running.
"""

import contextlib
import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from unittest import mock

from cquarry_cli import writeops
from cquarry_cli.cli import main

from _fixtures import SCHEMA as _SCHEMA

# Set mode's audience column: the normalized value + link tables ride
# with this fixture (the registry row is seeded per test).
_SCHEMA += """
CREATE TABLE custom_column_1 (id INTEGER PRIMARY KEY, value TEXT);
CREATE TABLE books_custom_column_1_link (id INTEGER PRIMARY KEY, book INT,
    value INT, UNIQUE (book, value));
"""


class _TempDBCase(unittest.TestCase):
    def setUp(self):
        # The DB lives in its own directory so a sibling temp dir counts as
        # OUTSIDE the library for the --backup-dir check, exactly as in
        # production.
        self._tmp = tempfile.mkdtemp(prefix="cquarry_lib_")
        self.db_path = os.path.join(self._tmp, "metadata.db")
        con = sqlite3.connect(self.db_path)
        con.executescript(_SCHEMA)
        con.executemany(
            "INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,"
            "has_cover,last_modified,series_index,path,uuid) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    1,
                    "Tagged",
                    "Tagged",
                    "Author A",
                    "2020-01-01",
                    "2020-01-01",
                    1,
                    "2020-01-01 00:00:00",
                    1.0,
                    "p1",
                    "u1",
                ),
                (
                    2,
                    "Untagged Target",
                    "Untagged Target",
                    "Author A",
                    "2020-01-02",
                    "2020-01-02",
                    0,
                    "2020-01-02 00:00:00",
                    1.0,
                    "p2",
                    "u2",
                ),
            ],
        )
        con.execute("INSERT INTO tags (id, name) VALUES (1, 'Curated')")
        con.execute("INSERT INTO books_tags_link (book, tag) VALUES (1, 1)")
        con.execute("INSERT INTO ratings (id, rating) VALUES (1, 9)")
        con.execute("INSERT INTO books_ratings_link (book, rating) VALUES (1, 1)")
        con.execute(
            "INSERT INTO custom_columns (id, label, name, datatype, is_multiple, "
            "editable, display, normalized) "
            "VALUES (1, 'audience', 'Audience', 'text', 1, 1, '{}', 1)"
        )
        con.commit()
        con.close()
        # The suite must not depend on whether the real Calibre is running.
        self._guard = mock.patch(
            "cquarry_cli.guards.calibre_running", return_value=False
        )
        self._guard.start()
        self.addCleanup(self._guard.stop)

    def tearDown(self):
        shutil.rmtree(self._tmp)

    def _tag_map(self):
        con = sqlite3.connect(self.db_path)
        try:
            return {
                book: sorted(
                    n
                    for (n,) in con.execute(
                        "SELECT t.name FROM books_tags_link l JOIN tags t "
                        "ON t.id = l.tag WHERE l.book = ?",
                        (book,),
                    )
                )
                for book in (1, 2)
            }
        finally:
            con.close()


class TestBlankTargetSources(_TempDBCase):
    def test_blank_target_sources_are_named_even_without_batch_verbs(self):
        for flag in ("--ids", "--from-manifest"):
            for batch in ([], ["--batch-add-tag", "Test"]):
                with self.subTest(flag=flag, batch=batch):
                    out, err = io.StringIO(), io.StringIO()
                    with redirect_stdout(out), redirect_stderr(err):
                        code = main(["--db", self.db_path, flag, "", *batch])
                    self.assertEqual(code, 2)
                    self.assertIn(flag, err.getvalue())
                    self.assertNotIn("need a target source", err.getvalue())


class TestRepeatableEdits(_TempDBCase):
    def test_column_and_identifier_edits_repeat_in_one_set_pass(self):
        from contextlib import closing

        from cquarry.db import CalibreDB

        with closing(sqlite3.connect(self.db_path)) as con, con:
            con.executescript("""
                INSERT INTO custom_columns (id,label,name,datatype,is_multiple,editable,normalized)
                VALUES (2,'shelf','Shelf','text',1,1,1);
                CREATE TABLE custom_column_2 (id INTEGER PRIMARY KEY, value TEXT);
                CREATE TABLE books_custom_column_2_link
                    (id INTEGER PRIMARY KEY, book INT, value INT, UNIQUE (book, value));
            """)
        backup = self.enterContext(
            tempfile.TemporaryDirectory(prefix="cquarry_repeat_")
        )
        base = [
            "--ids",
            "1",
            "--apply",
            "--backup-dir",
            backup,
            "--db",
            self.db_path,
            "--format",
            "json",
        ]
        set_flags = [
            "--batch-set-column",
            "#audience",
            "A",
            "--batch-set-column",
            "#shelf",
            "S",
            "--batch-set-identifier",
            "first",
            "1",
            "--batch-set-identifier",
            "second",
            "2",
        ]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main([*base, *set_flags]), 0)
        with CalibreDB(self.db_path) as db:
            self.assertTrue(db.load_custom_column("#audience").get(1))
            self.assertTrue(db.load_custom_column("#shelf").get(1))
            self.assertEqual(db.get_identifiers(1), {"first": "1", "second": "2"})
        self.assertEqual(len(os.listdir(backup)), 1)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(
                main(
                    [
                        *base,
                        "--batch-clear-column",
                        "#audience",
                        "--batch-clear-column",
                        "#shelf",
                        "--batch-clear-identifier",
                        "first",
                        "--batch-clear-identifier",
                        "second",
                    ]
                ),
                0,
            )
        with CalibreDB(self.db_path) as db:
            self.assertFalse(db.load_custom_column("#audience").get(1))
            self.assertFalse(db.load_custom_column("#shelf").get(1))
            self.assertEqual(db.get_identifiers(1), {})
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(
                main(
                    [
                        *base,
                        "--batch-set-column",
                        "#reading_status",
                        "A",
                        "--batch-set-column",
                        "#shelf",
                        "S",
                    ]
                ),
                2,
            )
        self.assertIn("banned", err.getvalue())
        self.assertEqual(len(os.listdir(backup)), 2)


class TestTargetSetSources(_TempDBCase):
    """Exactly one source, always with verbs; combinations are refused
    before anything executes."""

    def test_two_sources_refused(self):
        # The mutually exclusive argparse group catches this before main()
        # runs, exiting 2 the same way an argument problem should.
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                main(
                    [
                        "--ids",
                        "1",
                        "--from-untagged",
                        "--batch-clear-tags",
                        "--db",
                        self.db_path,
                    ]
                )
        self.assertEqual(caught.exception.code, 2)

    def test_verbs_need_a_source(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--batch-clear-tags", "--db", self.db_path])
        self.assertEqual(rc, 2)
        self.assertIn("need a target source", err.getvalue())

    def test_source_needs_verbs(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--ids", "1", "--db", self.db_path])
        self.assertEqual(rc, 2)
        self.assertIn("at least one --batch-* verb", err.getvalue())

    def test_single_book_verb_combination_refused_and_nothing_ran(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--set-title",
                    "1",
                    "Should Not Stick",
                    "--batch-clear-tags",
                    "--ids",
                    "2",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("cannot be combined", err.getvalue())
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            title = con.execute("SELECT title FROM books WHERE id=1").fetchone()[0]
        self.assertEqual(title, "Tagged")

    def test_unknown_ids_abort_before_anything_opens_writable(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(["--ids", "1,99", "--batch-clear-tags", "--db", self.db_path])
        self.assertEqual(rc, 2)
        self.assertIn("unknown book id(s): 99", err_cap.getvalue())

    def test_bad_id_token_refused(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--ids", "1,x", "--batch-clear-tags", "--db", self.db_path])
        self.assertEqual(rc, 2)

    def test_missing_manifest_file_refused(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--from-manifest",
                    "/nonexistent/batch.ids",
                    "--batch-clear-tags",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("unreadable", err.getvalue())

    def test_manifest_unknown_id_refused(self):
        fd, path = tempfile.mkstemp(suffix=".ids", text=True)
        os.write(fd, b"1\n2, 99\n")
        os.close(fd)
        self.addCleanup(os.remove, path)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                ["--from-manifest", path, "--batch-clear-tags", "--db", self.db_path]
            )
        self.assertEqual(rc, 2)
        self.assertIn("unknown book id(s): 99", err_cap.getvalue())

    def test_from_search_resolves_read_only(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--from-search",
                    "tags:Curated",
                    "--batch-clear-tags",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        self.assertIn("Resolved 1 book(s): 1", out.getvalue())
        self.assertIn("--from-search tags:Curated", out.getvalue())
        self.assertEqual(self._tag_map()[1], ["Curated"])

    def test_from_untagged_resolves_read_only(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                ["--from-untagged", "--batch-add-tag", "Pending", "--db", self.db_path]
            )
        self.assertEqual(rc, 0)
        self.assertIn("Resolved 1 book(s): 2", out.getvalue())

    def test_bad_search_expression_refused(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                [
                    "--from-search",
                    'search:"No Such Search"',
                    "--batch-clear-tags",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("could not be resolved", err_cap.getvalue())

    def test_blank_from_search_refused_before_backup_or_mutation(self):
        # #99: a whitespace-only selector passed the source truthiness
        # gate and the engine stripped it into an all-books read, so a
        # blank filter authorized a whole-library write. Set mode now
        # refuses blank expressions at the usage door (exit 2) before
        # any backup or write opens; the empty string already refused as
        # a missing source, and read mode's empty-query contract is
        # untouched -- the guard lives in setwrite._validate only.
        for blank in ("", "  ", "\t\t"):
            with self.subTest(blank=repr(blank)):
                backup = tempfile.mkdtemp(prefix="cquarry_bak_")
                self.addCleanup(shutil.rmtree, backup, True)
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    rc = main(
                        [
                            "--from-search",
                            blank,
                            "--batch-add-tag",
                            "Swept",
                            "--apply",
                            "--backup-dir",
                            backup,
                            "--db",
                            self.db_path,
                        ]
                    )
                self.assertEqual(rc, 2)
                self.assertEqual(os.listdir(backup), [])
                self.assertEqual(self._tag_map(), {1: ["Curated"], 2: []})
        # The dry-run face refuses the same way: the selector is a usage
        # fact, not an apply fact.
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--from-search",
                    "  ",
                    "--batch-add-tag",
                    "Swept",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertEqual(self._tag_map(), {1: ["Curated"], 2: []})


class TestDryRunDefault(_TempDBCase):
    """Nothing opens WritableCalibreDB without --apply."""

    def test_dry_run_prints_plan_and_writes_nothing(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                ["--ids", "1,2", "--batch-add-tag", "Batch", "--db", self.db_path]
            )
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("DRY RUN", text)
        self.assertIn("Target: --ids 1,2", text)
        self.assertIn("Resolved 2 book(s): 1, 2", text)
        self.assertIn("- add tag 'Batch'", text)
        self.assertEqual(self._tag_map(), {1: ["Curated"], 2: []})

    def test_dry_run_json_shape(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--ids",
                    "1",
                    "--batch-clear-tags",
                    "--format",
                    "json",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report["dry_run"], True)
        self.assertEqual(report["committed"], False)
        self.assertEqual(report["results"], [])
        self.assertEqual(report["target"], "--ids 1")
        self.assertEqual(report["verbs"], ["clear tags"])
        self.assertEqual(self._tag_map()[1], ["Curated"])


class TestApply(_TempDBCase):
    """--apply: mandatory --backup-dir outside the library, one batch()
    transaction, honest per-verb reporting."""

    def test_empty_apply_validates_rails_without_a_backup_or_writer(self):
        with tempfile.TemporaryDirectory() as outside:
            argv = [
                "--db",
                self.db_path,
                "--from-search",
                "tags:=Does Not Exist",
                "--batch-add-tag",
                "Batch",
                "--apply",
                "--format",
                "json",
            ]
            with (
                mock.patch(
                    "cquarry_cli.guards.calibre_running", return_value=False
                ) as live,
                mock.patch("cquarry.write.WritableCalibreDB") as writer,
                redirect_stdout(io.StringIO()) as out,
            ):
                self.assertEqual(main([*argv, "--backup-dir", outside]), 0)
                self.assertEqual(os.listdir(outside), [])
                writer.assert_not_called()
                report = json.loads(out.getvalue())
                self.assertEqual(report["ids"], [])
                self.assertFalse(report["committed"])
                live.return_value = True
                self.assertEqual(main([*argv, "--backup-dir", outside]), 1)
                live.return_value = False
                self.assertEqual(
                    main([*argv, "--backup-dir", os.path.dirname(self.db_path)]), 2
                )

    def test_apply_requires_backup_dir(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                [
                    "--ids",
                    "1",
                    "--batch-add-tag",
                    "Batch",
                    "--apply",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("--backup-dir", err_cap.getvalue())
        self.assertEqual(self._tag_map()[1], ["Curated"])

    def test_backup_dir_inside_library_refused(self):
        lib_dir = os.path.dirname(self.db_path)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                [
                    "--ids",
                    "1",
                    "--batch-add-tag",
                    "Batch",
                    "--apply",
                    "--backup-dir",
                    lib_dir,
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("OUTSIDE the library directory", err_cap.getvalue())

    def test_apply_happy_path(self):
        backup_dir = tempfile.mkdtemp(prefix="cquarry_bak_")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--ids",
                    "1,2",
                    "--batch-add-tag",
                    "Batch",
                    "--apply",
                    "--backup-dir",
                    backup_dir,
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("Backed up metadata.db to", text)
        self.assertIn("add tag 'Batch': 2 applied, 0 already-so, 0 failed", text)
        self.assertIn(
            "Committed as one transaction: 2 applied, 0 already-so, 0 failed.",
            text,
        )
        self.assertEqual(self._tag_map(), {1: ["Batch", "Curated"], 2: ["Batch"]})
        backups = os.listdir(backup_dir)
        self.assertEqual(len(backups), 1)  # timestamped restore point
        self.assertTrue(backups[0].startswith("metadata-"))
        # 3.41.0: the backup goes through the sqlite backup API like the
        # other doors, so it is a live database, not a file copy.
        con = sqlite3.connect(os.path.join(backup_dir, backups[0]))
        try:
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertIsNotNone(con.execute("SELECT COUNT(*) FROM books").fetchone())
        finally:
            con.close()

    def test_apply_reports_already_so(self):
        backup_dir = tempfile.mkdtemp(prefix="cquarry_bak_")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--ids",
                    "1,2",
                    "--batch-clear-tags",
                    "--apply",
                    "--backup-dir",
                    backup_dir,
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        self.assertIn("clear tags: 1 applied, 1 already-so, 0 failed", out.getvalue())
        self.assertEqual(self._tag_map(), {1: [], 2: []})

    def test_failure_rolls_everything_back(self):
        backup_dir = tempfile.mkdtemp(prefix="cquarry_bak_")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                [
                    "--ids",
                    "1",
                    "--batch-add-tag",
                    "Batch",
                    "--batch-set-column",
                    "missing",
                    "X",
                    "--apply",
                    "--backup-dir",
                    backup_dir,
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 1)
        self.assertIn("book 1, set #missing = 'X'", err_cap.getvalue())
        self.assertIn("Nothing was written", out.getvalue())
        self.assertEqual(self._tag_map()[1], ["Curated"])

    def test_commit_per_book_escape_hatch(self):
        backup_dir = tempfile.mkdtemp(prefix="cquarry_bak_")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--ids",
                    "1,2",
                    "--batch-add-tag",
                    "Batch",
                    "--apply",
                    "--commit-per-book",
                    "--backup-dir",
                    backup_dir,
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        self.assertIn("Committed per book (2 transactions)", out.getvalue())
        self.assertEqual(self._tag_map(), {1: ["Batch", "Curated"], 2: ["Batch"]})

    def test_apply_json_shape(self):
        backup_dir = tempfile.mkdtemp(prefix="cquarry_bak_")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--ids",
                    "1",
                    "--batch-add-tag",
                    "Batch",
                    "--apply",
                    "--format",
                    "json",
                    "--backup-dir",
                    backup_dir,
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report["committed"], True)
        self.assertEqual(report["dry_run"], False)
        self.assertEqual(report["verbs"], ["add tag 'Batch'"])
        self.assertEqual(
            report["results"],
            [{"id": 1, "verb": "add tag 'Batch'", "status": "applied", "detail": None}],
        )

    def test_series_index_lands(self):
        backup_dir = tempfile.mkdtemp(prefix="cquarry_bak_")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--ids",
                    "1,2",
                    "--batch-set-series",
                    "Wings",
                    "--series-index",
                    "2.5",
                    "--apply",
                    "--backup-dir",
                    backup_dir,
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db_path)
        try:
            rows = con.execute(
                "SELECT l.book, s.name, b.series_index FROM books_series_link l "
                "JOIN series s ON s.id = l.series JOIN books b ON b.id = l.book "
                "ORDER BY l.book"
            ).fetchall()
        finally:
            con.close()
        self.assertEqual(rows, [(1, "Wings", 2.5), (2, "Wings", 2.5)])

    def test_series_index_without_batch_set_series_refused(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--ids",
                    "1",
                    "--batch-clear-tags",
                    "--series-index",
                    "2",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)


class TestPapercuts(_TempDBCase):
    """The :740 papercuts: a cover-state typo used to traceback with
    exit 1; the backup used to overwrite by fixed name; the dry-run JSON
    hid the resolved ids."""

    def test_cover_typo_is_a_usage_error_not_a_traceback(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                [
                    "--ids",
                    "1",
                    "--batch-set-cover",
                    "maybe",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("cover state", err_cap.getvalue())

    def test_second_backup_keeps_the_first(self):
        backup_dir = tempfile.mkdtemp(prefix="cquarry_bak_")
        self.addCleanup(shutil.rmtree, backup_dir, True)
        for _ in range(2):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = main(
                    [
                        "--ids",
                        "1",
                        "--batch-add-tag",
                        "Batch",
                        "--apply",
                        "--backup-dir",
                        backup_dir,
                        "--db",
                        self.db_path,
                    ]
                )
            self.assertEqual(rc, 0)
        backups = os.listdir(backup_dir)
        self.assertEqual(len(backups), 2)  # both restore points survive

    def test_dry_run_json_names_the_resolved_ids(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--ids",
                    "1,2",
                    "--batch-add-tag",
                    "Batch",
                    "--format",
                    "json",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["ids"], [1, 2])


class TestEmptyValues(_TempDBCase):
    """The sweep's pair of empty-string holes: `--batch-set-title ""`
    vanished through the truthiness gates while `--batch-set-column
    audience ""` was collected and cquarry treats '' as a clear -- it
    wiped the column on every targeted book with rc 0. Both are refused
    arguments now, exit 2."""

    def test_empty_column_value_is_refused_not_a_clear(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                [
                    "--ids",
                    "1,2",
                    "--batch-set-column",
                    "audience",
                    "",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("empty value is refused", err_cap.getvalue())

    def test_empty_title_is_refused_not_silently_dropped(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                [
                    "--ids",
                    "1",
                    "--batch-set-title",
                    "",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("empty value is refused", err_cap.getvalue())

    def test_empty_tag_is_refused(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                [
                    "--ids",
                    "1",
                    "--batch-add-tag",
                    "",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("empty value is refused", err_cap.getvalue())


class TestCommitPerBook(_TempDBCase):
    """The sweep found --commit-per-book mechanically inert: nested
    batches joined the outer transaction while the report claimed per-book
    commits. Each book is now its own outermost batch, a book whose verbs
    fail rolls back alone, and the report says exactly that."""

    def _flaky_tag(self):
        real = writeops.action_add_tag

        def flaky(bid, tags, quiet=False):
            if bid == 2:

                def broken(wdb):
                    raise ValueError("boom on book 2")

                return broken
            return real(bid, tags, quiet=quiet)

        return mock.patch.object(writeops, "action_add_tag", side_effect=flaky)

    def test_lock_at_commit_reports_the_earlier_book(self):
        from cquarry.write import WritableCalibreDB

        batch = WritableCalibreDB.batch
        calls = 0

        @contextmanager
        def lock_second_commit(writer):
            nonlocal calls
            calls += 1
            with batch(writer):
                yield
                if calls == 2:
                    raise sqlite3.OperationalError("fixture lock")

        backup_dir = tempfile.mkdtemp(prefix="cquarry_bak_")
        self.addCleanup(shutil.rmtree, backup_dir, True)
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(WritableCalibreDB, "batch", lock_second_commit),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            rc = main(
                [
                    "--ids",
                    "1,2",
                    "--batch-add-tag",
                    "Batch",
                    "--apply",
                    "--commit-per-book",
                    "--backup-dir",
                    backup_dir,
                    "--format",
                    "json",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 1)
        self.assertIn("fixture lock", err.getvalue())
        result = json.loads(out.getvalue())
        self.assertFalse(result["committed"])
        self.assertEqual(
            {row["id"]: row["book_committed"] for row in result["results"]},
            {1: True, 2: False},
        )
        self.assertEqual(self._tag_map()[1], ["Batch", "Curated"])
        self.assertEqual(self._tag_map()[2], [])

    def test_failing_book_rolls_back_alone_and_the_rest_commit(self):
        backup_dir = tempfile.mkdtemp(prefix="cquarry_bak_")
        self.addCleanup(shutil.rmtree, backup_dir, True)
        out, err = io.StringIO(), io.StringIO()
        with (
            self._flaky_tag(),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            rc = main(
                [
                    "--ids",
                    "1,2",
                    "--batch-add-tag",
                    "Batch",
                    "--apply",
                    "--commit-per-book",
                    "--backup-dir",
                    backup_dir,
                    "--format",
                    "json",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 1)
        tags = self._tag_map()
        self.assertEqual(tags[1], ["Batch", "Curated"])  # book 1 committed
        self.assertEqual(tags[2], [])  # book 2 rolled back alone
        payload = json.loads(out.getvalue())
        self.assertFalse(payload["committed"])
        by_book = {r["id"]: r["status"] for r in payload["results"]}
        self.assertEqual(by_book[1], "applied")
        self.assertEqual(by_book[2], "failed")  # the verb itself failed
        committed_by_book = {r["id"]: r["book_committed"] for r in payload["results"]}
        self.assertEqual(committed_by_book, {1: True, 2: False})

    def test_all_books_commit_per_book(self):
        backup_dir = tempfile.mkdtemp(prefix="cquarry_bak_")
        self.addCleanup(shutil.rmtree, backup_dir, True)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--ids",
                    "1,2",
                    "--batch-add-tag",
                    "Batch",
                    "--apply",
                    "--commit-per-book",
                    "--backup-dir",
                    backup_dir,
                    "--format",
                    "json",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["committed"])
        self.assertEqual(
            [r["book_committed"] for r in payload["results"]], [True, True]
        )
        self.assertEqual(self._tag_map()[2], ["Batch"])


class TestRatingCarveOut(_TempDBCase):
    """--batch-clear-rating is manifest-only, mechanically enforced; the
    banned labels are refused by name."""

    def test_rating_clear_refused_with_ids(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(["--ids", "1", "--batch-clear-rating", "--db", self.db_path])
        self.assertEqual(rc, 2)
        self.assertIn("--from-manifest", err_cap.getvalue())
        with contextlib.closing(sqlite3.connect(self.db_path)) as con:
            linked = con.execute("SELECT COUNT(*) FROM books_ratings_link").fetchone()[
                0
            ]
        self.assertEqual(linked, 1)

    def test_rating_clear_refused_with_search_and_untagged(self):
        for source in (["--from-search", "tags:Curated"], ["--from-untagged"]):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = main(source + ["--batch-clear-rating", "--db", self.db_path])
            self.assertEqual(rc, 2)

    def test_rating_clear_refused_without_a_real_manifest(self):
        # The honor-system gate: any id file used to unlock a bulk rating
        # clear. The repo's own manifest validator is now consulted.
        fd, path = tempfile.mkstemp(suffix=".ids", text=True)
        os.write(fd, b"1\n")
        os.close(fd)
        self.addCleanup(os.remove, path)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(
                [
                    "--from-manifest",
                    path,
                    "--batch-clear-rating",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("does not validate as one", err_cap.getvalue())

    def test_rating_clear_legal_with_manifest(self):
        # The gate is mechanically real: the id file must be a valid,
        # sealed batch manifest, and the targets must be ids it imported.
        from cquarry_cli import manifest as _manifest

        man = _manifest.new_manifest(self._tmp)
        entry = _manifest.new_file_entry("book.epub")
        entry["verdict"] = "approved_for_import"
        entry["import"]["imported_id"] = 1
        _manifest.add_file(man, entry)
        _manifest.approve(man, ["book.epub"])
        _manifest.sign(man)
        fd, path = tempfile.mkstemp(suffix=".json", text=True)
        os.close(fd)
        _manifest.save(man, path)
        self.addCleanup(os.remove, path)
        backup_dir = tempfile.mkdtemp(prefix="cquarry_bak_")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--from-manifest",
                    path,
                    "--batch-clear-rating",
                    "--batch-clear-tags",
                    "--apply",
                    "--backup-dir",
                    backup_dir,
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0, err.getvalue())
        con = sqlite3.connect(self.db_path)
        try:
            linked = con.execute(
                "SELECT COUNT(*) FROM books_ratings_link WHERE book = 1"
            ).fetchone()[0]
        finally:
            con.close()
        self.assertEqual(linked, 0)  # a true clear, no phantom 0 row
        self.assertIn("clear rating: 1 applied", out.getvalue())

    def test_banned_labels_refused_by_name(self):
        cases = [
            ["--batch-set-column", "reading_status", "x"],
            ["--batch-set-column", "#status", "x"],
            ["--batch-clear-column", "DATE_READ"],
            ["--batch-add-column-value", "date_read", "x"],
        ]
        for verb in cases:
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err) as err_cap:
                rc = main(["--ids", "1"] + verb + ["--db", self.db_path])
            self.assertEqual(rc, 2, verb)
            self.assertIn("banned for set writes", err_cap.getvalue())

    def test_add_column_value_appends(self):
        backup_dir = tempfile.mkdtemp(prefix="cquarry_bak_")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--ids",
                    "1",
                    "--batch-add-column-value",
                    "audience",
                    "Brandon",
                    "--apply",
                    "--backup-dir",
                    backup_dir,
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 0)
        self.assertIn("add #audience value 'Brandon': 1 applied", out.getvalue())
        con = sqlite3.connect(self.db_path)
        try:
            values = [
                r[0]
                for r in con.execute(
                    "SELECT c.value FROM books_custom_column_1_link l "
                    "JOIN custom_column_1 c ON c.id = l.value WHERE l.book = 1"
                )
            ]
        finally:
            con.close()
        self.assertEqual(values, ["Brandon"])


class TestApplyModeDangling(_TempDBCase):
    """--apply and friends mean nothing without a set write."""

    def test_apply_alone_refused(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err) as err_cap:
            rc = main(["--apply", "--db", self.db_path])
        self.assertEqual(rc, 2)
        self.assertIn("need a target source", err_cap.getvalue())

    def test_backup_dir_alone_refused(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--backup-dir", "/tmp", "--db", self.db_path])
        self.assertEqual(rc, 2)

    def test_csv_format_refused_for_set_writes(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(
                [
                    "--ids",
                    "1",
                    "--batch-clear-tags",
                    "--format",
                    "csv",
                    "--db",
                    self.db_path,
                ]
            )
        self.assertEqual(rc, 2)


class TestSingleBookRatingZeroRemap(_TempDBCase):
    """--set-rating ID 0 remaps to a true clear (Brandon's 2026-09-06
    decision): the phantom 0-rating row is gone, matching Calibre's own
    0-stars semantics."""

    def test_zero_clears_an_existing_rating(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--set-rating", "1", "0", "--db", self.db_path])
        self.assertEqual(rc, 0)
        self.assertIn("Cleared rating of book 1.", out.getvalue())
        con = sqlite3.connect(self.db_path)
        try:
            linked = con.execute(
                "SELECT COUNT(*) FROM books_ratings_link WHERE book = 1"
            ).fetchone()[0]
        finally:
            con.close()
        self.assertEqual(linked, 0)

    def test_zero_on_unrated_book_is_an_honest_no_op(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(["--set-rating", "2", "0", "--db", self.db_path])
        self.assertEqual(rc, 0)
        self.assertIn("Already clear:", out.getvalue())
        con = sqlite3.connect(self.db_path)
        try:
            for_book_2 = con.execute(
                "SELECT COUNT(*) FROM books_ratings_link WHERE book = 2"
            ).fetchone()[0]
            total = con.execute("SELECT COUNT(*) FROM ratings").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(for_book_2, 0)  # no phantom row written
        self.assertEqual(total, 1)  # book 1's seeded rating untouched


class TestSliceCVerbs(_TempDBCase):
    """The slice-C batch verbs (issue #186): --batch-set-tags (full
    replace), --batch-set-timestamp, --batch-set-series-index, and
    --batch-set-custom-series-index, with the #214 preview rendering
    their diffs free (the engine whitelist covers all four)."""

    def setUp(self):
        super().setUp()
        # A SIBLING dir: the harness's db lives inside the library dir,
        # so the backup rail needs a target outside it.
        self._bak = tempfile.mkdtemp(prefix="cquarry_bak_")

    def tearDown(self):
        shutil.rmtree(self._bak, ignore_errors=True)
        super().tearDown()

    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--db", self.db_path, *argv])
        return code, out.getvalue(), err.getvalue()

    def _book_tags(self, book_id):
        con = sqlite3.connect(self.db_path)
        try:
            return [
                r[0]
                for r in con.execute(
                    "SELECT t.name FROM books_tags_link l JOIN tags t "
                    "ON t.id = l.tag WHERE l.book = ? ORDER BY t.name",
                    (book_id,),
                ).fetchall()
            ]
        finally:
            con.close()

    def _seed(self, sql):
        con = sqlite3.connect(self.db_path)
        try:
            con.execute(sql)
            con.commit()
        finally:
            con.close()

    def test_batch_set_tags_dry_run_then_apply(self):
        code, out, _err = self._run(
            "--ids", "1,2", "--batch-set-tags", "curated, queue"
        )
        self.assertEqual(code, 0)
        self.assertIn("set tags to curated, queue", out)
        self.assertIn("DRY RUN", out)
        self.assertEqual(self._book_tags(1), ["Curated"])
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, out, _err = self._run(
                "--ids",
                "1,2",
                "--batch-set-tags",
                "curated, queue",
                "--apply",
                "--backup-dir",
                self._bak,
            )
        self.assertEqual(code, 0)
        self.assertIn("2 applied", out)
        self.assertEqual(self._book_tags(1), ["curated", "queue"])
        self.assertEqual(self._book_tags(2), ["curated", "queue"])

    def test_batch_set_tags_replaces_not_appends(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, _out, _err = self._run(
                "--ids",
                "1",
                "--batch-set-tags",
                "fresh",
                "--apply",
                "--backup-dir",
                self._bak,
            )
        self.assertEqual(code, 0)
        self.assertEqual(self._book_tags(1), ["fresh"])

    def test_batch_set_timestamp_applies(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, out, _err = self._run(
                "--ids",
                "1,2",
                "--batch-set-timestamp",
                "2021-03-04",
                "--apply",
                "--backup-dir",
                self._bak,
            )
        self.assertEqual(code, 0)
        con = sqlite3.connect(self.db_path)
        try:
            stamps = [
                r[0][:10]
                for r in con.execute(
                    "SELECT timestamp FROM books ORDER BY id"
                ).fetchall()
            ]
        finally:
            con.close()
        self.assertEqual(stamps, ["2021-03-04", "2021-03-04"])
        self.assertIn("2 applied", out)

    def test_batch_set_series_index_requires_a_series(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, _out, err = self._run(
                "--ids",
                "1",
                "--batch-set-series-index",
                "2.5",
                "--apply",
                "--backup-dir",
                self._bak,
            )
        self.assertEqual(code, 1)
        self.assertIn("no series", err)

    def test_batch_set_series_index_after_set_series(self):
        with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
            code, _out, _err = self._run(
                "--ids",
                "1,2",
                "--batch-set-series",
                "Bulk Series",
                "--apply",
                "--backup-dir",
                self._bak,
            )
            self.assertEqual(code, 0)
            code, out, _err = self._run(
                "--ids",
                "1,2",
                "--batch-set-series-index",
                "7",
                "--apply",
                "--backup-dir",
                self._bak,
            )
        self.assertEqual(code, 0)
        con = sqlite3.connect(self.db_path)
        try:
            indexes = [
                r[0]
                for r in con.execute(
                    "SELECT series_index FROM books ORDER BY id"
                ).fetchall()
            ]
        finally:
            con.close()
        self.assertEqual(indexes, [7.0, 7.0])
        self.assertIn("2 applied", out)

    def test_batch_set_custom_series_index_forbidden_label(self):
        code, _out, err = self._run(
            "--ids", "1", "--batch-set-custom-series-index", "date_read", "2"
        )
        self.assertEqual(code, 2)
        self.assertIn("banned", err)

    def test_batch_set_custom_series_index_refuses_a_blankish_label(self):
        # #534: "   #" passed the old blank check (lstrip takes only '#'
        # characters) and the unstripped spelling rode into the write.
        code, _out, err = self._run(
            "--ids", "1", "--batch-set-custom-series-index", "   #", "1"
        )
        self.assertEqual(code, 2)
        self.assertIn("blank", err)

    def test_batch_set_tags_preview_renders_the_diff(self):
        self._seed("INSERT INTO tags (id, name) VALUES (10, 'gone')")
        self._seed("INSERT INTO books_tags_link (book, tag) VALUES (1, 10)")
        code, out, _err = self._run(
            "--ids", "1", "--batch-set-tags", "kept", "--preview"
        )
        self.assertEqual(code, 0)
        self.assertIn("Preview:", out)
        self.assertIn("- 'gone'", out)
        self.assertIn("+ 'kept'", out)
        # The preview writes nothing.
        self.assertIn("gone", self._book_tags(1))
        self.assertNotIn("kept", self._book_tags(1))

    def test_batch_series_index_doors_refuse_non_finite(self):
        # #275: the engine refuses a non-finite index after write
        # preflight; the batch doors refuse it as usage before any plan.
        # (A bare `-inf` never reaches the door: argparse reads it as an
        # option. The equals form reaches the argparse type door.)
        for raw in ("nan", "inf"):
            code, _out, err = self._run("--ids", "1", "--batch-set-series-index", raw)
            self.assertEqual(code, 2, raw)
            self.assertIn("finite", err)
            code, _out, err = self._run(
                "--ids", "1", "--batch-set-custom-series-index", "audience", raw
            )
            self.assertEqual(code, 2, raw)
            self.assertIn("finite", err)
        for raw in ("--batch-set-series-index=nan", "--batch-set-series-index=-inf"):
            code, _out, err = self._run("--ids", "1", raw)
            self.assertEqual(code, 2, raw)
            self.assertIn("finite", err)


if __name__ == "__main__":
    unittest.main()
